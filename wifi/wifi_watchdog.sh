#!/usr/bin/env bash
# WiFi watchdog for the satellite, run every 2 min by satellite-wifi-watchdog.timer.
# The Zero W's brcmfmac chip can drop off the network for good (sometimes the
# interface itself disappears), and a headless satellite then needs a power
# cycle. Each run checks that the interface exists, has a default route and
# its gateway answers; on consecutive failures it escalates:
#   2nd: ask NetworkManager to reconnect (or a driver reload if the interface
#        is gone). After a few rejected associations NM marks the connection
#        failed and stops retrying on its own, so nothing else gets it back.
#   3rd: radio off/on, then reconnect
#   4th: reload the brcmfmac driver, then reconnect
#   5th and later (~8-10 min without network): clean reboot, however long the
#        Pi has been up. Anti boot-loop: reboots in a row that don't bring the
#        network back are counted across boots; after QUICK_REBOOTS of them it
#        reboots at most once every SLOW_REBOOT_S (a long router outage = 3
#        quick tries, then one an hour). Any good check resets the count.
# It also kills `iw ... scan` processes stuck for over STUCK_SCAN_S: when
# NetAlertX times out a WIFICANARY run it kills the plugin but not its `iw`,
# which can then spin at full CPU for good.
# Installed to /usr/local/sbin (root-owned) by install-wifi-guard.sh; the
# interface comes from /etc/default/satellite-wifi-watchdog.

set -uo pipefail

IFACE=wlan0
[[ -f /etc/default/satellite-wifi-watchdog ]] && source /etc/default/satellite-wifi-watchdog

STATE=/run/satellite-wifi-watchdog.fails  # /run: the count restarts on every boot
# On the SD card, not the (volatile) journal, so the trail survives the reboot
LOG=/var/log/satellite-wifi-watchdog.log
# Survives the reboot: "<watchdog reboots in a row> <epoch of the last one>"
REBOOTS=/var/lib/satellite-wifi-watchdog/reboots
QUICK_REBOOTS=3
SLOW_REBOOT_S=3600
STUCK_SCAN_S=180  # a normal scan takes seconds; WIFICANARY's limit is 60 s

log() {
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "${LOG}"
}

# 0 = fine, 1 = no route / gateway silent, 2 = interface missing
check() {
  [[ -e /sys/class/net/${IFACE} ]] || return 2
  local gw
  gw="$(ip -4 route show default dev "${IFACE}" | awk '{print $3; exit}')"
  [[ -n ${gw} ]] || return 1
  ping -c 3 -W 2 -I "${IFACE}" "${gw}" > /dev/null 2>&1 || return 1
}

# What the radio and driver looked like at the first failure, before any fix
# or reboot wipes it (dmesg doesn't survive the reboot, nor does the journal
# unless PERSISTENT_JOURNAL is on).
evidence() {
  {
    echo "  nmcli:";    nmcli -t -f DEVICE,STATE,CONNECTION device 2>&1 | sed 's/^/    /'
    echo "  wireless:"; tail -n +3 /proc/net/wireless 2>&1 | sed 's/^/    /'
    echo "  dmesg:";    dmesg | grep -iE 'brcm|wlan|mmc' | tail -n 15 | sed 's/^/    /'
  } >> "${LOG}"
}

# Clean reboot unless the anti boot-loop limit says wait.
reboot_if_allowed() {
  local count=0 last=0 now
  [[ -f ${REBOOTS} ]] && read -r count last < "${REBOOTS}"
  now="$(date +%s)"
  # No RTC: a reboot without network can bring the clock back to before the
  # last reboot; restart the wait from now rather than block it for good.
  (( now < last )) && last=${now}
  if (( count < QUICK_REBOOTS || now - last >= SLOW_REBOOT_S )); then
    log "  rebooting (watchdog reboot $((count + 1)) in a row without network)"
    mkdir -p "$(dirname "${REBOOTS}")"
    echo "$((count + 1)) ${now}" > "${REBOOTS}"
    sync
    systemctl reboot
  else
    echo "${count} ${last}" > "${REBOOTS}"
    log "  no reboot: ${count} in a row without network, next one from $(date -d "@$((last + SLOW_REBOOT_S))" '+%H:%M')"
  fi
}

reload_driver() {
  log "  reloading brcmfmac"
  modprobe -r brcmfmac_cyw brcmfmac 2>> "${LOG}"
  sleep 2
  modprobe brcmfmac 2>> "${LOG}"
}

# Radio cycles and driver reloads don't clear NM's failed state; this does.
reconnect() {
  log "  nmcli device connect ${IFACE}"
  local i
  for i in 1 2 3 4 5; do  # after a driver reload the interface takes a moment
    [[ -e /sys/class/net/${IFACE} ]] && break
    sleep 2
  done
  nmcli --wait 45 device connect "${IFACE}" >> "${LOG}" 2>&1
}

# Orphaned scans first: they eat the CPU and can keep the radio busy.
while read -r pid age; do
  log "killed iw scan stuck for ${age}s (pid ${pid})"
  kill -KILL "${pid}" 2>/dev/null
done < <(ps -eo pid=,etimes=,args= | awk -v iface="${IFACE}" -v max="${STUCK_SCAN_S}" \
  '$3 ~ /(^|\/)iw$/ && $4 == "dev" && $5 == iface && $6 == "scan" && $2 > max {print $1, $2}')

fails="$(cat "${STATE}" 2>/dev/null || echo 0)"
check
status=$?

if [[ ${status} -eq 0 ]]; then
  [[ ${fails} -gt 0 ]] && log "${IFACE} ok again after ${fails} failed check(s)"
  if [[ -f ${REBOOTS} ]]; then
    log "${IFACE} ok again after $(cut -d' ' -f1 "${REBOOTS}") watchdog reboot(s)"
    rm -f "${REBOOTS}"
  fi
  rm -f "${STATE}"
  exit 0
fi

fails=$((fails + 1))
echo "${fails}" > "${STATE}"
reason="gateway unreachable"
[[ ${status} -eq 2 ]] && reason="interface missing"
log "check ${fails} failed: ${reason}"
[[ ${fails} -eq 1 ]] && evidence

case ${fails} in
  1) ;;  # could be a blip (e.g. mid-scan); act from the next one
  2)
    if [[ ${status} -eq 2 ]]; then
      reload_driver
    fi
    reconnect
    ;;
  3)
    log "  radio off/on"
    nmcli radio wifi off; sleep 5; nmcli radio wifi on
    reconnect
    ;;
  4) reload_driver; reconnect ;;
  *) reboot_if_allowed ;;
esac
