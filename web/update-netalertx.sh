#!/usr/bin/env bash
# Moves /app to a newer NetAlertX release, for the web page's Update button.
#
# install-web.sh copies this file to /usr/local/sbin/satellite-update-netalertx
# (root-owned) and lets SATELLITE_USER run that copy with sudo and no password.
# That is why it is self-contained: it never runs or sources anything from the
# repo, which SATELLITE_USER can edit, and it takes nothing from the caller but
# the tag, which must be vX.Y.Z and newer than the installed one (no downgrades:
# a newer release may have migrated the database).
#
# Steps: stop NetAlertX, copy the database, fetch and check out the tag, start
# NetAlertX and wait for it to stay up. If it doesn't, it goes back to the old
# release and database. Only the newest database copy is kept. Same as
# "Updating NetAlertX" in the README minus apt and the venv: if the new
# release's requirements.txt changed, it says so, and those are added by hand
# (see "More plugins").
#
# Usage:  sudo satellite-update-netalertx vX.Y.Z

set -euo pipefail

APP=/app
DB=/data/db/app.db
SERVICE=netalertx
LOCK=/run/satellite-update-netalertx.lock
UP_WAIT_S=120   # the Zero W takes a while to import the server
STAY_UP_S=30    # and a crash on start shows up as a restart loop

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
[[ $# -eq 1 && $1 =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 vX.Y.Z" >&2; exit 2; }
NEW="$1"

exec 9>"${LOCK}"
flock -n 9 || { echo "an update is already running" >&2; exit 3; }

git_app() { git -c "safe.directory=${APP}" -C "${APP}" "$@"; }
key() { local v="${1#v}"; IFS=. read -r a b c <<<"${v%%-*}"; printf '%05d%05d%05d' "$a" "$b" "$c"; }

OLD="$(git_app describe --tags --abbrev=0)"
OLD_COMMIT="$(git_app rev-parse HEAD)"
[[ ${OLD} =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "installed version '${OLD}' is not a release tag" >&2; exit 4; }
[[ $(key "${NEW}") > $(key "${OLD}") ]] || { echo "${NEW} is not newer than ${OLD}" >&2; exit 5; }

echo "== ${OLD} -> ${NEW}"
git_app fetch -q --depth 1 origin tag "${NEW}"

BACKUP="${DB}.before-${NEW}"
FINISHED=0
rollback() {
  set +e  # best effort: get NetAlertX running again on the old release
  echo "== rolling back to ${OLD}"
  systemctl stop "${SERVICE}"
  git_app -c advice.detachedHead=false checkout -q "${OLD_COMMIT}"
  [[ -f ${BACKUP} ]] && cp -a "${BACKUP}" "${DB}"
  systemctl start "${SERVICE}"
  echo "   back on $(git_app describe --tags)"
}
# From here on, any failure (set -e included) must not leave NetAlertX
# stopped or half-updated.
on_exit() {
  local rc=$?
  ((FINISHED)) || { echo "update failed (rc=${rc})" >&2; rollback; }
  exit "${rc}"
}
trap on_exit EXIT

echo "== stop ${SERVICE}, database copy -> ${BACKUP}"
rm -f "${BACKUP}"  # a copy left by an earlier failed try is stale
systemctl stop "${SERVICE}"
cp -a "${DB}" "${BACKUP}"

git_app -c advice.detachedHead=false checkout -q "${NEW}"
echo "   now at $(git_app describe --tags)"
# a new value makes browsers reload the UI's JS/CSS
[[ -d ${APP}/front ]] && date +%s > "${APP}/front/buildtimestamp.txt"

if ! git_app diff --quiet "${OLD_COMMIT}" HEAD -- requirements.txt; then
  echo "== note: requirements.txt changed; a plugin may need a package added by hand:"
  git_app diff --no-color -U0 "${OLD_COMMIT}" HEAD -- requirements.txt | grep -E '^[+-][^+-]' || true
fi

echo "== start ${SERVICE}"
systemctl start "${SERVICE}"
up=0
for ((i = 0; i < UP_WAIT_S; i += 5)); do
  sleep 5
  if systemctl is-active -q "${SERVICE}"; then up=1; break; fi
done
if ((up)); then
  restarts_before="$(systemctl show -P NRestarts "${SERVICE}")"
  sleep "${STAY_UP_S}"
  systemctl is-active -q "${SERVICE}" && [[ $(systemctl show -P NRestarts "${SERVICE}") == "${restarts_before}" ]] || up=0
fi
if ((!up)); then
  echo "${SERVICE} did not stay up on ${NEW}:" >&2
  journalctl -u "${SERVICE}" -n 15 --no-pager -o cat | grep -viE "token|encryption|setting override" >&2 || true
  exit 7  # on_exit rolls back
fi
FINISHED=1
# keep only this update's copy: the SD card is small
find "$(dirname "${DB}")" -maxdepth 1 -name "$(basename "${DB}").before-v*" ! -path "${BACKUP}" -delete || true
echo "== done: NetAlertX ${NEW} running (old database kept at ${BACKUP})"
