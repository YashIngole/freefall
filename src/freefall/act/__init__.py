"""Input execution backends: dry-run recorder or the live OS injector."""
from __future__ import annotations

import sys


def make_input_backend(live: bool):
    if not live:
        from .quartz import DryRunBackend

        return DryRunBackend()
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    from .quartz import QuartzBackend

    return QuartzBackend()
