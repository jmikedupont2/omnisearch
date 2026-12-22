#!/usr/bin/env python3
"""kant-tile/1 exec provider for controlling the OmniSearch OS ISO.

GET  /tile/omnisearch-os/          status page + controls
POST /tile/omnisearch-os/verify    recompute sha256 and compare with .sha256
POST /tile/omnisearch-os/inspect   file(1) + archive/boot metadata
POST /tile/omnisearch-os/boot      start the ISO in QEMU headless (if installed)
POST /tile/omnisearch-os/stop      stop the QEMU instance started here

POST actions are gated by the pastebin's normal session/token guard for exec
tiles; the page includes a token login box for interactive use.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ISO = Path(os.environ.get("OMNISEARCH_ISO", "/mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso"))
SUM = ISO.with_suffix(ISO.suffix + ".sha256")
STATE_DIR = Path(os.environ.get("ISO_CONTROL_STATE", "/mnt/data3/kant/iso-control"))
STATE_FILE = STATE_DIR / "state.json"
QEMU_BIN = os.environ.get("QEMU_SYSTEM_X86_64", "qemu-system-x86_64")
SERIAL_LOG = STATE_DIR / "qemu-serial.log"
QEMU_LOG = STATE_DIR / "qemu.log"
RELEASE_URL = "https://github.com/jmikedupont2/omnisearch/releases/tag/v0.1.0"
DOWNLOAD_URL = "https://github.com/jmikedupont2/omnisearch/releases/download/v0.1.0/omnisearch-os-0.1.0-x86_64-linux.iso"
DOCKERHUB_URL = "https://hub.docker.com/r/h4ckermike/omnisearch-os"


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n")
        tmp.replace(STATE_FILE)
    except Exception:
        pass


def respond(status: int, ctype: str, body: str) -> None:
    payload = {"status": status, "content_type": ctype, "headers": {}, "body": body}
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def expected_hash() -> str:
    try:
        return SUM.read_text().split()[0].strip()
    except Exception:
        return ""


def qemu_alive(state: dict) -> bool:
    pid = state.get("qemu_pid")
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def file_size() -> str:
    try:
        n = ISO.stat().st_size
        return f"{n:,} bytes ({n / (1024 ** 3):.2f} GiB)"
    except Exception:
        return "missing"


def page(state: dict) -> str:
    iso_ok = ISO.is_file()
    qemu = shutil.which(QEMU_BIN)
    alive = qemu_alive(state)
    serial_tail = ""
    try:
        serial_tail = "\n".join(SERIAL_LOG.read_text(errors="replace").splitlines()[-25:])
    except Exception:
        pass
    verify = state.get("last_verify") or {}
    inspect = state.get("last_inspect") or {}
    qemu_note = f"running pid {state.get('qemu_pid')}" if alive else (
        f"available: {qemu}" if qemu else "qemu-system-x86_64 not installed"
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OmniSearch OS · ISO control</title>
<style>
body{{font-family:monospace;background:#0a0f0a;color:#c8facc;margin:0;padding:24px;line-height:1.5}}
a{{color:#6cf}} code,pre{{background:#111a11;border:1px solid #2d4a2d;border-radius:4px;padding:2px 5px}}
pre{{padding:12px;overflow:auto;max-height:260px}}
.card{{border:1px solid #2d4a2d;border-radius:8px;padding:16px;margin:12px 0;background:#0e160e}}
button{{font-family:monospace;background:#1c3b1c;color:#c8facc;border:1px solid #4f8f4f;border-radius:4px;padding:8px 12px;margin:4px;cursor:pointer}}
button:hover{{background:#285428}} .ok{{color:#7dff7d}} .bad{{color:#ff7b7b}} .muted{{color:#8fa88f}}
.row{{display:flex;flex-wrap:wrap;gap:8px}} label{{display:block;margin-top:8px}}
input{{font-family:monospace;background:#111;color:#c8facc;border:1px solid #4f8f4f;padding:6px;width:min(520px,90%)}}
#result{{margin-top:12px}}
</style></head><body>
<h1>OmniSearch OS · ISO control</h1>
<p class="muted">Bootable NixOS live image: pastebin, OmniSearch, gui2proof, observability capture, eBPF/zkperf, ZOS plugins and proof tools.</p>
<div class="card">
  <div><b>ISO:</b> <code>{html.escape(str(ISO))}</code></div>
  <div><b>Present:</b> <span class="{'ok' if iso_ok else 'bad'}">{'yes' if iso_ok else 'no'}</span></div>
  <div><b>Size:</b> {html.escape(file_size())}</div>
  <div><b>Expected SHA-256:</b> <code>{html.escape(expected_hash() or 'no .sha256 beside ISO')}</code></div>
  <div><b>QEMU:</b> <span class="{'ok' if alive else 'muted'}">{html.escape(qemu_note)}</span></div>
  <div><b>Last verify:</b> {html.escape(json.dumps(verify) if verify else 'not run here')}</div>
</div>
<div class="card">
  <div class="row">
    <button onclick="act('verify')">✓ Verify SHA-256</button>
    <button onclick="act('inspect')">🔍 Inspect ISO</button>
    <button onclick="act('boot')">▶ Boot in QEMU</button>
    <button onclick="act('stop')">■ Stop QEMU</button>
    <a href="{DOWNLOAD_URL}" target="_blank" rel="noopener">⇩ Download ISO</a>
    <a href="{RELEASE_URL}" target="_blank" rel="noopener">GitHub release</a>
    <a href="{DOCKERHUB_URL}" target="_blank" rel="noopener">Docker Hub image</a>
  </div>
  <label>Agent bearer token or tile token (for POST actions):
    <input id="token" type="password" placeholder="paste an account token from /account or the deployment tile token" autocomplete="off">
  </label>
  <button onclick="login()">Check token</button>
  <a href="/account" target="_blank" rel="noopener">Create agent account</a>
  <span id="login-status" class="muted"></span>
  <div id="result"><pre>{html.escape(inspect.get('output', 'Press Inspect ISO for metadata.'))}</pre></div>
</div>
<div class="card">
  <b>Serial console (last 25 lines)</b>
  <pre id="serial">{html.escape(serial_tail)}</pre>
</div>
<script>
const base = location.pathname.startsWith('/pastebin/') ? '/pastebin' : '';
function authHeaders() {{
  const token = document.getElementById('token').value.trim();
  if (!token) return {{}};
  return {{'Authorization': 'Bearer ' + token, 'x-tile-token': token}};
}}
async function login() {{
  const r = await fetch(base + '/api/whoami', {{headers: authHeaders()}});
  document.getElementById('login-status').textContent = r.ok ? 'token accepted' : 'token rejected (' + r.status + ')';
}}
async function act(op) {{
  const r = await fetch(base + '/tile/omnisearch-os/' + op, {{
    method: 'POST', headers: {{'content-type': 'application/json', ...authHeaders()}}, body: '{{}}'
  }});
  const text = await r.text();
  document.getElementById('result').innerHTML = r.status === 401
    ? '<p class="bad">Paste an agent token (create one at /account) or the deployment tile token, then press again.</p>'
    : '<div class="' + (r.ok ? 'ok' : 'bad') + '">' + r.status + '</div>' + text;
  if (r.ok && op === 'boot') {{ setTimeout(() => location.reload(), 1200); }}
}}
</script>
</body></html>"""


