import sys
from pathlib import Path
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_update as local
from windows_drop import read_drop

with patch.object(local.subprocess, "run") as run:
    for output in [b"", b"  ", b"123\r\n456", b"0"]:
        run.return_value.stdout = output
        try:
            local.listener_pid(25575, "RCON")
        except ValueError as exc:
            assert "25575" in str(exc)
        else:
            raise AssertionError(output)
    run.return_value.stdout = b"123\r\n"
    assert local.listener_pid(25575, "RCON") == 123

import tempfile
import zipfile
from diagnostics import LOG
import logging
import io

paths = ["C:/새 폴더/test.jar", "C:/two.jar"]


def query(handle, index, buffer, size):
    if index == 0xFFFFFFFF:
        return len(paths)
    if buffer is not None:
        buffer.value = paths[index]
    return len(paths[index])


shell = Mock()
shell.DragQueryFileW.side_effect = query
assert read_drop(shell, 42) == paths
shell.DragFinish.assert_called_once_with(42)


def jar(path, name, version):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("plugin.yml", f"name: {name}\nversion: {version}\n")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    local.diagnostics.DATA = root / "data"
    logs = io.StringIO()
    LOG.addHandler(logging.StreamHandler(logs))
    LOG.setLevel(logging.INFO)
    plugins = root / "plugins"
    plugins.mkdir()
    for name in ("a", "b"):
        jar(plugins / (name + ".jar"), name, 1)
        jar(root / (name + ".jar"), name, 2)
    assert not local.enqueue(root, [root / "a.jar", root / "b.jar"])
    jar(root / "a.jar", "a", 3)
    assert not local.enqueue(root, [root / "a.jar"])
    (root / "a.jar").unlink()
    batch = local.plan(root)
    assert len(batch) == 2
    assert not list(local.queue_dir(root / "other").glob("*.jar"))
    with patch.object(local.operations, "status", return_value="확인 불가"), patch.object(local.time, "sleep"):
        try:
            local.apply_queue(root, batch, "", "", False)
        except ValueError as exc:
            assert "확인 불가" in str(exc)
        else:
            raise AssertionError("unknown state")
    assert "verify_stop" in logs.getvalue()
    replace = local.os.replace

    def fail_second(src, dest):
        if dest == batch[1][1]:
            raise PermissionError("locked")
        replace(src, dest)

    with patch.object(local, "probe", return_value="포트 닫힘"), patch.object(local.os, "replace", fail_second):
        try:
            local.apply_queue(root, batch, "", "", False)
        except PermissionError:
            pass
        else:
            raise AssertionError("rollback")
    assert local.plan(root) == batch
    with patch.object(local, "shutdown") as shutdown, patch.object(local.os, "startfile", create=True) as launch, \
            patch.object(local.operations, "status", side_effect=["확인 불가", "포트 닫힘", "실행 중"]), patch.object(local.time, "sleep"):
        local.apply_queue(root, batch, "run.bat", "stop", True)
        shutdown.assert_called_once()
        launch.assert_called_once()
    from paperdesk import jar_field
    assert jar_field(plugins / "a.jar", "version") == "3"
    assert jar_field(plugins / "b.jar", "version") == "2"
    assert not local.plan(root)
    assert "rollback" in logs.getvalue() and "batch complete" in logs.getvalue()
print("PASS multiple drop, pending copies, unknown state, rollback, restart and logging")
