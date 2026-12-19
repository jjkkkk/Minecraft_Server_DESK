import base64
import ctypes
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox
from urllib.request import Request, urlopen

TOPIC_PATTERN = r"paperdesk-[0-9a-f]{32}"


def topic_for_user():
    folder = Path(os.environ["LOCALAPPDATA"]) / "PaperPluginDesk"
    folder.mkdir(exist_ok=True)
    path = folder / "notify-topic.txt"
    if not path.exists():
        try:
            with path.open("x", encoding="ascii") as out:
                out.write("paperdesk-" + secrets.token_hex(16))
        except FileExistsError:
            pass
    topic = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(TOPIC_PATTERN, topic):
        raise ValueError("알림 주제 설정을 읽을 수 없습니다.")
    return topic


def encode(text):
    return base64.b64encode(text.encode("utf-16le")).decode("ascii")


def send_test(topic):
    req = Request("https://ntfy.sh/" + topic, data="테스트 알림입니다. 서버 PC 알림 수신을 확인했습니다.".encode(),
                  headers={"Title": "Paper Plugin Desk", "Content-Type": "text/plain; charset=utf-8"})
    with urlopen(req, timeout=15) as res:
        res.read()


RUN_MARKER = r"Global\PaperPluginDesk.ApplicationRunning"


def hold_run_marker():
    # The OS closes this process handle even after a crash or forced exit.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    handle = create(None, False, RUN_MARKER)
    if not handle and ctypes.get_last_error() == 5:
        access = kernel.OpenMutexW
        access.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        access.restype = ctypes.c_void_p
        handle = access(0x100000, False, RUN_MARKER)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


# Task Scheduler runs this read-only probe independently of the desktop session.
STATUS_PROBE = r"""
try {
    $marker=[Threading.Mutex]::OpenExisting('MARKER',[Security.AccessControl.MutexRights]::Synchronize)
    $marker.Dispose()
    $state='실행 중'
} catch {
    $e=$_.Exception.GetBaseException()
    if ($e -is [Threading.WaitHandleCannotBeOpenedException]) { $state='꺼짐' }
    elseif ($e -is [UnauthorizedAccessException]) { $state='실행 중' }
    else { $state='확인 실패' }
}
$message='Paper 플러그인 관리 프로그램 · ' + $state
""".replace("MARKER", RUN_MARKER)


def task_script(topic, enable, server=None):
    if not re.fullmatch(TOPIC_PATTERN, topic):
        raise ValueError("잘못된 알림 주제")
    messages = {"Boot": "서버 PC의 Windows가 부팅되었습니다.", "Shutdown": "서버 PC에 종료 또는 재시작이 요청되었습니다."}
    messages["Status"] = ""
    payloads = {}
    for kind, msg in messages.items():
        attempts = 60 if kind == "Boot" else 3 if kind == "Status" else 1
        message_script = STATUS_PROBE if kind == "Status" else f"$message='{msg}'"
        if kind=="Status" and server:
            host,port=server
            host64=base64.b64encode(host.encode()).decode("ascii")
            message_script+=f"""
$hostName=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{host64}'))
$client=New-Object Net.Sockets.TcpClient
try {{
    $ar=$client.BeginConnect($hostName,{int(port)},$null,$null)
    if (!$ar.AsyncWaitHandle.WaitOne(1500)) {{ throw 'timeout' }}
    $client.EndConnect($ar)
    $message+=' / Paper 서버 포트 응답'
}} catch {{ $message+=' / Paper 서버 포트 응답 없음' }} finally {{ $client.Close() }}
"""
        payloads[kind] = encode(f"""
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
{message_script}
$kst=[DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(9))
$body = [Text.Encoding]::UTF8.GetBytes($message + ' ' + $kst.ToString('yyyy-MM-dd HH:mm:ss') + ' KST')
for ($i=0; $i -lt {attempts}; $i++) {{
    try {{
        Invoke-RestMethod -Uri 'https://ntfy.sh/{topic}' -Method Post -Body $body -ContentType 'text/plain; charset=utf-8' -Headers @{{Title='Paper Plugin Desk'}} -TimeoutSec 8 | Out-Null
        exit 0
    }} catch {{ if ($i + 1 -lt {attempts}) {{ Start-Sleep -Seconds 30 }} }}
}}
exit 1
""")
    # Only these fixed commands and an app-generated topic enter the scheduled tasks.
    prefix = "PaperPluginDesk-" + topic[-12:] + "-"
    script = """
$ErrorActionPreference='Stop'
$svc=New-Object -ComObject 'Schedule.Service'
$svc.Connect()
$folder=$svc.GetFolder('\x5c')
function RemoveTask($name) {
    try { $folder.DeleteTask($name,0) } catch { if ($_.Exception.HResult -ne -2147024894) { throw } }
}
"""
    for kind in messages:
        name = prefix + kind
        if not enable:
            script += f"RemoveTask '{name}'\n"
            continue
        trigger = ("$trigger=$d.Triggers.Create(8)" if kind == "Boot" else
                   """$trigger=$d.Triggers.Create(0)
$trigger.Subscription='<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[Provider[@Name="User32"] and (EventID=1074)]]</Select></Query></QueryList>'""")
        if kind == "Status":
            trigger = """$trigger=$d.Triggers.Create(3)
$trigger.StartBoundary='2024-01-02T11:00:00+09:00'
$trigger.WeeksInterval=1
$trigger.DaysOfWeek=124"""
        script += f"""
$d=$svc.NewTask(0)
$d.RegistrationInfo.Description='Paper Plugin Desk: {kind} push'
$d.Principal.UserId='S-1-5-19'
$d.Principal.LogonType=5
$d.Settings.DisallowStartIfOnBatteries=$false
$d.Settings.StopIfGoingOnBatteries=$false
$d.Settings.ExecutionTimeLimit='PT1H'
{trigger}
$a=$d.Actions.Create(0)
$a.Path=Join-Path $env:SystemRoot 'System32\x5cWindowsPowerShell\x5cv1.0\x5cpowershell.exe'
$a.Arguments='-NoProfile -NonInteractive -EncodedCommand {payloads[kind]}'
$folder.RegisterTaskDefinition('{name}',$d,6,'S-1-5-19',$null,5) | Out-Null
"""
    return "try {\n" + script + "\nexit 0 } catch { exit 1 }"


