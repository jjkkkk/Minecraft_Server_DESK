"""Receive Explorer drops on Tk's native top-level window."""
import ctypes as c
from ctypes import wintypes as w
from queue import SimpleQueue

WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082


def read_drop(shell, handle):
    try:
        query = shell.DragQueryFileW
        paths = []
        for index in range(query(handle, 0xFFFFFFFF, None, 0)):
            length = query(handle, index, None, 0)
            path = c.create_unicode_buffer(length + 1)
            if not length or query(handle, index, path, length + 1) != length:
                return []
            paths.append(path.value)
        return paths
    finally:
        shell.DragFinish(handle)


def register(win, receive):
    shell = c.WinDLL("shell32")
    controls = c.WinDLL("comctl32")
    user = c.WinDLL("user32")
    user.GetAncestor.argtypes = [w.HWND, w.UINT]
    user.GetAncestor.restype = w.HWND
    hwnd = user.GetAncestor(win.winfo_id(), 2)  # GA_ROOT
    shell.DragAcceptFiles.argtypes = [w.HWND, w.BOOL]
    shell.DragAcceptFiles.restype = None
    shell.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
    shell.DragQueryFileW.restype = w.UINT
    shell.DragFinish.argtypes = [w.HANDLE]
    shell.DragFinish.restype = None
    args = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    proc = c.WINFUNCTYPE(c.c_ssize_t, *args, c.c_size_t, c.c_size_t)
    controls.DefSubclassProc.argtypes = args
    controls.DefSubclassProc.restype = c.c_ssize_t
    controls.SetWindowSubclass.argtypes = [w.HWND, proc, c.c_size_t, c.c_size_t]
    controls.RemoveWindowSubclass.argtypes = [w.HWND, proc, c.c_size_t]
    pending = SimpleQueue()

    @proc
    def handler(window, message, wp, lp, identifier, data):
        if message == WM_DROPFILES:
            pending.put(read_drop(shell, wp))
            return 0
        if message == WM_NCDESTROY:
            controls.RemoveWindowSubclass(window, handler, identifier)
        return controls.DefSubclassProc(window, message, wp, lp)

    if not hwnd or not controls.SetWindowSubclass(hwnd, handler, 1, 0):
        raise OSError("Windows 파일 드롭 등록 실패")
    win.drop_handler = handler
    shell.DragAcceptFiles(hwnd, True)

    # Process dialogs outside the Win32 callback on the Tk event loop.
    def poll():
        if not pending.empty():
            receive(pending.get())
        win.after(150, poll)

    win.after(150, poll)