def action_verify(state: dict) -> tuple[int, str]:
    if not ISO.is_file():
        return 404, "<p class='bad'>ISO not found</p>"
    expected = expected_hash()
    if not expected:
        return 409, "<p class='bad'>No .sha256 file next to the ISO</p>"
    got = sha256_file(ISO)
    ok = got == expected
    state["last_verify"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "sha256": got, "expected": expected, "ok": ok}
    save_state(state)
    return (200 if ok else 409), (
        f"<p class='{'ok' if ok else 'bad'}'>SHA-256 {'matches' if ok else 'MISMATCH'}</p>"
        f"<pre>{html.escape(got)}\nexpected: {html.escape(expected)}</pre>"
    )


def action_inspect(state: dict) -> tuple[int, str]:
    if not ISO.is_file():
        return 404, "<p class='bad'>ISO not found</p>"
    out = [f"path: {ISO}", f"size: {file_size()}"]
    file_bin = shutil.which("file")
    if file_bin:
        out.append(subprocess.run([file_bin, str(ISO)], capture_output=True, text=True, timeout=10).stdout.strip())
    xorriso = shutil.which("xorriso")
    if xorriso:
        p = subprocess.run([xorriso, "-indev", str(ISO), "-report_el_torito", "plain"],
                           capture_output=True, text=True, timeout=20)
        out.append("\n".join(line for line in p.stdout.splitlines()
                             if "El Torito" in line or "Volume id" in line or "boot img" in line))
    text = "\n".join(x for x in out if x)
    state["last_inspect"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "output": text}
    save_state(state)
    return 200, f"<pre>{html.escape(text)}</pre>"


