"""The window: header with the live readings, the tabs Fan curve and Settings, one Save for both.

It runs with normal rights. It edits the JSON file, which the running program reads every sample, and only reads
live.json, which the elevated program writes. Run:  python -m omen_cooling settings"""

import os
import sys
import time
import tkinter as tk
from tkinter import ttk

from . import paths
from . import ui_model as model
from .curve_ui import CurveTab
from .state import TITLE
from .ui_theme import Theme, dpi_aware, system_theme, title_bar, window_icon

POLL_MS = 2000
ERROR_SHOWN_S = 8


class SettingsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        px = app.theme.px
        self.entries, self.vars, self.readings, self.ticks, self.errors = {}, {}, {}, {}, {}
        self.wrong, self.kept = {}, []  # errors shown; every sensor listed since the window opened
        left, right = ttk.Frame(self, width=px(283)), ttk.Frame(self, width=px(283))
        left.grid(row=0, column=0, sticky="nw")
        right.grid(row=0, column=1, sticky="nw", padx=(px(24), 0))
        self.columnconfigure(0, minsize=px(283))
        self.columnconfigure(1, minsize=px(283))

        self._heading(left, "Control mode", first=True)
        for text, detail, value in (("Fan curve", "your points", True), ("Two steps", "BIOS or full speed", False)):
            row = ttk.Frame(left)
            row.pack(fill="x", pady=px(1))
            ttk.Radiobutton(row, text=text, value=value, variable=app.enabled, command=app.changed).pack(side="left")
            ttk.Label(row, text=" " + detail, style="Muted.TLabel").pack(side="left")
        self.two_title = self._heading(left, "Two steps", "")
        self.two = [self._field(left, "on_c", "Full speed from", "°C"),
                    self._field(left, "off_c", "Back to BIOS at", "°C"),
                    self._field(left, "min_off_s", "Stay in BIOS at least", "s")]
        self._heading(left, "Safety", "(both modes)")
        self._field(left, "hard_c", "Emergency: full speed from", "°C")
        self._field(left, "min_on_s", "Then hold at least", "s")
        self._field(left, "failsafe_misses", "Missed readings to full speed", "")

        self._heading(right, "Sensors that drive the fans", first=True)
        self.sensor_box = ttk.Frame(right)
        self.sensor_box.pack(fill="x")
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.more = ttk.Menubutton(row, text="More sensors")
        self.menu = tk.Menu(self.more, tearoff=False, background=app.theme.c["field"],
                            foreground=app.theme.c["ink"], selectcolor=app.theme.c["ink"])
        self.more["menu"] = self.menu
        ttk.Label(right, text="The hottest ticked sensor is used.", style="Hint.TLabel").pack(anchor="w")
        self.more_row = row
        self.errors["sensors"] = ttk.Label(right, style="Err.TLabel", wraplength=px(280))
        self._heading(right, "Timing")
        self._field(right, "interval_s", "Read temperature every", "s", "1 to 10 s.")
        self._field(right, "resend_s", "Repeat fan command every", "s", "5 to 60 s. The laptop forgets a set speed.")
        self._heading(right, "Settings file")
        ttk.Label(right, text=model.short_path(app.config_path), style="Muted.TLabel").pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(px(4), 0))
        if sys.platform == "win32":
            ttk.Button(row, text="Open folder",
                       command=lambda: app.open_folder(os.path.dirname(os.path.abspath(app.config_path)))).pack(side="left")
            ttk.Button(row, text="Open log folder",
                       command=lambda: app.open_folder(paths.LOG_DIR)).pack(side="left", padx=(px(4), 0))
        command = "omen-cooling.cmd status" if sys.platform == "win32" else "python -m omen_cooling status"
        ttk.Label(right, text="All sensor names: run '%s'." % command, style="Hint.TLabel").pack(anchor="w", pady=(px(4), 0))
        self.shown = None
        self.refresh()

    def _heading(self, parent, text, detail=None, first=False):
        px = self.app.theme.px
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(0 if first else px(10), 0))
        ttk.Label(row, text=text, style="Bold.TLabel").pack(side="left")
        note = None
        if detail is not None:
            note = ttk.Label(row, text=" " + detail, style="Muted.TLabel")
            note.pack(side="left")
        ttk.Separator(parent).pack(fill="x", pady=(px(2), px(4)))
        return note

    def _field(self, parent, key, label, unit, hint=""):
        px = self.app.theme.px
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=px(1))
        text = ttk.Label(row, text=label)
        text.pack(side="left", padx=(0, px(8)))
        ttk.Label(row, text=unit, width=2, style="Muted.TLabel").pack(side="right", padx=(px(4), 0))
        var = tk.StringVar(value=self.app.draft.fields[key])
        entry = ttk.Entry(row, textvariable=var, width=5, justify="right", font=self.app.theme.font)
        entry.pack(side="right")

        def typed(*_):
            if self.app.draft.fields[key] != var.get():
                self.app.draft.fields[key] = var.get()
                self.app.changed()

        var.trace_add("write", typed)
        if hint:
            ttk.Label(parent, text=hint, style="Hint.TLabel").pack(anchor="w")
        error = ttk.Label(parent, style="Err.TLabel", wraplength=px(280))
        self.entries[key], self.vars[key] = entry, var
        self.errors[key] = error
        error.after_this = row
        return text, entry

    def set_errors(self, errors):
        self.wrong = errors
        self._groups()
        for key, label in self.errors.items():
            if key in errors:
                label.configure(text=errors[key])
                label.pack(anchor="w", after=getattr(label, "after_this", self.more_row))
            else:
                label.pack_forget()
            if key in self.entries:
                self.entries[key].configure(style="Err.TEntry" if key in errors else "TEntry")

    def refresh(self):
        """After a change of the draft: which group works, and the values after Revert."""
        draft = self.app.draft
        for key, var in self.vars.items():
            if var.get() != draft.fields[key]:
                var.set(draft.fields[key])
        self._groups()
        self.refresh_sensors()

    def _groups(self):
        """The two-step fields are off while the curve is on, unless one of them stands in the way of Save."""
        draft = self.app.draft
        blocking = (any(k in self.wrong for k in ("on_c", "off_c", "min_off_s"))
                    or '"Full speed from"' in self.wrong.get("hard_c", ""))
        off = draft.enabled and not blocking
        self.two_title.configure(text=" (inactive: fan curve is on)" if off else
                                 " (correct these)" if draft.enabled else " (in use)")
        for text, entry in self.two:
            entry.state(["disabled" if off else "!disabled"])
            text.configure(style="Muted.TLabel" if off else "TLabel")

    def refresh_sensors(self):
        draft, px = self.app.draft, self.app.theme.px
        temps = self.app.live.get("temps", {}) if self.app.live_kind == "ok" else {}
        self.kept += [s for s in draft.sensors if s not in self.kept]
        shown, others = model.sensor_lists(draft.sensors + [s for s in self.kept if s not in draft.sensors], temps)
        if (shown, others) != self.shown:
            self.shown = (shown, others)
            for child in self.sensor_box.winfo_children():
                child.destroy()
            self.readings, self.ticks = {}, {}
            for name in shown:
                row = ttk.Frame(self.sensor_box)
                row.pack(fill="x", pady=px(1))
                var = tk.BooleanVar()
                ttk.Checkbutton(row, text=model.sensor_label(name), variable=var,
                                command=lambda n=name, v=var: self.tick(n, v.get())).pack(side="left")
                reading = ttk.Label(row, style="Mono.TLabel")
                reading.pack(side="right")
                self.readings[name], self.ticks[name] = reading, var
            self.menu.delete(0, "end")
            for name in others:
                self.menu.add_command(label=model.sensor_label(name), command=lambda n=name: self.tick(n, True))
            if others:
                self.more.pack(side="left")
            else:
                self.more.pack_forget()
        for name, var in self.ticks.items():
            var.set(name in draft.sensors)
            value = temps.get(name)
            self.readings[name].configure(text="-- °C" if value is None else "%.0f °C" % value)

    def tick(self, name, on):
        sensors = self.app.draft.sensors
        if on and name not in sensors:
            sensors.append(name)
        elif not on and name in sensors:
            sensors.remove(name)
        self.app.changed()


