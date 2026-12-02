# NetAlertX WiFi satellite (Raspberry Pi Zero W)

I had a pwnagotchi sitting around for a while without much real use, and I had
started working on a [NetAlertX](https://github.com/netalertx/NetAlertX) plugin,
[WIFICANARY](https://github.com/netalertx/NetAlertX/tree/main/server/plugins/wificanary),
based on [ESP32 WiFi Canary](https://github.com/simeononsecurity/esp32-wifi-canary).
But my NetAlertX instance is wired (as I assume most people's are), and I wanted
to put the plugin to use. So I combined the two and built a small satellite that
detects presence in a distant part of the house, checks for rogue APs and other
signs of intrusion or attacks, and reports it all to NetAlertX, which already
does a great job with it.

In short, it's a WiFi probe for when the main NetAlertX host (the **hub**) has
no WiFi or sits out of range. The Pi Zero W runs a full, lean
NetAlertX **natively (no Docker)** with `ARPSCAN` (presence) + `WIFICANARY`
(rogue APs), and the `SYNC` plugin pushes devices and detections to the hub.

Optional extras, each independent:

- **E-ink status screen** (Waveshare 2.13" HAT): canary/sync/NetAlertX checks,
  optional Uptime Kuma summary, weather, battery and the Pi's own health.
- **UPS-Lite** battery HAT: charge on screen and a clean poweroff before the
  battery runs flat.
- **Web page** at `http://<hostname>.local/`: what the e-ink is showing, plus
  Reboot / Power off buttons.

## Why no Docker

The `linux/arm/v6` NetAlertX image ships native Python extensions compiled for
ARMv7 (`pydantic_core`, `aiohttp`, `yarl`, `multidict`, `zeroconf`, ...), which
crash with SIGILL/segfault on the Zero W's real ARMv6 CPU. Raspberry Pi OS's apt
packages are built for ARMv6, so `install-baremetal.sh` takes every compiled
dependency from apt (in a venv with `--system-site-packages`) and pip only adds
pure-Python ones.

## Hardware

- Raspberry Pi Zero W (first generation, ARMv6). ~225 MB RAM stays free with
  everything running.
- Optional: Waveshare 2.13" e-Paper HAT (V2 tested), UPS-Lite v1.2 or v1.3.

## 1. Operating system

Raspberry Pi OS Lite **32-bit (armhf)**, trixie - the only option for the
original Zero W. Write it with **Raspberry Pi Imager 2.x** and use its
customisation steps to set the hostname, your user and password, WiFi
(with your country) and SSH. Older Imager versions, like the 1.8.x some Linux
distributions still package, don't write these settings for current images,
so the Pi boots with no user and no network: get Imager from
[raspberrypi.com/software](https://www.raspberrypi.com/software/) or its
[GitHub releases](https://github.com/raspberrypi/rpi-imager/releases).

The first boot takes a few minutes on a Zero W. Then
`ssh <user>@<hostname>.local`. The scripts assume the user is `pi`; with any
other name, set `SATELLITE_USER` in `.env` (next step).

## 2. Copy this repo and create `.env`

```bash
ssh <user>@<hostname>.local
sudo apt-get install -y git
git clone <this repo's URL> ~/netalertx_rpi0_satellite
cd ~/netalertx_rpi0_satellite
cp .env.example .env && chmod 600 .env
sed -i "s/^SYNC_ENCRYPTION_KEY=.*/SYNC_ENCRYPTION_KEY=$(openssl rand -hex 32)/" .env
nano .env
```

Everything site-specific lives in `.env`: hub URL and secrets, trusted networks,
scan interface/subnet, timezone, node name, the account that runs the extras
(`SATELLITE_USER`), e-ink model/rotation, Kuma and weather location, and the
language of the screen and web page (`LOCALE`: `en`, or `es` for Spanish;
`satellite_i18n.py` holds the strings).
`.env.example` documents each key.

To move the sync key to the hub, read it on the Pi itself
(`grep ^SYNC_ENCRYPTION_KEY .env`) rather than pasting it anywhere else.

## 3. Install NetAlertX

```bash
cd ~/netalertx_rpi0_satellite
sudo ./install-baremetal.sh      # apt + NetAlertX release to /app + venv + nginx/php-fpm + systemd
sudo ./apply-satellite-config.sh # writes the satellite config and starts the service
```

The UI is at `http://<hostname>.local:20211/`, GraphQL on `:20212`.

It installs the latest NetAlertX release, or the tag in `NETALERTX_VERSION`
(e.g. `v26.10.24`), as a shallow clone of that tag. See
[Updating NetAlertX](#updating-netalertx) to move to another release.

`install-baremetal.sh` mirrors the Docker image's layout (`/app`,
`/data/{config,db}`, `/tmp/{log,api,run}`) so NetAlertX's path defaults work
unchanged. It is re-runnable: it moves `/app` to the chosen tag and keeps `/data`.
Non-obvious bits:

- `pycryptodome` comes from **pip**: Debian's `python3-pycryptodome` installs the
  `Cryptodome` namespace, but NetAlertX imports `Crypto`.
- `cryptography<40` and `mcp` from upstream `requirements.txt` are skipped on
  purpose (a Docker-build pin, and not imported).
- `/tmp` is tmpfs on trixie; `/etc/tmpfiles.d/netalertx.conf` recreates the
  directories and logs on every boot. The UI `file()`s `db_is_locked.log`
  without checking it exists (HTTP 500 if missing).
- Debian's php-fpm unit has `PrivateTmp=true`, which hides `/tmp/api` from the UI,
  so it is overridden to `false`.

`apply-satellite-config.sh` writes `/data/config/app_conf_override.json` from
`.env` (re-applied on every start, wins over the UI, so the slow UI on a Zero W
is never needed), plus these straight into `app.conf`, which is read before the
override:

- `DISCOVER_PLUGINS=False` - with `True` every plugin loads, ignoring `LOADED_PLUGINS`.
- A lean `LOADED_PLUGINS` (no avahi/nbtscan/nslookup/dig), plus any in `EXTRA_PLUGINS`.
- `TIMEZONE` and `SCAN_SUBNETS`.

Re-run it after any `.env` change.

### Updating NetAlertX

The web page (section 8) shows the installed release, flags a newer one and
has an **Update NetAlertX** button for it (see there). By hand, or to also
pick up new apt/pip dependencies, on the Pi:

```bash
cd ~/netalertx_rpi0_satellite
sed -i 's/^NETALERTX_VERSION=.*/NETALERTX_VERSION=latest/' .env   # or a tag, e.g. v26.10.24
sudo cp -a /data/db/app.db /data/db/app.db.before-update            # the new release may migrate it
sudo ./install-baremetal.sh 2>&1 | tee ~/update-netalertx.log      # run it in tmux: slow on a Zero W
sudo ./apply-satellite-config.sh                                     # restarts NetAlertX on the new code
git -c safe.directory=/app -C /app describe --tags                  # the installed release
```

`install-baremetal.sh` fetches just that tag, checks it out and keeps `/data`;
apt and pip only add what changed. Keep the hub on the same release or a newer
one. Going back to an older release is the same with its tag, but restore
`app.db.before-update` too if the newer one migrated the database.
(`/app` belongs to root: plain `git -C /app` refuses it as "dubious ownership",
hence the `safe.directory`.)

### More plugins

Only the lean set's dependencies are installed (the Zero W compiles anything
pip can't find prebuilt, slowly). To load another plugin, install what it
needs first - its command-line tool from apt (e.g. `nmap`, `fping`,
`nbtscan`) and/or its Python package into NetAlertX's venv
(`sudo /opt/venv/bin/pip install <package>`, see upstream `requirements.txt`) -
then add its `unique_prefix` to `EXTRA_PLUGINS` and re-run
`apply-satellite-config.sh`. Keep the Zero W's ~430 MB of RAM in mind.

**Careful when sharing logs:** NetAlertX prints the override values, secrets
included, in `/tmp/log/app.log` ("Setting override" lines). Filter them out:

```bash
sudo journalctl -u netalertx -n 80 --no-pager -o cat | grep -viE "token|encryption|setting override"
tail -f /tmp/log/app.log | grep -viE "token|encryption|setting override"
```

## 4. Hub

On the hub's NetAlertX: **Settings → Sync Hub**, add this node to `SYNC_nodes`
(`http://<satellite-ip>:20211`), with the same `API_TOKEN` and
`SYNC_encryption_key` as this `.env`. Load `WIFICANARY` on the hub too, with
`RUN=schedule` and no interface, so it only processes what satellites send.

## 5. WiFi resilience (recommended)

The Zero W can drop off the WiFi and stay off, which on a headless satellite
means walking over to power-cycle it. The cause seen most: with a weak signal,
NetworkManager's background scan keeps trying to roam to a range extender on
the same SSID; those roams fail, and after a few the AP rejects every
association (`ASSOC-REJECT status_code=16` in the journal) until a reboot.

```bash
cd ~/netalertx_rpi0_satellite/wifi && sudo ./install-wifi-guard.sh
```

It applies these `.env` options; change one and re-run to apply or remove it
cleanly (the WiFi ones take effect from the next reconnect or reboot):

- `WIFI_LOCK_BSSID` (default empty): pins the WiFi connection to that AP's
  BSSID, so it never roams. Use your main AP's when an extender shares the SSID
  and the Pi sits where the AP's signal is weak; update it if you move the Pi
  or change the AP. Empty again unpins it.
- `WIFI_POWERSAVE_OFF` (default off): a NetworkManager drop-in with
  `wifi.powersave=2`. Costs battery; only worth it if the link is still flaky
  with the options above.
- `WIFI_WATCHDOG` (default on): `satellite-wifi-watchdog.timer` checks every
  2 min that the interface exists and its gateway answers. On consecutive
  failures it asks NetworkManager to reconnect (after a few rejected
  associations NM gives up and stops retrying on its own), then cycles the
  radio, then reloads the driver, each followed by a reconnect, and from the 5th failure
  (~8-10 min without network) reboots. To avoid a boot loop when the router
  itself is down, reboots in a row that don't bring the network back are counted
  across boots: after 3 of them it reboots at most once an hour, and the count
  resets as soon as the network answers. The first failure records the radio
  state and the driver's `dmesg` lines; everything goes to `/var/log/satellite-wifi-watchdog.log`.
  It also kills any `iw ... scan` on that interface stuck for over 3 min: when
  NetAlertX times out a WIFICANARY run it kills the plugin but not its `iw`,
  which can then spin at full CPU and slow everything down.
  The script is copied to `/usr/local/sbin`, since root runs it.
- `PERSISTENT_JOURNAL` (default off): Raspberry Pi OS keeps the journal in RAM,
  so a reboot erases the evidence. On, it is kept on the SD card (capped at
  `JOURNAL_MAX_USE`) and `journalctl -b -1` shows the previous boot. Off again
  deletes the stored journals.

## 6. E-ink screen (optional)

`eink/status_screen.py` reads NetAlertX's plugin result files under
`/tmp/log/plugins` (no network dependency on NetAlertX), draws, and puts the
panel back into deep sleep. `--preview file.png` renders without the hardware.

- Right column, one row per check, ✔ when fine or a white ✘ on black when not:
  Kuma (if `KUMA_URL`/`KUMA_SLUG` are set: up/total or the first monitor down),
  NetAlertX (local UI answering within 15 s), Canary (no detections and a
  scan in the last 15 min; otherwise the most serious detection + SSID), Sync hub
  (last push under 15 min).
- Left column: Open-Meteo weather (icon, current, today's max/min), refreshed at
  most every 2 h and cached; hidden if no location is configured.
- Header: date, time, battery. Footer: CPU use (average over the last 5 min)
  and temperature (`TEMP_UNIT`: `C` or `F`), RAM in use, WiFi signal.

```bash
cd ~/netalertx_rpi0_satellite/eink && sudo ./install-eink.sh
sudo reboot   # only if it says SPI was just enabled
```

It installs the apt packages, turns SPI on, adds `SATELLITE_USER` to the `gpio`
and `spi` groups, creates the venv `~/.venvs/eink` with the driver, and adds
`/etc/cron.d/satellite-eink`: a redraw every 5 min, 2 min after the
`WIFICANARY`/`SYNC` runs so it shows fresh results (log: `/tmp/eink.log`).
`EINK_SCREEN=false` in `.env` and a re-run remove the cron job and the venv.

- Driver: `waveshare-epaper` from PyPI, installed **`--no-deps`**: it declares
  `RPi.GPIO`, but its `epdconfig.py` actually uses `gpiozero` + `spidev`, which
  come from apt, built for ARMv6. It is imported as
  `from epaper import epaper; epaper("epd2in13_V2").EPD()`.
- Always a full refresh: each cron run is a new process, and the V2's partial
  mode needs a base image from the same session.
- Other Waveshare panels: set `EPD_MODEL` to the driver's name. The layout is
  drawn for 250×122, so other sizes need layout changes.

## 7. UPS-Lite (optional)

`ups/ups_lite.py` reads whichever fuel gauge answers: MAX17040 at `0x36` (v1.2)
or CW2015 at `0x62` (v1.3). "Charging" is inferred from the cell voltage, not
GPIO4, which is not wired to plug detection on the v1.2.

```bash
cd ~/netalertx_rpi0_satellite/ups && sudo ./install-ups.sh
# I2C is off by default: the first run enables it and asks for a reboot,
# then run it again
python3 ~/netalertx_rpi0_satellite/ups/ups_lite.py  # one reading
```

- `ups/battery_guard.py` (`ups-battery-guard` service, root) checks every 60 s.
  On battery and at ≤ 10 % or ≤ 3.45 V for 2 reads in a row, it creates
  `/run/satellite-shutdown`, draws the final screen (last status, crossed-out
  battery, "off") and powers off. The e-ink keeps the image without power.
  "On USB power" is the gauge's voltage-based guess or a steadily rising cell
  voltage (30 mV over the last 3 min, no step down): the guess alone misses a
  nearly empty battery right after the charger is plugged in, and the guard
  would power the Pi off on every boot until it had charged a while.
- After a battery shutdown the UPS still powers the halted Pi, and keeps
  draining the cell: switch the UPS off soon, or a night is enough to deep
  discharge the LiPo. Plugging the charger back in doesn't boot it either;
  toggle the UPS switch.
- `BATTERY_LOG=true` in `.env` adds `/etc/cron.d/satellite-battery-log`:
  `ups/log_battery.py` every 5 min as `SATELLITE_USER`, logging each reading to
  `~/battery_log.csv` and keeping a runtime estimate of the current on-battery
  session in `~/battery_runtime.txt`. Handy to measure your battery's runtime:
  charge it, unplug, and read the file after the guard powers off. `false` and
  a re-run remove the cron job.
- Taking the UPS off: set `UPS_LITE=false` and re-run `install-ups.sh`; it
  removes the guard service and the battery log. The e-ink drops the battery
  gauge by itself when no UPS-Lite answers.

## 8. Web page (optional)

`web/satellite_web.py` (stdlib only) serves `http://<hostname>.local/`: the
current e-ink image (copied to `eink/.screen.png` on every refresh; the page
polls and updates within 5 s) and **Refresh** / **Reboot** / **Power off** buttons.
**Refresh** redraws the panel right away instead of at the next cron run: the
health footer, Kuma, the NetAlertX check and the result ages are re-read, but
the WIFICANARY/SYNC results stay those of their last scheduled run.
Next to the buttons it shows the installed NetAlertX release, highlighted with
the newer one when GitHub has it (checked every 6 h in the background; the
installed release comes straight from `/app`'s git, so a manual checkout shows
up too), and then an **Update NetAlertX** button. It runs
`/usr/local/sbin/satellite-update-netalertx` (a root-owned copy of
`web/update-netalertx.sh`) with that release, which:

- stops NetAlertX, copies `/data/db/app.db` to `app.db.before-<tag>` (only the
  newest copy is kept), fetches and checks out the tag;
- starts NetAlertX and checks it stays up; if it doesn't, or any step fails,
  it goes back to the previous release and database;
- only moves forward (never to an older tag), and the browser can't choose the
  version: the server uses the latest release it fetched itself;
- doesn't touch apt or the venv: if the new release's `requirements.txt`
  changed, the log says so (see [More plugins](#more-plugins)).

> **Not tested on real hardware yet.** The update script has only been run
> against mocked `git`, `systemctl` and `sudo`, not on a Pi. Keep a backup of
> `/data` (or of the SD card) before using it, and please report how it goes.

It takes several minutes on a Zero W; the page shows when it finishes. Keep the
hub on the same release or newer. Re-run `install-web.sh` after pulling a new
version of the update script, so the root-owned copy follows.

```bash
cd ~/netalertx_rpi0_satellite/web && sudo ./install-web.sh
```

- **No login**: meant for a trusted LAN only. POSTs must come from the page
  itself (`Origin`/`Referer` must match `Host`), so a link or another site can't
  power it off through someone's browser.
- Runs as `SATELLITE_USER` with `CAP_NET_BIND_SERVICE` for port 80.
  `/etc/sudoers.d/satellite-web` allows only `systemctl poweroff`,
  `systemctl reboot`, `touch /run/satellite-shutdown` and the update script,
  without a password.
- Every button press is logged with each step's exit code to
  `~/satellite-web.log` (fsync'd, since by default the journal doesn't survive the poweroff).
- The e-ink script runs from `eink/`: `lgpio` creates its `.lgd-nfy*` pipe in the
  working directory, and the service's `/` is not writable.

## Related projects

- [netalertx_cyd_satellite](https://github.com/mauricio-camayo/netalertx_cyd_satellite):
  the same WiFi-side role on an ESP32 "Cheap Yellow Display" (CYD), without a
  local NetAlertX: the WIFICANARY checks and an ARP sweep, pushed straight to
  the hub.
- [NetAlertX](https://github.com/netalertx/NetAlertX): the hub both satellites
  report to.

## Credits

- [NetAlertX](https://github.com/netalertx/NetAlertX); `nginx-netalertx.conf`
  is adapted from its nginx template.
- Weather icons: [Meteocons](https://www.alessioatzeni.com/meteocons/) by
  Alessio Atzeni, from Adafruit's MIT-licensed 24 pt GFX font conversion
  (`meteocons24pt7b.h`, by Dan Cogliano), turned into PNGs with
  `eink/tools/gen_meteocons_png.py`.
- Weather data: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).

## License

[GPL-3.0](LICENSE), the same as NetAlertX.