def action_boot(state: dict) -> tuple[int, str]:
    if not ISO.is_file():
        return 404, "<p class='bad'>ISO not found</p>"
    qemu = shutil.which(QEMU_BIN)
    if not qemu:
        return 503, "<p class='bad'>qemu-system-x86_64 is not installed on the host</p>"
    if qemu_alive(state):
        return 200, f"<p class='ok'>QEMU already running (pid {state['qemu_pid']})</p>"
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log = QEMU_LOG.open("ab")
    cmd = [qemu, "-m", "2048", "-smp", "2", "-display", "none",
           "-serial", f"file:{SERIAL_LOG}", "-monitor", "none",
           "-no-reboot", "-cdrom", str(ISO), "-boot", "d"]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                            start_new_session=True, close_fds=True)
    log.close()
    state["qemu_pid"] = proc.pid
    state["qemu_started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save_state(state)
    time.sleep(1.5)
    if proc.poll() is not None:
        return 500, f"<p class='bad'>QEMU exited with {proc.returncode}</p><pre>{html.escape(QEMU_LOG.read_text(errors='replace')[-2000:])}</pre>"
    return 200, f"<p class='ok'>QEMU started (pid {proc.pid}); serial → {html.escape(str(SERIAL_LOG))}</p>"


def action_stop(state: dict) -> tuple[int, str]:
    pid = state.get("qemu_pid")
    if not isinstance(pid, int) or pid <= 0:
        return 200, "<p class='muted'>QEMU is not running</p>"
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.5)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    except OSError:
        pass
    state.pop("qemu_pid", None)
    save_state(state)
    return 200, f"<p class='ok'>Stopped QEMU pid {pid}</p>"


def main() -> int:
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except Exception:
        respond(400, "text/plain; charset=utf-8", "bad tile request JSON\n")
        return 0
    method = str(request.get("method") or "GET").upper()
    tail = str(request.get("path") or "").strip("/")
    state = load_state()
    if method == "GET" and tail == "":
        respond(200, "text/html; charset=utf-8", page(state))
        return 0
    if method == "POST":
        if tail == "verify":
            status, body = action_verify(state)
        elif tail == "inspect":
            status, body = action_inspect(state)
        elif tail == "boot":
            status, body = action_boot(state)
        elif tail == "stop":
            status, body = action_stop(state)
        else:
            status, body = 404, f"<p class='bad'>unknown action: {html.escape(tail)}</p>"
        respond(status, "text/html; charset=utf-8", body)
        return 0
    respond(404, "text/plain; charset=utf-8", "not found\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
