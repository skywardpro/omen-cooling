import sys
import unittest
from unittest import mock


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class FanUnlockTest(unittest.TestCase):
    def test_every_fan_command_is_preceded_by_the_fan_count_query(self):
        """Without query 0x10 the BIOS answers rc=0 and ignores the command (2026-12-24)."""
        from omen_cooling.backends import windows
        for on in (True, False):
            backend = windows.WindowsBackend()
            with mock.patch.object(backend, "_bios", return_value=[2]) as bios:
                backend.set_fan_max(on)
            types = [c.args[0] for c in bios.call_args_list]
            self.assertEqual([windows.T_FAN_COUNT, windows.T_SET_MAX_FAN], types[:2])


if __name__ == "__main__":
    unittest.main()