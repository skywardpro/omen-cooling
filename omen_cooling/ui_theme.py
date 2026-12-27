"""Look of the window: the two palettes, ttk styles on "clam", check and radio marks, DPI and the title bar.

All sizes are pixels at 100 % multiplied by `scale`; fonts are given in pixels, so one number scales everything."""

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

LIGHT = {"bg": "#f3f3f1", "field": "#ffffff", "ink": "#1b1f22", "muted": "#555d64", "rule": "#c4c6c4", "edge": "#7d817e",
         "panel": "#e6e7e4", "grid": "#d5d7d4", "curve": "#00706e", "heat": "#c2410c", "heat_ink": "#9a3208",
         "hot_fill": "#fbe9de", "bios_fill": "#eceeea", "accent": "#00615f", "on_accent": "#ffffff", "err": "#a4161a"}
DARK = {"bg": "#202326", "field": "#17191c", "ink": "#eceef0", "muted": "#a9b1b8", "rule": "#43484e", "edge": "#747b83",
        "panel": "#2c3034", "grid": "#34383d", "curve": "#3fc1bd", "heat": "#ff8a4c", "heat_ink": "#ffab7c",
        "hot_fill": "#3a251b", "bios_fill": "#22262a", "accent": "#3fc1bd", "on_accent": "#06201f", "err": "#ff8f8f"}


def system_theme() -> str:
    """"dark" when Windows is set to dark apps."""
    if sys.platform != "win32":
        return "light"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def dpi_aware() -> None:
    """Sharp text instead of a stretched bitmap. Call before the first window."""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def title_bar(root: tk.Misc, dark: bool) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    try:
        root.update_idletasks()
        user32 = ctypes.WinDLL("user32")
        user32.GetParent.argtypes, user32.GetParent.restype = [wintypes.HWND], wintypes.HWND
        value = ctypes.c_int(dark)
        ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(
            wintypes.HWND(user32.GetParent(root.winfo_id())), 20, ctypes.byref(value), 4)
    except (AttributeError, OSError):
        pass


