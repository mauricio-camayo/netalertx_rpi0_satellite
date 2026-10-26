#!/usr/bin/env bash
# Writes /data/config/app_conf_override.json from .env + the satellite's fixed settings.
# NetAlertX re-applies this file on every backend start, so these values win over
# anything edited in the UI - the satellite's UI is too slow on a Zero W, so all
# config (trusted networks included) lives here instead.
#
# Usage (on the Pi):  sudo ./apply-satellite-config.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT=/data/config/app_conf_override.json
APP_CONF=/data/config/app.conf

python3 -I - "${SCRIPT_DIR}/.env" "${OUT}" "${APP_CONF}" <<'EOF'
import base64, ipaddress, json, os, re, socket, subprocess, sys

env_path, out_path, app_conf_path = sys.argv[1:4]
env = {}
with open(env_path) as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("'\"")

missing = [k for k in ("API_TOKEN", "SYNC_HUB_URL", "SYNC_ENCRYPTION_KEY") if not env.get(k)]
if missing:
    sys.exit(f"missing in .env: {', '.join(missing)}")

SECURITY = {"open", "wep", "wpa", "wpa2", "wpa3"}


def trusted_aps():
    """Networks wificanary protects, from TRUSTED_AP_1, TRUSTED_AP_2, ... in .env,
    each "SSID|BSSID|security[,security...]" (BSSID may be empty). security =
    every encryption the AP may legitimately use (WPA2/WPA3 transition mode ->
    wpa2,wpa3). A BSSID enables the absent-baseline-with-clone-present check;
    another AP broadcasting the same SSID (extender/mesh) needs its own entry
    or it gets flagged as an evil twin."""
    keys = sorted((k for k in env if re.fullmatch(r"TRUSTED_AP_\d+", k)), key=lambda k: int(k[11:]))
    aps = []
    for key in keys:
        parts = env[key].rsplit("|", 2)  # SSIDs may contain '|', BSSID/security can't
        if len(parts) != 3 or not parts[0]:
            sys.exit(f"{key}: expected SSID|BSSID|security, e.g. MyWiFi|aa:bb:cc:dd:ee:ff|wpa2,wpa3")
        ssid, bssid, security = parts
        security = [s.strip().lower() for s in security.split(",") if s.strip()]
        if not security or set(security) - SECURITY:
            sys.exit(f"{key}: security must be a comma list of {', '.join(sorted(SECURITY))}")
        if bssid and not re.fullmatch(r"(?i)[0-9a-f]{2}(:[0-9a-f]{2}){5}", bssid):
            sys.exit(f"{key}: BSSID must look like aa:bb:cc:dd:ee:ff (or be empty)")
        aps.append({"ssid": ssid, "bssid": bssid.lower(), "security": security})
    if not aps:
        print("warning: no TRUSTED_AP_n in .env - wificanary has nothing to protect", file=sys.stderr)
    return aps


def encode_trusted_ap(ap):
    """Encode one network the same way the Settings UI popup form does
    (front/js/modal.js): base64 of a JSON list of [group, key, type, value]."""
    group = "WIFICANARY_trusted_aps_popupform"
    fields = [
        [group, "WIFICANARY_TRUSTED_SSID", "string", ap["ssid"]],
        [group, "WIFICANARY_TRUSTED_BSSID", "string", ap["bssid"]],
        [group, "WIFICANARY_TRUSTED_SECURITY", "array", json.dumps(ap["security"])],
    ]
    return base64.b64encode(json.dumps(fields).encode()).decode()


def iface_subnet(iface):
    """The IPv4 network iface is on right now, e.g. '192.168.1.0/24'."""
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", iface],
                         capture_output=True, text=True).stdout.split()
    if "inet" not in out:
        sys.exit(f"{iface} has no IPv4 address - connect it, or set SCAN_SUBNET in .env")
    return str(ipaddress.ip_interface(out[out.index("inet") + 1]).network)


