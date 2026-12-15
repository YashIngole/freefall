"""Small Win32 helpers shared by the Windows-only backends."""
from __future__ import annotations

import ctypes
import sys

_DPI_AWARE = False


def ensure_dpi_aware() -> None:
    """Put the process in per-monitor DPI-aware mode (once).

    Display rects, cursor positions and mouse injection then all share the
    same physical virtual-screen pixel space instead of being virtualized by
    Windows at non-100% scaling.
    """
    global _DPI_AWARE
    if _DPI_AWARE or sys.platform != "win32":
        return
    _DPI_AWARE = True
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        # PER_MONITOR_AWARE_V2 (Windows 10 1703+)
        set_context = user32.SetProcessDpiAwarenessContext
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_int
        if set_context(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE (Windows 8.1+)
        set_awareness = ctypes.WinDLL("shcore", use_last_error=True).SetProcessDpiAwareness
        set_awareness.argtypes = [ctypes.c_int]
        set_awareness.restype = ctypes.c_long
        if set_awareness(2) == 0:
            return
    except Exception:
        pass
    try:
        fn = user32.SetProcessDPIAware
        fn.argtypes = []
        fn.restype = ctypes.c_int
        fn()
    except Exception:
        pass
