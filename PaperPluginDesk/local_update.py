"""Local JAR replacement for Windows Paper servers."""
import ctypes
import hashlib
from diagnostics import LOG, error_code
import os
import socket
import struct
import shutil
import subprocess
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import diagnostics
import operations


def listener_pid(port, label):
    query = (
        "$ErrorActionPreference = 'Stop'; "
        f"Get-NetTCPConnection -State Listen | Where-Object {{ $_.LocalPort -eq {port} }} "
        "| Select-Object -ExpandProperty OwningProcess -Unique"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True, timeout=20, check=True, creationflags=0x080000
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{label} 포트 {port} 조회 실패. Windows PowerShell과 접근 권한을 확인하세요.") from exc
    value = result.stdout.strip()
    if not value:
        raise ValueError(f"{label} 포트 {port}에서 대기 중인 서버가 없습니다. "
                         "server.properties의 포트와 enable-rcon 설정을 확인하고 서버를 다시 시작하세요.")
    if not value.isdigit() or int(value) == 0:
        raise ValueError(f"{label} 포트 {port}의 서버 프로세스를 하나로 확인할 수 없습니다.")
    return int(value)


def shutdown(root, launch, stop):
    props = dict(line.split("=", 1) for line in
                 (root / "server.properties").read_text(encoding="utf-8-sig").splitlines()
                 if "=" in line and not line.startswith("#"))
    if props.get("enable-rcon") != "true" or not props.get("rcon.password"):
        raise ValueError("server.properties에서 enable-rcon=true 및 rcon.password 설정 후 서버를 다시 시작하세요.")
    script = root / launch
    if not script.is_file() or script.suffix.lower() not in (".bat", ".cmd"):
        raise ValueError("실행할 배치 파일을 확인하세요.")
    raw_port = props.get("rcon.port", "25575").strip()
    if not raw_port.isdecimal() or len(raw_port) > 5 or not 1 <= int(raw_port) <= 65535:
        raise ValueError("server.properties의 rcon.port에 1~65535 사이의 숫자를 입력하세요.")
    port = int(raw_port)
    game_port = operations.endpoint(root)[1]
    pid = listener_pid(port, "RCON")
    game_pid = listener_pid(game_port, "게임")
    LOG.info("RCON port=%d pid=%d game_pid=%d", port, pid, game_pid)
    if pid != game_pid:
        raise ValueError("게임 포트와 RCON 포트의 서버가 다릅니다.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        raise OSError("서버 프로세스를 확인할 수 없습니다.")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.settimeout(60)
            with sock.makefile("rb") as stream:
                def send(kind, command, request_id):
                    LOG.info("RCON request stage=%s", {1:"auth", 2:"save", 3:"stop"}[request_id])
                    payload = struct.pack("<ii", request_id, kind) + command.encode() + bytes(2)
                    sock.sendall(struct.pack("<i", len(payload)) + payload)

                def receive(request_id):
                    header = stream.read(4)
                    if len(header) != 4:
                        raise ValueError("RCON 연결이 종료되었습니다.")
                    length, = struct.unpack("<i", header)
                    if not 10 <= length <= 4 * 1024 * 1024:
                        raise ValueError("RCON 응답 크기 오류")
                    packet = stream.read(length)
                    if len(packet) != length or struct.unpack_from("<i", packet)[0] != request_id:
                        raise ValueError("RCON 인증 또는 응답 확인 실패")

                send(3, props["rcon.password"], 1)
                receive(1)
                send(2, "save-all flush", 2)
                receive(2)
                send(2, stop, 3)
                try:
                    receive(3)
                except (OSError, ValueError) as exc:
                    LOG.info("stop response %s", error_code(exc))
        if kernel.WaitForSingleObject(ctypes.c_void_p(handle), 120000) != 0:
            raise ValueError("서버가 종료되지 않았습니다. 종료 명령을 확인하세요.")
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    LOG.info("server process exited pid=%s", pid)
    return script


def queue_dir(root):
    key = os.path.normcase(str(root.resolve()))
    return diagnostics.DATA / "pending" / hashlib.sha256(key.encode()).hexdigest()


def enqueue(root, paths):
    from paperdesk import jar_field
    folder = queue_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    installed = [jar_field(p, "name").casefold() for p in (root / "plugins").glob("*.jar")]
    LOG.info("queue input count=%d", len(paths))
    failures = []
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp) / "incoming"
        for source in map(Path, paths):
            try:
                if source.suffix.lower() != ".jar":
                    raise ValueError("JAR 파일만 지원합니다.")
                shutil.copyfile(source, staged)
                name = jar_field(staged, "name")
                if name == "—" or installed.count(name.casefold()) != 1:
                    raise ValueError("일치하는 기존 플러그인이 하나여야 합니다.")
                with zipfile.ZipFile(staged) as jar:
                    if jar.testzip():
                        raise ValueError("손상된 파일")
                key = hashlib.sha256(name.casefold().encode()).hexdigest()
                os.replace(staged, folder / (key + ".jar"))
                LOG.info("queued server=%s plugin=%r version=%r", folder.name[:10], name, jar_field(source,"version"))
            except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
                LOG.warning("queue rejected file=%r error=%s", source.name, error_code(exc))
                failures.append(f"{source.name} · {exc}")
    return failures


def plan(root):
    from paperdesk import jar_field, digest
    installed = {}
    for path in (root / "plugins").glob("*.jar"):
        installed.setdefault(jar_field(path, "name").casefold(), []).append(path)
    batch = []
    for source in sorted(queue_dir(root).glob("*.jar")):
        name = jar_field(source, "name")
        matches = installed.get(name.casefold(), [])
        if name == "—" or len(matches) != 1 or matches[0].is_symlink():
            raise ValueError(f"{name} 설치 상태가 변경되었습니다. 대기 목록을 확인하세요.")
        original = matches[0]
        batch.append((source, original, digest(original), digest(source)))
    return batch


def probe(root):
    state = operations.status(root, timeout=4, trace=True)
    LOG.info("server=%s state=%s", queue_dir(root).name[:10], state)
    return state


def apply_queue(root, batch, launch, stop, restart):
    from paperdesk import digest
    LOG.info("batch start server=%s count=%d restart=%s", queue_dir(root).name[:10], len(batch), restart)
    stage = "prepare"
    backups = root / "paperdesk-backups"
    backups.mkdir(exist_ok=True)
    committed = []
    try:
        with tempfile.TemporaryDirectory(dir=root / "plugins") as tmp:
            prepared = []
            for source, original, old, new in batch:
                staged = Path(tmp) / source.name
                shutil.copyfile(source, staged)
                if digest(staged) != new or digest(original) != old:
                    raise ValueError("파일이 변경되었습니다. 대기 목록을 다시 확인하세요.")
                backup = backups / (uuid.uuid4().hex + "-" + original.name)
                prepared.append((staged, original, backup, old))
            if restart:
                stage = "shutdown"
                script = shutdown(root, launch, stop)
            stage = "verify_stop"
            for attempt in range(5):
                state = probe(root)
                if state == "포트 닫힘":
                    break
                time.sleep(1)
            else:
                raise ValueError(f"서버 상태가 ‘{state}’입니다. 자동 재시작 설정과 게임 포트를 확인하세요. JAR는 대기 중입니다.")
            stage = "backup"
            for staged, original, backup, old in prepared:
                shutil.copy2(original, backup)
                if digest(backup) != old:
                    raise ValueError("기존 JAR가 변경되어 교체를 보류했습니다.")
                LOG.info("backup=%r", backup.name)
            stage = "replace"
            try:
                for staged, original, backup, old in prepared:
                    if digest(original) != old:
                        raise ValueError("교체 직전 기존 JAR가 변경되었습니다.")
                    os.replace(staged, original)
                    committed.append((backup, original))
                    LOG.info("replaced file=%r", original.name)
            except Exception:
                failures = []
                for backup, original in reversed(committed):
                    try:
                        restore = Path(tmp) / "restore"
                        shutil.copy2(backup, restore)
                        os.replace(restore, original)
                        LOG.info("rollback file=%r", original.name)
                    except OSError:
                        failures.append(original.name)
                if failures:
                    raise RuntimeError("백업에서 수동 복원 필요 · " + ", ".join(failures))
                raise
        stage = "cleanup"
        for source, _, _, new in batch:
            if source.exists() and digest(source) == new:
                source.unlink()
        if restart:
            stage = "restart"
            LOG.info("launching server")
            os.startfile(str(script), cwd=str(root))
            for _ in range(120):
                if operations.status(root) == "실행 중":
                    LOG.info("server online")
                    break
                time.sleep(1)
            else:
                raise ValueError("교체 완료. 서버 재시작 응답을 확인하지 못했습니다.")
        LOG.info("batch complete count=%d", len(batch))
    except Exception as exc:
        LOG.error("batch stage=%s error=%s detail=%s", stage, error_code(exc),
                  str(exc) if isinstance(exc, (ValueError, RuntimeError)) else getattr(exc, "strerror", ""))
        raise


def controls(desk, parent):
    from paperdesk import jar_field
    row = ttk.Frame(parent)
    row.pack(fill="x")

    def settings():
        if not desk.root.get():
            return
        prefs = desk.prefs.setdefault("restart_commands", {})
        key = desk.root.get()
        launch, stop = prefs.get(key, ["run.bat", "stop"])
        launch = simpledialog.askstring("서버 실행", "서버 폴더 기준 실행 배치 파일", initialvalue=launch)
        if not launch:
            return
        stop = simpledialog.askstring("서버 종료", "Paper 콘솔 종료 명령", initialvalue=stop)
        if stop and stop.strip():
            prefs[key] = [launch.strip(), stop.strip()]
            diagnostics.save_settings(desk.prefs)

    def refresh(*args):
        root = Path(desk.root.get())
        count = len(list(queue_dir(root).glob("*.jar"))) if root.is_absolute() else 0
        apply_button.configure(text=f"대기 JAR 업데이트 ({count})")

    def dropped(paths):
        root = Path(desk.root.get())
        if not root.is_absolute() or not (root / "plugins").is_dir():
            messagebox.showinfo("JAR", "서버 탭을 먼저 선택하세요.")
            return
        if not paths:
            return
        try:
            failures = enqueue(root, paths)
        except OSError as exc:
            LOG.error("queue storage error=%s", error_code(exc))
            messagebox.showerror("대기 목록 저장 실패", str(exc))
            return
        refresh()
        if failures:
            messagebox.showwarning("추가하지 못한 파일", "\n".join(failures))

    def clear():
        root = Path(desk.root.get())
        if desk.busy or not root.is_absolute():
            return
        files = list(queue_dir(root).glob("*.jar"))
        names = "\n".join(jar_field(path, "name") for path in files)
        if files and messagebox.askyesno("대기 목록 비우기", names + "\n대기 목록을 비울까요?"):
            for path in files:
                path.unlink(missing_ok=True)
            refresh()

    def apply():
        root = Path(desk.root.get())
        if desk.busy or not root.is_absolute():
            messagebox.showinfo("JAR", "서버를 선택하고 진행 중인 작업이 끝나면 다시 시도하세요.")
            return
        if not list(queue_dir(root).glob("*.jar")):
            messagebox.showinfo("JAR", "먼저 JAR를 놓거나 파일을 선택하세요.")
            return

        def confirm(result):
            batch, state = result
            if state == "확인 불가":
                messagebox.showerror("상태 확인 실패", "서버 포트와 server.properties를 확인하세요. 대기 목록은 유지됩니다.")
                return
            restart = state == "실행 중"
            action = "서버 종료 → 일괄 업데이트 → 재시작" if restart else "일괄 업데이트"
            lines = [f"{jar_field(src,'name')}  {jar_field(old,'version')} → {jar_field(src,'version')}"
                     for src, old, _, _ in batch]
            desk.busy = True
            try:
                approved = messagebox.askyesno(action, "\n".join([str(root), *lines, action + "할까요?"]))
            finally:
                desk.busy = False
            if not batch or not approved:
                return
            launch, stop = desk.prefs.get("restart_commands", {}).get(desk_key, ["run.bat", "stop"])

            def done(_):
                refresh()
                messagebox.showinfo("업데이트 완료", f"{root.name} · {len(batch)}개 교체 완료")
                desk.show_local()

            desk.run(action, lambda: apply_queue(root, batch, launch, stop, restart), done)

        desk_key = desk.root.get()
        desk.run("대기 JAR와 서버 상태 확인 중…", lambda: (plan(root), probe(root)), confirm)

    button = ttk.Button(row, text="JAR 놓기 / 파일 선택", command=lambda: dropped(
        filedialog.askopenfilenames(filetypes=[("Paper JAR", "*.jar")])))
    button.pack(side="left")
    apply_button = ttk.Button(row, command=apply)
    apply_button.pack(side="left")
    ttk.Button(row, text="대기 비우기", command=clear).pack(side="left")
    desk.root.trace_add("write", refresh)
    desk.refresh_pending = refresh
    refresh()

    def register_drop():
        if os.name == "nt":
            import windows_drop
            try:
                windows_drop.register(desk.win, dropped)
                return
            except (AttributeError, OSError):
                diagnostics.LOG.exception("Windows drop registration failed")
        button.configure(text="JAR 파일 선택 (드롭 사용 불가)")

    desk.win.after_idle(register_drop)
    ttk.Button(row, text="실행 파일 · 종료 명령 설정", command=settings).pack(side="left")
