"""The "Fan curve" tab: the graph with draggable points, the live marker and the fields of the selected point.

Mouse: drag a point, double-click to add, right-click to remove. Keyboard, with the graph focused: arrows move the
selected point, Page Up / Page Down select, Insert adds, Delete removes."""

import tkinter as tk
from tkinter import ttk

from . import ui_model as model
from .curve import FIRST_POINT_GAP_C, FLOOR, PRESETS, TEMP_MAX, TEMP_MIN

W, H = 590, 300  # pixels at 100 % scaling
LEFT, RIGHT, TOP, BOTTOM = 44, 14, 14, 28
Y0, Y1 = 1000, 6600
MAX_Y = 6300  # where full speed is drawn: above the fastest curve speed


class CurveTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.theme = app, app.theme
        t, px = app.theme, app.theme.px
        self.sel = min(2, len(app.draft.points) - 1)
        self.drag = False
        self.shown = None  # (selection, point) the two fields were filled from
        self._filling = False

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Checkbutton(bar, text="Control the fans with this curve", variable=app.enabled,
                        command=app.changed).pack(side="left")
        self.presets = {}
        for name in PRESETS:  # created left to right: that is the order of Tab
            self.presets[name] = ttk.Button(bar, text=name, command=lambda n=name: self.preset(n))
        for name in reversed(list(PRESETS)):
            self.presets[name].pack(side="right", padx=(px(4), 0))

        self.canvas = tk.Canvas(self, width=px(W), height=px(H), background=t.c["field"], takefocus=1,
                                highlightthickness=max(1, px(1)), highlightbackground=t.c["edge"],
                                highlightcolor=t.c["ink"])
        self.canvas.pack(pady=(px(8), px(8)))
        for event, handler in (("<Button-1>", self._press), ("<B1-Motion>", self._drag),
                               ("<ButtonRelease-1>", self._release), ("<Double-Button-1>", self._double),
                               ("<Button-3>", self._right), ("<Left>", lambda e: self.nudge(-1, 0)),
                               ("<Right>", lambda e: self.nudge(1, 0)), ("<Up>", lambda e: self.nudge(0, 100)),
                               ("<Down>", lambda e: self.nudge(0, -100)), ("<Prior>", lambda e: self.select(1)),
                               ("<Next>", lambda e: self.select(-1)), ("<Insert>", lambda e: self.add()),
                               ("<Delete>", lambda e: self.remove()), ("<FocusIn>", lambda e: self.draw()),
                               ("<FocusOut>", lambda e: self.draw())):
            self.canvas.bind(event, handler)

        row = ttk.Frame(self)
        row.pack(fill="x")
        self.which = ttk.Label(row, style="Bold.TLabel")
        self.which.pack(side="left", padx=(0, px(8)))
        self.temp, self.rpm = tk.StringVar(), tk.StringVar()
        for var, unit, step in ((self.temp, "°C", (1, 0)), (self.rpm, "RPM", (0, 100))):
            entry = ttk.Entry(row, textvariable=var, width=6, justify="right", font=t.font)
            entry.pack(side="left")
            ttk.Label(row, text=unit, style="Muted.TLabel").pack(side="left", padx=(px(4), px(10)))
            entry.bind("<Return>", self._typed)
            entry.bind("<FocusOut>", self._typed)
            entry.bind("<Up>", lambda e, s=step: self.nudge(*s))
            entry.bind("<Down>", lambda e, s=step: self.nudge(-s[0], -s[1]))
            var.trace_add("write", lambda *_: self._filling or app.typed())
        add = ttk.Button(row, text="Add", command=self.add)
        ttk.Button(row, text="Remove", command=self.remove).pack(side="right")
        add.pack(side="right", padx=(0, px(4)))

        self.note = tk.StringVar()
        self.hint = "Drag a point, or Tab to the graph: ←→ temperature, ↑↓ speed, Page Up/Down next point, Insert, Delete."
        self.note_label = ttk.Label(self, textvariable=self.note, style="Hint.TLabel", wraplength=px(W))
        self.note_label.pack(anchor="w", pady=(px(4), 0))
        self.refresh()

    # -- editing -----------------------------------------------------------------------------------
    @property
    def points(self):
        return self.app.draft.points

    def _set(self, points, why=""):
        self.app.draft.points = points
        self.sel = min(self.sel, len(points) - 1)
        self.app.changed()
        if why:
            self.note.set(why)

    def preset(self, name):
        self.sel = min(self.sel, len(PRESETS[name]) - 1)
        self._set([list(p) for p in PRESETS[name]])

    def move(self, temp, rpm):
        moved = model.move_point(self.points, self.sel, temp, rpm)
        stopped = moved[self.sel][1] > round(rpm / 100.0) * 100
        self._set(moved, "Stopped: hot temperatures need at least this speed." if stopped else "")

    def nudge(self, dt, drpm):
        self._typed()
        self.move(self.points[self.sel][0] + dt, self.points[self.sel][1] + drpm)
        return "break"

    def select(self, step):
        self._typed()
        self.sel = (self.sel + step) % len(self.points)
        self.refresh()
        return "break"

    def add(self, temp=None, rpm=None):
        self._typed()
        points, i, why = model.add_point(self.points, temp, rpm, after=self.sel)
        if i is not None:
            self.sel = i
        self._set(points, why)

    def remove(self):
        self._typed()
        points, why = model.remove_point(self.points, self.sel)
        self._set(points, why)

    def numbers(self):
        """The two fields as a point, None when they do not hold two numbers."""
        try:
            return [int(round(float(v.get().strip().replace(",", ".")))) for v in (self.temp, self.rpm)]
        except (ValueError, OverflowError):
            return None

    def pending(self) -> bool:
        """Something is typed that is not yet in the curve."""
        return self.shown is not None and self.numbers() != self.points[self.sel]

    def _typed(self, _event=None) -> bool:
        """Take the typed numbers into the curve; False when they are no numbers."""
        if not self.pending():
            return True
        numbers = self.numbers()
        self.shown = None  # fill the fields again from the point
        if numbers is None:
            self._fields()
            self.note.set("A point needs two numbers: temperature and speed.")
        else:
            self.move(*numbers)
            self._fields()
        return numbers is not None

    # -- mouse -------------------------------------------------------------------------------------
    def _x(self, temp):
        return self.theme.k * (LEFT + (temp - TEMP_MIN) * (W - LEFT - RIGHT) / (TEMP_MAX - TEMP_MIN))

    def _y(self, rpm):
        return self.theme.k * (H - BOTTOM - (rpm - Y0) * (H - TOP - BOTTOM) / (Y1 - Y0))

    def value(self, x, y):
        x, y = x / self.theme.k, y / self.theme.k
        temp = TEMP_MIN + (x - LEFT) * (TEMP_MAX - TEMP_MIN) / (W - LEFT - RIGHT)
        rpm = Y0 + (H - BOTTOM - y) * (Y1 - Y0) / (H - TOP - BOTTOM)
        return round(temp), round(rpm / 100) * 100

    def _hit(self, event):
        near = self.theme.px(12)
        for i, (t, r) in enumerate(self.points):
            if abs(self._x(t) - event.x) <= near and abs(self._y(r) - event.y) <= near:
                return i
        return None

    def _press(self, event):
        self._typed()
        self.canvas.focus_set()
        i = self._hit(event)
        self.drag = i is not None
        if self.drag:
            self.sel = i
            self.refresh()

    def _drag(self, event):
        if self.drag:
            self.move(*self.value(event.x, event.y))

    def _release(self, _event):
        self.drag = False

    def _double(self, event):
        self._typed()
        if self._hit(event) is None:
            self.add(*self.value(event.x, event.y))

    def _right(self, event):
        self._typed()
        i = self._hit(event)
        if i is not None:
            self.sel = i
            self.remove()

    # -- drawing -----------------------------------------------------------------------------------
    def _fields(self):
        t, r = self.points[self.sel]
        self.which.configure(text="Point %d of %d" % (self.sel + 1, len(self.points)))
        if self.shown != (self.sel, t, r):  # another change must not wipe what is being typed
            self.shown, self._filling = (self.sel, t, r), True
            self.temp.set("%d" % t)
            self.rpm.set("%d" % r)
            self._filling = False

    def refresh(self):
        """After any change of the draft or of the selection."""
        self._fields()
        self.note.set(self.hint)
        for name, button in self.presets.items():
            chosen = [list(p) for p in PRESETS[name]] == self.points
            button.configure(style="Selected.TButton" if chosen else "TButton")
        self.draw()

    def draw(self):
        c, t, px = self.canvas, self.theme, self.theme.px
        col = t.c
        c.delete("all")
        left, right = self._x(TEMP_MIN), self._x(TEMP_MAX)
        top, bottom = t.k * TOP, t.k * (H - BOTTOM)
        enabled = self.app.enabled.get()

        def limit(key):
            value = self.app.draft.value(key)
            return value if value is not None and TEMP_MIN < value <= TEMP_MAX else getattr(self.app.cfg.policy, key)

        hard = limit("hard_c")
        if not enabled:  # two steps: full speed starts at their threshold
            hard = min(hard, limit("on_c"))
        first, last = self.points[0], self.points[-1]

        bios = self._x(max(TEMP_MIN, first[0] - FIRST_POINT_GAP_C))
        c.create_rectangle(left, top, bios, bottom, fill=col["bios_fill"], outline="")
        c.create_text((left + bios) / 2, bottom - px(12), text="BIOS", fill=col["muted"], font=t.bold)
        for rpm in range(2000, 6001, 1000):
            c.create_line(left, self._y(rpm), right, self._y(rpm), fill=col["grid"])
            c.create_text(left - px(8), self._y(rpm), text=str(rpm), anchor="e", fill=col["muted"], font=t.mono)

        hx = self._x(hard)
        c.create_rectangle(hx, top, right, bottom, fill=col["hot_fill"], outline="")
        step, height = px(9), bottom - top
        offset = -height
        while offset < right - hx:  # 45 degree hatching, clipped to the zone
            x0, x1 = max(hx, hx + offset), min(right, hx + offset + height)
            if x1 > x0:
                c.create_line(x0, bottom - (x0 - hx - offset), x1, bottom - (x1 - hx - offset), fill=col["heat"])
            offset += step
        c.create_line(hx, top, hx, bottom, fill=col["heat"], width=px(2))

        c.create_line(left, bottom, right, bottom, fill=col["muted"])
        taken = []
        for temp in [hard, TEMP_MAX, TEMP_MIN] + [p[0] for p in self.points] + [40]:
            x = self._x(temp)
            if all(abs(x - other) >= px(30) for other in taken):
                taken.append(x)
                c.create_line(x, bottom, x, bottom + px(4), fill=col["muted"])
                c.create_text(x, bottom + px(14), text="%g°" % temp, fill=col["muted"], font=t.mono)

        colour = col["curve"] if enabled else col["muted"]
        dash = () if enabled else (6, 4)
        line = [(a, b) for a, b in self.points if a < hard]
        flat = []
        if line:
            end = self._y(self._rpm_at(hard))
            flat = [v for a, b in line for v in (self._x(a), self._y(b))] + [hx, end]
            c.create_line(*flat, fill=colour, width=px(3), dash=dash)
            c.create_line(hx, end, hx, self._y(MAX_Y), right, self._y(MAX_Y), fill=col["heat"], width=px(3))
        else:
            c.create_line(hx, self._y(MAX_Y), right, self._y(MAX_Y), fill=col["heat"], width=px(3))
        c.create_text((hx + right) / 2, self._y(MAX_Y) + px(10), text="MAX", fill=col["heat_ink"], font=t.bold)
        curve_line = list(zip(flat[::2], flat[1::2]))
        c.create_line(self._x(first[0]), self._y(first[1]), self._x(first[0]), bottom, fill=colour, dash=(2, 4))
        floor_t, floor_r = FLOOR[-1]  # where the lowest allowed speed is reached
        fx, fy = self._x(floor_t), self._y(floor_r) + px(1)
        c.create_polygon(fx, fy, fx - px(6), fy + px(9), fx + px(6), fy + px(9), fill=col["muted"], outline="")
        now_box = marker = None

        live = self.app.live if self.app.live_kind == "ok" else {}
        if live.get("temp") is not None:
            temp = min(max(live["temp"], TEMP_MIN), TEMP_MAX)
            x = self._x(temp)
            c.create_line(x, top, x, bottom, fill=col["muted"], dash=(4, 4))
            now_box = c.bbox(c.create_text(min(x, hx) - px(4), top - px(1), text="now %.0f°" % live["temp"],
                                           anchor="ne", fill=col["ink"], font=t.bold, tags="now"))
            rpm = live.get("target") if live.get("state") == "curve" else None
            rpm = rpm if rpm is not None else (max(live["fans"]) if live.get("fans") else None)
            if rpm is not None:
                y, r = self._y(min(max(rpm, Y0), Y1)), px(6)
                c.create_polygon(x, y - r, x + r, y, x, y + r, x - r, y, fill=col["ink"], outline="")
                marker = (x, y)

        # bottom right: no curve may run this low at these temperatures
        self._on_field(c.create_text(min(hx, right) - px(8), self._y(1650), anchor="e", fill=col["muted"], font=t.small,
                                     text="at %d°: %d RPM or more" % (floor_t, floor_r)))
        if not enabled:
            self._on_field(c.create_text(left + px(8), top + px(4), anchor="nw", fill=col["ink"], font=t.bold,
                                         text="Curve is off.\nFull speed from %g °C." % hard))

        for i, (a, b) in enumerate(self.points):
            x, y, r = self._x(a), self._y(b), px(6)
            c.create_oval(x - r, y - r, x + r, y + r, fill=col["field"], outline=colour, width=px(3))
            if i == self.sel:
                s = px(11)
                focused = c.focus_displayof() is c
                c.create_rectangle(x - s, y - s, x + s, y + s, outline=col["ink"], dash=(3, 2),
                                   width=px(2) if focused else 1)
                self._on_field(self._point_label(i, hx, curve_line, now_box, marker))

    def _point_label(self, i, hx, curve_line, now_box, marker):
        """The selected point's numbers, at the first place that covers neither "now", the curve, a point nor the
        emergency zone and its line. Above-left comes first: a rising curve does not run through it."""
        c, t, px = self.canvas, self.theme, self.theme.px
        a, b = self.points[i]
        x, y = self._x(a), self._y(b)
        left, right = self._x(TEMP_MIN), self._x(TEMP_MAX)
        limit = hx - px(6) if x < hx else right - px(2)
        label = c.create_text(0, 0, anchor="w", text="%d °C · %d RPM" % (a, b), fill=t.c["ink"], font=t.mono_small,
                              tags="label")
        x0, y0, x1, y1 = c.bbox(label)
        wide, high = x1 - x0, y1 - y0

        along = []  # the curve, the other points and the marker, as spots to keep clear of
        for (ax, ay), (bx, by) in zip(curve_line, curve_line[1:]):
            steps = int(max(abs(bx - ax), abs(by - ay)) // px(3)) + 1
            along += [(ax + (bx - ax) * n / steps, ay + (by - ay) * n / steps, px(3)) for n in range(steps + 1)]
        along += [(self._x(p), self._y(r), px(12 if j == i else 8)) for j, (p, r) in enumerate(self.points)]
        if marker:
            along.append((marker[0], marker[1], px(7)))

        def free(lx, ly):
            box = (lx, ly - high / 2, lx + wide, ly + high / 2)
            if box[0] < left + px(4) or box[2] > limit or box[1] < 0 or box[3] > self._y(Y0) - px(2):
                return False
            if now_box and (box[0] < now_box[2] + px(2) and box[2] > now_box[0] - px(2)
                            and box[1] < now_box[3] + px(2) and box[3] > now_box[1] - px(2)):
                return False
            return not any(box[0] - r < px_ < box[2] + r and box[1] - r < py_ < box[3] + r for px_, py_, r in along)

        ends = [x + px(12), x - px(16)]  # where the right edge may be
        if now_box:
            ends.append(now_box[0] - px(6))
        spots = [(min(end, limit) - wide, y + px(dy)) for dy in (-22, -16) for end in ends]
        spots += [(min(x - px(12), limit - wide), y + px(dy)) for dy in (22, 32, 42, 54, 68)]
        spots += [(min(end, limit) - wide, y + px(dy)) for dy in (0, -34, 16) for end in ends]
        spot = next((s for s in spots if free(*s)), None)
        if spot is None:  # nowhere is clear: above the point, short of the zone
            spot = (max(left + px(4), min(x + px(12), limit) - wide), y - px(22))
        c.coords(label, *spot)
        return label

    def _on_field(self, item):
        """A plain patch behind a text, so that lines under it do not strike it through."""
        back = self.canvas.create_rectangle(self.canvas.bbox(item), fill=self.theme.c["field"], outline="")
        self.canvas.tag_lower(back, item)

    def _rpm_at(self, temp):
        points = self.points
        if temp <= points[0][0]:
            return points[0][1]
        for (t1, r1), (t2, r2) in zip(points, points[1:]):
            if temp <= t2:
                return r1 + (r2 - r1) * (temp - t1) / (t2 - t1)
        return points[-1][1]
