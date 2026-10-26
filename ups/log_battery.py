#!/usr/bin/env python3
"""
Battery runtime measurement, self-contained on the Pi (run from cron every 5 min).

Each run appends one UPS-Lite reading to ~/battery_log.csv and, while running
on battery, rewrites ~/battery_runtime.txt with a summary of the current
on-battery session (start, drop, drain rate, projected full runtime, time
left). When battery_guard.py powers the Pi off, the last summary written is
the measured result; once USB is plugged back in the summary is left as is,
so it is still there after the next boot.

CSV columns: timestamp, percent, volts, charging, load1 (1-min load average).
"""

import csv
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from satellite_i18n import T  # noqa: E402
from ups_lite import read_battery  # noqa: E402

LOG_FILE = os.path.expanduser("~/battery_log.csv")
SUMMARY_FILE = os.path.expanduser("~/battery_runtime.txt")


def append_reading(bat):
    """Append the reading to the CSV; write the header first if the file is new."""
    new_file = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        out = csv.writer(f)
        if new_file:
            out.writerow(["timestamp", "percent", "volts", "charging", "load1"])
        out.writerow([datetime.now().isoformat(timespec="seconds"), f"{bat['percent']:.1f}",
                      f"{bat['volts']:.3f}", int(bat["charging"]), f"{os.getloadavg()[0]:.2f}"])


def battery_session():
    """Rows of the trailing on-battery run in the CSV (contiguous charging=0
    rows at the end), oldest first; empty if the last reading was charging."""
    with open(LOG_FILE, newline="") as f:
        rows = list(csv.DictReader(f))
    session = []
    for row in reversed(rows):
        if row["charging"] != "0":
            break
        session.append(row)
    return list(reversed(session))


def fmt_hours(hours):
    """'3 h 25 min' style duration."""
    total_min = round(hours * 60)
    return f"{total_min // 60} h {total_min % 60:02d} min"


def write_summary(session):
    """Rewrite SUMMARY_FILE from the current on-battery session."""
    first, last = session[0], session[-1]
    t0 = datetime.fromisoformat(first["timestamp"])
    t1 = datetime.fromisoformat(last["timestamp"])
    hours = (t1 - t0).total_seconds() / 3600
    drop = float(first["percent"]) - float(last["percent"])
    loads = [float(r["load1"]) for r in session]

    lines = [
        T["bat_start"].format(when=f"{t0:%Y-%m-%d %H:%M}", percent=first["percent"], volts=first["volts"]),
        T["bat_last"].format(when=f"{t1:%Y-%m-%d %H:%M}", percent=last["percent"], volts=last["volts"]),
        T["bat_time"].format(duration=fmt_hours(hours), reads=len(session), load=sum(loads) / len(loads)),
    ]
    if hours > 0 and drop > 0:
        rate = drop / hours
        lines += [
            T["bat_drain"].format(drop=drop, rate=rate),
            T["bat_runtime"].format(duration=fmt_hours(100 / rate)),
            T["bat_left"].format(duration=fmt_hours(max(0.0, float(last["percent"])) / rate)),
        ]
    else:
        lines.append(T["bat_no_drain"])
    lines.append(T["bat_note"])

    tmp = SUMMARY_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, SUMMARY_FILE)  # never leave a half-written summary if power dies mid-write


def main():
    """Log one reading, then refresh the summary if we are on battery."""
    bat = read_battery()
    if bat is None:
        return
    append_reading(bat)
    session = battery_session()
    if len(session) >= 2:
        write_summary(session)


if __name__ == "__main__":
    main()