def window_icon(root: tk.Tk) -> None:
    """The window's own icon, drawn like the tray's fan curve sign: a rising wedge under a curve."""
    images = []
    for size in (32, 16):
        image = tk.PhotoImage(master=root, width=size, height=size)
        image.put("#0f62a8", to=(0, 0, size, size))
        step = size // 16
        for i in range(1, 15):  # one column of the wedge and its curve point after another
            x = i * step
            image.put("#ffffff", to=(x, size - step * (2 + i // 3), x + step, size - step * 2))
            image.put("#ffffff", to=(x, step * (9 - i // 2), x + step, step * (11 - i // 2)))
        images.append(image)
    root.iconphoto(True, *images)
    root._omen_icons = images  # Tk drops an image that Python no longer holds


def _mix(a: str, b: str, share: float) -> str:
    """`share` of colour b over colour a."""
    pa, pb = (int(a[i:i + 2], 16) for i in (1, 3, 5)), (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * share)) for x, y in zip(pa, pb))


class Theme:
    def __init__(self, root: tk.Tk, name: str, scale: float):
        self.name, self.k = name, scale
        self.c = DARK if name == "dark" else LIGHT
        families = set(tkfont.families(root))
        mono = next((f for f in ("Cascadia Mono", "Consolas") if f in families), "Courier")
        ui = "Segoe UI" if "Segoe UI" in families else "Helvetica"
        self.font, self.bold, self.small = self._f(ui, 13), self._f(ui, 13, "bold"), self._f(ui, 12)
        self.mono, self.mono_bold, self.big = self._f(mono, 12), self._f(mono, 13, "bold"), self._f(mono, 26, "bold")
        self.mono_small = self._f(mono, 11, "bold")
        self._images = []  # Tk drops an image that Python no longer holds
        self._styles(root)

    def px(self, value: float) -> int:
        return int(round(value * self.k))

    def _f(self, family, size, weight="normal"):
        return (family, -self.px(size), weight)

    def _mark(self, root, round_: bool, fill: str, edge: str, tick: str = "", ring: float = 1.0) -> tk.PhotoImage:
        """A 14 px check box or radio button, drawn here so that it is smooth at every scale."""
        size, gap, bg = self.px(14), self.px(5), self.c["bg"]
        image = tk.PhotoImage(master=root, width=size + gap, height=size)
        edge_w = max(1.0, ring * self.k)

        def near(x, y, a, b):  # distance from a point to the segment a-b
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
            return ((x - a[0] - t * dx) ** 2 + (y - a[1] - t * dy) ** 2) ** 0.5

        strokes = (((0.22, 0.52), (0.42, 0.72)), ((0.42, 0.72), (0.80, 0.28)))
        rows = []
        for py in range(size):
            row = []
            for pxl in range(size + gap):
                shares = {}
                for sy in range(3):
                    for sx in range(3):
                        x, y = pxl + (sx + 0.5) / 3, py + (sy + 0.5) / 3
                        r = size / 2
                        d = r - ((x - r) ** 2 + (y - r) ** 2) ** 0.5 if round_ else min(x, y, size - x, size - y)
                        colour = bg if x > size or d < 0 else edge if d < edge_w else fill
                        if tick and colour != bg and any(
                                near(x, y, (a[0] * size, a[1] * size), (b[0] * size, b[1] * size)) < size * 0.08
                                for a, b in strokes):
                            colour = tick
                        shares[colour] = shares.get(colour, 0) + 1
                mixed, seen = bg, 0
                for colour, n in shares.items():
                    seen += n
                    mixed = _mix(mixed, colour, n / seen)
                row.append(mixed)
            rows.append("{%s}" % " ".join(row))
        image.put(" ".join(rows))
        self._images.append(image)
        return image

    def _styles(self, root):
        c, px = self.c, self.px
        root.configure(background=c["bg"])
        s = ttk.Style(root)
        s.theme_use("clam")
        s.configure(".", background=c["bg"], foreground=c["ink"], font=self.font, bordercolor=c["edge"],
                    lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["panel"], focuscolor=c["muted"])
        s.configure("Muted.TLabel", foreground=c["muted"])
        s.configure("Hint.TLabel", foreground=c["muted"], font=self.small)
        s.configure("Bold.TLabel", font=self.bold)
        s.configure("Mono.TLabel", font=self.mono_bold)
        s.configure("Err.TLabel", foreground=c["err"], font=self.bold)
        s.configure("Big.TLabel", font=self.big)
        s.configure("TSeparator", background=c["rule"])

        def button(name, fill, ink, edge, inner, font=self.font):
            s.configure(name, background=fill, foreground=ink, bordercolor=edge, lightcolor=inner, darkcolor=inner,
                        font=font, padding=(px(10), px(2)), width=-7, relief="raised", anchor="center")
            over = _mix(fill, ink, 0.10)
            s.map(name, background=[("disabled", c["panel"]), ("pressed", _mix(fill, ink, 0.2)), ("active", over)],
                  foreground=[("disabled", c["muted"])], lightcolor=[("disabled", c["panel"]), ("active", inner if inner != fill else over)],
                  darkcolor=[("disabled", c["panel"]), ("active", inner if inner != fill else over)],
                  bordercolor=[("disabled", c["rule"]), ("focus", c["ink"])])

        button("TButton", c["field"], c["ink"], c["edge"], c["field"])
        button("Primary.TButton", c["accent"], c["on_accent"], c["accent"], c["accent"], self.bold)
        button("Selected.TButton", c["field"], c["ink"], c["accent"], c["accent"], self.bold)
        s.configure("TMenubutton", background=c["field"], foreground=c["ink"], arrowcolor=c["ink"],
                    lightcolor=c["field"], darkcolor=c["field"], padding=(px(8), px(1)), font=self.small,
                    arrowsize=px(4))
        s.map("TMenubutton", background=[("active", c["panel"])])

        for name, edge in (("TEntry", c["edge"]), ("Err.TEntry", c["err"])):
            s.configure(name, fieldbackground=c["field"], foreground=c["ink"], insertcolor=c["ink"],
                        bordercolor=edge, lightcolor=c["err"] if name == "Err.TEntry" else c["field"],
                        darkcolor=c["field"], padding=(px(5), px(1)))
            s.map(name, fieldbackground=[("disabled", c["panel"])], foreground=[("disabled", c["muted"])],
                  bordercolor=[("focus", c["err"] if name == "Err.TEntry" else c["accent"])],
                  lightcolor=[("focus", c["err"] if name == "Err.TEntry" else c["accent"])])

        for widget, round_ in (("Checkbutton", False), ("Radiobutton", True)):
            off = self._mark(root, round_, c["field"], c["muted"])
            on = (self._mark(root, round_, c["field"], c["accent"], ring=4.0) if round_
                  else self._mark(root, round_, c["accent"], c["accent"], tick=c["on_accent"]))
            element = "Omen.%s.mark" % widget
            s.element_create(element, "image", off, ("selected", on), sticky="w")
            s.layout("T" + widget, [("%s.padding" % widget, {"sticky": "nswe", "children": [
                (element, {"side": "left", "sticky": ""}),
                ("%s.focus" % widget, {"side": "left", "sticky": "", "children": [
                    ("%s.label" % widget, {"sticky": "nswe"})]})]})])
            s.configure("T" + widget, padding=(0, px(1)), focuscolor=c["muted"])
            s.map("T" + widget, background=[("active", c["bg"])])
        s.configure("Vertical.TScrollbar", background=c["panel"], arrowcolor=c["ink"], lightcolor=c["panel"],
                    darkcolor=c["panel"])
