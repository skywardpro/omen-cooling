import csv
import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from omen_cooling import report

T0 = dt.datetime(2026, 1, 1, 2, 0, 0)


def write_log(directory, rows):
    """rows: (offset seconds, control_c, state, applied, cpu temp)."""
    path = os.path.join(directory, "omen-2026-01-01.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "control_c", "state", "applied", "error", "cpu.cpu_package"])
        for off, c, state, applied, cpu in rows:
            w.writerow([(T0 + dt.timedelta(seconds=off)).strftime(report.TIME_FORMAT), c, state, applied, "", cpu])
    return path


class ReportTest(unittest.TestCase):
    def test_gaps_stats_and_events(self):
        with tempfile.TemporaryDirectory() as d:
            write_log(d, [(0, 60, "auto", "auto", 60), (5, 90, "max", "max", 90), (10, 91, "max", "max", 91),
                          (1000, 50, "auto", "auto", 50), (1005, 50, "auto", "auto", 50)])
            rows = report.read_rows(d)
            gaps = report.find_gaps(rows)
            self.assertEqual(len(gaps), 1)
            self.assertEqual((gaps[0][0][0], gaps[0][1][0]), (T0 + dt.timedelta(seconds=10), T0 + dt.timedelta(seconds=1000)))
            stats = report.day_stats(rows)[0]
            self.assertEqual(stats["samples"], 5)
            self.assertAlmostEqual(stats["max_share"], 0.4)
            self.assertEqual(stats["peaks"]["cpu.cpu_package"], (91.0, "02:00:10"))
            event = {"time": T0 + dt.timedelta(seconds=990), "id": 41, "text": "x"}
            text = report.render(rows, [event], now=T0 + dt.timedelta(seconds=1010))
            self.assertIn("UNEXPECTED SHUTDOWN (Kernel-Power 41)", text)
            self.assertIn("control=91  state=max", text)          # the last row before the gap is shown
            self.assertNotIn("not logging now", text)

    def test_half_written_last_line_is_ignored_and_stale_log_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_log(d, [(0, 60, "auto", "auto", 60), (5, 61, "auto", "auto", 61)])
            with open(path, "a", encoding="utf-8") as f:
                f.write("2026-01-01 02:0")                         # cut off mid-line by a power loss
            rows = report.read_rows(d)
            self.assertEqual(len(rows), 2)
            self.assertIn("not logging now", report.render(rows, now=T0 + dt.timedelta(hours=3)))

    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(report.run(d, 7, False), "No log rows found.")


def rows_at(*offsets, error=""):
    return [(T0 + dt.timedelta(seconds=o), {"applied": "auto", "error": error}) for o in offsets]


class GapTest(unittest.TestCase):
    def test_slow_sampling_has_no_gaps(self):
        self.assertEqual(report.find_gaps(rows_at(*range(0, 600, 30))), [])

    def test_a_pause_must_be_three_times_the_usual_distance(self):
        self.assertEqual(report.find_gaps(rows_at(0, 20, 40, 60, 110, 130)), [])
        self.assertEqual(len(report.find_gaps(rows_at(0, 20, 40, 60, 130, 150))), 1)

    def test_a_short_pause_is_counted_and_not_listed(self):
        text = report.render(rows_at(0, 5, 10, 100, 105), now=T0 + dt.timedelta(seconds=110))
        self.assertIn("more than 5 minutes): 0", text)
        self.assertIn("2026-01-01  1", text)
        self.assertNotIn("last row before", text)

    def test_warnings_are_not_counted_as_errors(self):
        for text, errors in (("sensor missing: gpunvidia.gpu_core", 0), ("log: disk full", 0), ("untested model", 0),
                             ("read: no answer", 1), ("set: refused", 1), ("sensor missing: cpu.cpu_package", 1)):
            self.assertEqual(report.day_stats(rows_at(0, error=text))[0]["errors"], errors, text)

    def test_the_end_of_a_run_is_shown_only_when_it_is_certain(self):
        output = ["--- start 2026-01-01T01:00:00 ---", "error: an earlier one", "02:00:01 fan MAX (x, temp=90)",
                  "fan AUTO (exit)", "error: [Errno 28] No space left on device",
                  "--- start 2026-01-01T02:20:00 ---", "running: on>=75", "fan AUTO (exit)"]
        rows = rows_at(0, 5, 1300, 1305)
        text = report.render(rows, now=T0 + dt.timedelta(seconds=1310), output=output)
        self.assertEqual(text.count("program output:"), 2)
        self.assertIn("No space left", text)
        self.assertNotIn("an earlier one", text)
        at = lambda s: T0 + dt.timedelta(seconds=s)
        self.assertEqual(report.exit_lines(output, at(5), at(600)), [])     # the next run began after the gap
        self.assertEqual(report.exit_lines(output[:5], at(5), at(1300)), [])  # the run may still be going

    def test_damaged_bytes_do_not_stop_the_report(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_log(d, [(0, 60, "auto", "auto", 60)])
            with open(path, "ab") as f:
                f.write(b"\x81\xff garbage\r\n")
            self.assertEqual(len(report.read_rows(d)), 1)
            self.assertIn("1 samples", report.run(d, 0, False))


class EventTest(unittest.TestCase):
    def events(self, output):
        real, calls = subprocess.run, []

        def run(args, **kwargs):
            calls.append((args, kwargs))
            kwargs.pop("cwd")
            return real([sys.executable, "-c", "import sys; sys.stdout.buffer.write(%r)" % output], **kwargs)

        with mock.patch.object(report.paths, "system32", lambda *p: "/".join(("sys",) + p)), \
                mock.patch.object(report.subprocess, "run", run):
            found = report.windows_events(T0)
        return found, calls[0][0]

    def test_bytes_of_no_known_encoding(self):
        found, args = self.events(b'{"t":"2026-01-01T02:00:00","Id":41,"x":"\x81"}')
        self.assertEqual(found, [{"time": T0, "id": 41}])
        self.assertEqual(args[0], "sys/WindowsPowerShell/v1.0/powershell.exe")
        self.assertNotIn("Message", args[-1])

    def test_any_failure_gives_no_events(self):
        for output in (b"\x81", b"[1]", b'{"t":"never","Id":1}'):
            self.assertEqual(self.events(output)[0], [], output)


if __name__ == "__main__":
    unittest.main()
