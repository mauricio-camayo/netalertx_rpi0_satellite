#!/usr/bin/env python3
"""
Tiny web UI for the satellite, like pwnagotchi's: shows what the e-ink is
displaying right now plus Refresh / Reboot / Power off buttons, at http://<hostname>.local/,
and the installed NetAlertX version, with an Update button when a newer release is out.

Stdlib only (the Zero W is slow enough already). The image is the copy that
eink/status_screen.py saves on every panel refresh (eink/.screen.png). The page
polls /mtime every few seconds and only re-downloads the image when that
changes, so it follows the panel within POLL_S of each refresh.

No login (LAN-only, by choice). POSTs must come from the page itself
(Origin/Referer host == Host), so a link or another site can't trigger a
poweroff from someone's browser.

Runs as SATELLITE_USER (satellite-web.service, with CAP_NET_BIND_SERVICE for
port 80); poweroff/reboot and the update go through the narrow sudoers rule
that web/install-web.sh writes. The update runs a root-owned copy of
web/update-netalertx.sh, always with the latest release tag this server
fetched itself; the browser can't choose a version.
"""

import html
import json
import os
import socket
import string
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import satellite_config as cfg  # noqa: E402
from satellite_i18n import T  # noqa: E402

SCREEN_PNG = os.path.join(HERE, "..", "eink", ".screen.png")
EINK_PYTHON = cfg.EINK_PYTHON
EINK_SCRIPT = os.path.join(HERE, "..", "eink", "status_screen.py")
SHUTDOWN_FLAG = "/run/satellite-shutdown"  # same flag battery_guard.py uses
# Persistent trail of every button press; Raspberry Pi OS keeps the journal in
# RAM by default, so without it a failed farewell screen leaves no trace after
# the poweroff.
ACTION_LOG = os.path.expanduser("~/satellite-web.log")

# NetAlertX checkout (install-baremetal.sh). Its git state is the only source
# of truth for the installed version, so a manual checkout can't leave a stale
# copy anywhere.
NETALERTX_APP = "/app"
LATEST_RELEASE_URL = "https://api.github.com/repos/netalertx/NetAlertX/releases/latest"
RELEASE_CHECK_S = 6 * 3600  # GitHub allows 60 unauthenticated calls/hour; this needs 4/day
RELEASE_RETRY_S = 30 * 60   # after a failed check (offline, rate-limited)
UPDATER = "/usr/local/sbin/satellite-update-netalertx"  # installed by install-web.sh
UPDATE_TIMEOUT_S = 30 * 60  # git fetch + a slow first start on the Zero W

PORT = int(cfg.get("SATELLITE_WEB_PORT", "80"))
NODE_NAME = cfg.get("NODE_NAME", socket.gethostname())
POLL_S = 5  # how often the page asks whether the panel image changed

