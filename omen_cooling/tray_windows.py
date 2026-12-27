"""Windows tray icon (pure ctypes, no third-party packages).

The icon says the state by colour and by shape: green with the temperature alone (BIOS controls), blue with a rising
wedge (fan curve), orange with bars above and below (full speed), a red triangle (error), grey dots (starting); a white
frame and corner flag mean the user forced the mode. Menu: mode (program controls / full speed now / leave to BIOS),
fan curve and settings, exit. A left click opens the window, a right click the menu. The window is opened by a scheduled task with
normal rights: nothing else is started from this elevated process. It runs its own thread with a Win32 message loop and only reads `Status` and writes `Control`.
"""

import ctypes
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from typing import Optional

from . import paths
from . import state as st
from .messages import plain

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

WM_DESTROY, WM_CLOSE, WM_TIMER, WM_LBUTTONUP, WM_RBUTTONUP = 0x0002, 0x0010, 0x0113, 0x0202, 0x0205
WM_TRAYICON = 0x8000 + 1  # WM_APP + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
TIMER_ID, TIMER_MS = 1, 2000

ID_POLICY, ID_MAX, ID_AUTO, ID_WINDOW, ID_EXIT = 101, 102, 103, 104, 105
WINDOW_START_S = 3.0  # a second click within this time does not ask for a second window


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", w.HINSTANCE), ("hIcon", w.HANDLE), ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HANDLE), ("szTip", ctypes.c_wchar * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", w.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", w.HANDLE)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                ("hbmMask", w.HANDLE), ("hbmColor", w.HANDLE)]


def _prototypes() -> None:
    """Explicit signatures: without them 64-bit handles are truncated to 32 bits."""
    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = w.ATOM
    user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, w.HWND, w.HANDLE, w.HINSTANCE, w.LPVOID]
    user32.CreateWindowExW.restype = w.HWND
    user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
    user32.GetMessageW.restype = w.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DestroyWindow.argtypes = [w.HWND]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, w.LPVOID]
    user32.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]
    user32.RegisterWindowMessageW.argtypes = [w.LPCWSTR]
    user32.RegisterWindowMessageW.restype = w.UINT
    user32.CreatePopupMenu.restype = w.HANDLE
    user32.AppendMenuW.argtypes = [w.HANDLE, w.UINT, ctypes.c_size_t, w.LPCWSTR]
    user32.TrackPopupMenu.argtypes = [w.HANDLE, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [w.HANDLE]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
    user32.SetForegroundWindow.argtypes = [w.HWND]
    user32.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    user32.FindWindowW.restype = w.HWND
    user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    user32.GetDC.argtypes = [w.HWND]
    user32.GetDC.restype = w.HANDLE
    user32.ReleaseDC.argtypes = [w.HWND, w.HANDLE]
    user32.FillRect.argtypes = [w.HANDLE, ctypes.POINTER(w.RECT), w.HANDLE]
    user32.DrawTextW.argtypes = [w.HANDLE, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.RECT), w.UINT]
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    user32.CreateIconIndirect.restype = w.HANDLE
    user32.DestroyIcon.argtypes = [w.HANDLE]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    gdi32.Polygon.argtypes = [w.HANDLE, ctypes.POINTER(w.POINT), ctypes.c_int]
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = w.HANDLE
    gdi32.CreateCompatibleDC.argtypes = [w.HANDLE]
    gdi32.CreateCompatibleDC.restype = w.HANDLE
    gdi32.CreateCompatibleBitmap.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = w.HANDLE
    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, w.UINT, w.UINT, w.LPVOID]
    gdi32.CreateBitmap.restype = w.HANDLE
    gdi32.SelectObject.argtypes = [w.HANDLE, w.HANDLE]
    gdi32.SelectObject.restype = w.HANDLE
    gdi32.DeleteObject.argtypes = [w.HANDLE]
    gdi32.DeleteDC.argtypes = [w.HANDLE]
    gdi32.CreateSolidBrush.argtypes = [w.DWORD]
    gdi32.CreateSolidBrush.restype = w.HANDLE
    gdi32.SetBkMode.argtypes = [w.HANDLE, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [w.HANDLE, w.DWORD]
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]
    gdi32.CreateFontW.restype = w.HANDLE
    shell32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = w.BOOL
    kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
    kernel32.GetModuleHandleW.restype = w.HINSTANCE


