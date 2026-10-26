#!/usr/bin/env bash
# Installs the satellite web UI (e-ink view + poweroff/reboot) as a systemd
# service running as SATELLITE_USER (.env, default pi), plus a sudoers rule
# limited to exactly the three commands it needs. Serves on port 80
# (http://<hostname>.local/) via CAP_NET_BIND_SERVICE, so it doesn't need root.
#
# Usage (on the Pi):  sudo ./install-web.sh

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../env.sh"
USER_NAME="$(satellite_user)"

SUDOERS=/etc/sudoers.d/satellite-web
cat > "${SUDOERS}.tmp" <<EOF
${USER_NAME} ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot, /usr/bin/touch /run/satellite-shutdown
EOF
chmod 440 "${SUDOERS}.tmp"
visudo -cf "${SUDOERS}.tmp"
mv "${SUDOERS}.tmp" "${SUDOERS}"

cat > /etc/systemd/system/satellite-web.service <<EOF
[Unit]
Description=Satellite web UI (e-ink view + poweroff/reboot)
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