# $placeholders filled from satellite_i18n.T (string.Template: CSS/JS braces stay as-is)
PAGE_TEMPLATE = string.Template("""<!doctype html>
<html lang="$lang"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title</title>
<style>
 body { font-family: sans-serif; background: #222; color: #eee; margin: 0; padding: 16px;
        display: flex; flex-direction: column; align-items: center; gap: 12px; }
 img { width: 100%; max-width: 500px; image-rendering: pixelated; background: #fff;
       border: 6px solid #555; border-radius: 6px; box-sizing: border-box; }
 .buttons { display: flex; gap: 12px; }
 button { font-size: 1rem; padding: 10px 20px; border: 0; border-radius: 6px; cursor: pointer; }
 #refresh { background: #4a4; color: #fff; }
 #refresh:disabled { opacity: .5; cursor: wait; }
 #off { background: #c33; color: #fff; }
 #reboot { background: #d90; color: #000; }
 .buttons { align-items: center; flex-wrap: wrap; justify-content: center; }
 #ver { color: #aaa; font-size: .85rem; }
 #ver.update { color: #000; background: #6cf; padding: 4px 8px; border-radius: 4px; }
 #update { background: #369; color: #fff; }
 small { color: #aaa; }
</style></head><body>
<h3>$node</h3>
<img id="screen" alt="$screen_alt">
<small id="age">$loading</small>
<div class="buttons">
 <button id="refresh" onclick="refresh()">$refresh</button>
 <button id="reboot" onclick="act('reboot', T.confirm_reboot)">$reboot</button>
 <button id="off" onclick="act('shutdown', T.confirm_shutdown)">$shutdown</button>
 <span id="ver"></span>
 <button id="update" onclick="update()" hidden>$update</button>
</div>
<small id="msg"></small>
<script>
const T = $js_strings;
let shown = null, refreshing = false;
function fmt(t) {
  const d = new Date(t * 1000), mins = Math.floor((Date.now() / 1000 - t) / 60);
  return T.screen_age.replace('{time}', d.toTimeString().slice(0, 5)).replace('{mins}', mins);
}
async function poll() {
  try {
    const t = Number(await (await fetch('/mtime', {cache: 'no-store'})).text());
    if (!t) { document.getElementById('age').textContent = T.no_image; return; }
    if (t !== shown) {
      document.getElementById('screen').src = '/screen.png?t=' + t; shown = t;
      if (refreshing) { refreshing = false; document.getElementById('refresh').disabled = false;
                        document.getElementById('msg').textContent = ''; }
    }
    document.getElementById('age').textContent = fmt(t);
  } catch (e) {
    document.getElementById('age').textContent = T.offline;
    document.getElementById('msg').textContent = '';  // 'powering off…'/'rebooting…' is done once it's gone
  }
}
poll(); setInterval(poll, $poll_ms);
let updating = false;
async function version() {
  try {
    const v = await (await fetch('/version', {cache: 'no-store'})).json();
    const el = document.getElementById('ver'), btn = document.getElementById('update');
    if (v.installed) {
      el.textContent = 'NetAlertX ' + v.installed + (v.update ? ' → ' + T.update_available.replace('{latest}', v.latest) : '');
      el.className = v.update ? 'update' : '';
    }
    btn.hidden = !v.update || v.updating;
    if (v.updating) document.getElementById('msg').textContent = T.updating;
    else if (updating) document.getElementById('msg').textContent = v.last_update.ok ? T.update_ok : T.update_failed;
    updating = v.updating;
  } catch (e) {}  // offline: poll() already says so
  setTimeout(version, updating ? 15000 : 30 * 60 * 1000);
}
version();
async function update() {
  if (!confirm(T.confirm_update)) return;
  const msg = document.getElementById('msg');
  try {
    const r = await fetch('/update', {method: 'POST'});
    msg.textContent = await r.text();
    if (r.ok) { updating = true; document.getElementById('update').hidden = true; setTimeout(version, 15000); }
  } catch (e) { msg.textContent = T.offline; }
}
async function refresh() {
  const btn = document.getElementById('refresh'), msg = document.getElementById('msg');
  btn.disabled = true;
  try {
    const r = await fetch('/refresh', {method: 'POST'});
    msg.textContent = await r.text();
    refreshing = r.ok;  // poll() clears it when the new image arrives
  } catch (e) { msg.textContent = T.offline; }
  // A refresh that never lands (panel error) must not leave the button dead
  setTimeout(() => { refreshing = false; btn.disabled = false; }, refreshing ? 120000 : 0);
}
async function act(what, question) {
  if (!confirm(question)) return;
  const msg = document.getElementById('msg');
  try {
    const r = await fetch('/' + what, {method: 'POST'});
    msg.textContent = await r.text();
  } catch (e) { msg.textContent = T.no_reply; }
}
</script></body></html>
""")
JS_KEYS = ("confirm_reboot", "confirm_shutdown", "screen_age", "no_image", "offline", "no_reply",
           "update_available", "confirm_update", "updating", "update_ok", "update_failed")