def _rgb(r: int, g: int, b: int) -> int:
    return r | (g << 8) | (b << 16)  # COLORREF is 0x00BBGGRR


COLOURS = {"auto": _rgb(29, 122, 58), "curve": _rgb(15, 98, 168), "max": _rgb(240, 138, 28), "error": _rgb(184, 38, 42),
           "start": _rgb(98, 104, 110)}
WHITE, INK = _rgb(255, 255, 255), _rgb(23, 32, 31)


FRAME_FROM = 40  # smaller icons have no room for a frame: the corner flag alone marks "forced"
PIXEL_DIGITS = {"0": "01110 10001 10001 10001 10001 10001 01110", "1": "010 110 010 010 010 010 111",
                "2": "01110 10001 00001 00110 01000 10000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
                "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
                "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
                "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100"}


def icon_shapes(kind: str, forced: bool, size: int):
    """What an icon of `size` pixels is made of: (text box or None, text colour, [(colour, corner points)]).
    Boxes and boundaries are pixel edges."""
    def shape(colour, *corners):
        return colour, [(int(round(x * size)), int(round(y * size))) for x, y in corners]

    def box(colour, left, top, right, bottom):
        return shape(colour, (left, top), (right, top), (right, bottom), (left, bottom))

    area, ink, shapes = (0.0, 0.0, 1.0, 1.0), WHITE, []
    if kind == "curve":  # rising wedge under the digits
        area = (0.0, 0.0, 1.0, 0.78)
        shapes = [shape(WHITE, (0.06, 0.96), (0.94, 0.68), (0.94, 0.96))]
    elif kind == "max":  # bars above and below, dark digits
        area, ink = (0.0, 0.17, 1.0, 0.83), INK
        shapes = [box(INK, 0.06, 0.06, 0.94, 0.17), box(INK, 0.06, 0.83, 0.94, 0.94)]
    elif kind == "error":  # triangle with "!"
        area = None
        shapes = [shape(WHITE, (0.5, 0.0), (1.0, 0.97), (0.0, 0.97)),
                  box(COLOURS["error"], 0.41, 0.28, 0.59, 0.62), box(COLOURS["error"], 0.41, 0.74, 0.59, 0.9)]
    elif kind == "start":  # three dots
        area = None
        shapes = [box(WHITE, x, 0.43, x + 0.16, 0.59) for x in (0.16, 0.42, 0.68)]
    if forced:  # a flag in the top right corner; the digits move down out of its way
        if area and kind != "max":  # between the bars there is no room to move
            area = (area[0], max(area[1], 0.22), area[2], min(area[3] + 0.04, 1.0))
        shapes += [shape(WHITE, (0.56, 0), (1, 0), (1, 0.32))]
        if size >= FRAME_FROM:
            edge = max(1, size // 16) / size
            shapes += [box(WHITE, 0, 0, 1, edge), box(WHITE, 0, 1 - edge, 1, 1), box(WHITE, 0, 0, edge, 1),
                       box(WHITE, 1 - edge, 0, 1, 1)]
    return area, ink, shapes


def pixel_text(text: str, size: int, area):
    """Three digits do not fit in a small icon with a font: boxes (left, top, right, bottom) drawn pixel by pixel."""
    glyphs = [PIXEL_DIGITS[ch].split() for ch in text]
    k = max(1, size // 16)
    width = k * (sum(len(g[0]) for g in glyphs) + len(glyphs) - 1)
    top, bottom = area[1] * size, area[3] * size
    height = min(int(round(size * 0.58)), int(bottom - top) - 2)  # clear of the bars
    x, y = max(0, (size - width) // 2), int(round((top + bottom - height) / 2))
    boxes = []
    for glyph in glyphs:
        for row, bits in enumerate(glyph):
            y0, y1 = y + row * height // 7, y + (row + 1) * height // 7
            boxes += [(x + i * k, y0, x + (i + 1) * k, y1) for i, bit in enumerate(bits) if bit == "1"]
        x += k * (len(glyph[0]) + 1)
    return boxes


def make_icon(kind: str, text: str, forced: bool = False, size: int = None):
    """A square icon for the state `kind`, at the size the tray asks for unless `size` is given."""
    size = size or user32.GetSystemMetrics(49) or 16  # SM_CXSMICON
    area, ink, shapes = icon_shapes(kind, forced, size)
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    colour_bmp = gdi32.CreateCompatibleBitmap(screen, size, size)
    old_bmp = gdi32.SelectObject(dc, colour_bmp)

    def fill(colour, rect):
        brush = gdi32.CreateSolidBrush(colour)
        user32.FillRect(dc, ctypes.byref(w.RECT(*rect)), brush)
        gdi32.DeleteObject(brush)

    fill(COLOURS[kind], (0, 0, size, size))
    old_pen = gdi32.SelectObject(dc, gdi32.GetStockObject(8))  # NULL_PEN: no outline
    for colour, corners in shapes:
        xs, ys = sorted({x for x, _ in corners}), sorted({y for _, y in corners})
        if len(corners) == 4 and len(xs) == 2 and len(ys) == 2:
            fill(colour, (xs[0], ys[0], xs[1], ys[1]))
            continue
        brush = gdi32.CreateSolidBrush(colour)
        old_brush = gdi32.SelectObject(dc, brush)
        # without a pen the right and bottom edges are left out, hence the extra pixel there
        points = (w.POINT * len(corners))(*[w.POINT(x + (x == xs[-1]), y + (y == ys[-1])) for x, y in corners])
        gdi32.Polygon(dc, points, len(corners))
        gdi32.SelectObject(dc, old_brush)
        gdi32.DeleteObject(brush)
    gdi32.SelectObject(dc, old_pen)
    font = None
    if area and len(text) > 2 and size < FRAME_FROM and text.isdigit():
        for rect in pixel_text(text, size, area):
            fill(ink, rect)
    elif area:
        left, top, right, bottom = (int(round(v * size)) for v in area)
        rect = w.RECT(left, top, right, bottom)
        gdi32.SetBkMode(dc, 1)  # TRANSPARENT
        gdi32.SetTextColor(dc, ink)
        share = {"max": 1.0, "curve": 0.98}.get(kind, 0.84)
        if forced and kind != "max":  # the box is lower: keep the digits as large as without the flag
            share = {"curve": 1.08}.get(kind, 0.98)
        height = -int((bottom - top) * (0.66 if len(text) > 2 else share))
        font = gdi32.CreateFontW(height, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        old_font = gdi32.SelectObject(dc, font)
        user32.DrawTextW(dc, text, -1, ctypes.byref(rect), 0x1 | 0x4 | 0x20 | 0x100)  # centred, one line, no clip
        gdi32.SelectObject(dc, old_font)
    gdi32.SelectObject(dc, old_bmp)
    mask_bits = (ctypes.c_ubyte * (((size + 15) // 16) * 2 * size))()  # all zero: every pixel is drawn
    mask = gdi32.CreateBitmap(size, size, 1, 1, ctypes.cast(mask_bits, w.LPVOID))
    info = ICONINFO(True, 0, 0, mask, colour_bmp)
    icon = user32.CreateIconIndirect(ctypes.byref(info))
    for handle in (font, mask, colour_bmp):
        if handle:
            gdi32.DeleteObject(handle)
    gdi32.DeleteDC(dc)
    user32.ReleaseDC(None, screen)
    return icon


MODE_LABEL = {st.POLICY: "Program controls", st.MAX: "Full speed now", st.AUTO: "Leave to BIOS"}
STATE_LABEL = {"max": "full speed", "auto": "BIOS controls", "curve": "fan curve"}


class WindowsTray:
    def __init__(self, status: st.Status, control: st.Control, stop: threading.Event):
        self.status, self.control, self.stop = status, control, stop
        self._hwnd = None
        self._icon = None
        self._nid: Optional[NOTIFYICONDATAW] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._ok = False
        self._asked = float("-inf")  # when the window task was last started
        self._launcher: Optional[subprocess.Popen] = None
        self._wndproc = WNDPROC(self._on_message)  # keep a reference or the callback is freed
        self._taskbar_created = 0

    # -- public ------------------------------------------------------------------------------------
    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(10)
        return self._ok

    def close(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread:
            self._thread.join(5)

    # -- thread ------------------------------------------------------------------------------------
    def _run(self) -> None:
        try:
            _prototypes()
            user32.SetProcessDPIAware()  # before any size is asked: otherwise the icon is stretched and blurred
            hinst = kernel32.GetModuleHandleW(None)
            cls = WNDCLASSW()
            cls.lpfnWndProc, cls.hInstance, cls.lpszClassName = self._wndproc, hinst, "OmenCoolingTray"
            user32.RegisterClassW(ctypes.byref(cls))
            self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
            self._hwnd = user32.CreateWindowExW(0, "OmenCoolingTray", "Omen-Cooling", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not self._hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self._add_icon()
            user32.SetTimer(self._hwnd, TIMER_ID, TIMER_MS, None)
            self._ok = True
        except Exception as exc:  # the tray is optional: report and let the control loop carry on
            import traceback
            print("tray unavailable: %s\n%s" % (exc, traceback.format_exc()), file=sys.stderr)
        finally:
            self._ready.set()
        if not self._ok:
            return
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _now(self) -> str:
        """"70 °C · fan curve, target 4300 RPM"."""
        s = self.status
        temp = "no temperature" if s.temp is None else "%.0f °C" % s.temp
        if s.blocked:
            return temp
        what = STATE_LABEL.get(s.state, s.state)
        if s.state == "curve" and s.target_rpm:
            what += ", target %d RPM" % s.target_rpm
        return "%s · %s" % (temp, what)

    def _fans(self) -> str:
        fans = self.status.fans
        return "fans %s RPM" % " / ".join("%d" % f for f in fans) if fans else "fan speeds unknown"

    def _view(self):
        """(icon kind, text on the icon, forced by the user, tooltip)."""
        s = self.status
        temp = "--" if s.temp is None else "%d" % round(s.temp)
        if s.error:
            kind, text = "error", "!"
        elif s.state in ("max", "auto", "curve"):
            kind, text = s.state, temp
        else:
            kind, text = "start", ""
        forced = s.mode != st.POLICY and not s.blocked
        lines = ["%s\n%s" % (self._now(), self._fans())]
        if s.blocked:  # no fan state or mode to report: the BIOS has the fans, whatever the menu says
            lines.append("Not controlling the fans on this laptop")
        elif forced:
            lines.append("Forced by you: %s" % MODE_LABEL[s.mode])
        if s.error or (s.warning and not s.blocked):
            lines.append(plain(s.error or s.warning, bool(s.blocked)))
        return kind, text, forced, "\n".join(lines)[:127]

    def _add_icon(self) -> None:
        kind, text, forced, tip = self._view()
        old, self._icon = self._icon, make_icon(kind, text, forced)
        nid = NOTIFYICONDATAW()
        nid.cbSize, nid.hWnd, nid.uID = ctypes.sizeof(NOTIFYICONDATAW), self._hwnd, 1
        nid.uFlags, nid.uCallbackMessage, nid.hIcon, nid.szTip = NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAYICON, self._icon, tip
        self._nid = nid
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))  # fails while Explorer is not ready: _refresh retries
        if old:
            user32.DestroyIcon(old)

    def _refresh(self) -> None:
        if self.stop.is_set():
            user32.DestroyWindow(self._hwnd)
            return
        if self._launcher is not None and self._launcher.poll() is not None:
            code, self._launcher = self._launcher.returncode, None
            if code:
                self._window_failed("schtasks ended with %d" % code)
        kind, text, forced, tip = self._view()
        new_icon = make_icon(kind, text, forced)
        self._nid.hIcon, self._nid.szTip = new_icon, tip
        if not shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid)):  # there is no icon: add it
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
        if self._icon:
            user32.DestroyIcon(self._icon)
        self._icon = new_icon

    def _menu(self) -> None:
        s = self.status
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, self._now())
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, self._fans())
        if s.error:
            user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, plain(s.error, bool(s.blocked))[:90])
        if s.warning and not s.blocked:
            user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, plain(s.warning)[:90])
        if s.blocked:
            user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, "Not controlling the fans on this laptop")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        for ident, mode in ((ID_POLICY, st.POLICY), (ID_MAX, st.MAX), (ID_AUTO, st.AUTO)):
            flags = MF_STRING | (MF_CHECKED if self.control.mode == mode else 0)
            if s.blocked:
                flags = MF_STRING | MF_GRAYED
            user32.AppendMenuW(menu, flags, ident, MODE_LABEL[mode])
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_WINDOW, "Fan curve and settings…")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "Exit" if s.blocked else "Exit (fans back to BIOS)")
        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self._hwnd)  # without this the menu does not close on an outside click
        choice = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, self._hwnd, None)
        user32.DestroyMenu(menu)
        self._command(choice)

    def _command(self, ident: int) -> None:
        if ident == ID_POLICY:
            self.control.set(st.POLICY)
        elif ident == ID_MAX:
            self.control.set(st.MAX)
        elif ident == ID_AUTO:
            self.control.set(st.AUTO)
        elif ident == ID_WINDOW:
            self._open_window()
        elif ident == ID_EXIT:
            self.stop.set()
            user32.DestroyWindow(self._hwnd)

    def _open_window(self) -> None:
        hwnd = user32.FindWindowW("TkTopLevel", st.TITLE)
        if hwnd:  # already open: bring it to the front
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return
        if time.monotonic() - self._asked < WINDOW_START_S:
            return
        self._asked = time.monotonic()
        try:  # not waited for: the menu and the icon stay alive; _refresh looks at the result
            self._launcher = subprocess.Popen(
                [paths.system32("schtasks.exe"), "/run", "/tn", paths.WINDOW_TASK], cwd=paths.system32(),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)  # CREATE_NO_WINDOW
        except OSError as exc:
            self._window_failed(exc)

    def _window_failed(self, why) -> None:
        print("could not open the window (%s). Open it by hand: run 'omen-cooling.cmd curve' in the program folder, "
              "or 'python -m omen_cooling curve'" % why, file=sys.stderr)

    def _on_message(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TIMER:
                self._refresh()
                return 0
            if msg == WM_TRAYICON:
                if lparam == WM_RBUTTONUP:
                    self._menu()
                elif lparam == WM_LBUTTONUP:
                    self._open_window()
                return 0
            if msg == self._taskbar_created and self._taskbar_created:  # Explorer restarted: put the icon back
                self._add_icon()
                return 0
            if msg == WM_DESTROY:
                user32.KillTimer(hwnd, TIMER_ID)
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                if self._icon:
                    user32.DestroyIcon(self._icon)
                user32.PostQuitMessage(0)
                return 0
        except Exception as exc:  # never let an exception escape into the Win32 callback
            print("tray error: %s" % exc, file=sys.stderr)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