def configure(topic, enable, server=None):
    encoded = encode(task_script(topic, enable, server))
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    wrapper = ("try { $p=Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -Verb RunAs "
               "-WindowStyle Hidden -PassThru -Wait -ArgumentList "
               f"'-NoProfile -NonInteractive -EncodedCommand {encoded}'; exit $p.ExitCode "
               "} catch { exit 2 }")
    result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", wrapper],
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Windows 알림 작업 설정이 완료되지 않았습니다. 관리자 승인을 확인하고 다시 시도하세요. 등록 해제로 알림 작업을 정리할 수 있습니다.")


class NotificationPanel:
    def __init__(self, parent, desk):
        self.desk = desk
        try:
            self.run_marker = hold_run_marker()
        except OSError as exc:
            logging.getLogger("paperdesk").warning("run marker failed winerror=%s", getattr(exc,"winerror",None))
            messagebox.showwarning("실행 상태 알림", "프로그램 실행 표시를 등록하지 못했습니다. 정기 알림의 상태가 부정확할 수 있습니다.")
        ttk.Button(parent, text="휴대폰 알림 설정…", command=self.open).pack(anchor="w", pady=(0, 6))

    def open(self):
        if self.desk.busy:
            return
        try:
            topic = topic_for_user()
        except (OSError, ValueError) as exc:
            messagebox.showerror("알림 설정", str(exc))
            return
        win = tk.Toplevel(self.desk.win)
        win.title("재시작 및 프로그램 실행 상태 알림")
        frame = ttk.Frame(win, padding=15)
        frame.pack()
        ttk.Label(frame, text="1. 휴대폰에 ntfy 앱을 설치하고 기본 서버 ntfy.sh에서 아래 주제를 구독하세요.").pack(anchor="w")
        entry = ttk.Entry(frame, width=54)
        entry.insert(0, topic)
        entry.configure(state="readonly")
        entry.pack(fill="x", pady=5)
        def copy():
            win.clipboard_clear()
            win.clipboard_append(topic)
        ttk.Button(frame, text="주제 복사", command=copy).pack(anchor="w")
        ttk.Label(frame, text="주제를 아는 사람은 알림을 읽거나 보낼 수 있습니다. 다른 사람에게 공유하지 마세요.").pack(anchor="w")
        ttk.Label(frame, text="2. 테스트가 휴대폰에 도착하면 알림 등록을 누르고 Windows 관리자 요청을 승인하세요.").pack(anchor="w", pady=8)
        ttk.Label(frame, text="화~토 오전 11시(한국시간)에 관리 프로그램의 실행 여부를 알려드립니다. 기존 사용자도 알림 등록을 한 번 눌러 주세요.").pack(anchor="w", pady=(0,8))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        def act(mode):
            if self.desk.busy:
                return
            win.destroy()
            if mode == "test":
                fn = lambda: send_test(topic)
                note = "테스트 전송 완료. 휴대폰에서 수신을 확인하세요."
            else:
                from operations import endpoint
                try:server=endpoint(Path(self.desk.root.get()))
                except (ValueError,OSError):server=None
                fn = lambda: configure(topic, mode == "on",server)
                note = "종료·부팅 알림 및 화~토 오전 11시 실행 상태 알림을 등록했습니다." if mode == "on" else "Windows 알림 작업을 해제했습니다."
            def done(_):
                self.desk.status.set(note)
                messagebox.showinfo("휴대폰 알림", note)
            self.desk.run("알림 작업 처리 중…", fn, done)
        for label, mode in [("테스트 보내기","test"),("알림 등록","on"),("등록 해제","off")]:
            ttk.Button(buttons, text=label, command=lambda m=mode: act(m)).pack(side="left", padx=2)