class App:
    def __init__(self, root: tk.Tk, config_path: str, tab: str = "settings", theme: str = None, scale: float = None):
        self.root, self.config_path = root, config_path
        self.live_path = os.path.join(paths.LOG_DIR, "live.json")
        scale = scale or max(1.0, root.winfo_fpixels("1i") / 96.0)
        self.theme = t = Theme(root, theme or system_theme(), scale)
        px = t.px
        self.live_kind, self.live = model.read_live(self.live_path)
        self.saved = None  # (settings, time of saving) after Save, until something is edited
        self.applied_at = None
        self.note, self.note_until = "", 0.0
        self.kept_as = ""  # where the last Save put a damaged file
        self.tab = None
        self.curve = None
        self.extra_height = 0
        self.hidden_keys = {}  # settings the window does not show, from the last file it had
        self._load()
        root.title(TITLE)
        window_icon(root)

        head = self.head = ttk.Frame(root, padding=(px(16), px(8), px(16), px(8)))
        head.pack(side="top", fill="x")
        self.temp = ttk.Label(head, style="Big.TLabel")
        self.temp.pack(side="left")
        ttk.Label(head, text="hottest ticked sensor", style="Hint.TLabel").pack(
            side="left", padx=(px(6), 0), pady=(px(8), 0))
        self.detail = ttk.Label(head, style="Hint.TLabel")
        self.state = ttk.Label(head, style="Bold.TLabel")
        self.fans = ttk.Label(head, style="Mono.TLabel")
        self.fans.pack(side="left", padx=(px(14), 0), pady=(px(8), 0))
        self.fans_word = ttk.Label(head, text="fans now", style="Hint.TLabel")
        self.fans_word.pack(side="left", padx=(px(6), 0), pady=(px(8), 0))
        self.detail.pack(side="right", pady=(px(8), 0))
        self.state.pack(side="right", padx=(0, px(6)), pady=(px(8), 0))

        self.banner = tk.Frame(root, background=t.c["hot_fill"])
        self.banner_text = tk.Label(self.banner, background=t.c["hot_fill"], foreground=t.c["ink"], font=t.font,
                                    justify="left", anchor="w", wraplength=px(440))
        self.banner_text.pack(side="left", padx=px(16), pady=px(6))
        self.banner_button = ttk.Button(self.banner, text="Open log folder", command=lambda: self.open_folder(paths.LOG_DIR))

        tabs = tk.Frame(root, background=t.c["bg"])
        tabs.pack(side="top", fill="x")
        self.tabs_row = tabs
        self.tab_buttons = {}
        for i, (name, text) in enumerate((("curve", "Fan curve"), ("settings", "Settings"))):
            holder = tk.Frame(tabs, background=t.c["edge"])
            holder.pack(side="left", padx=(px(16) if i == 0 else px(2), 0))
            strip = tk.Frame(holder, height=px(3))
            strip.pack(fill="x", padx=1, pady=(1, 0))
            button = tk.Button(holder, text=text, relief="flat", borderwidth=0, padx=px(14), pady=px(2),
                               highlightthickness=0, command=lambda n=name: self.show(n), cursor="hand2")
            button.pack(padx=1)
            button.bind("<FocusIn>", lambda e: e.widget.configure(underline=0))
            button.bind("<FocusOut>", lambda e: e.widget.configure(underline=-1))
            button.bind("<Return>", lambda e, n=name: self.show(n))
            self.tab_buttons[name] = (holder, strip, button)
        ttk.Separator(root).pack(side="top", fill="x")

        middle = ttk.Frame(root)
        middle.pack(side="top", fill="both", expand=True)
        self.scroll = tk.Canvas(middle, background=t.c["bg"], highlightthickness=0, borderwidth=0)
        self.scrollbar = ttk.Scrollbar(middle, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=self.scrollbar.set)
        self.scroll.pack(fill="both", expand=True)
        self.page = ttk.Frame(self.scroll, padding=(px(16), px(12), px(16), px(10)))
        self.scroll.create_window(0, 0, window=self.page, anchor="nw")
        self.curve = CurveTab(self.page, self)
        self.settings = SettingsTab(self.page, self)

        # made last, so Tab reaches it last; packed first, so it stays on screen however small the window gets
        foot = ttk.Frame(root, padding=(px(16), 0, px(16), px(12)))
        foot.pack(side="bottom", fill="x", before=head)
        ttk.Separator(foot).pack(fill="x", pady=(0, px(10)))
        self.revert_button = ttk.Button(foot, text="Revert", command=self.revert)
        self.save_button = ttk.Button(foot, text="Save", style="Primary.TButton", command=self.save)
        self.close_button = ttk.Button(foot, text="Close", command=self.close)
        self.close_button.pack(side="right")
        self.save_button.pack(side="right", padx=px(4))
        self.revert_button.pack(side="right")
        self.message = ttk.Label(foot, style="Bold.TLabel", wraplength=px(330))
        self.message.pack(side="left")
        self.curve.grid(row=0, column=0, sticky="nw")
        self.settings.grid(row=0, column=0, sticky="nw")
        self.scroll.bind("<Configure>", lambda e: self._scrollbar())
        root.bind_all("<MouseWheel>", self._wheel)
        root.bind("<Escape>", lambda e: self.close())
        root.bind("<Control-KeyPress>", self._control_key)
        root.bind("<Control-Tab>", lambda e: self.show("settings" if self.tab == "curve" else "curve"))
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.show(tab if tab in self.tab_buttons else "curve")
        self._update()
        self._fit()
        title_bar(root, t.name == "dark")
        self._after = root.after(POLL_MS, self._poll)

    # -- settings ----------------------------------------------------------------------------------
    def _load(self):
        self.file = model.load_settings(self.config_path)
        self.cfg = self.file.cfg
        self._remember_hidden()
        self.broken = self.file.problem
        if self.file.base is not None:
            name = os.path.basename(model.copy_name(self.config_path, self.file.disk))
            self.broken += "\nSave keeps the old file as %s." % name
        self.draft = model.Draft(self.cfg)
        if hasattr(self, "enabled"):
            self.enabled.set(self.draft.enabled)
        else:
            self.enabled = tk.BooleanVar(self.root, self.draft.enabled)

    def _remember_hidden(self):
        if self.file.disk not in (None, model.UNREADABLE):
            self.hidden_keys = {k: getattr(self.cfg, k) for k in ("keep_days", "tray", "allow_untested_model")}

    @property
    def dirty(self) -> bool:
        return self.draft.dirty or bool(self.curve and self.curve.pending())

    def typed(self):
        """A key in a point field: nothing is in the curve yet, but it counts as a change."""
        self.saved = None
        self.note = ""
        self._update()

    def changed(self):
        self.draft.enabled = bool(self.enabled.get())
        self.saved = None
        self.note = ""
        self.curve.refresh()
        self.settings.refresh()
        self.settings.set_errors(self.draft.errors() if self.settings_errors else {})
        self._update()

    settings_errors = False  # field errors are shown after a Save that failed, then kept up to date

    def revert(self):
        self._load()
        self.settings_errors = False
        self.kept_as = ""
        self.settings.kept = []
        self.curve.shown = None
        self.curve.sel = min(self.curve.sel, len(self.draft.points) - 1)
        self.changed()

    def _control_key(self, event):
        """Ctrl+S by the key, not the letter: on the Russian layout the S key types another one."""
        if event.keycode == 83 if sys.platform == "win32" else event.keysym.lower() == "s":
            self.save()
            return "break"

    def _refuse(self, why: str) -> bool:
        self._say("Not saved. " + why[:160])
        return False

    def save(self) -> bool:
        if not self.curve._typed():
            self.show("curve")
            return self._refuse("A point needs two numbers: temperature and speed.")
        errors = self.draft.errors()
        self.settings_errors = bool(errors)
        self.settings.set_errors(errors)
        if errors:
            self.show("curve" if list(errors) == ["curve"] else "settings")
            return self._refuse(next(iter(errors.values())))

        disk, why = model.read_file(self.config_path)  # again: it may have changed, or be locked
        if disk == model.UNREADABLE:
            return self._refuse("The settings file cannot be read: %s" % why)
        if disk is not None and disk != self.file.disk:
            answer = self.ask_changed()
            if answer == "reload":
                self.revert()
                self._say("The file is loaded from disk. Nothing was saved.")
            if answer != "save":
                return False
            self.file = model.load_settings(self.config_path)
            disk = self.file.disk
            if disk == model.UNREADABLE:
                return self._refuse(self.file.problem)
        elif disk is None:
            self.file = model.Loaded(self.cfg, None)

        kept = ""
        if self.file.base is not None:
            try:
                kept = os.path.basename(model.keep_copy(self.config_path, disk))
            except OSError as exc:
                return self._refuse("The old file cannot be kept as a copy: %s" % exc.strerror)
        base = self.file.base
        if disk is None:  # deleted while open: what the window does not show must not fall back to the defaults
            base = dict(self.hidden_keys)
        try:
            self.cfg = self.draft.save(self.config_path, base)
        except (OSError, ValueError, OverflowError) as exc:
            return self._refuse("The settings file cannot be written: %s" % exc.strerror
                                if isinstance(exc, OSError) else str(exc))
        self.file = model.Loaded(self.cfg, model.read_file(self.config_path)[0])
        self._remember_hidden()
        self.broken, self.kept_as = "", kept
        self.saved, self.applied_at = (model.as_settings(self.cfg), time.time()), None
        self.note = ""
        self._update()
        return True

    def close(self):
        if self.curve.pending() and self.curve.numbers() is None:
            self.save()  # says what is wrong; the window and the other changes stay as they are
            return
        if self.dirty:
            answer = self.ask()
            if answer == "cancel" or (answer == "save" and not self.save()):
                return
        self.root.after_cancel(self._after)
        self.root.destroy()

    def question(self, text="Save the changes before closing?",
                 buttons=(("save", "Save"), ("discard", "Don't save"), ("cancel", "Cancel"))):
        """A window with a question; `answer` is set by its buttons, the first of which is the default."""
        t, px = self.theme, self.theme.px
        top = tk.Toplevel(self.root, background=t.c["bg"])
        top.title(TITLE)
        top.resizable(False, False)
        top.transient(self.root)
        top.answer = tk.StringVar(top, "")
        body = ttk.Frame(top, padding=px(16))
        body.pack()
        ttk.Label(body, text=text, style="Bold.TLabel", wraplength=px(360)).pack(anchor="w", pady=(0, px(14)))
        row = ttk.Frame(body)
        row.pack(anchor="e")
        top.buttons = {}
        for i, (name, label) in enumerate(buttons):
            button = ttk.Button(row, text=label, style="TButton" if i else "Primary.TButton",
                                command=lambda n=name: top.answer.set(n))
            button.pack(side="left", padx=(px(6), 0))
            button.bind("<Return>", lambda e, n=name: top.answer.set(n))
            top.buttons[name] = button
        top.bind("<Escape>", lambda e: top.answer.set("cancel"))
        top.protocol("WM_DELETE_WINDOW", lambda: top.answer.set("cancel"))
        top.geometry("+%d+%d" % (self.root.winfo_rootx() + px(120), self.root.winfo_rooty() + px(200)))
        title_bar(top, t.name == "dark")
        return top

    def ask(self, *question) -> str:
        top = self.question(*question)
        next(iter(top.buttons.values())).focus_set()
        top.grab_set()
        top.wait_variable(top.answer)
        answer = top.answer.get()
        top.destroy()
        return answer

    def ask_changed(self) -> str:
        """"reload", "save" or "cancel": the file is not the one the window was filled from."""
        return self.ask("config.json was changed outside this window after it was read.",
                        (("reload", "Load the file"), ("save", "Save over it"), ("cancel", "Cancel")))

    def open_folder(self, folder):
        try:
            os.startfile(folder)
        except OSError as exc:
            self._say("The folder cannot be opened: %s" % exc.strerror)

    # -- showing -----------------------------------------------------------------------------------
    def show(self, name):
        self.tab = name
        c = self.theme.c
        for other, (holder, strip, button) in self.tab_buttons.items():
            on = other == name
            strip.configure(background=c["accent"] if on else c["bg"])
            holder.configure(background=c["edge"] if on else c["bg"])
            button.configure(background=c["field"] if on else c["bg"], foreground=c["ink"] if on else c["muted"],
                             activebackground=c["panel"], activeforeground=c["ink"],
                             font=self.theme.bold if on else self.theme.font)
        (self.curve if name == "curve" else self.settings).tkraise()
        for frame, key in ((self.curve, "curve"), (self.settings, "settings")):
            if key == name:
                frame.grid()
            else:
                frame.grid_remove()

    def _say(self, text):
        self.note, self.note_until = text, time.monotonic() + ERROR_SHOWN_S
        self._update()

    def _update(self):
        """Header, banner, the line under the buttons and the buttons themselves."""
        px = self.theme.px
        temp, fans, state, detail = model.headline(self.live_kind, self.live)
        self.temp.configure(text=temp)
        self.fans.configure(text=fans)
        self.state.configure(text=state)
        long = len(state) + len(detail) > 34 or len(fans) > 16
        self.detail.configure(text="" if long else detail)

        kind, sentence = model.problem(self.live_kind, self.live)
        if self.broken:
            kind, sentence = "warning", self.broken
        elif long and detail:
            note = ("To change it, use the tray menu." if detail == "change it in the tray menu"
                    else "%s: %s." % (state, detail))
            kind, sentence = kind or "note", sentence or note
        if sentence:
            self.banner_text.configure(text=sentence)
            if kind == "error" or (kind == "warning" and not self.broken):
                self.banner_button.pack(side="right", padx=px(16))
            else:
                self.banner_button.pack_forget()
            self.banner.pack(side="top", fill="x", before=self.tabs_row, pady=(0, px(6)))
        else:
            self.banner.pack_forget()

        dirty = self.dirty
        new = self.file.disk is None
        self.revert_button.state(["!disabled" if dirty else "disabled"])
        self.save_button.state(["!disabled" if dirty or new or self.file.base is not None else "disabled"])
        if self.note and (time.monotonic() < self.note_until or self.settings_errors):
            text, style = self.note, "Err.TLabel"
        elif dirty:
            text, style = "● Unsaved changes", "Bold.TLabel"
        elif self.saved:
            text, self.applied_at = model.saved_message(self.saved[0], self.saved[1], self.live_kind, self.live,
                                                        self.applied_at)
            if self.kept_as:
                text += " The old file is %s." % self.kept_as
            style = "Bold.TLabel"
        else:
            text, style = "No settings file yet: Save creates it." if new else "", "Bold.TLabel"
        self.message.configure(text=text, style=style)
        self._make_room()

    def read(self):
        kind, data = model.read_live(self.live_path)
        if kind in ("broken", "missing") and self.live_kind == "ok" and time.time() - self.live["time"] <= model.LIVE_MAX_AGE_S:
            return  # the program is replacing the file right now
        self.live_kind, self.live = kind, data

    def _follow_file(self):
        """A file changed outside is shown again when the window has nothing of its own to lose."""
        disk = model.read_file(self.config_path, tries=1)[0]
        if disk != self.file.disk and disk != model.UNREADABLE and not self.dirty:
            self.revert()

    def _poll(self):
        self.read()
        self._follow_file()
        self.settings.refresh_sensors()
        self.curve.draw()
        self._update()
        self._after = self.root.after(POLL_MS, self._poll)

    # -- size --------------------------------------------------------------------------------------
    def _screen_room(self):
        return self.root.winfo_screenheight() - self.theme.px(80)  # taskbar and title bar

    def _extra_height(self):
        """What the banner and a footer message of several lines take from the page."""
        banner = self.banner.winfo_reqheight() + self.theme.px(6) if self.banner.winfo_manager() == "pack" else 0
        return banner + max(0, self.message.winfo_reqheight() - self.save_button.winfo_reqheight())

    def _make_room(self):
        """The window grows by them, and shrinks again, so the page keeps its height."""
        if not getattr(self, "fitted", False):
            return
        root = self.root
        root.update_idletasks()
        height = self._extra_height()
        if height != self.extra_height:
            current = root.winfo_height()
            if current > 1:
                new = min(current + height - self.extra_height, self._screen_room())
                root.geometry("%dx%d" % (root.winfo_width(), new))
            self.extra_height = height

    def _fit(self):
        """The window takes the size of its content, or of the screen when that is smaller (then it scrolls)."""
        root = self.root
        root.update_idletasks()
        sizes = []
        current = self.tab
        for name in ("curve", "settings"):
            self.show(name)
            root.update_idletasks()
            sizes.append((self.page.winfo_reqwidth(), self.page.winfo_reqheight()))
        self.show(current)
        width, height = max(s[0] for s in sizes), max(s[1] for s in sizes)
        self.scroll.configure(width=width, height=height, scrollregion=(0, 0, width, height))
        root.update_idletasks()
        screen = self._screen_room()
        want = root.winfo_reqheight()
        root.geometry("%dx%d" % (root.winfo_reqwidth(), min(want, screen)))
        root.minsize(min(width, root.winfo_screenwidth()), self.theme.px(320))
        self.extra_height = self._extra_height()
        self.fitted = True

    def _scrollbar(self):
        """Laid over the page's right margin, so it takes no width from the page and never moves the window."""
        if self.page.winfo_reqheight() > self.scroll.winfo_height() > 1:
            self.scrollbar.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne", width=self.theme.px(14))
        else:
            self.scrollbar.place_forget()
            self.scroll.yview_moveto(0)

    def _wheel(self, event):
        if self.scrollbar.winfo_ismapped():
            self.scroll.yview_scroll(-1 if event.delta > 0 else 1, "units")


def _raise_open_window() -> bool:
    """True when the window is already open; it is brought to the front."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes, user32.FindWindowW.restype = [wintypes.LPCWSTR] * 2, wintypes.HWND
    hwnd = user32.FindWindowW("TkTopLevel", TITLE)
    if not hwnd:
        return False
    user32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
    user32.SetForegroundWindow(wintypes.HWND(hwnd))
    return True


def open_window(config_path: str, tab: str = "settings") -> None:
    if _raise_open_window():
        return
    dpi_aware()
    root = tk.Tk()
    App(root, config_path, tab)
    root.mainloop()
