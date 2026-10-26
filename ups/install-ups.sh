#!/usr/bin/env bash
# Installs the UPS-Lite safe-shutdown guard as a systemd service, plus the
# optional battery log (BATTERY_LOG in .env): /etc/cron.d/satellite-battery-log
# runs log_battery.py every 5 min as SATELLITE_USER (~/battery_log.csv and
# ~/battery_runtime.txt). BATTERY_LOG=false removes that cron job.
# Turns I2C on if needed; that takes a reboot, then run this again.
# UPS_LITE=false (the UPS taken off) removes the guard service and the battery
# log; I2C stays on and existing log files are kept.
#
# Usage (on the Pi):  sudo ./install-ups.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../env.sh"

is_true() { [[ ${1,,} =~ ^(1|true|yes|on)$ ]]; }

GUARD_UNIT=/etc/systemd/system/ups-battery-guard.service
CRON=/etc/cron.d/satellite-battery-log

if ! is_true "$(env_get UPS_LITE true)"; then
  if [[ -f ${GUARD_UNIT} ]]; then
    systemctl disable --now ups-battery-guard
    rm -f "${GUARD_UNIT}"
    systemctl daemon-reload
  fi
  rm -f "${CRON}" /run/satellite-shutdown
  echo "UPS-Lite: removed (guard service and battery log; existing log files are kept)"
  exit 0
fi

if ! dpkg -s python3-smbus2 > /dev/null 2>&1; then
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-smbus2
fi

if [[ ! -e /dev/i2c-1 ]]; then
  raspi-config nonint do_i2c 0
  echo "I2C was just enabled - reboot (sudo reboot), then run this script again." >&2
  exit 1
fi
python3 "${SCRIPT_DIR}/ups_lite.py"

cat > "${GUARD_UNIT}" <<EOF
[Unit]
Description=UPS-Lite safe shutdown on low battery

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${SCRIPT_DIR}/battery_guard.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now ups-battery-guard
systemctl --no-pager --lines=3 status ups-battery-guard

if is_true "$(env_get BATTERY_LOG false)"; then
  printf '*/5 * * * * %s /usr/bin/python3 %s/log_battery.py >> /tmp/battery_log.err 2>&1\n' \
    "$(satellite_user)" "${SCRIPT_DIR}" > "${CRON}"
  chmod 644 "${CRON}"
  echo "Battery log: on (~/battery_log.csv, ~/battery_runtime.txt)"
elif [[ -f ${CRON} ]]; then
  rm -f "${CRON}"
  echo "Battery log: removed (existing CSV/summary files are kept)"
fi
