"""Tray icon factory. Only Windows has one so far; elsewhere the program runs without a tray."""

import sys
import threading

from .state import Control, Status


def create(status: Status, control: Control, stop: threading.Event):
    """Return a started tray object with close(), or None when there is no tray on this platform."""
    if sys.platform != "win32":
        return None
    from .tray_windows import WindowsTray
    tray = WindowsTray(status, control, stop)
    return tray if tray.start() else None