PAGE = PAGE_TEMPLATE.substitute(
    {k: html.escape(T[k]) for k in ("lang", "title", "screen_alt", "loading", "refresh", "reboot", "shutdown", "update")},
    node=html.escape(NODE_NAME),
    poll_ms=POLL_S * 1000,
    # JSON is valid JS; escape "</" so no string can close the <script> tag
    js_strings=json.dumps({k: T[k] for k in JS_KEYS}, ensure_ascii=False).replace("</", "<\\/"),
)


def version_key(tag):
    """(major, minor, patch) of a 'vX.Y.Z' tag, or None for anything else."""
    parts = tag.lstrip("v").split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


_installed = {"head_mtime": None, "tag": ""}


def installed_version():
    """`git describe --tags` of NETALERTX_APP ('v26.10.24', or e.g.
    'v26.10.24-5-gabc123' off a tag), '' if it can't be read. Cached until
    .git/HEAD changes - every checkout rewrites it - so no git process per
    page load. /app belongs to root: safe.directory on the command line (a
    trusted config scope) lets this user read it without touching any config."""
    try:
        mtime = os.stat(os.path.join(NETALERTX_APP, ".git", "HEAD")).st_mtime_ns
    except OSError:
        return ""
    if mtime != _installed["head_mtime"]:
        try:
            r = subprocess.run(["git", "-c", f"safe.directory={NETALERTX_APP}", "-C", NETALERTX_APP,
                                "describe", "--tags"], capture_output=True, text=True, timeout=15)
            tag = r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            tag = ""
        _installed.update(head_mtime=mtime, tag=tag)
    return _installed["tag"]


