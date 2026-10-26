#!/usr/bin/env python3
"""
Standalone status screen for the NetAlertX WiFi satellite (Pi Zero W).

Talks directly to the Waveshare e-ink driver (2.13" V2 by default). Reads NetAlertX's plugin log files straight from the bare-metal install's
log dir (/tmp/log/plugins, see install-baremetal.sh) instead of querying
the API, so it has zero runtime dependency on NetAlertX being reachable
over the network.

Site-specific values (panel model, Kuma, weather location) come from the
repo's .env through satellite_config.py.

Driver: PyPI `waveshare-epaper` (installed --no-deps; its epdconfig actually
uses gpiozero + spidev from apt, not the RPi.GPIO it declares). It nests the
vendor lib under `epaper/`, so it is loaded via epaper.epaper(model), not
`import waveshare_epd`.
"""

import contextlib
import fcntl
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "ups"))
import satellite_config as cfg  # noqa: E402
from satellite_i18n import T  # noqa: E402
from ups_lite import read_battery  # noqa: E402

EPD_MODEL = cfg.get("EPD_MODEL", "epd2in13_V2")
ROTATE_180 = cfg.get_bool("EPD_ROTATE_180")  # panel mounted upside down

# Optional Uptime Kuma public status page - read-only JSON, no credentials needed.
# Without KUMA_URL/KUMA_SLUG the Kuma row is left out.
KUMA_URL = cfg.get("KUMA_URL").rstrip("/")
KUMA_SLUG = cfg.get("KUMA_SLUG")
KUMA_TIMEOUT_S = 8

# Show the most telling detection first when several fire for the same AP
MOTOR_PRIORITY = ["evil_twin", "security_downgrade", "pwnagotchi_nearby", "pineapple_oui",
                  "absent_baseline_clone", "duplicate_ssid_diff_vendor"]

# Local NetAlertX UI (nginx, from install-baremetal.sh). Generous timeout: a
# busy Zero W (first scans after boot, a heavy plugin run) can take ~10 s to
# answer, and that is slow, not down.
NETALERTX_UI_URL = "http://127.0.0.1:20211/"
NETALERTX_UI_TIMEOUT_S = 15
# Scan/sync older than this counts as "not running" (both run every 5 min)
STALE_AFTER_S = 15 * 60

# Open-Meteo (free, no API key). Location: WEATHER_LAT/WEATHER_LON, or else
# WEATHER_CITY (+ optional WEATHER_COUNTRY, ISO 3166-1 alpha-2) resolved once
# through Open-Meteo's geocoding API and cached. Neither set -> no weather.
# timezone=auto makes "today's" max/min follow the location's own day.
# Fetched at most every WEATHER_REFRESH_S; between fetches the cached JSON is used.
WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
               "&current=temperature_2m,weather_code,is_day"
               "&daily=temperature_2m_max,temperature_2m_min"
               "&timezone=auto&forecast_days=1")
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search?count=1&format=json&"
WEATHER_REFRESH_S = 2 * 3600
WEATHER_MAX_AGE_S = 12 * 3600  # older cache than this is not shown at all
WEATHER_CACHE = os.path.join(HERE, ".weather.json")
GEOCODE_CACHE = os.path.join(HERE, ".geocode.json")
# /proc/stat totals of the previous run: CPU % is the average since then (the
# 5 min between cron runs), so this script's own startup barely shows in it.
CPU_CACHE = os.path.join(HERE, ".cpu.json")
TEMP_UNIT = cfg.get("TEMP_UNIT", "C").upper()  # C or F
ICON_DIR = os.path.join(HERE, "icons")

COL_SPLIT = 102  # x of the vertical divider between weather (left) and checks (right)

# Serializes panel access between the cron run (SATELLITE_USER) and the shutdown
# screen (root). Lives next to the script, not in sticky /tmp, so both users can open it.
PANEL_LOCK = os.path.join(HERE, ".panel.lock")
# Created by battery_guard.py (or the web UI) before poweroff; /run is wiped on boot.
SHUTDOWN_FLAG = "/run/satellite-shutdown"
# Copy of whatever was last pushed to the panel, served by web/satellite_web.py
SCREEN_PNG = os.path.join(HERE, ".screen.png")


@contextlib.contextmanager
def panel_lock():
    """Hold an exclusive flock on PANEL_LOCK while driving the e-ink."""
    fd = os.open(PANEL_LOCK, os.O_RDONLY | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)

