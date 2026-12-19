import base64
import ctypes
import os
from pathlib import Path
import subprocess
from tkinter import messagebox, ttk
import tkinter as tk

AU = r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU"
STATE = r"SOFTWARE\PaperPluginDesk"
EDITION = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"


def read_value(key, name):
    import winreg as wr
    try:
        with wr.OpenKey(wr.HKEY_LOCAL_MACHINE, key, 0, wr.KEY_READ | wr.KEY_WOW64_64KEY) as handle:
            return wr.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


# Keep the elevated operation independent of the UI, server folder and network.
POLICY_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$base = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine','Registry64')
$mutex = [Threading.Mutex]::new($false,'Global\PaperPluginDesk.UpdatePolicy')
try { $locked = $mutex.WaitOne(10000) } catch [Threading.AbandonedMutexException] { $locked = $true }
if (!$locked) { exit 10 }
try {
    $state = $base.CreateSubKey('SOFTWARE\PaperPluginDesk')
    $key = $base.CreateSubKey('SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU')
    $saved = $state.GetValue('OriginalNoAutoUpdate', $null)
    $value = $key.GetValue('NoAutoUpdate', $null)
    if ($null -ne $value -and ($key.GetValueKind('NoAutoUpdate') -ne 'DWord' -or $value -notin @(0,1))) { exit 12 }
    if ($null -ne $saved -and ($state.GetValueKind('OriginalNoAutoUpdate') -ne 'DWord' -or $saved -notin @(0,1,2))) { exit 12 }
    if ($enable) {
        if ($null -eq $saved) {
            $original = if ($null -eq $value) { 2 } else { $value }
            $state.SetValue('OriginalNoAutoUpdate',$original,'DWord')
            $state.Flush()
        }
        $key.SetValue('NoAutoUpdate',1,'DWord')
        $key.Flush()
        if ($key.GetValue('NoAutoUpdate') -ne 1) { exit 13 }
    } elseif ($null -ne $saved) {
        if ($value -eq 1) {
            if ($saved -eq 2) { $key.DeleteValue('NoAutoUpdate',$false) }
            else { $key.SetValue('NoAutoUpdate',$saved,'DWord') }
            $key.Flush()
        }
        # Preserve external edits. If we no longer own the current value, release the backup.
        $state.DeleteValue('OriginalNoAutoUpdate',$false)
    }
} catch { exit 13 } finally { $mutex.ReleaseMutex(); $mutex.Dispose(); $base.Dispose() }
exit 0
"""


def change_policy(enable):
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = "$enable = $" + ("true" if enable else "false") + "\n" + POLICY_SCRIPT
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    wrapper = ("try { $p = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') "
               "-Verb RunAs -WindowStyle Hidden -Wait -PassThru "
               f"-ArgumentList '-NoProfile -NonInteractive -EncodedCommand {encoded}'; "
               "exit $p.ExitCode } catch { exit 20 }")
    result = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", wrapper],
                            creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    if result.returncode:
        raise RuntimeError({10: "다른 창에서 정책 변경 중입니다.", 12: "기존 정책 값 형식을 확인하세요.",
                            20: "관리자 승인이 취소되었거나 권한을 얻지 못했습니다."}
                           .get(result.returncode, "Windows 업데이트 정책을 변경하지 못했습니다."))


class RestartGuard:
    def __init__(self, window):
        self.window = window
        self.proc = None

    def start(self):
        if self.proc is not None:
            return
        from ctypes import wintypes as w
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.com = ctypes.WinDLL("comctl32", use_last_error=True)
        ptr, word, signed = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ssize_t
        callback = ctypes.WINFUNCTYPE(signed, ptr, w.UINT, word, signed, word, word)
        self.com.SetWindowSubclass.argtypes = [ptr, callback, word, word]
        self.com.RemoveWindowSubclass.argtypes = [ptr, callback, word]
        self.com.DefSubclassProc.argtypes = [ptr, w.UINT, word, signed]
        self.com.DefSubclassProc.restype = signed
        self.user.GetAncestor.argtypes = [ptr, w.UINT]
        self.user.GetAncestor.restype = ptr
        self.user.ShutdownBlockReasonCreate.argtypes = [ptr, w.LPCWSTR]
        self.user.ShutdownBlockReasonDestroy.argtypes = [ptr]
        self.window.update_idletasks()
        self.hwnd = self.user.GetAncestor(self.window.winfo_id(), 2)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        @callback
        def proc(hwnd, msg, wp, lp, subclass, data):
            # Leave explicit logoff and forced critical shutdown to Windows.
            if msg == 0x0011 and not (lp & 0xC0000000):
                return 0
            return self.com.DefSubclassProc(hwnd, msg, wp, lp)

        if not self.com.SetWindowSubclass(self.hwnd, proc, 1, 0):
            raise RuntimeError("Windows 종료 요청을 감지할 수 없습니다.")
        self.proc = proc
        if not self.user.ShutdownBlockReasonCreate(self.hwnd, "Paper 서버 운영 중 · 플러그인 관리자에서 재시작 보호를 해제하세요."):
            err = ctypes.WinError(ctypes.get_last_error())
            self.stop()
            raise err

    def stop(self):
        if self.proc is not None:
            if not self.com.RemoveWindowSubclass(self.hwnd, self.proc, 1):
                raise RuntimeError("재시작 보호 해제에 실패했습니다.")
            self.user.ShutdownBlockReasonDestroy(self.hwnd)
            self.proc = None


class WindowsControls:
    def __init__(self, parent, desk):
        self.desk = desk
        self.guard = RestartGuard(desk.win)
        self.guard_on = tk.BooleanVar()
        self.policy_status = tk.StringVar()
        box = ttk.LabelFrame(parent, text="서버 PC 운영 설정", padding=6)
        box.pack(fill="x", pady=(0, 8))
        ttk.Label(box, textvariable=self.policy_status).pack(side="left")
        self.pause = ttk.Button(box, text="자동 업데이트 중지", command=lambda: self.change(True))
        self.restore = ttk.Button(box, text="원래 설정 복원", command=lambda: self.change(False))
        self.pause.pack(side="left", padx=4)
        self.restore.pack(side="left")
        ttk.Checkbutton(box, text="창이 열린 동안 재시작 보호", variable=self.guard_on,
                        command=self.toggle).pack(side="right")
        self.refresh(resume=True)

    def refresh(self, resume=False):
        try:
            owned = read_value(STATE, "OriginalNoAutoUpdate") is not None
            disabled = read_value(AU, "NoAutoUpdate") == 1
            edition = str(read_value(EDITION, "EditionID") or "")
            supported = edition.startswith(("Professional", "Enterprise", "Education", "IoTEnterprise", "Server"))
            self.policy_status.set("자동 업데이트 정책 · " + ("중지 설정됨" if disabled else "기본/외부 설정"))
            self.pause.configure(state="normal" if supported and not (owned and disabled) else "disabled")
            self.restore.configure(state="normal" if owned else "disabled")
            if not supported:
                self.policy_status.set("이 에디션은 재시작 보호만 지원")
            if resume and self.desk.prefs.get("restart_guard", owned and disabled):
                self.guard_on.set(True)
                self.toggle()
        except OSError as exc:
            self.policy_status.set("정책 조회 실패")
            self.desk.status.set(str(exc))

    def toggle(self):
        try:
            self.guard.start() if self.guard_on.get() else self.guard.stop()
            self.desk.prefs["restart_guard"] = self.guard_on.get()
            self.desk.schedule_save()
        except (OSError, RuntimeError) as exc:
            self.guard_on.set(self.guard.proc is not None)
            messagebox.showerror("재시작 보호", str(exc))

    def change(self, enable):
        if self.desk.busy:
            return
        if enable and not messagebox.askyesno("서버 PC 업데이트", "이 PC 전체의 자동 업데이트를 중지하고 재시작 보호를 켤까요?\n업데이트 정책은 창을 닫아도 유지됩니다. 점검할 때 원래 설정으로 복원하세요."):
            return
        def done(_):
            self.guard_on.set(enable)
            self.toggle()
            self.refresh()
            self.desk.status.set("Windows 업데이트 정책 작업 완료")
        self.desk.run("Windows 관리자 승인 대기 중…", lambda: change_policy(enable), done)
