"""Fixed places. Everything lives next to the program, so the installed copy uses its own protected folder."""

import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(APP_DIR, "logs")
WINDOW_TASK = "OmenCooling window"


def config_path() -> str:
    """The settings stay with the user: they hold only range-checked values, so an ordinary account may write them."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    else:
        base = os.path.expanduser("~/.config")
    return os.path.join(base, "OmenCooling", "config.json")


def system32(*parts: str) -> str:
    """A path in the Windows system folder. Asked from Windows: a user can change environment variables."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(260)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < size < len(buffer):
        raise OSError("cannot find the Windows system folder")
    return os.path.join(buffer.value, *parts)
