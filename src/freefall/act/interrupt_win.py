"""Windows low-level input hooks: WH_KEYBOARD_LL + WH_MOUSE_LL (ctypes).

The hook callbacks only decode the event and enqueue it: Windows silently
removes a low-level hook that takes too long, so no callbacks, logging or disk
I/O run in the hook thread. A worker thread feeds UserInputMonitor.handle.
Our own injected events carry OUR_TAG in dwExtraInfo and are dropped here.
"""
from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes
from functools import lru_cache

from .events import OUR_TAG

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_QUIT = 0x0012

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_MOUSEHWHEEL = 0x020E

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

MOUSE_KINDS = {
    WM_MOUSEMOVE: "mouse_move",
    WM_LBUTTONDOWN: "mouse_down",
    WM_RBUTTONDOWN: "mouse_down",
    WM_MBUTTONDOWN: "mouse_down",
    WM_XBUTTONDOWN: "mouse_down",
    WM_MOUSEWHEEL: "scroll",
    WM_MOUSEHWHEEL: "scroll",
}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


def key_event(wparam: int, info: KBDLLHOOKSTRUCT) -> tuple[str, int, bool] | None:
    """(kind, virtual-key code, tagged) for key-down events, else None."""
    if wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return None
    return "key_down", int(info.vkCode), int(info.dwExtraInfo) == OUR_TAG


def mouse_event(wparam: int, info: MSLLHOOKSTRUCT) -> tuple[str, bool] | None:
    """(kind, tagged) for the mouse messages the tap cares about, else None."""
    kind = MOUSE_KINDS.get(wparam)
    if kind is None:
        return None
    return kind, int(info.dwExtraInfo) == OUR_TAG


@lru_cache(maxsize=1)
def _api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HANDLE
    return user32, kernel32


def run_hook(monitor) -> None:
    """Install the hooks on this thread and pump messages until stopped."""
    user32, kernel32 = _api()
    thread_id = int(kernel32.GetCurrentThreadId())
    msg = wintypes.MSG()
    # Create this thread's message queue before another thread can post WM_QUIT.
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    events: queue.SimpleQueue = queue.SimpleQueue()

    def worker():
        while True:
            item = events.get()
            if item is None:
                break
            try:
                monitor.handle(*item)
            except Exception:
                pass

    worker_thread = threading.Thread(target=worker, name="freefall-input-events", daemon=True)
    worker_thread.start()

    def keyboard_proc(n_code, wparam, lparam):
        if n_code >= 0:
            try:
                info = ctypes.cast(ctypes.c_void_p(int(lparam)), ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                parsed = key_event(int(wparam), info)
                if parsed and not parsed[2]:  # drop OUR_TAG events
                    events.put(parsed)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    def mouse_proc(n_code, wparam, lparam):
        if n_code >= 0:
            try:
                info = ctypes.cast(ctypes.c_void_p(int(lparam)), ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                parsed = mouse_event(int(wparam), info)
                if parsed and not parsed[1]:  # drop OUR_TAG events
                    events.put((parsed[0], None, False))
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    kb_proc = HOOKPROC(keyboard_proc)
    mouse_proc_ref = None
    h_keyboard = None
    h_mouse = None
    try:
        hmod = kernel32.GetModuleHandleW(None)
        h_keyboard = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, hmod, 0)
        if not h_keyboard:
            monitor.error = f"could not install keyboard hook (Windows error {ctypes.get_last_error()})"
            monitor._ready.set()
            return
        if monitor.on_user_input is not None:
            # Dry-run only needs Esc twice; the mouse hook is for stop-on-touch.
            mouse_proc_ref = HOOKPROC(mouse_proc)
            h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_proc_ref, hmod, 0)
            if not h_mouse:
                err = ctypes.get_last_error()
                monitor.error = f"could not install mouse hook (Windows error {err})"
                monitor._ready.set()
                return
        # ctypes callbacks must stay alive while installed.
        monitor._hook_procs = (kb_proc, mouse_proc_ref)
        monitor._hook_thread_id = thread_id
        monitor._ready.set()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
    except Exception as exc:
        monitor.error = f"input hook failed: {type(exc).__name__}: {exc}"[:200]
        monitor._ready.set()
    finally:
        if h_mouse:
            user32.UnhookWindowsHookEx(h_mouse)
        if h_keyboard:
            user32.UnhookWindowsHookEx(h_keyboard)
        monitor._hook_procs = None
        monitor._hook_thread_id = None
        events.put(None)
        worker_thread.join(timeout=2.0)


def stop_hook(monitor) -> None:
    thread = getattr(monitor, "_thread", None)
    thread_id = getattr(monitor, "_hook_thread_id", None)
    if not thread_id or thread is None or not thread.is_alive() or thread is threading.current_thread():
        return
    user32, _kernel32 = _api()
    user32.PostThreadMessageW(int(thread_id), WM_QUIT, 0, 0)
    thread.join(timeout=2.0)
