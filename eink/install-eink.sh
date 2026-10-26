#!/usr/bin/env bash
# Sets up the e-ink status screen, or removes it, per EINK_SCREEN in .env:
#   - apt packages (Pillow, gpiozero + spidev built for ARMv6, DejaVu fonts)
#   - SPI on (raspi-config; needs a reboot the first time)
#   - SATELLITE_USER in the gpio and spi groups
#   - venv ~SATELLITE_USER/.venvs/eink with the waveshare-epaper driver
#   - /etc/cron.d/satellite-eink: redraw every 5 min, 2 min after the
#     WIFICANARY/SYNC runs so it shows fresh results
# EINK_SCREEN=false removes the cron job and the venv (SPI stays on).
#
# Usage (on the Pi):  sudo ./install-eink.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../env.sh"

is_true() { [[ ${1,,} =~ ^(1|true|yes|on)$ ]]; }

USER_NAME="$(satellite_user)"
USER_HOME="$(getent passwd "${USER_NAME}" | cut -d: -f6)"
VENV="${USER_HOME}/.venvs/eink"
CRON=/etc/cron.d/satellite-eink

if ! is_true "$(env_get EINK_SCREEN true)"; then
  rm -f "${CRON}"
  rm -rf "${VENV}"
  echo "E-ink screen: removed (cron job and venv; SPI left on)"
  exit 0
fi

echo "== apt packages"
# python3-lgpio (gpiozero's pin backend) is only in the Raspberry Pi archive
EXTRA=""
apt-cache show python3-lgpio > /dev/null 2>&1 && EXTRA=python3-lgpio
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  python3-venv python3-pil python3-gpiozero python3-spidev python3-smbus2 fonts-dejavu-core ${EXTRA}

echo "== SPI"
raspi-config nonint do_spi 0
REBOOT=""
ls /dev/spidev* > /dev/null 2>&1 || REBOOT=yes

echo "== ${USER_NAME} in gpio + spi"
usermod -aG gpio,spi "${USER_NAME}"

echo "== venv ${VENV}"
# Driver from PyPI with --no-deps: it declares RPi.GPIO, but its epdconfig.py
# actually uses gpiozero + spidev, which come from apt above (ARMv6 builds).
sudo -u "${USER_NAME}" python3 -m venv --system-site-packages "${VENV}"
sudo -u "${USER_NAME}" "${VENV}/bin/pip" install -q --no-deps waveshare-epaper

echo "== cron ${CRON}"
# cwd = eink/: lgpio creates its .lgd-nfy* pipe in the working directory
cat > "${CRON}" <<EOF
2-59/5 * * * * ${USER_NAME} cd ${SCRIPT_DIR} && ${VENV}/bin/python status_screen.py >> /tmp/eink.log 2>&1
EOF
chmod 644 "${CRON}"

if [[ -n ${REBOOT} ]]; then
  echo "E-ink screen: installed. SPI was just enabled - reboot to activate it (sudo reboot)."
else
  echo "E-ink screen: installed, first redraw within 5 min (log: /tmp/eink.log)."
fi
