#!/usr/bin/env bash
# Bare-metal NetAlertX install for the Pi Zero W satellite (Raspbian trixie, armhf/ARMv6).
#
# Why not Docker: the upstream linux/arm/v6 image ships ARMv7-compiled native
# extensions (pydantic_core, aiohttp, yarl, zeroconf, ...) that segfault/SIGILL
# on a real ARMv6 CPU. Raspbian's apt packages are built for ARMv6, so every
# compiled Python dependency comes from apt and pip only adds pure-Python ones.
#
# Mirrors the Docker image's filesystem layout (/app, /data/{config,db},
# /tmp/{log,api,run}) so NetAlertX's own path defaults work unchanged.
#
# Installs the NetAlertX release named by NETALERTX_VERSION in .env (a tag like
# v26.10.24), or the latest GitHub release when it is unset/"latest".
#
# Usage (on the Pi):  sudo ./install-baremetal.sh
# Re-runnable: keeps /data, moves an existing /app to the chosen release.

set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"
APP=/app
VENV=/opt/venv
PHPV=8.4
REPO=https://github.com/netalertx/NetAlertX

echo "== apt dependencies"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  git ca-certificates curl sudo sqlite3 cron iw iproute2 net-tools \
  arp-scan dnsutils \
  nginx-light php${PHPV}-fpm php${PHPV}-sqlite3 php${PHPV}-curl php${PHPV}-cli \
  python3 python3-venv python3-pip \
  python3-pydantic python3-pydantic-core python3-aiohttp python3-zeroconf \
  python3-psutil python3-scapy python3-flask python3-flask-cors \
  python3-graphene python3-requests python3-paho-mqtt python3-dnspython \
  python3-gunicorn python3-nmap python3-pytz python3-simplejson python3-httplib2 \
  python3-chardet python3-yattag python3-six python3-urllib3 python3-dateutil \
  python3-packaging

VERSION="$(env_get NETALERTX_VERSION latest)"
if [[ ${VERSION} == latest ]]; then
  VERSION="$(curl -fsSL https://api.github.com/repos/netalertx/NetAlertX/releases/latest \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])')"
