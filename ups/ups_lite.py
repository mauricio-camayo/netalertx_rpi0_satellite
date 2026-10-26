#!/usr/bin/env python3
"""
UPS-Lite (XiaoJ) battery reader for the Pi Zero W satellite.

Two board revisions use different fuel gauges on I2C bus 1; whichever answers
is used:
  - v1.2: MAX17040 at 0x36 - VCELL reg 0x02 (12-bit, 1.25 mV/LSB, left-aligned
    by 4 bits), SOC reg 0x04 (high byte = %, low byte = 1/256 %).
  - v1.3: CW2015 at 0x62 - VCELL reg 0x02 (14-bit, 305 uV/LSB), SOC reg 0x04
    (integer %), reg 0x05 (1/256 %).
USB power is inferred from the cell voltage (see LIPO_OCV below), not GPIO4.

Run directly to print one reading:  python3 ups_lite.py
"""

I2C_BUS = 1

# Charging is inferred from voltage, NOT GPIO4: on the v1.2 board GPIO4 is not
# wired to plug detection (the pin just follows whatever pull is set - 0 with
# pull-down, 1 with pull-up - with the charge LED on), and
# a floating pin reading 1 would silently disable the safe shutdown.
# (percent, resting volts) for a single LiPo cell
LIPO_OCV = [(0, 3.30), (10, 3.60), (20, 3.70), (40, 3.80), (60, 3.90), (80, 4.03), (100, 4.20)]
CHARGE_MARGIN_V = 0.10  # measured on a v1.2: 76% -> 4.05 V on battery, 4.18-4.21 V on USB
FULL_PERCENT = 97

GAUGES = {
    0x36: "MAX17040",
    0x62: "CW2015",
}


def _read_be16(bus, addr, reg):
    """Read a big-endian 16-bit register (SMBus words are little-endian)."""
    raw = bus.read_word_data(addr, reg)
    return ((raw & 0xFF) << 8) | (raw >> 8)


def _read_gauge(bus, addr):
    """Return (percent, volts) from the fuel gauge at addr."""
    vcell = _read_be16(bus, addr, 0x02)
    soc = _read_be16(bus, addr, 0x04)
    if GAUGES[addr] == "MAX17040":
        volts = (vcell >> 4) * 1.25 / 1000
    else:  # CW2015
        volts = (vcell & 0x3FFF) * 305 / 1_000_000
    percent = (soc >> 8) + (soc & 0xFF) / 256
    return min(percent, 100.0), volts


def _resting_volts(percent):
    """Typical LiPo open-circuit voltage at a given state of charge."""
    for (p0, v0), (p1, v1) in zip(LIPO_OCV, LIPO_OCV[1:]):
        if percent <= p1:
            return v0 + (v1 - v0) * (max(percent, p0) - p0) / (p1 - p0)
    return LIPO_OCV[-1][1]


def _is_charging(percent, volts):
    """Infer USB power from the cell voltage: the charger holds it well above
    its resting voltage for that charge level, while running on battery the
    Pi's load pulls it slightly below. Near full the two converge, so above
    FULL_PERCENT it reports False (the % alone says enough there)."""
    if percent >= FULL_PERCENT:
        return False
    return volts - _resting_volts(percent) >= CHARGE_MARGIN_V


def read_battery():
    """One battery reading as {'percent', 'volts', 'charging', 'gauge'}, or None
    when no UPS-Lite gauge answers on I2C (UPS not fitted / I2C disabled)."""
    try:
        from smbus2 import SMBus
    except ImportError:
        return None
    try:
        with SMBus(I2C_BUS) as bus:
            for addr, name in GAUGES.items():
                try:
                    percent, volts = _read_gauge(bus, addr)
                except OSError:
                    continue  # nothing at this address
                return {"percent": percent, "volts": volts,
                        "charging": _is_charging(percent, volts), "gauge": name}
    except OSError:
        return None  # /dev/i2c-1 missing
    return None


if __name__ == "__main__":
    print(read_battery())