LOG_DIR = os.environ.get("NETALERTX_PLUGINS_LOG", "/tmp/log/plugins")
# File names use the plugin's upper-case unique_prefix (server/plugin.py, sync.py)
WIFICANARY_RESULT_FILE = os.path.join(LOG_DIR, "last_result.WIFICANARY.log")
# Rewritten on every SYNC run (even empty), so its mtime = last push to the hub.
# (script.SYNC.log is never created on the bare-metal install.)
SYNC_RESULT_FILE = os.path.join(LOG_DIR, "last_result.SYNC.log")

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_PATH_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def read_wificanary_detections():
    """Parse last_result.WIFICANARY.log (pipe-delimited Plugin_Object rows).

    Column order: primaryId(bssid)|secondaryId(motor)|created|watched1(reason)|
    watched2(security)|watched3(signal)|watched4(oui)|extra(ssid)|foreignKey|
    helpVal1..4 - see plugin_helper.Plugin_Object.write() in NetAlertX core.

    Returns a list of dicts, empty if the file is missing or has no rows
    (both mean "nothing flagged on the last run").
    """
    detections = []
    if not os.path.exists(WIFICANARY_RESULT_FILE):
        return detections

    with open(WIFICANARY_RESULT_FILE, "r") as fp:
        for line in fp:
            line = line.rstrip("\n")
            if not line:
                continue
            cols = line.split("|")
            if len(cols) < 8:
                continue
            detections.append({
                "bssid": cols[0],
                "motor": cols[1],
                "reason": cols[3],
                "security": cols[4],
                "signal": cols[5],
                "oui": cols[6],
                "ssid": cols[7],
            })
    rank = {m: i for i, m in enumerate(MOTOR_PRIORITY)}
    detections.sort(key=lambda d: rank.get(d["motor"], len(rank)))
    return detections


def cpu_times():
    """(busy, total) jiffies from the aggregate 'cpu' line of /proc/stat."""
    with open("/proc/stat") as f:
        fields = [int(v) for v in f.readline().split()[1:]]
    idle = fields[3] + fields[4]  # idle + iowait
    total = sum(fields[:8])       # user..steal; guest is already in user
    return total - idle, total


def read_cpu_percent():
    """CPU use in % since the previous run (via CPU_CACHE); on the first run
    (or after a reboot, when the counters restart) a 1 s sample instead."""
    try:
        busy, total = cpu_times()
    except (OSError, ValueError, IndexError):
        return None
    prev = None
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        with open(CPU_CACHE) as f:
            cached = json.load(f)
        prev = (cached["busy"], cached["total"])
    if prev is None or total <= prev[1]:
        time.sleep(1)
        prev = (busy, total)
        busy, total = cpu_times()
    with contextlib.suppress(OSError):
        with open(CPU_CACHE, "w") as f:
            json.dump({"busy": busy, "total": total}, f)
    return 100 * (busy - prev[0]) / max(1, total - prev[1])


def read_health():
    """Satellite health from /sys and /proc (no extra deps): CPU temp in °C,
    CPU use and RAM in use in %, wlan0 signal in dBm - each None if unreadable."""
    health = {"temp": None, "cpu_pct": read_cpu_percent(), "mem_pct": None, "signal": None}
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            health["temp"] = int(f.read().strip()) / 1000
    except (OSError, ValueError):
        pass
    try:
        with open("/proc/meminfo") as f:
            mem = {line.split(":")[0]: int(line.split()[1]) for line in f}
        health["mem_pct"] = 100 * (mem["MemTotal"] - mem["MemAvailable"]) / mem["MemTotal"]
    except (OSError, ValueError, IndexError, KeyError, ZeroDivisionError):
        pass
    try:
        with open("/proc/net/wireless") as f:
            for line in f:
                if line.strip().startswith("wlan0:"):
                    # columns: iface status link level noise ... ; level is dBm, e.g. "-61."
                    health["signal"] = int(float(line.split()[3]))
                    break
    except (OSError, ValueError, IndexError):
        pass
    return health


def read_kuma_status():
    """Fetch the Kuma status page and return {'up': n, 'total': n, 'down': [names]}
    from each monitor's latest heartbeat, or None if Kuma can't be reached."""
    if not (KUMA_URL and KUMA_SLUG):
        return None
    try:
        with urllib.request.urlopen(f"{KUMA_URL}/api/status-page/{KUMA_SLUG}", timeout=KUMA_TIMEOUT_S) as r:
            page = json.load(r)
        with urllib.request.urlopen(f"{KUMA_URL}/api/status-page/heartbeat/{KUMA_SLUG}", timeout=KUMA_TIMEOUT_S) as r:
            beats = json.load(r)["heartbeatList"]
    except (OSError, ValueError, KeyError):
        return None

    up, down = 0, []
    for group in page.get("publicGroupList", []):
        for mon in group.get("monitorList", []):
            last = (beats.get(str(mon["id"])) or [{}])[-1]
            if last.get("status") == 1:
                up += 1
            else:
                down.append(mon["name"])
    return {"up": up, "total": up + len(down), "down": down}


