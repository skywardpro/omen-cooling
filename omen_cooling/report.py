"""Log analysis: `python -m omen_cooling --config config.json report [--days N] [--events]`.

Reads every logs/omen-*.csv and prints, per day, how hot it got and how long the fans ran at full speed,
and lists the **gaps** in the log. A gap is a stretch with no rows: the program was stopped, the machine was
off or asleep, or power was cut. With --events (Windows) each gap is matched with the System events that
explain it: Kernel-Power 41 / EventLog 6008 (unexpected shutdown), 1074 (planned shutdown or restart).
"""

import csv
import datetime as dt
import glob
import json
import os
import re
import subprocess
from typing import Dict, List, Optional, Tuple

from . import paths

Row = Tuple[dt.datetime, Dict[str, str]]
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MAIN_SENSORS = ["cpu.cpu_package", "cpu.core_max", "gpunvidia.gpu_core", "gpunvidia.gpu_hot_spot"]
# The `error` column also carries warnings (controller.py); only these mean that control itself had a problem.
ERRORS = ("read: ", "set: ", "sensor missing: cpu.")
LONG_GAP_S = 300.0  # longer gaps are listed one by one, shorter ones counted


def read_rows(log_dir: str, since: Optional[dt.datetime] = None) -> List[Row]:
    rows: List[Row] = []
    for path in sorted(glob.glob(os.path.join(log_dir, "omen-*.csv"))):
        with open(path, newline="", encoding="utf-8", errors="replace") as f:  # a power cut can leave any bytes
            try:
                for rec in csv.DictReader(f):
                    try:
                        t = dt.datetime.strptime(rec["time"], TIME_FORMAT)
                    except (KeyError, TypeError, ValueError):
                        continue  # a half-written line after a power cut
                    if since is None or t >= since:
                        rows.append((t, rec))
            except csv.Error:
                pass  # damaged beyond reading: the rows before the damage count
    rows.sort(key=lambda r: r[0])
    return rows


