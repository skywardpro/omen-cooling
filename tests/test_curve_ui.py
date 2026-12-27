import json
import os
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

from omen_cooling import config as config_mod, settings_ui, ui_model as model


OWN = [[50, 3100], [60, 3900], [70, 4900], [80, 6000]]  # a curve that is no preset


class WindowCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("no display: %s" % exc)
        self.root.withdraw()
        self.addCleanup(self.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = os.path.join(folder.name, "logs")
        os.makedirs(self.logs)
        self.path = os.path.join(folder.name, "settings", "config.json")
        os.makedirs(os.path.dirname(self.path))
        self.live()
        self.app = None

    def live(self, **extra):
        with open(os.path.join(self.logs, "live.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"time": time.time(), "temp": 61.0, "state": "auto", "fans": []}, **extra), f)

    def open(self):
        with mock.patch.object(settings_ui.paths, "LOG_DIR", self.logs):
            self.app = settings_ui.App(self.root, self.path, "curve", theme="light", scale=1.0)
        return self.app

    def write(self, content, path=None):
        if not isinstance(content, str):
            content = json.dumps(content)
        with open(path or self.path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return content.encode()

    def on_disk(self, path=None):
        with open(path or self.path, "rb") as f:
            return f.read()

    def destroy(self):
        try:
            if self.app:
                self.root.after_cancel(self.app._after)
            self.root.destroy()
        except tk.TclError:
            pass  # closed by the test



class WindowTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.open()

    def test_reads_the_live_file_from_the_log_folder_of_the_program(self):
        self.assertEqual(self.app.live["temp"], 61.0)

    def test_an_invalid_field_is_said_under_the_field_and_nothing_is_written(self):
        self.app.draft.fields["on_c"] = "abc"
        self.app.changed()
        self.assertFalse(self.app.save())
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.app.settings.errors["on_c"].winfo_manager(), "pack")
        self.assertEqual(str(self.app.settings.entries["on_c"].cget("style")), "Err.TEntry")

    def test_revert_and_save(self):
        self.app.curve.preset("Cool")
        self.assertTrue(self.app.draft.dirty)
        self.app.revert()
        self.assertFalse(self.app.draft.dirty)
        self.app.curve.preset("Cool")
        self.assertTrue(self.app.save())
        self.assertEqual([list(p) for p in config_mod.load(self.path).curve.points], self.app.draft.points)

    def test_closing_with_changes_asks_and_cancel_keeps_the_window(self):
        self.app.curve.preset("Quiet")
        with mock.patch.object(self.app, "ask", return_value="cancel") as ask:
            self.app.close()
        ask.assert_called_once()
        self.assertTrue(self.root.winfo_exists())
        self.assertFalse(os.path.exists(self.path))



class DamagedFileTest(WindowCase):
    def save_keeps(self, content, named):
        original = self.write(content)
        app = self.open()
        self.assertIn(named, app.broken)
        self.assertIn("config.json.bak", app.broken)
        self.assertEqual(str(app.save_button.cget("state") or app.save_button.state()).count("disabled"), 0)
        self.assertTrue(app.save(), app.note)
        self.assertEqual(self.on_disk(self.path + ".bak"), original)
        return config_mod.load(self.path)

    def test_one_bad_value_keeps_the_rest_and_a_copy(self):
        cfg = self.save_keeps({"interval_s": 99, "keep_days": 7, "curve": {"enabled": True, "points": OWN},
                               "policy": {"on_c": 80, "off_c": 70}}, "interval_s")
        self.assertEqual(([list(p) for p in cfg.curve.points], cfg.policy.on_c, cfg.keep_days, cfg.interval_s),
                         (OWN, 80, 7, 5.0))

    def test_an_unknown_key_can_be_repaired(self):
        cfg = self.save_keeps({"sensor": [], "keep_days": 7}, "sensor")
        self.assertEqual(cfg.keep_days, 7)

    def test_a_section_that_is_no_object_can_be_repaired(self):
        self.assertEqual(self.save_keeps({"policy": 5, "keep_days": 7}, "policy").keep_days, 7)

    def test_a_file_that_is_no_json(self):
        original = self.write('{\n "keep_days": 7,,\n}')
        app = self.open()
        self.assertIn("the mistake is in line 2", app.broken)
        self.assertTrue(app.save(), app.note)
        self.assertEqual(self.on_disk(self.path + ".bak"), original)

    def test_an_earlier_copy_is_not_written_over(self):
        self.write("the first original", self.path + ".bak")
        original = self.write({"interval_s": 99})
        app = self.open()
        self.assertIn("config.json.bak2", app.broken)
        self.assertTrue(app.save())
        self.assertEqual(self.on_disk(self.path + ".bak"), b"the first original")
        self.assertEqual(self.on_disk(self.path + ".bak2"), original)

    def test_nothing_is_written_when_the_copy_fails(self):
        original = self.write({"interval_s": 99})
        app = self.open()
        with mock.patch.object(model, "keep_copy", side_effect=PermissionError(13, "Access is denied")):
            self.assertFalse(app.save())
        self.assertIn("cannot be kept", app.note)
        self.assertEqual(self.on_disk(), original)

    def locked(self, times):
        real, left = open, [times]

        def fake(path, *args, **kwargs):
            if path == self.path and left[0] > 0:
                left[0] -= 1
                raise PermissionError(13, "Access is denied")
            return real(path, *args, **kwargs)

        return mock.patch("builtins.open", fake), left

    def test_a_file_locked_for_a_moment_is_read_on_opening(self):
        self.write({"keep_days": 7, "curve": {"points": OWN}})
        patch, _ = self.locked(2)
        with patch:
            app = self.open()
        self.assertEqual((app.broken, app.draft.points), ("", OWN))

    def test_a_file_that_stays_locked_is_never_written(self):
        original = self.write({"keep_days": 7, "curve": {"points": OWN}})
        patch, left = self.locked(10 ** 6)
        with patch:
            app = self.open()
            app.curve.preset("Cool")
            self.assertFalse(app.save())
            left[0] = 0  # free again: the file is not the one the window shows
            with mock.patch.object(app, "ask_changed", return_value="cancel"):
                self.assertFalse(app.save())
        self.assertEqual(self.on_disk(), original)

    def test_a_file_deleted_while_open_keeps_what_the_window_does_not_show(self):
        for follow in (False, True):  # noticed by Save itself, or by the poll before it
            self.write({"keep_days": 7, "tray": False, "allow_untested_model": True})
            app = self.app or self.open()
            app.revert()
            os.remove(self.path)
            if follow:
                app._follow_file()
            self.assertTrue(app.save(), app.note)
            cfg = config_mod.load(self.path)
            self.assertEqual((cfg.keep_days, cfg.tray, cfg.allow_untested_model), (7, False, True), follow)

    def test_a_new_user_can_save_the_defaults(self):
        app = self.open()
        self.assertFalse(app.save_button.instate(["disabled"]))
        self.assertFalse(app.dirty)
        self.assertTrue(app.save())
        self.assertEqual(config_mod.load(self.path), config_mod.Config())


class ChangedFileTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.write({"keep_days": 7})
        self.open()
        self.app.curve.preset("Cool")
        self.theirs = self.write({"keep_days": 9, "curve": {"points": OWN}})

    def save(self, answer):
        with mock.patch.object(self.app, "ask_changed", return_value=answer) as ask:
            done = self.app.save()
        ask.assert_called_once()
        return done

    def test_cancel_writes_nothing(self):
        self.assertFalse(self.save("cancel"))
        self.assertEqual(self.on_disk(), self.theirs)
        self.assertTrue(self.app.dirty)

    def test_load_shows_their_file(self):
        self.assertFalse(self.save("reload"))
        self.assertEqual((self.on_disk(), self.app.draft.points, self.app.dirty), (self.theirs, OWN, False))

    def test_save_over_keeps_their_other_keys(self):
        self.assertTrue(self.save("save"))
        cfg = config_mod.load(self.path)
        self.assertEqual((cfg.keep_days, [list(p) for p in cfg.curve.points]), (9, self.app.draft.points))

    def test_a_window_without_changes_follows_the_file(self):
        self.app.revert()
        self.write({"curve": {"points": [[55, 3000], [85, 6000]]}})
        self.app._follow_file()
        self.assertEqual(len(self.app.draft.points), 2)


class TypingTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.write({"curve": {"points": OWN}})
        self.app = self.open()
        self.app.curve.sel = 1
        self.app.curve.refresh()

    def test_a_typed_number_is_unsaved_and_save_takes_it(self):
        self.app.curve.temp.set("62")
        self.assertTrue(self.app.dirty)
        self.assertFalse(self.app.save_button.instate(["disabled"]))
        self.assertTrue(self.app.save())
        self.assertEqual(config_mod.load(self.path).curve.points[1], (62, 3900))

    def test_close_asks_about_a_typed_number(self):
        self.app.curve.temp.set("62")
        with mock.patch.object(self.app, "ask", return_value="cancel") as ask:
            self.app.close()
        ask.assert_called_once()

    def test_other_actions_keep_it(self):
        self.app.curve.temp.set("62")
        self.app.settings.tick("gpunvidia.gpu_core", False)
        self.assertEqual(self.app.curve.temp.get(), "62")
        self.app.curve.select(1)
        self.assertEqual(self.app.draft.points[1][0], 62)

    def test_no_number_stops_save_and_close(self):
        self.app.curve.temp.set("6x")
        self.app.close()
        self.assertTrue(self.root.winfo_exists())
        self.assertIn("two numbers", self.app.note)
        self.assertEqual(config_mod.load(self.path).curve.points[1], (60, 3900))

    def test_ctrl_s_works_by_the_key_on_any_layout(self):
        self.assertTrue(self.root.bind("<Control-KeyPress>"))
        with mock.patch.object(self.app, "save") as save:
            self.app._control_key(mock.Mock(keycode=83, keysym="Cyrillic_yeru" if sys.platform == "win32" else "s"))
            self.app._control_key(mock.Mock(keycode=65, keysym="a"))
        save.assert_called_once()

    def test_a_field_that_stands_in_the_way_can_be_edited(self):
        self.app.enabled.set(True)
        self.app.changed()
        self.assertTrue(self.app.settings.entries["on_c"].instate(["disabled"]))
        self.app.draft.fields["hard_c"] = "80"
        self.app.changed()
        self.assertFalse(self.app.save())
        self.assertFalse(self.app.settings.entries["on_c"].instate(["disabled"]))

    def test_an_unticked_sensor_stays_listed(self):
        name = "other.sensor"
        self.app.settings.tick(name, True)
        self.app.settings.tick(name, False)
        self.assertIn(name, self.app.settings.ticks)


class ShownWindowTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.write({"curve": {"enabled": True, "points": OWN}})
        self.app = self.open()
        self.root.deiconify()
        self.root.update()

    def test_a_banner_that_arrives_does_not_cut_the_page(self):
        app = self.app
        before, window = app.scroll.winfo_height(), self.root.winfo_height()
        width = self.root.winfo_width()
        if window + 100 > app._screen_room():
            self.skipTest("the screen is too small")
        self.live(error="set: refused", time=time.time() + 1)
        app.read()
        app._update()
        self.root.update()
        self.assertGreaterEqual(app.scroll.winfo_height(), before)
        self.assertEqual((self.root.winfo_width(), app.scrollbar.winfo_ismapped()), (width, 0))
        self.live(time=time.time() + 2)
        app.read()
        app._update()
        self.root.update()
        self.assertEqual(self.root.winfo_height(), window)

    def test_a_message_of_two_lines_does_not_cut_the_page(self):
        app = self.app
        before, window = app.scroll.winfo_height(), self.root.winfo_height()
        if window + 100 > app._screen_room():
            self.skipTest("the screen is too small")
        app._say("Not saved. " + "a long reason " * 8)
        self.root.update()
        self.assertGreater(self.root.winfo_height(), window)
        self.assertGreaterEqual(app.scroll.winfo_height(), before)
        self.assertFalse(app.scrollbar.winfo_ismapped())

    def test_the_header_fits_with_the_longest_values(self):
        app = self.app
        width = self.root.winfo_width()
        for extra in ({"state": "curve", "target": 6000}, {"mode": "max", "state": "max"}, {"blocked": "board"}):
            self.live(**dict({"temp": 100.0, "fans": [6000, 6000], "time": time.time() + 1}, **extra))
            app.read()
            app._update()
            self.root.update()
            self.assertLessEqual(app.head.winfo_reqwidth(), width, extra)

    def test_the_label_of_a_point_keeps_clear(self):
        app, canvas = self.app, self.app.curve.canvas
        for preset in ("Quiet", "Balanced", "Cool"):
            app.curve.preset(preset)
            points = app.draft.points
            for temp in (None, 55, 70, 78, 83, 85, 88, 90, 92, 95, 100):
                app.live_kind = "ok" if temp else "missing"
                app.live = dict(app.live, temp=temp, state="curve", target=6000, fans=[6000], blocked="")
                for i, (t, r) in enumerate(points):
                    app.curve.sel = i
                    app.curve.draw()
                    left, top, right, bottom = canvas.bbox("label")
                    where = (preset, temp, i)
                    self.assertLessEqual(right, app.curve._x(92) - 3, where)
                    now = canvas.bbox("now")
                    if now:
                        self.assertFalse(left < now[2] and right > now[0] and top < now[3] and bottom > now[1], where)
                    for step in range(int(points[0][0]) * 10, 920):
                        x, y = app.curve._x(step / 10), app.curve._y(app.curve._rpm_at(step / 10))
                        self.assertFalse(left < x < right and top < y < bottom, where)

    def test_a_small_window_has_a_scrollbar(self):
        self.root.geometry("%dx360" % self.root.winfo_width())
        self.root.update()
        self.assertGreater(self.app.scrollbar.winfo_width(), 5)

    def test_tab_goes_from_the_top(self):
        order, widget = [], self.root
        for _ in range(60):
            widget = widget.tk_focusNext()
            if widget is None or str(widget) in [str(w) for w in order]:
                break
            order.append(widget)
        texts = [str(w.cget("text")) for w in order if "text" in w.keys()]
        wanted = ["Fan curve", "Settings", "Control the fans with this curve", "Quiet", "Balanced", "Cool",
                  "Add", "Remove", "Close"]
        self.assertEqual([t for t in texts if t in wanted], wanted)


if __name__ == "__main__":
    unittest.main()
