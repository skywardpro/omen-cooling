import sys
import threading
import unittest
from unittest import mock

from omen_cooling.state import Control, Status


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TrayTest(unittest.TestCase):
    def setUp(self):
        from omen_cooling import tray_windows
        self.t = tray_windows
        self.user32, self.shell32 = mock.Mock(), mock.Mock()
        self.user32.FindWindowW.return_value = 0
        for name, value in (("user32", self.user32), ("shell32", self.shell32), ("make_icon", lambda *a: 1)):
            patcher = mock.patch.object(tray_windows, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tray = tray_windows.WindowsTray(Status(), Control(), threading.Event())

    def test_a_failed_add_is_tried_again(self):
        self.shell32.Shell_NotifyIconW.side_effect = [0, 0, 0, 0, 1, 1]
        self.tray._add_icon()
        for _ in range(3):
            self.tray._refresh()
        asked = [call.args[0] for call in self.shell32.Shell_NotifyIconW.call_args_list]
        add, modify = self.t.NIM_ADD, self.t.NIM_MODIFY
        self.assertEqual(asked, [add, modify, add, modify, add, modify])

    def click(self, *messages):
        with mock.patch.object(self.t.subprocess, "Popen") as popen, \
                mock.patch.object(self.tray, "_menu") as menu:
            for message in messages:
                self.tray._on_message(0, self.t.WM_TRAYICON, 0, message)
        return popen, menu

    def test_a_blocked_machine_says_that_the_fans_are_not_controlled(self):
        status = self.tray.status
        status.state, status.temp = "auto", 96.0
        status.blocked = status.warning = "board 1234 is not tested"
        kind, text, forced, tip = self.tray._view()
        self.assertEqual((kind, text, forced), ("auto", "96", False))
        self.assertIn("Not controlling the fans on this laptop", tip)
        self.assertNotIn("Forced", tip)
        with mock.patch.object(self.t.ctypes, "byref", lambda x: x):
            self.tray._menu()
        items = {call.args[3]: call.args[1] for call in self.user32.AppendMenuW.call_args_list if call.args[3]}
        self.assertIn("Not controlling the fans on this laptop", items)
        for label in ("Program controls", "Full speed now", "Leave to BIOS"):
            self.assertTrue(items[label] & self.t.MF_GRAYED, label)
        self.assertIn("Exit", items)

    def test_the_tooltip_names_state_fans_and_a_forced_mode(self):
        status = self.tray.status
        status.state, status.temp, status.target_rpm, status.fans = "curve", 70.0, 4300, [4300, 4300]
        self.assertEqual(self.tray._view(),
                         ("curve", "70", False, "70 °C · fan curve, target 4300 RPM\nfans 4300 / 4300 RPM"))
        status.mode, status.state = "max", "max"
        kind, _, forced, tip = self.tray._view()
        self.assertEqual((kind, forced), ("max", True))
        self.assertIn("Forced by you: Full speed now", tip)
        status.error = "set: BIOS call failed " * 20
        kind, text, _, tip = self.tray._view()
        self.assertEqual((kind, text), ("error", "!"))
        self.assertIn("The BIOS did not accept a fan command.", tip)
        self.assertLessEqual(len(tip), 127)

    def test_every_state_has_its_own_shape(self):
        kinds = ("auto", "curve", "max", "error", "start")
        for size in (16, 20, 24, 32):
            seen = [self.t.icon_shapes(kind, forced, size) for kind in kinds for forced in (False, True)]
            self.assertEqual(len({repr((area, shapes)) for area, _, shapes in seen}), len(seen), size)
            for _, _, shapes in seen:
                for _, corners in shapes:
                    self.assertTrue(all(0 <= x <= size and 0 <= y <= size for x, y in corners), corners)

    def test_a_small_icon_keeps_the_digits_clear(self):
        for size in (16, 20, 24, 32):
            for kind in ("auto", "curve", "max"):
                area, _, shapes = self.t.icon_shapes(kind, True, size)
                edges = [c for colour, c in shapes if {x for x, _ in c} == {0, size} and {y for _, y in c} != {0, size}
                         and colour == self.t.WHITE]
                self.assertEqual(edges, [], (kind, size))  # no frame
                for left, top, right, bottom in self.t.pixel_text("100", size, area):
                    self.assertTrue(0 <= left < right <= size and 0 <= top < bottom <= size, (kind, size))
            _, _, shapes = self.t.icon_shapes("error", False, size)
            bar, dot = shapes[1][1], shapes[2][1]
            self.assertGreaterEqual(min(y for _, y in dot) - max(y for _, y in bar), 1, size)

    def test_a_forced_full_speed_icon_does_not_move_its_digits(self):
        for size in (16, 20, 24, 32):
            self.assertEqual(self.t.icon_shapes("max", True, size)[0], self.t.icon_shapes("max", False, size)[0])

    def test_left_click_starts_the_window_task_once_and_never_python(self):
        popen, menu = self.click(self.t.WM_LBUTTONUP, 0x0203, self.t.WM_LBUTTONUP)  # a double click
        menu.assert_not_called()
        popen.assert_called_once()
        args = popen.call_args.args[0]
        self.assertTrue(args[0].lower().endswith("system32\\schtasks.exe"), args[0])
        self.assertEqual(args[1:], ["/run", "/tn", "OmenCooling window"])
        self.assertNotIn(sys.executable, args)
        popen.return_value.wait.assert_not_called()

    def test_an_open_window_is_brought_to_the_front(self):
        self.user32.FindWindowW.return_value = 7
        popen, _ = self.click(self.t.WM_LBUTTONUP)
        popen.assert_not_called()
        self.user32.SetForegroundWindow.assert_called_once_with(7)
        self.user32.FindWindowW.assert_called_with("TkTopLevel", "Omen-Cooling")

    def test_right_click_opens_only_the_menu(self):
        popen, menu = self.click(self.t.WM_RBUTTONUP)
        popen.assert_not_called()
        menu.assert_called_once()

    def test_a_failed_start_says_how_to_open_it_by_hand(self):
        self.tray._launcher = mock.Mock(returncode=1, **{"poll.return_value": 1})
        self.tray._nid = self.t.NOTIFYICONDATAW()
        with mock.patch("builtins.print") as out:
            self.tray._refresh()
        self.assertIn("omen-cooling.cmd curve", out.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
