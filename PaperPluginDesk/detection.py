"""Read local server and launcher metadata without starting Minecraft."""
import json
import re
import zipfile
from pathlib import Path

VERSION = r"\d+(?:\.\d+){1,3}"
def metadata(path):
    try:
        if path.stat().st_size < 4_000_000:
            with path.open(encoding="utf-8-sig") as src:
                value = json.load(src)
                return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def detect(root):
    choices = {}

    def add(game, source):
        if isinstance(game, str) and re.fullmatch(VERSION, game):
            choices.setdefault(game, source)

    # Active binary metadata takes precedence over filenames or a historical log.
    for path in sorted(root.glob("*.jar")):
        try:
            with zipfile.ZipFile(path) as jar:
                if "version.json" in jar.namelist() and jar.getinfo("version.json").file_size < 1_000_000:
                    data = json.loads(jar.read("version.json"))
                    if isinstance(data, dict) and ("world_version" in data or "protocol_version" in data):
                        add(data.get("id"), path.name)
                key = "META-INF/versions.list"
                if key in jar.namelist() and jar.getinfo(key).file_size < 1_000_000:
                    for line in jar.read(key).decode().splitlines():
                        fields = line.split()
                        if len(fields) == 3:
                            add(fields[1], path.name)
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
            pass
        match = re.match(rf"paper-({VERSION})(?:-|\.jar$)", path.name, re.I)
        if match:
            add(match[1], path.name)
    if choices:
        return choices
    try:
        with (root / "logs/latest.log").open("rb") as src:
            log = src.read(2_000_000).decode("utf-8", "replace")
        for pattern in [rf"Starting minecraft server version ({VERSION})(?=\s|$)", rf"for Minecraft ({VERSION})(?=\s|$)"]:
            for value in re.findall(pattern, log, re.I):
                add(value, "logs/latest.log")
    except OSError:
        pass
    if not choices:
        for path in root.glob("versions/*/*.json"):
            doc = metadata(path)
            add(doc.get("inheritsFrom") or doc.get("id"), "런처 버전 목록")
        for path in root.glob("versions/*/paper-*.jar"):
            add(path.parent.name, "서버 버전 폴더")
    return choices
