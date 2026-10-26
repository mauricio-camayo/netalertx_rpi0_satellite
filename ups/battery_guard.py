#!/usr/bin/env python3
"""
Safe-shutdown guard for the UPS-Lite: powers the Pi off cleanly before the
battery runs flat, so NetAlertX's SQLite DB and the SD card aren't cut mid-write.

Polls every CHECK_EVERY_S. Shuts down only when running on battery (no USB
power) AND the charge is at/below SHUTDOWN_PERCENT or the cell voltage is
at/below SHUTDOWN_VOLTS, for CONFIRM_READS consecutive reads - so one noisy
reading, or a dip while plugged in, never powers it off.

"On USB power" is the gauge's voltage-based guess (ups_lite._is_charging) OR
a steadily rising cell voltage. The guess alone misses a nearly empty battery
right after the charger is plugged in: the cell hasn't climbed far enough
above its resting voltage yet, and the guard used to power the Pi off on
every boot until it had charged a while. A climb of RISE_V over the last
RISE_READS readings, with no step down beyond RISE_NOISE_V, only happens
while charging (on battery a load drop can add a one-off bump, not a climb).

Runs as root via ups-battery-guard.service (poweroff needs it).
"""

import os
import subprocess
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
from satellite_config import EINK_PYTHON  # noqa: E402
from ups_lite import read_battery  # noqa: E402

EINK_SCRIPT = os.path.join(HERE, "..", "eink", "status_screen.py")
SHUTDOWN_FLAG = "/run/satellite-shutdown"  # stops cron e-ink runs from overwriting the farewell

CHECK_EVERY_S = 60
SHUTDOWN_PERCENT = 10
SHUTDOWN_VOLTS = 3.45   # LiPo is near-empty below this under load, whatever the gauge says
CONFIRM_READS = 2
RISE_READS = 4         # readings in the trend window (3 min at CHECK_EVERY_S)
RISE_V = 0.03          # total climb over the window that means "charging"
RISE_NOISE_V = 0.005   # any single step down beyond this breaks the climb


def log(msg):
    """Print to stdout; systemd forwards it to the journal."""
    print(msg, flush=True)


def voltage_rising(volts):
    """True when the window of readings (oldest first) climbs by RISE_V or
    more with no step down beyond RISE_NOISE_V."""
    if len(volts) < RISE_READS:
        return False
    steps = [b - a for a, b in zip(volts, list(volts)[1:])]
    return volts[-1] - volts[0] >= RISE_V and min(steps) >= -RISE_NOISE_V


def is_critical(bat, rising=False):
    """True if this reading alone would justify shutting down. Anything but a
    clear sign of USB power (the gauge's guess, or a rising voltage) counts as
    on battery - a spurious clean poweroff beats a hard power cut."""
    on_battery = bat["charging"] is not True and not rising
    low = bat["percent"] <= SHUTDOWN_PERCENT or bat["volts"] <= SHUTDOWN_VOLTS
    return on_battery and low


def show_farewell():
    """Leave the final screen on the e-ink (last status, crossed-out battery).
    Best effort: a display failure or hang must never block the poweroff itself."""
    try:
        open(SHUTDOWN_FLAG, "w").close()
        # cwd like the cron job: lgpio creates its .lgd-nfy* pipe in the working dir
        subprocess.run([EINK_PYTHON, EINK_SCRIPT, "--shutdown"], timeout=90, check=False,
                       cwd=os.path.dirname(EINK_SCRIPT))
    except (OSError, subprocess.SubprocessError) as e:
        log(f"farewell screen failed: {e}")


def main():
    """Poll the gauge forever; poweroff after CONFIRM_READS critical reads in
    a row, and never before a full RISE_READS window shows it isn't charging."""
    strikes = 0
    warned_missing = False
    volts = deque(maxlen=RISE_READS)
    was_rising = False
    while True:
        bat = read_battery()
        if bat is None:
            if not warned_missing:
                log("UPS-Lite gauge not found on I2C - guard idle (I2C off or UPS not fitted)")
                warned_missing = True
        else:
            warned_missing = False
            volts.append(bat["volts"])
            rising = voltage_rising(volts)
            if rising != was_rising:
                log(f"cell voltage {'rising - charging' if rising else 'no longer rising'} "
                    f"({' > '.join(f'{v:.3f}' for v in volts)} V)")
                was_rising = rising
            if is_critical(bat, rising):
                strikes += 1
                waiting = " - checking the voltage trend first" if (
                    strikes >= CONFIRM_READS and len(volts) < RISE_READS) else ""
                log(f"battery critical {bat['percent']:.0f}% {bat['volts']:.2f}V on battery "
                    f"({min(strikes, CONFIRM_READS)}/{CONFIRM_READS}{waiting})")
                if strikes >= CONFIRM_READS and len(volts) >= RISE_READS:
                    log("shutting down to protect the SD card")
                    show_farewell()
                    subprocess.run(["systemctl", "poweroff"], timeout=30)
                    return
            elif strikes:
                log(f"battery back above threshold ({bat['percent']:.0f}% {bat['volts']:.2f}V)")
                strikes = 0
        time.sleep(CHECK_EVERY_S)


if __name__ == "__main__":
    main()
