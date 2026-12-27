import sys
import unittest
from unittest import mock

from omen_cooling.backends.base import BackendError


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class MemoryLogTest(unittest.TestCase):
    def test_memory_is_logged_when_the_helper_does_not_answer(self):
        from omen_cooling.backends.windows import WindowsBackend
        backend = WindowsBackend()
        with mock.patch.object(backend._sensor_helper, "ask", side_effect=BackendError("no answer")) as ask:
            self.assertRaises(BackendError, backend.read_temps)
            extra = backend.read_extra()
        self.assertEqual(1, ask.call_count)  # extras never ask the helper themselves
        self.assertEqual({"mem.available_mb", "mem.commit_mb", "mem.commit_limit_mb"}, set(extra))
        self.assertGreater(extra["mem.available_mb"], 0)
        self.assertLessEqual(extra["mem.commit_mb"], extra["mem.commit_limit_mb"])


if __name__ == "__main__":
    unittest.main()
