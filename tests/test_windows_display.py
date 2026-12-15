"""Windows display/capture/doctor selection. Skipped on other platforms."""
from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_display_number_from_device_name():
    from freefall.capture.displays_win import _display_number

    assert _display_number(r"\\.\DISPLAY1", 9) == 1
    assert _display_number(r"\\.\DISPLAY12", 9) == 12
    assert _display_number("", 4) == 4


def test_windows_displays_and_cursor_are_physical_pixels():
    from freefall.capture.displays import list_displays, pick_display

    displays = list_displays()
    assert displays, "expected at least one Windows display"
    assert displays[0].is_main
    assert all(d.width_pt > 0 and d.height_pt > 0 and d.scale == 1.0 for d in displays)
    picked = pick_display(0)
    assert picked in displays


def test_windows_capture_backend_selection():
    from freefall.capture import backends

    assert isinstance(backends.make_backend("auto"), backends.MSSBackend)
    assert isinstance(backends.make_backend("mss"), backends.MSSBackend)
    with pytest.raises(backends.CaptureError, match="macOS-only"):
        backends.make_backend("sck")
    with pytest.raises(backends.CaptureError, match="exclude-app"):
        backends.make_backend("auto", ["com.example.app"])


def test_windows_cursor_position_returns_floats():
    from freefall.capture.displays import cursor_position

    x, y = cursor_position()
    assert isinstance(x, float) and isinstance(y, float)


def test_windows_doctor_fixes_has_no_macos_fixes():
    from freefall.cli import _perm_checks_windows, doctor_fixes
    from freefall.config import Config

    assert doctor_fixes(_perm_checks_windows(), {"openrouter"}, set(), Config(provider="fake:demo")) == []


def test_windows_doctor_permission_rows_need_no_macos_fixes():
    from freefall.cli import _perm_checks_windows

    rows = _perm_checks_windows()
    names = [name for name, _status, _why in rows]
    assert names == ["Screen capture", "Input injection", "Microphone"]
    assert all(status not in {"MISSING", "DENIED"} for _name, status, _why in rows)


def test_win32_functions_use_pointer_sized_handles():
    from ctypes import wintypes

    from freefall.capture import displays_win as D

    assert D.user32.GetMonitorInfoW.argtypes[0] is wintypes.HANDLE
    assert D._MONITORENUMPROC._argtypes_[0] is wintypes.HANDLE


def test_mss_backend_reuses_one_session_per_thread_and_closes():
    from freefall.capture.backends import MSSBackend
    from freefall.types import DisplayGeometry

    created, closed = [], []

    class FakeShot:
        size = (4, 3)
        bgra = bytes(4 * 3 * 4)

    class FakeMSS:
        def __init__(self):
            created.append(self)

        def grab(self, region):
            assert region == {"left": 0, "top": 0, "width": 4, "height": 3}
            return FakeShot()

        def close(self):
            closed.append(self)

    backend = MSSBackend()
    backend._mss = FakeMSS
    display = DisplayGeometry(1, 0.0, 0.0, 4.0, 3.0, 1.0)
    first, second = backend.grab(display, 1280), backend.grab(display, 1280)
    assert len(created) == 1 and first.size == second.size == (4, 3)
    backend.close()
    assert closed == [created[0]]
