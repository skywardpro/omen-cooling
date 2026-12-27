"""Backend selection by platform. To add one: implement backends.base.Backend and branch here."""

import sys

from .base import Backend, BackendError  # noqa: F401  (re-exported)


def create(patient: bool = False, allow_untested_model: bool = False) -> Backend:
    """patient: one-shot commands wait until a helper process has started. The loop must not: it gets a BackendError
    after 10 s without a temperature, or 30 s without an answer to a fan command, and asks again with its next sample."""
    if sys.platform == "win32":
        from . import windows
        board = windows.board_name()
        return windows.WindowsBackend(patient, board, "" if allow_untested_model else windows.blocked_board(board))
    if sys.platform.startswith("linux"):
        from .linux import LinuxBackend
        return LinuxBackend()
    raise BackendError("unsupported platform: %s" % sys.platform)
