#!/usr/bin/env bash
# Installs the satellite web UI (e-ink view + poweroff/reboot + NetAlertX
# update) as a systemd service running as SATELLITE_USER (.env, default pi),
# plus a sudoers rule limited to exactly the commands it needs. The update
# script is copied root-owned to /usr/local/sbin, so the user can't change
# what runs as root; re-run this after pulling a new version of it. Serves on
# port 80 (http://<hostname>.local/) via CAP_NET_BIND_SERVICE, so it doesn't
# need root.
#
# Usage (on the Pi):  sudo ./install-web.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../env.sh"
USER_NAME="$(satellite_user)"

UPDATER=/usr/local/sbin/satellite-update-netalertx
install -m 755 -o root -g root "${SCRIPT_DIR}/update-netalertx.sh" "${UPDATER}"

SUDOERS=/etc/sudoers.d/satellite-web
cat > "${SUDOERS}.tmp" <<EOF
${USER_NAME} ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot, /usr/bin/touch /run/satellite-shutdown, ${UPDATER}
EOF
chmod 440 "${SUDOERS}.tmp"
visudo -cf "${SUDOERS}.tmp"
mv "${SUDOERS}.tmp" "${SUDOERS}"

cat > /etc/systemd/system/satellite-web.service <<EOF
[Unit]
Description=Satellite web UI (e-ink view + poweroff/reboot + NetAlertX update)
After=network-online.target

[Service]
Type=simple
User=${USER_NAME}
AmbientCapabilities=CAP_NET_BIND_SERVICE
ExecStart=/usr/bin/python3 ${SCRIPT_DIR}/satellite_web.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now satellite-web
systemctl --no-pager --lines=3 status satellite-web