fi
[[ ${VERSION} =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "bad NetAlertX version '${VERSION}' (want vX.Y.Z)" >&2; exit 1; }

echo "== NetAlertX ${VERSION} -> ${APP}"
# Shallow clone of just that tag; on re-runs fetch the tag and check it out
# (a detached HEAD at the release, never a moving branch).
if [[ -d ${APP}/.git ]]; then
  git -C "${APP}" fetch --depth 1 origin tag "${VERSION}"
  git -C "${APP}" -c advice.detachedHead=false checkout -q "${VERSION}"
else
  git -c advice.detachedHead=false clone -q --depth 1 --branch "${VERSION}" "${REPO}" "${APP}"
fi
echo "   now at $(git -C "${APP}" describe --tags)"
[[ -f ${APP}/front/buildtimestamp.txt ]] || date +%s > "${APP}/front/buildtimestamp.txt"
ln -sfn "${APP}/install/production-filesystem/services" /services

echo "== python venv (system site-packages = apt's ARMv6 builds)"
[[ -x ${VENV}/bin/python3 ]] || python3 -m venv --system-site-packages "${VENV}"
# Only what the core and the loaded plugins (apply-satellite-config.sh) import
# and Debian doesn't package. The rest of upstream's requirements.txt belongs
# to plugins this satellite doesn't load (router imports, speedtest, WoL, ...) -
# see "More plugins" in the README to add one. Skipped on purpose:
#   cryptography<40 (only a Docker-build pin; server crypto uses pycryptodome),
#   mcp (not imported anywhere - mcp_endpoint is NetAlertX's own code).
# pycryptodome comes from pip (piwheels ARMv6 build): Debian's python3-pycryptodome
# installs it as the `Cryptodome` namespace, but NetAlertX imports `Crypto`.
"${VENV}/bin/pip" install --no-cache-dir pycryptodome cron-converter json2table

echo "== data dirs"
install -d -m 2775 -o root -g www-data /data /data/config /data/db
[[ -f /data/config/app.conf ]] || install -m 664 -o root -g www-data "${APP}/back/app.conf" /data/config/app.conf
[[ -f /data/db/app.db ]] || install -m 664 -o root -g www-data "${APP}/back/app.db" /data/db/app.db

echo "== runtime dirs in /tmp (tmpfs on trixie), recreated every boot"
cat > /etc/tmpfiles.d/netalertx.conf <<'EOF'
d /tmp/log          2775 root www-data -
d /tmp/log/plugins  2775 root www-data -
d /tmp/api          2775 root www-data -
d /tmp/run          2775 root www-data -
d /tmp/run/tmp      2775 root www-data -
d /tmp/run/logs     2775 root www-data -
# The PHP UI file()s some of these without checking they exist (db.php -> HTTP 500)
f /tmp/log/app.log             0664 root www-data -
f /tmp/log/app_front.log       0664 root www-data -
f /tmp/log/app.php_errors.log  0664 root www-data -
f /tmp/log/stderr.log          0664 root www-data -
f /tmp/log/db_is_locked.log    0664 root www-data -
f /tmp/log/execution_queue.log 0664 root www-data -
f /tmp/api/user_notifications.json 0664 root www-data -
# never age-clean these out of /tmp
x /tmp/log
x /tmp/api
x /tmp/run
EOF
systemd-tmpfiles --create /etc/tmpfiles.d/netalertx.conf

echo "== environment (same values as the Docker image's ENV)"
cat > /etc/default/netalertx <<EOF
NETALERTX_APP=${APP}
NETALERTX_DATA=/data
NETALERTX_CONFIG=/data/config
NETALERTX_FRONT=${APP}/front
NETALERTX_SERVER=${APP}/server
NETALERTX_PLUGINS=${APP}/server/plugins
NETALERTX_API=/tmp/api
NETALERTX_DB=/data/db
NETALERTX_DB_FILE=/data/db/app.db
NETALERTX_BACK=${APP}/back
NETALERTX_LOG=/tmp/log
NETALERTX_PLUGINS_LOG=/tmp/log/plugins
NETALERTX_CONFIG_FILE=/data/config/app.conf
LOG_IP_CHANGES=/tmp/log/IP_changes.log
LOG_APP=/tmp/log/app.log
LOG_APP_FRONT=/tmp/log/app_front.log
LOG_REPORT_OUTPUT_TXT=/tmp/log/report_output.txt
LOG_DB_IS_LOCKED=/tmp/log/db_is_locked.log
LOG_REPORT_OUTPUT_HTML=/tmp/log/report_output.html
LOG_STDERR=/tmp/log/stderr.log
LOG_APP_PHP_ERRORS=/tmp/log/app.php_errors.log
LOG_EXECUTION_QUEUE=/tmp/log/execution_queue.log
LOG_REPORT_OUTPUT_JSON=/tmp/log/report_output.json
LOG_CRON=/tmp/log/cron.log
SYSTEM_SERVICES=/services
SYSTEM_SERVICES_SCRIPTS=/services/scripts
SYSTEM_SERVICES_RUN=/tmp/run
SYSTEM_SERVICES_RUN_TMP=/tmp/run/tmp
SYSTEM_SERVICES_RUN_LOG=/tmp/run/logs
VIRTUAL_ENV=${VENV}
PYTHONUNBUFFERED=1
PYTHONPATH=${APP}:${APP}/server:${APP}/server/plugins
PATH=${VENV}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
VENDORSPATH=${APP}/back/ieee-oui.txt
VENDORSPATH_NEWEST=/tmp/run/tmp/ieee-oui.txt
LISTEN_ADDR=0.0.0.0
PORT=20211
NETALERTX_DEBUG=0
LANG=C.UTF-8
EOF

echo "== php-fpm ${PHPV}"
# Debian's php-fpm unit has PrivateTmp=true, which would hide /tmp/{api,log} from the UI.
install -d /etc/systemd/system/php${PHPV}-fpm.service.d
printf '[Service]\nPrivateTmp=false\n' > /etc/systemd/system/php${PHPV}-fpm.service.d/netalertx.conf
cat > /etc/php/${PHPV}/fpm/pool.d/zz-netalertx.conf <<'EOF'
[www]
pm = ondemand
pm.max_children = 3
pm.process_idle_timeout = 30s
env[NETALERTX_CONFIG] = /data/config
env[NETALERTX_DB] = /data/db
env[NETALERTX_LOG] = /tmp/log
env[NETALERTX_API] = /tmp/api
php_admin_value[memory_limit] = 128M
EOF

echo "== nginx"
rm -f /etc/nginx/sites-enabled/default
# the template says php8.4; follow PHPV so a version bump can't silently break the UI
sed "s/php8\.4-fpm/php${PHPV}-fpm/" "${SCRIPT_DIR}/nginx-netalertx.conf" > /etc/nginx/conf.d/netalertx.conf
chmod 644 /etc/nginx/conf.d/netalertx.conf
nginx -t

echo "== cron (UI-triggered backend restarts + vendor DB refresh)"
cat > /etc/cron.d/netalertx <<'EOF'
LOG_EXECUTION_QUEUE=/tmp/log/execution_queue.log
SYSTEM_SERVICES_RUN_TMP=/tmp/run/tmp
* * * * * root /services/scripts/cron_script.sh >> /tmp/log/cron.log 2>&1
0 */6 * * * root /services/scripts/update_vendors.sh >> /tmp/log/cron.log 2>&1
EOF

echo "== netalertx.service"
cat > /etc/systemd/system/netalertx.service <<EOF
[Unit]
Description=NetAlertX backend (satellite)
After=network-online.target nginx.service php${PHPV}-fpm.service systemd-tmpfiles-setup.service
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=/etc/default/netalertx
WorkingDirectory=${APP}
ExecStart=${VENV}/bin/python3 -m server
Restart=always
RestartSec=10
UMask=0002

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now php${PHPV}-fpm nginx cron
systemctl restart php${PHPV}-fpm nginx
systemctl enable netalertx

echo "== done. Apply satellite settings with: sudo ./apply-satellite-config.sh"