class LatestRelease:
    """Newest NetAlertX release tag, refreshed by a background thread so page
    loads never wait on GitHub. Empty until the first check succeeds."""
    tag = ""

    @classmethod
    def watch(cls):
        while True:
            try:
                req = urllib.request.Request(LATEST_RELEASE_URL, headers={
                    "Accept": "application/vnd.github+json", "User-Agent": "netalertx-rpi0-satellite"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    tag = json.load(r)["tag_name"]
                if version_key(tag):
                    cls.tag = tag
                time.sleep(RELEASE_CHECK_S)
            except (OSError, ValueError, KeyError):
                time.sleep(RELEASE_RETRY_S)


class Update:
    """State of the Update button's run, for /version."""
    running = False
    last = {}  # {'tag', 'ok', 'at'} of the last run since this server started


def version_status():
    """{'installed', 'latest', 'update', 'updating', 'last_update'} for the
    page; update only when both are proper tags and latest is newer."""
    installed, latest = installed_version(), LatestRelease.tag
    have, newest = version_key(installed), version_key(latest)
    return {"installed": installed, "latest": latest,
            "update": bool(have and newest and newest > have),
            "updating": Update.running, "last_update": Update.last}


def screen_mtime():
    """mtime of the panel copy as an int, 0 if there is none yet."""
    try:
        return int(os.path.getmtime(SCREEN_PNG))
    except OSError:
        return 0


def log_action(msg):
    """Append a timestamped line to ACTION_LOG and fsync it, so it survives
    the poweroff that usually follows. Never raises."""
    try:
        with open(ACTION_LOG, "a") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        print(f"action log failed: {e}", flush=True)


def run_logged(label, cmd, **kwargs):
    """Run cmd, logging its exit code and any output (stderr included)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, **kwargs)
    except (OSError, subprocess.SubprocessError) as e:
        log_action(f"  {label}: failed to run: {e}")
        return
    log_action(f"  {label}: rc={r.returncode}")
    output = (r.stdout + r.stderr).strip()
    if output:
        log_action("    " + output.replace("\n", "\n    "))


def power(action, client):
    """Poweroff (with the 'off' farewell screen, like battery_guard.py) or
    reboot, a couple of seconds later so the HTTP reply gets out first."""
    log_action(f"{action} requested from {client}")
    time.sleep(2)
    if action == "shutdown":
        run_logged("shutdown flag", ["sudo", "-n", "/usr/bin/touch", SHUTDOWN_FLAG])
        # cwd like the cron job: lgpio creates its .lgd-nfy* pipe in the working dir
        run_logged("farewell screen", [EINK_PYTHON, EINK_SCRIPT, "--shutdown"], timeout=90,
                   cwd=os.path.dirname(EINK_SCRIPT))
        run_logged("poweroff", ["sudo", "-n", "/usr/bin/systemctl", "poweroff"])
    else:
        run_logged("reboot", ["sudo", "-n", "/usr/bin/systemctl", "reboot"])


def update(tag, client):
    """Run the root-owned updater for tag; its output (steps, and the reason
    and rollback when it fails) goes to ACTION_LOG."""
    log_action(f"NetAlertX update to {tag} requested from {client}")
    ok = False
    try:
        r = subprocess.run(["sudo", "-n", UPDATER, tag], capture_output=True, text=True,
                           timeout=UPDATE_TIMEOUT_S, check=False)
        ok = r.returncode == 0
        log_action(f"  update: rc={r.returncode}")
        output = (r.stdout + r.stderr).strip()
        if output:
            log_action("    " + output.replace("\n", "\n    "))
    except (OSError, subprocess.SubprocessError) as e:
        log_action(f"  update: failed to run: {e}")
    finally:
        _installed["head_mtime"] = None  # re-read the version even if HEAD's mtime didn't move
        Update.last = {"tag": tag, "ok": ok, "at": int(time.time())}
        Update.running = False
        Handler.busy.release()


def refresh(client):
    """Redraw the panel (and so the page's image) now instead of at the next
    cron run: health, Kuma, NetAlertX up and the result ages are re-read; the
    WIFICANARY/SYNC results stay whatever their last scheduled run left."""
    log_action(f"refresh requested from {client}")
    try:
        run_logged("redraw", [EINK_PYTHON, EINK_SCRIPT], timeout=90, cwd=os.path.dirname(EINK_SCRIPT))
    finally:
        Handler.busy.release()


class Handler(BaseHTTPRequestHandler):
    busy = threading.Lock()  # one action at a time; a refresh frees it when done

    def log_message(self, fmt, *args):
        pass  # keep the journal quiet; errors still print

    def send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def same_origin(self):
        source = self.headers.get("Origin") or self.headers.get("Referer") or ""
        return bool(source) and urlsplit(source).netloc == self.headers.get("Host")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self.send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/version":
            self.send(200, json.dumps(version_status()), "application/json")
        elif path == "/mtime":
            self.send(200, str(screen_mtime()))
        elif path == "/screen.png":
            try:
                with open(SCREEN_PNG, "rb") as f:
                    self.send(200, f.read(), "image/png")
            except OSError:
                self.send(404, T["no_image"])
        else:
            self.send(404, T["not_found"])

    def do_POST(self):
        action = urlsplit(self.path).path.strip("/")
        if action not in ("refresh", "shutdown", "reboot", "update"):
            self.send(404, T["not_found"])
        elif not self.same_origin():
            self.send(403, T["bad_origin"])
        elif not self.busy.acquire(blocking=False):
            self.send(409, T["busy"])
        elif action == "update":
            status = version_status()
            if not status["update"]:
                self.busy.release()
                self.send(409, T["no_update"])
            else:
                Update.running = True
                threading.Thread(target=update, args=(status["latest"], self.client_address[0]),
                                 daemon=True).start()
                self.send(200, T["updating"])
        elif action == "refresh":
            threading.Thread(target=refresh, args=(self.client_address[0],), daemon=True).start()
            self.send(200, T["refreshing"])
        else:
            threading.Thread(target=power, args=(action, self.client_address[0]), daemon=True).start()
            self.send(200, T["shutting_down"] if action == "shutdown" else T["rebooting"])


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Port probes (e.g. a scan from the hub) connect and reset without a
        # request; each one would otherwise dump a traceback into the journal.
        if isinstance(sys.exc_info()[1], ConnectionResetError):
            return
        super().handle_error(request, client_address)


def main():
    threading.Thread(target=LatestRelease.watch, daemon=True).start()
    print(f"listening on :{PORT}", flush=True)
    Server(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