def read_netalertx_up():
    """True when the local NetAlertX web UI answers. Not `systemctl
    is-active` too: under load it times out on D-Bus ("Failed to get load
    state") and flagged a running NetAlertX as down."""
    try:
        with urllib.request.urlopen(NETALERTX_UI_URL, timeout=NETALERTX_UI_TIMEOUT_S) as r:
            return r.status == 200
    except OSError:
        return False


def weather_location():
    """(lat, lon) for the forecast: explicit WEATHER_LAT/WEATHER_LON, else
    WEATHER_CITY geocoded (cached per city/country, so the lookup happens
    once), else None."""
    lat, lon = cfg.get("WEATHER_LAT"), cfg.get("WEATHER_LON")
    if lat and lon:
        return float(lat), float(lon)
    city = cfg.get("WEATHER_CITY")
    if not city:
        return None
    query = {"name": city}
    if cfg.get("WEATHER_COUNTRY"):
        query["countryCode"] = cfg.get("WEATHER_COUNTRY").upper()
    with contextlib.suppress(OSError, ValueError):
        with open(GEOCODE_CACHE) as f:
            cached = json.load(f)
        if cached["query"] == query:
            return cached["lat"], cached["lon"]
    try:
        with urllib.request.urlopen(GEOCODING_URL + urllib.parse.urlencode(query), timeout=10) as r:
            place = json.load(r)["results"][0]
    except (OSError, ValueError, KeyError, IndexError):
        return None  # unknown city or offline: retried on the next run
    with open(GEOCODE_CACHE, "w") as f:
        json.dump({"query": query, "lat": place["latitude"], "lon": place["longitude"]}, f)
    return place["latitude"], place["longitude"]


def read_weather():
    """Current temp, today's max/min and WMO code from Open-Meteo, through a
    file cache so the API is hit at most every WEATHER_REFRESH_S. A failed
    fetch keeps the old cache; returns None if there is nothing recent enough
    or no location is configured."""
    location = weather_location()
    if location is None:
        return None
    cached = None
    with contextlib.suppress(OSError, ValueError):
        with open(WEATHER_CACHE) as f:
            cached = json.load(f)
    age_s = time.time() - os.path.getmtime(WEATHER_CACHE) if cached else None
    if cached is None or age_s >= WEATHER_REFRESH_S:
        try:
            url = WEATHER_URL.format(lat=location[0], lon=location[1])
            with urllib.request.urlopen(url, timeout=10) as r:
                data = json.load(r)
            cached = {
                "temp": data["current"]["temperature_2m"],
                "code": data["current"]["weather_code"],
                "is_day": data["current"]["is_day"] == 1,
                "max": data["daily"]["temperature_2m_max"][0],
                "min": data["daily"]["temperature_2m_min"][0],
            }
            with open(WEATHER_CACHE, "w") as f:
                json.dump(cached, f)
            age_s = 0
        except (OSError, ValueError, KeyError, IndexError):
            pass
    if cached is None or age_s >= WEATHER_MAX_AGE_S:
        return None
    return cached


def weather_icon_name(code, is_day):
    """WMO weather code -> icon file in ICON_DIR (see tools/gen_meteocons_png.py)."""
    if code == 0:
        return "clear_day" if is_day else "clear_night"
    if code in (1, 2):
        return "partly_day"
    if code == 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in (51, 53, 55, 56, 57):
        return "drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    return "na"


def file_age_s(path):
    """Seconds since path's mtime, or None if it doesn't exist."""
    if not os.path.exists(path):
        return None
    return time.time() - os.path.getmtime(path)


def age_label(age_s):
    """Short age ('3m' / '2h'), or '--' for None."""
    if age_s is None:
        return "--"
    if age_s < 3600:
        return f"{int(age_s // 60)}m"
    return f"{int(age_s // 3600)}h"


def fit(draw, text, font, max_w):
    """Trim text with a trailing '…' until it fits max_w pixels."""
    if draw.textlength(text, font=font) <= max_w:
        return text
    while text and draw.textlength(text + "…", font=font) > max_w:
        text = text[:-1]
    return text + "…"


