#!/usr/bin/env bash
# Applies the WiFi resilience options from .env, each one on or off:
#   WIFI_POWERSAVE_OFF  NetworkManager drop-in that turns WiFi power saving off
#                       (more stable on some setups, at a cost in battery)
#   WIFI_LOCK_BSSID     pin the WiFi connection to one AP (its BSSID), so it
#                       never tries to roam to another AP with the same SSID
#   WIFI_WATCHDOG       satellite-wifi-watchdog.timer, see wifi_watchdog.sh
#   PERSISTENT_JOURNAL  keep the journal on the SD card (Raspberry Pi OS keeps it
#                       in RAM), capped at JOURNAL_MAX_USE, so `journalctl -b -1`
#                       shows what happened before a crash or reboot
# Re-run after changing any of them: "false" removes what "true" installed.
#
# Usage (on the Pi):  sudo ./install-wifi-guard.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../env.sh"

is_true() { [[ ${1,,} =~ ^(1|true|yes|on)$ ]]; }

IFACE="$(env_get WIFI_IFACE wlan0)"

POWERSAVE_CONF=/etc/NetworkManager/conf.d/90-satellite-wifi-powersave.conf
if is_true "$(env_get WIFI_POWERSAVE_OFF false)"; then
  # 2 = disable; a connection default, so it applies from the next (re)connect
  printf '[connection]\nwifi.powersave=2\n' > "${POWERSAVE_CONF}"
  nmcli general reload conf
  echo "WiFi power save: off from the next reconnect or reboot"
elif [[ -f ${POWERSAVE_CONF} ]]; then
  rm -f "${POWERSAVE_CONF}"
  nmcli general reload conf
  echo "WiFi power save: back to the default from the next reconnect or reboot"
fi

# With a weak signal, NetworkManager's background scan keeps trying to roam to
# any other AP broadcasting the SSID (a range extender); on the Zero W those
# roams can fail until every association is rejected and only a reboot helps.
# Pinning the BSSID stops it. Empty value = unpin.
LOCK_BSSID="$(env_get WIFI_LOCK_BSSID)"
CONN="$(nmcli -g GENERAL.CONNECTION device show "${IFACE}" 2>/dev/null || true)"
if [[ -z ${CONN} ]]; then
  echo "WiFi BSSID lock: skipped, ${IFACE} has no active connection" >&2
elif [[ -n ${LOCK_BSSID} ]]; then
  [[ ${LOCK_BSSID} =~ ^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$ ]] \
    || { echo "WIFI_LOCK_BSSID must look like aa:bb:cc:dd:ee:ff" >&2; exit 1; }
  nmcli connection modify "${CONN}" 802-11-wireless.bssid "${LOCK_BSSID}"
  echo "WiFi BSSID lock: '${CONN}' pinned to ${LOCK_BSSID} from the next reconnect or reboot"
elif [[ -n $(nmcli -g 802-11-wireless.bssid connection show "${CONN}" 2>/dev/null) ]]; then
  nmcli connection modify "${CONN}" 802-11-wireless.bssid ""
  echo "WiFi BSSID lock: '${CONN}' unpinned from the next reconnect or reboot"
fi

WATCHDOG_BIN=/usr/local/sbin/satellite-wifi-watchdog
UNIT_DIR=/etc/systemd/system
if is_true "$(env_get WIFI_WATCHDOG true)"; then
  # Root runs it, so it is copied somewhere only root can write, not run from the repo
  install -m 755 -o root -g root "${SCRIPT_DIR}/wifi_watchdog.sh" "${WATCHDOG_BIN}"
  printf 'IFACE=%s\n' "${IFACE}" > /etc/default/satellite-wifi-watchdog
  cat > "${UNIT_DIR}/satellite-wifi-watchdog.service" <<EOF
[Unit]
Description=Satellite WiFi watchdog (reconnect, reload driver, reboot)

[Service]
Type=oneshot
ExecStart=${WATCHDOG_BIN}
EOF
  cat > "${UNIT_DIR}/satellite-wifi-watchdog.timer" <<'EOF'
[Unit]
Description=Satellite WiFi watchdog every 2 min

[Timer]
OnBootSec=5min
OnUnitActiveSec=2min

[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable --now satellite-wifi-watchdog.timer
  echo "WiFi watchdog: on (log: /var/log/satellite-wifi-watchdog.log)"
elif [[ -f ${UNIT_DIR}/satellite-wifi-watchdog.timer ]]; then
  systemctl disable --now satellite-wifi-watchdog.timer
  rm -f "${UNIT_DIR}/satellite-wifi-watchdog.timer" "${UNIT_DIR}/satellite-wifi-watchdog.service" \
        "${WATCHDOG_BIN}" /etc/default/satellite-wifi-watchdog /run/satellite-wifi-watchdog.fails
  rm -rf /var/lib/satellite-wifi-watchdog
  systemctl daemon-reload
  echo "WiFi watchdog: removed (its log stays in /var/log)"
fi

JOURNAL_CONF=/etc/systemd/journald.conf.d/90-satellite-persistent.conf
if is_true "$(env_get PERSISTENT_JOURNAL false)"; then
  install -d /etc/systemd/journald.conf.d
  printf '[Journal]\nStorage=persistent\nSystemMaxUse=%s\n' "$(env_get JOURNAL_MAX_USE 50M)" > "${JOURNAL_CONF}"
  systemctl restart systemd-journald
  journalctl --flush
  echo "Journal: persistent, up to $(env_get JOURNAL_MAX_USE 50M)"
elif [[ -f ${JOURNAL_CONF} ]]; then
  rm -f "${JOURNAL_CONF}"
  systemctl restart systemd-journald
  # Back to RAM only: drop what was stored, or it would sit on the card forever
  find /var/log/journal -mindepth 1 -delete
  echo "Journal: back to volatile, stored journals deleted"
fi