def system_timezone():
    """The Pi's own timezone (timedatectl set-timezone), UTC if unknown."""
    target = os.path.realpath("/etc/localtime")
    return target.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in target else "UTC"


iface = env.get("WIFI_IFACE") or "wlan0"
subnet = env.get("SCAN_SUBNET") or iface_subnet(iface)
timezone = env.get("TZ") or system_timezone()
scan_subnets = [f"{subnet} --interface={iface}"]

override = {
    "TIMEZONE": timezone,
    "SCAN_SUBNETS": scan_subnets,

    # Must equal the hub's API_TOKEN - sync authenticates with it.
    "API_TOKEN": env["API_TOKEN"],

    "ARPSCAN_RUN": "schedule",
    "ARPSCAN_RUN_SCHD": "*/5 * * * *",

    "WIFICANARY_RUN": "schedule",
    "WIFICANARY_RUN_SCHD": "*/5 * * * *",
    "WIFICANARY_IFACE": iface,
    "WIFICANARY_trusted_aps": [encode_trusted_ap(ap) for ap in trusted_aps()],
    # Create a flagged Device on the hub per detection. Set WIFICANARY_IMPORT_ON=false
    # while the trusted list is still being filled in, so false positives don't.
    "WIFICANARY_IMPORT_ON": env.get("WIFICANARY_IMPORT_ON", "true").lower() in ("1", "true", "yes", "on"),

    "SYNC_RUN": "schedule",
    "SYNC_RUN_SCHD": "*/5 * * * *",
    "SYNC_hub_url": env["SYNC_HUB_URL"],
    "SYNC_encryption_key": env["SYNC_ENCRYPTION_KEY"],
    "SYNC_node_name": env.get("NODE_NAME") or socket.gethostname(),
    "SYNC_devices": True,
    # Matched against the plugin's unique_prefix - case-sensitive, must be upper-case.
    "SYNC_plugins": ["WIFICANARY"],
}

fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
with os.fdopen(fd, "w") as f:
    json.dump(override, f, indent=2)
print(f"wrote {out_path} ({len(override)} settings; secrets not shown)")

# These are read before the override file is applied, so they go into app.conf itself
# (same as the Docker entrypoint's 36-override-individual-settings.sh does for LOADED_PLUGINS).
# - DISCOVER_PLUGINS=True loads EVERY plugin dir regardless of LOADED_PLUGINS
#   (get_plugins_configs(loadAll)), so it must be False for the lean set to stick.
# - Lean set for a 1-core/426MB Zero W: no avahi/nbtscan/nslookup/dig/internet checks.
# - TIMEZONE: the core logger picks it up from app.conf before the override runs.
plugins = ["ARPSCAN", "DBCLNP", "MAINT", "NEWDEV", "NTFPRCS", "SETPWD", "SYNC", "UI", "VNDRPDT",
           "WIFICANARY", "WORKFLOWS"]
# EXTRA_PLUGINS: comma list of more unique_prefixes (their deps: README "More plugins")
plugins += [p.strip().upper() for p in env.get("EXTRA_PLUGINS", "").split(",") if p.strip() and p.strip().upper() not in plugins]
app_conf = {
    "DISCOVER_PLUGINS": "False",
    "LOADED_PLUGINS": repr(plugins),
    "TIMEZONE": repr(timezone),
    "SCAN_SUBNETS": repr(scan_subnets),
}
with open(app_conf_path) as f:
    lines = f.read().splitlines()
for i, line in enumerate(lines):
    key = line.split("=", 1)[0].strip()
    if key in app_conf:
        lines[i] = f"{key}={app_conf[key]}"
with open(app_conf_path, "w") as f:
    f.write("\n".join(lines) + "\n")
print(f"updated {app_conf_path}: TIMEZONE={timezone}, SCAN_SUBNETS={scan_subnets}")
EOF

chown root:www-data "${OUT}"
chmod 640 "${OUT}"
systemctl restart netalertx