def build_checks(detections, kuma, netalertx_up):
    """One (name, ok, detail) row per thing to watch, in display order."""
    scan_age = file_age_s(WIFICANARY_RESULT_FILE)
    sync_age = file_age_s(SYNC_RESULT_FILE)
    scan_fresh = scan_age is not None and scan_age < STALE_AFTER_S
    sync_fresh = sync_age is not None and sync_age < STALE_AFTER_S

    rows = []
    if KUMA_URL and KUMA_SLUG:
        if kuma is None:
            rows.append(("Kuma", False, T["no_data"]))
        elif kuma["down"]:
            rows.append(("Kuma", False, kuma["down"][0]))
        else:
            rows.append(("Kuma", True, f"{kuma['up']}/{kuma['total']}"))

    if detections:
        worst = detections[0]
        label = T["motors"].get(worst["motor"], worst["motor"])
        canary_row = ("Canary", False, f"{label} '{worst['ssid']}'")
    else:
        canary_row = ("Canary", scan_fresh, age_label(scan_age))

    return rows + [
        ("NetAlertX", netalertx_up, "" if netalertx_up else T["down"]),
        canary_row,
        ("Sync hub", sync_fresh, age_label(sync_age)),
    ]


def draw_checks(draw, checks, fonts):
    """Right column: a mark per check - plain ✔ when fine, white ✘ on a black
    box when not, so a problem stands out from across the room - then the
    name and a short right-aligned detail (count, age, or what failed)."""
    small, tiny, _big = fonts
    mark_font = ImageFont.truetype(FONT_PATH_BOLD, 14)
    x0 = COL_SPLIT + 3
    right = 248
    for i, (name, ok, detail) in enumerate(checks):
        y = 22 + i * 21
        if ok:
            draw.text((x0 + 2, y), "✔", font=mark_font, fill=0)
        else:
            draw.rectangle((x0, y, x0 + 16, y + 17), fill=0)
            draw.text((x0 + 2, y), "✘", font=mark_font, fill=255)
        draw.text((x0 + 21, y + 1), name, font=small, fill=0)
        name_end = x0 + 21 + draw.textlength(name, font=small) + 6
        if detail:
            text = fit(draw, detail, tiny, right - name_end)
            draw.text((right - draw.textlength(text, font=tiny), y + 3), text, font=tiny, fill=0)


