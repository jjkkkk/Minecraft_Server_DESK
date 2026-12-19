import json
import logging
import os
import platform
import tempfile
import zipfile
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

VERSION = "1.11.3"
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PaperPluginDesk"
LOG = logging.getLogger("paperdesk")
LOG.addHandler(logging.NullHandler())


def start_logging():
    folder = DATA / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + f"-{os.getpid()}.log"
    handler = RotatingFileHandler(folder / name, maxBytes=512_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.setLevel(logging.INFO)
    LOG.addHandler(handler)
    for old in sorted(folder.glob("*.log*"), reverse=True)[30:]:
        try:
            old.unlink()
        except OSError:
            pass
    LOG.info("start app=%s os=%s %s python=%s", VERSION, platform.system(), platform.release(), platform.python_version())


def error_code(exc):
    # Structured diagnostics avoid URLs, notification topics, paths and usernames.
    fields = [type(exc).__name__]
    for key in ("code", "errno", "winerror"):
        v = getattr(exc, key, None)
        if isinstance(v, int):
            fields.append(f"{key}={v}")
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        fields.append(error_code(reason))
    return " ".join(fields)


def export_logs(destination):
    files = sorted((DATA / "logs").glob("*.log*"))
    if not files:
        raise ValueError("내보낼 진단 로그가 없습니다.")
    with tempfile.NamedTemporaryFile(dir=Path(destination).parent, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                archive.write(file, file.name)
        os.replace(path, destination)
    finally:
        path.unlink(missing_ok=True)


def load_settings():
    try:
        obj = json.loads((DATA / "settings.json").read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (ValueError, OSError):
        return {}


def save_settings(values):
    DATA.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=DATA)
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(values, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(path, DATA / "settings.json")
    finally:
        path.unlink(missing_ok=True)