def find_gaps(rows: List[Row], min_gap_s: Optional[float] = None) -> List[Tuple[Row, Row]]:
    """Pairs (last row before, first row after) where the time between rows exceeds min_gap_s; by default
    30 s or three times the usual distance between rows, whichever is more."""
    pairs = list(zip(rows, rows[1:]))
    distances = [(b[0] - a[0]).total_seconds() for a, b in pairs]
    if min_gap_s is None:
        min_gap_s = max(30.0, 3 * sorted(distances)[len(distances) // 2]) if distances else 30.0
    return [pair for pair, distance in zip(pairs, distances) if distance > min_gap_s]


def exit_lines(output: List[str], last_row: dt.datetime, next_row: dt.datetime) -> List[str]:
    """What the program printed when it ended during a gap. The output file has only a time of day, so a line
    is taken only from the end of the run that was going at `last_row`, and only if the next run began inside
    the gap. Otherwise it is not certain when it happened, and nothing is returned."""
    runs: List[Tuple[Optional[dt.datetime], List[str]]] = []
    for line in (raw.rstrip() for raw in output):
        start = re.match(r"--- start (\S+) ---$", line)
        if start:
            try:
                runs.append((dt.datetime.fromisoformat(start.group(1)), []))
            except ValueError:
                runs.append((None, []))
        elif runs:
            if re.match(r"\d\d:\d\d:\d\d |running:", line):
                runs[-1][1].clear()  # the program went on after what came before
            elif line.startswith("error:") or "fan AUTO (exit)" in line:
                runs[-1][1].append(line)
    for (start, tail), (following, _) in zip(runs, runs[1:]):
        if start and following and start <= last_row < following <= next_row:
            return tail[-4:]
    return []


def _num(rec: Dict[str, str], key: str) -> Optional[float]:
    try:
        return float(rec[key])
    except (KeyError, ValueError, TypeError):
        return None


def day_stats(rows: List[Row]) -> List[dict]:
    days: Dict[str, List[Row]] = {}
    for r in rows:
        days.setdefault(r[0].strftime("%Y-%m-%d"), []).append(r)
    out = []
    for day, items in sorted(days.items()):
        control = [v for v in (_num(r[1], "control_c") for r in items) if v is not None]
        stats = {"day": day, "samples": len(items),
                 "first": items[0][0].strftime("%H:%M"), "last": items[-1][0].strftime("%H:%M"),
                 "max_share": sum(1 for r in items if r[1].get("applied") == "max") / len(items),
                 "errors": sum(1 for r in items if (r[1].get("error") or "").startswith(ERRORS)),
                 "control": (min(control), sum(control) / len(control), max(control)) if control else None,
                 "peaks": {}}
        for key in MAIN_SENSORS:
            vals = [(v, r[0]) for r in items for v in [_num(r[1], key)] if v is not None]
            if vals:
                peak = max(vals, key=lambda x: x[0])
                stats["peaks"][key] = (peak[0], peak[1].strftime("%H:%M:%S"))
        out.append(stats)
    return out


def windows_events(since: dt.datetime) -> List[dict]:
    """System events that explain a gap. Empty list when not on Windows or PowerShell fails.

    Only time and number are asked for: the message is in the language of Windows and in no certain encoding."""
    ps = ("$s=[datetime]'%s'; Get-WinEvent -FilterHashtable @{LogName='System';Id=41,6008,1074,1076;StartTime=$s} "
          "-ErrorAction SilentlyContinue | Select-Object @{n='t';e={$_.TimeCreated.ToString('s')}},Id "
          "| ConvertTo-Json -Compress" % since.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        out = subprocess.run([paths.system32("WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile",
                              "-Command", ps], capture_output=True, text=True, errors="replace",
                             cwd=paths.system32(), timeout=60).stdout.strip()
        data = json.loads(out) if out else []
        if isinstance(data, dict):
            data = [data]
        return [{"time": dt.datetime.fromisoformat(d["t"]), "id": d["Id"]} for d in data]
    except Exception:  # the report is still useful without the events
        return []


EVENT_NAMES = {41: "UNEXPECTED SHUTDOWN (Kernel-Power 41)", 6008: "UNEXPECTED SHUTDOWN (EventLog 6008)",
               1074: "planned shutdown/restart (1074)", 1076: "shutdown reason entered by user (1076)"}


def _fmt(rec: Dict[str, str]) -> str:
    parts = ["control=%s" % (rec.get("control_c") or "n/a"), "state=%s" % rec.get("state", "?"),
             "applied=%s" % (rec.get("applied") or "?")]
    for label, key in (("cpu", "cpu.cpu_package"), ("gpu", "gpunvidia.gpu_core"),
                       ("cpuW", "power.cpu.cpu_package"), ("gpuW", "power.gpunvidia.gpu_package"),
                       ("cpu%", "load.cpu.cpu_total"), ("gpu%", "load.gpunvidia.gpu_core"),
                       ("freeMB", "mem.available_mb"), ("commitMB", "mem.commit_mb")):
        if rec.get(key):
            parts.append("%s=%s" % (label, rec[key]))
    return "  ".join(parts)


def render(rows: List[Row], events: Optional[List[dict]] = None, now: Optional[dt.datetime] = None,
           output: Optional[List[str]] = None) -> str:
    if not rows:
        return "No log rows found."
    now = now or dt.datetime.now()
    lines = ["Log: %s -> %s, %d samples" % (rows[0][0].strftime(TIME_FORMAT), rows[-1][0].strftime(TIME_FORMAT), len(rows)), ""]
    lines.append("Per day (control temperature min / avg / max; share of samples at full speed):")
    for s in day_stats(rows):
        c = "n/a" if s["control"] is None else "%.0f / %.0f / %.0f C" % s["control"]
        peaks = ", ".join("%s %.0f C at %s" % (k, v[0], v[1]) for k, v in s["peaks"].items())
        lines.append("  %s  %s-%s  %5d samples  control %s  full speed %.0f%%  errors %d" % (
            s["day"], s["first"], s["last"], s["samples"], c, s["max_share"] * 100, s["errors"]))
        if peaks:
            lines.append("      peaks: " + peaks)
    age = (now - rows[-1][0]).total_seconds()
    lines += ["", "Last row is %s old%s" % (("%d s" % age) if age < 120 else ("%.0f min" % (age / 60)),
                                           "" if age < 120 else "  <- the program is not logging now")]

    gaps, slow = [], {}
    for a, b in find_gaps(rows):
        if (b[0] - a[0]).total_seconds() > LONG_GAP_S:
            gaps.append((a, b))
        else:
            day = a[0].strftime("%Y-%m-%d")
            slow[day] = slow.get(day, 0) + 1
    if slow:
        lines += ["", "Slow samples (pauses of up to 5 minutes), per day:"]
        lines += ["  %s  %d" % item for item in sorted(slow.items())]
    lines += ["", "Gaps in the log (no rows for more than 5 minutes): %d" % len(gaps)]
    for (a, b) in gaps:
        a_t, b_t = a[0], b[0]
        lines.append("  %s -> %s  (%s)" % (a_t.strftime(TIME_FORMAT), b_t.strftime(TIME_FORMAT), str(b_t - a_t).split(".")[0]))
        lines.append("      last row before:  " + _fmt(a[1]))
        lines.append("      first row after:  " + _fmt(b[1]))
        lines += ["      program output:   " + line[:300] for line in exit_lines(output or [], a_t, b_t)]
        if events is not None:
            near = [e for e in events if a_t - dt.timedelta(minutes=2) <= e["time"] <= b_t + dt.timedelta(minutes=2)]
            for e in sorted(near, key=lambda e: e["time"]):
                lines.append("      event %s  %s" % (e["time"].strftime("%H:%M:%S"), EVENT_NAMES.get(e["id"], str(e["id"]))))
            if not near:
                lines.append("      no shutdown event nearby: the program was probably stopped or the machine slept")
    if events is None:
        lines.append("  (add --events to match gaps with Windows shutdown events)")
    return "\n".join(lines)


def run(log_dir: str, days: int, with_events: bool) -> str:
    since = dt.datetime.now() - dt.timedelta(days=days) if days > 0 else None
    rows = read_rows(log_dir, since)
    events = windows_events(since or rows[0][0]) if with_events and rows else None
    try:
        with open(os.path.join(log_dir, "omen-cooling.out.txt"), encoding="utf-8", errors="replace") as f:
            output = f.readlines()
    except OSError:
        output = []
    return render(rows, events, output=output)