def draw_weather(draw, image, weather, fonts):
    """Left column: condition icon with the current temperature beside it,
    today's max/min underneath."""
    small, _tiny, big = fonts
    x0, x1 = 2, COL_SPLIT - 2
    if weather is None:
        draw.text((x0, 22), T["weather"], font=small, fill=0)
        draw.text((x0, 40), T["no_data"], font=small, fill=0)
        return
    icon = Image.open(os.path.join(ICON_DIR, weather_icon_name(weather["code"], weather["is_day"]) + ".png"))
    # icons are at most 47x47; centre each one in that box so the temp never moves
    image.paste(icon.convert("1"), (x0 + (47 - icon.width) // 2, 22 + (47 - icon.height) // 2))
    temp_font = ImageFont.truetype(FONT_PATH_BOLD, 22)
    temp = f"{round(weather['temp'])}°"
    draw.text((x1 - draw.textlength(temp, font=temp_font), 32), temp, font=temp_font, fill=0)
    for i, (label, key) in enumerate(((T["max"], "max"), (T["min"], "min"))):
        text = f"{label} {round(weather[key])}°"
        draw.text((x0 + (x1 - x0 - draw.textlength(text, font=small)) // 2, 72 + i * 16),
                  text, font=small, fill=0)


def draw_footer(draw, health, font):
    """One small line under the bottom divider: the satellite's own health
    (CPU use + temperature in TEMP_UNIT, RAM in use, WiFi signal), each
    centred in a third of the width."""

    def fmt(value, template):
        return "--" if value is None else template.format(value)
    temp = health["temp"]
    if temp is not None and TEMP_UNIT == "F":
        temp = temp * 9 / 5 + 32
    items = [
        f"CPU {fmt(health['cpu_pct'], '{:.0f}%')} {fmt(temp, '{:.0f}°' + ('F' if TEMP_UNIT == 'F' else 'C'))}",
        f"RAM {fmt(health['mem_pct'], '{:.0f}%')}",
        f"WiFi {fmt(health['signal'], '{} dBm')}",
    ]
    third = 250 / len(items)
    for i, text in enumerate(items):
        draw.text((round(third * i + (third - draw.textlength(text, font=font)) / 2), 110),
                  text, font=font, fill=0)


def draw_battery(draw, battery, right_x, font, powered_off=False):
    """Top-right battery gauge: a small cell outline filled to the charge level,
    then the percentage, with a '+' while USB power is plugged in. With
    powered_off it becomes an empty, crossed-out cell + 'off' - the rest
    of the screen keeps its last status and the header clock shows when it
    died. Draws nothing when no UPS-Lite answers (unless powered_off)."""
    if battery is None and not powered_off:
        return
    if powered_off:
        label, pct = T["off"], 0
    else:
        pct = max(0, min(100, round(battery["percent"])))
        label = f"{'+' if battery['charging'] else ''}{pct}%"
    text_w = draw.textlength(label, font=font)
    x_text = right_x - text_w
    # cell icon: 18x9 body + 2px nub, left of the text
    bx = x_text - 24
    draw.rectangle((bx, 4, bx + 18, 13), outline=0)
    draw.rectangle((bx + 19, 7, bx + 20, 10), fill=0)
    fill_w = round(16 * pct / 100)
    if fill_w:
        draw.rectangle((bx + 1, 5, bx + 1 + fill_w, 12), fill=0)
    if powered_off:
        draw.line((bx - 2, 15, bx + 22, 2), fill=0, width=2)
    draw.text((x_text, 0), label, font=font, fill=0)


def build_image(width, height, checks, weather, health, battery, powered_off=False):
    """Render the status layout into a landscape PIL Image for a panel whose
    native (portrait) size is width x height. powered_off swaps only the
    battery gauge for the 'shut down on empty battery' mark."""
    image = Image.new("1", (height, width), 255)
    draw = ImageDraw.Draw(image)
    fonts = (ImageFont.truetype(FONT_PATH, 14), ImageFont.truetype(FONT_PATH, 12),
             ImageFont.truetype(FONT_PATH_BOLD, 18))
    footer_font = ImageFont.truetype(FONT_PATH, 10)

    now = datetime.now()
    # short header date ('Thu 22 Oct'), without depending on the system locale
    date = f"{T['days'][now.weekday()]} {now.day:02d} {T['months'][now.month - 1]}"
    draw.text((2, 0), f"{date}  {now:%H:%M}", font=fonts[0], fill=0)
    draw_battery(draw, battery, height - 2, fonts[0], powered_off)
    draw.line((0, 18, height, 18), fill=0)

    draw_checks(draw, checks, fonts)
    draw.line((COL_SPLIT, 20, COL_SPLIT, 105), fill=0)
    draw_weather(draw, image, weather, fonts)

    draw.line((0, 107, height, 107), fill=0)
    draw_footer(draw, health, footer_font)

    return image


def show_on_panel(image):
    """Push one image to the e-ink with a full refresh, then deep-sleep it."""
    from epaper import epaper  # only needed (and installed) on the Pi
    epd = epaper(EPD_MODEL).EPD()
    if ROTATE_180:
        image = image.rotate(180)
    epd.init(epd.FULL_UPDATE)
    epd.display(epd.getbuffer(image))
    epd.sleep()


def save_screen_copy(image):
    """Write the drawn image to SCREEN_PNG for the web UI. Atomic replace, so
    the web server never serves a half-written file; best effort."""
    tmp = SCREEN_PNG + ".tmp"
    try:
        image.save(tmp, format="PNG")
        os.chmod(tmp, 0o644)
        os.replace(tmp, SCREEN_PNG)
    except OSError as e:
        print(f"screen copy failed: {e}", file=sys.stderr)


def main():
    """Draw the current status once and put the panel back to deep sleep.

    Always a full refresh: each cron run is a fresh process, and the V2's
    partial mode needs a base image loaded earlier in the same session, so a
    full update every 5 min is both simpler and ghosting-free.
      --preview FILE.png    render to a PNG instead of the panel
      --shutdown            last status with the 'off' battery mark
                            (called by battery_guard.py right before poweroff)
    A file lock keeps a cron run and the shutdown screen off the SPI bus at
    the same time, and once SHUTDOWN_FLAG exists cron runs stop drawing so
    they can't overwrite the final screen."""
    args = sys.argv[1:]
    preview = args[args.index("--preview") + 1] if "--preview" in args else None
    shutdown = "--shutdown" in args

    if not shutdown and not preview and os.path.exists(SHUTDOWN_FLAG):
        return  # final screen is up; the Pi is about to power off

    checks = build_checks(read_wificanary_detections(), read_kuma_status(), read_netalertx_up())
    image = build_image(122, 250, checks, read_weather(), read_health(), read_battery(),
                        powered_off=shutdown)
    if preview:
        image.save(preview)
        return
    with panel_lock():
        if shutdown or not os.path.exists(SHUTDOWN_FLAG):
            show_on_panel(image)
            save_screen_copy(image)


if __name__ == "__main__":
    main()
