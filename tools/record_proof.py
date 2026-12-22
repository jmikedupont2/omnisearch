#!/usr/bin/env python3
"""Record a GUI session and connect the recordings into one verifiable proof.

A bundle contains:
  screen/recording.mp4   screen capture (Xvfb + Chromium + ffmpeg x11grab)
  screen/poster.png      a frame extracted from the recording
  screen/target.html     the page rendered for the capture
  telemetry.jsonl        /proc descendant samples (PIDs, RSS, threads)
  ebpf.json              kprobe program/link/sample evidence (zkperf_regs.bpf.o)
  zkperf-regs.jsonl      register snapshots from zkperf-regs-record
  zkperf-perf.txt        perf counters for the captured process
  gui2proof.json         live gui2proof-tile + observability-capture evidence
  proof_graph.nt         N-Triples linking the proof to every artifact hash
  proof.json             manifest, checks, commitment, verdict
  index.html             human-readable proof page

Usage:
  tools/record_proof.py record --url http://127.0.0.1:8090/omnisearch --seconds 5
  tools/record_proof.py verify --bundle proofs/<session-id>
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

PROTOCOL = "kant-proof-recording/1"
PROOF_NS = "http://dasl.org/proof#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"

REPO = Path(__file__).resolve().parent.parent
DEFAULT_OUT_ROOT = REPO / "proofs"
DEFAULT_CHROME = "/nix/store/i3aw8mzwbwwhjf4bk1ilidxkhv4qd30w-chromium-unwrapped-158.0.8127.107/libexec/chromium/chromium"
DEFAULT_BPF_OBJ = "/home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o"
DEFAULT_ZKPERF_REGS = "/home/mdupont/.local/bin/zkperf-regs-record"
DEFAULT_EBPF_MONITOR = "/home/mdupont/.local/bin/ebpf_monitor"
FALLBACK_EBPF_MONITOR = "/home/mdupont/projects/fast/deploy/observability/ebpf_monitor"
DEFAULT_GUI2PROOF = "http://127.0.0.1:8404"
DEFAULT_CAPTURE = "http://127.0.0.1:8412"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def session_id() -> str:
    return time.strftime("session-%Y%m%dT%H%M%SZ", time.gmtime())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def which(name: str) -> str | None:
    return shutil.which(name)


def find_ebpf_monitor(explicit: str | None) -> str | None:
    for candidate in (explicit, os.environ.get("EBPF_MONITOR"), DEFAULT_EBPF_MONITOR, FALLBACK_EBPF_MONITOR):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_chrome(explicit: str | None) -> str | None:
    for candidate in (explicit, os.environ.get("GUI2LEAN4_BROWSER"), DEFAULT_CHROME):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = which(name)
        if found:
            return found
    return None


def http_json(url: str, timeout: float = 5.0):
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            try:
                return {"ok": True, "status": resp.status, "json": json.loads(body), "url": url}
            except Exception:
                return {"ok": True, "status": resp.status, "text": body.decode("utf-8", "replace"), "url": url}
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc)}


def fetch_html(url: str, timeout: float = 8.0) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def proc_children(pid: int) -> list[int]:
    out: list[int] = []
    task_dir = Path(f"/proc/{pid}/task")
    try:
        for t in task_dir.iterdir():
            try:
                txt = (t / "children").read_text().strip()
            except OSError:
                continue
            if txt:
                out.extend(int(x) for x in txt.split())
    except OSError:
        pass
    return out


def read_proc_info(pid: int):
    try:
        comm = Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return None
    rss_kb = 0
    threads = 0
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
            elif line.startswith("Threads:"):
                threads = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        cmdline = ""
    return {"pid": pid, "comm": comm, "cmdline": cmdline, "rss_kb": rss_kb, "threads": threads}


def descendants(root_pid: int) -> list[dict]:
    seen: list[dict] = []
    stack = [root_pid]
    visited: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in visited:
            continue
        visited.add(pid)
        info = read_proc_info(pid)
        if info is None:
            continue
        seen.append(info)
        stack.extend(proc_children(pid))
    return seen


def free_display(start: int = 90, end: int = 130) -> int:
    for n in range(start, end):
        if not Path(f"/tmp/.X{n}-lock").exists() and not Path(f"/tmp/.X11-unix/X{n}").exists():
            return n
    raise RuntimeError("no free X display number")


def terminate_group(proc: subprocess.Popen | None, sig=signal.SIGTERM) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            pass


def run_sudo_capture(args: list[str], timeout: float) -> subprocess.Popen | None:
    """Run a root monitor if passwordless sudo works, else None."""
    probe = subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if probe.returncode != 0:
        return None
    return subprocess.Popen(
        ["sudo", "-n"] + args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def parse_perf(path: Path) -> dict:
    res = {"cycles": 0, "instructions": 0, "context_switches": 0, "page_faults": 0,
           "branches": 0, "branch_misses": 0, "not_counted": 0}
    if not path.exists():
        return res
    for line in path.read_text(errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "<not counted>" in s:
            if "<not counted>" in s:
                res["not_counted"] += 1
            continue
        parts = s.split()
        if len(parts) < 2 or not parts[0][0].isdigit():
            continue
        try:
            val = int(parts[0].replace(",", ""))
        except ValueError:
            continue
        ev = parts[1].lower()
        if "cycles" in ev and "cpu_atom" not in ev:
            res["cycles"] += val
        elif "cycles" in ev and res["cycles"] == 0:
            res["cycles"] += val
        elif "instructions" in ev and "cpu_atom" not in ev:
            res["instructions"] += val
        elif "instructions" in ev and res["instructions"] == 0:
            res["instructions"] += val
        elif "context-switches" in ev:
            res["context_switches"] += val
        elif "page-faults" in ev:
            res["page_faults"] += val
        elif ev.startswith("branches"):
            res["branches"] += val
        elif "branch-misses" in ev:
            res["branch_misses"] += val
    return res


def parse_telemetry(path: Path) -> dict:
    samples = 0
    peak_rss = 0
    peak_threads = 0
    max_procs = 0
    pids: set[int] = set()
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            samples += 1
            peak_rss = max(peak_rss, int(row.get("rss_kb") or 0))
            peak_threads = max(peak_threads, int(row.get("threads") or 0))
            max_procs = max(max_procs, int(row.get("procs") or 0))
            for p in row.get("pids") or []:
                if isinstance(p.get("pid"), int):
                    pids.add(p["pid"])
    return {"samples": samples, "peak_rss_kb": peak_rss, "peak_threads": peak_threads,
            "max_procs": max_procs, "pids": sorted(pids)}


def ffprobe_info(path: Path) -> dict:
    ffprobe = which("ffprobe")
    if not ffprobe or not path.exists():
        return {}
    p = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,nb_frames,duration:format=duration,size",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=15,
    )
    if p.returncode != 0:
        return {"error": p.stderr.strip()[:300]}
    try:
        return json.loads(p.stdout or "{}")
    except Exception as exc:
        return {"error": str(exc)}


def nt_lit(value) -> str:
    return json.dumps(str(value), ensure_ascii=True)


def build_turtle(sid: str, artifacts: dict, commitment: str) -> str:
    subj = f"urn:proof:recording:{sid}"
    lines = [
        f"<{subj}> <{RDF_TYPE}> <{PROOF_NS}RecordingProof> .",
        f"<{subj}> <{PROOF_NS}session> {nt_lit(sid)} .",
        f"<{subj}> <{PROOF_NS}commitment> {nt_lit('sha256:' + commitment)} .",
    ]
    for kind, meta in sorted(artifacts.items()):
        art = f"urn:proof:recording:{sid}:artifact:{kind}"
        lines.append(f"<{subj}> <{PROOF_NS}hasArtifact> <{art}> .")
        lines.append(f"<{art}> <{RDF_TYPE}> <{PROOF_NS}RecordingArtifact> .")
        lines.append(f"<{art}> <{PROOF_NS}kind> {nt_lit(kind)} .")
        lines.append(f"<{art}> <{PROOF_NS}path> {nt_lit(meta.get('path', ''))} .")
        lines.append(f"<{art}> <{PROOF_NS}sha256> {nt_lit(meta.get('sha256', ''))} .")
        lines.append(f"<{art}> <{PROOF_NS}bytes> {nt_lit(meta.get('bytes', 0))} .")
        if meta.get("layer"):
            lines.append(f"<{art}> <{PROOF_NS}layer> {nt_lit(meta.get('layer'))} .")
        if meta.get("verdict"):
            lines.append(f"<{art}> <{PROOF_NS}verdict> {nt_lit(meta.get('verdict'))} .")
    return "\n".join(lines) + "\n"


def compute_commitment(artifacts: dict) -> str:
    payload = sorted(
        (name, str(meta.get("sha256", "")), int(meta.get("bytes", 0)))
        for name, meta in artifacts.items()
    )
    blob = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return sha256_bytes(blob)


def artifact(path: Path, bundle: Path, layer: str, **extra) -> dict:
    rel = str(path.relative_to(bundle))
    meta = {
        "path": rel,
        "bytes": path.stat().st_size if path.exists() else 0,
        "sha256": sha256_file(path) if path.exists() else None,
        "layer": layer,
        "exists": path.exists(),
    }
    meta.update(extra)
    return meta


def fetch_gui2proof(gui2proof: str, capture: str) -> dict:
    data = {
        "gui2proof_url": gui2proof,
        "capture_url": capture,
        "collected_at": now_iso(),
        "health": http_json(f"{gui2proof}/api/health"),
        "targets": http_json(f"{gui2proof}/api/targets"),
        "status": http_json(f"{gui2proof}/api/status", timeout=8),
        "capture_health": http_json(f"{capture}/health"),
        "capture_proof": http_json(f"{capture}/api/proof", timeout=15),
    }
    health = data["health"].get("json") or {}
    cap = data["capture_proof"].get("json") or {}
    if data["health"].get("ok"):
        data["gui2proof_ok"] = health.get("status") == "up"
        data["gui2proof_targets"] = health.get("targets") or []
    else:
        data["gui2proof_ok"] = False
    if data["capture_proof"].get("ok"):
        data["capture_verdict"] = cap.get("verdict")
        data["capture_checks"] = (cap.get("summary") or {}).get("checks")
        data["capture_passed"] = (cap.get("summary") or {}).get("passed")
        data["capture_failed"] = (cap.get("summary") or {}).get("failed")
        data["capture_chain_id"] = cap.get("chain_id")
        data["capture_bundle"] = ((cap.get("proof") or {}).get("artifacts") or {}).get("bundle_dir")
    else:
        data["capture_verdict"] = None
        data["capture_failed"] = None
    return data


def cmd_record(args) -> int:
    out_root = Path(args.out_root).resolve()
    sid = args.session or session_id()
    bundle = out_root / sid
    if bundle.exists() and not args.force:
        print(f"record_proof: bundle exists: {bundle} (use --force)", file=sys.stderr)
        return 2
    if bundle.exists() and args.force:
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True, exist_ok=True)
    screen_dir = bundle / "screen"
    screen_dir.mkdir(exist_ok=True)

    chrome = find_chrome(args.chrome)
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        print("record_proof: ffmpeg not found", file=sys.stderr)
        return 2
    if not chrome:
        print("record_proof: chromium/chrome not found", file=sys.stderr)
        return 2
    if not which("Xvfb"):
        print("record_proof: Xvfb not found", file=sys.stderr)
        return 2

    width, height = args.width, args.height
    seconds = max(1.0, float(args.seconds))

    target_html = screen_dir / "target.html"
    if args.html_file:
        shutil.copyfile(args.html_file, target_html)
    else:
        target_html.write_text(fetch_html(args.url), encoding="utf-8")

    # 1. Start the virtual display and render the target page.
    display_num = free_display()
    display = f":{display_num}"
    xvfb = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", f"{width}x{height}x24", "-nolisten", "tcp"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    sock = Path(f"/tmp/.X11-unix/X{display_num}")
    deadline = time.time() + 6
    while time.time() < deadline and not sock.exists():
        if xvfb.poll() is not None:
            break
        time.sleep(0.1)
    if not sock.exists():
        terminate_group(xvfb)
        print(f"record_proof: Xvfb {display} failed to start", file=sys.stderr)
        return 1

    profile = bundle / "screen" / ".chromium-profile"
    chrome_log = open(bundle / "screen" / "chromium.log", "w", encoding="utf-8")
    env = os.environ.copy()
    env["DISPLAY"] = display
    chrome_proc = subprocess.Popen(
        [
            chrome, "--test-type", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
            "--no-first-run", f"--user-data-dir={profile}", f"--window-size={width},{height}",
            "--window-position=0,0", f"--app=file://{target_html}",
        ],
        stdin=subprocess.DEVNULL, stdout=chrome_log, stderr=subprocess.STDOUT,
        env=env, start_new_session=True,
    )
    warmup = max(1.0, float(args.warmup))
    time.sleep(warmup)
    target_pid = chrome_proc.pid
    if chrome_proc.poll() is not None:
        terminate_group(xvfb)
        chrome_log.close()
        print("record_proof: chromium exited before capture", file=sys.stderr)
        return 1

    # 2. Start privileged monitors against the target process.
    bpf_json = bundle / "ebpf.json"
    zk_regs = bundle / "zkperf-regs.jsonl"
    zk_perf = bundle / "zkperf-perf.txt"
    monitors: dict[str, subprocess.Popen | None] = {
        "ebpf": None, "zkperf_regs": None, "perf": None,
    }
    ebpf_monitor = find_ebpf_monitor(args.ebpf_monitor)
    zkperf_bin = args.zkperf_regs if Path(args.zkperf_regs).is_file() else None
    perf_bin = which("perf")
    if ebpf_monitor and Path(args.bpf_obj).is_file():
        monitors["ebpf"] = run_sudo_capture(
            ["timeout", "-s", "INT", str(int(seconds) + 3) + "s", ebpf_monitor,
             "--pid", str(target_pid), "--obj", args.bpf_obj,
             "--out", str(bpf_json), "--timeout", str(int(seconds) + 1)],
            seconds + 3,
        )
    if zkperf_bin:
        monitors["zkperf_regs"] = run_sudo_capture(
            ["timeout", "-s", "INT", str(int(seconds) + 3) + "s", zkperf_bin,
             "--pid", str(target_pid), "-d", str(int(seconds)), "-o", str(zk_regs)],
            seconds + 3,
        )
    if perf_bin:
        monitors["perf"] = run_sudo_capture(
            ["timeout", "-s", "INT", str(int(seconds) + 2) + "s", perf_bin, "stat",
             "-p", str(target_pid), "-e",
             "cycles,instructions,context-switches,page-faults,branches,branch-misses",
             "-o", str(zk_perf)],
            seconds + 2,
        )

    # 3. Record the virtual screen and sample telemetry concurrently.
    tel_path = bundle / "telemetry.jsonl"
    tel_fp = open(tel_path, "w", encoding="utf-8")
    stop = threading.Event()
    sample_lock = threading.Lock()
    sample_rows = [0]

    def sample_loop():
        while not stop.is_set():
            rows = []
            for root in (target_pid, xvfb.pid):
                for info in descendants(root):
                    rows.append(info)
            # de-duplicate by pid
            by_pid = {r["pid"]: r for r in rows}
            rows = list(by_pid.values())
            if rows:
                row = {
                    "ts": now_iso(),
                    "procs": len(rows),
                    "rss_kb": sum(r["rss_kb"] for r in rows),
                    "threads": sum(r["threads"] for r in rows),
                    "pids": [{"pid": r["pid"], "comm": r["comm"], "rss_kb": r["rss_kb"],
                              "threads": r["threads"]} for r in rows[:24]],
                }
                with sample_lock:
                    tel_fp.write(json.dumps(row, separators=(",", ":")) + "\n")
                    tel_fp.flush()
                    sample_rows[0] += 1
            stop.wait(0.25)

    sampler = threading.Thread(target=sample_loop, daemon=True)
    sampler.start()
    recording = screen_dir / "recording.mp4"
    ff = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "x11grab", "-video_size", f"{width}x{height}", "-framerate", str(args.fps),
            "-i", display, "-t", f"{seconds:.2f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(recording),
        ],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds + 25,
    )
    (bundle / "screen" / "ffmpeg.log").write_text((ff.stderr or "") + (ff.stdout or ""), encoding="utf-8")
    time.sleep(0.4)
    stop.set()
    sampler.join(timeout=2)

    # 4. Stop monitors/browser/Xvfb and collect outputs.
    for name, proc in monitors.items():
        if proc is not None:
            try:
                proc.wait(timeout=seconds + 5)
            except Exception:
                terminate_group(proc)
    terminate_group(chrome_proc)
    terminate_group(xvfb)
    chrome_log.close()
    shutil.rmtree(profile, ignore_errors=True)

    # 5. Poster frame.
    poster = screen_dir / "poster.png"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "0.5",
         "-i", str(recording), "-frames:v", "1", str(poster)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
    )

    # 6. gui2proof + deep-proof capture evidence.
    g2p = fetch_gui2proof(args.gui2proof_url.rstrip("/"), args.capture_url.rstrip("/"))
    g2p_path = bundle / "gui2proof.json"
    g2p_path.write_text(json.dumps(g2p, indent=2) + "\n", encoding="utf-8")

    # 7. Analyze evidence and build artifact manifest.
    probe = ffprobe_info(recording)
    tel_summary = parse_telemetry(tel_path)
    ebpf_data = {}
    if bpf_json.exists():
        try:
            ebpf_data = json.loads(bpf_json.read_text(encoding="utf-8"))
        except Exception:
            ebpf_data = {}
    zk_snapshots = sum(1 for l in zk_regs.read_text(errors="replace").splitlines() if l.strip()) if zk_regs.exists() else 0
    if zk_regs.exists():
        # The register snapshots are dense; store them deterministically compressed.
        gz_path = zk_regs.with_suffix(zk_regs.suffix + ".gz")
        gz_path.write_bytes(gzip.compress(zk_regs.read_bytes(), compresslevel=6, mtime=0))
        zk_regs.unlink()
        zk_regs = gz_path
    perf_summary = parse_perf(zk_perf)

    artifacts = {
        "screen_recording": artifact(recording, bundle, "screen", mime="video/mp4", ffprobe=probe),
        "screen_poster": artifact(poster, bundle, "screen", mime="image/png"),
        "screen_target_html": artifact(target_html, bundle, "screen", mime="text/html", url=args.url),
        "telemetry": artifact(tel_path, bundle, "telemetry", **tel_summary),
        "ebpf": artifact(bpf_json, bundle, "ebpf",
                         sample_count=int(ebpf_data.get("sample_count") or 0),
                         links_attached=int(ebpf_data.get("links_attached") or 0),
                         program_id=ebpf_data.get("program_id")),
        "zkperf_regs": artifact(zk_regs, bundle, "zkperf", snapshots=zk_snapshots),
        "zkperf_perf": artifact(zk_perf, bundle, "zkperf", **perf_summary),
        "gui2proof": artifact(g2p_path, bundle, "gui2proof",
                              verdict=g2p.get("capture_verdict"),
                              gui2proof_ok=bool(g2p.get("gui2proof_ok")),
                              capture_failed=g2p.get("capture_failed")),
    }

    # 8. Checks and commitment.
    checks = []

    def add(cid: str, what: str, ok: bool, evidence: str):
        checks.append({"id": cid, "what": what, "ok": bool(ok), "evidence": evidence})

    rec_dur = 0.0
    try:
        rec_dur = float((probe.get("format") or {}).get("duration") or 0.0)
    except Exception:
        rec_dur = 0.0
    add("screen_recording_exists", "screen recording exists and is non-empty",
        recording.exists() and recording.stat().st_size > 0,
        f"{recording.stat().st_size if recording.exists() else 0} bytes")
    add("screen_recording_duration", "screen recording has a positive duration and video stream",
        rec_dur >= max(0.5, seconds * 0.5) and bool(probe.get("streams")),
        f"duration={rec_dur:.2f}s streams={len(probe.get('streams') or [])} codec={(probe.get('streams') or [{}])[0].get('codec_name')}")
    add("screen_poster_exists", "poster frame extracted from the recording",
        poster.exists() and poster.stat().st_size > 0,
        f"{poster.stat().st_size if poster.exists() else 0} bytes")
    add("telemetry_sampled", "telemetry has /proc descendant samples",
        tel_summary["samples"] > 0 and tel_summary["peak_rss_kb"] > 0,
        f"samples={tel_summary['samples']} peak_rss_kb={tel_summary['peak_rss_kb']} peak_threads={tel_summary['peak_threads']}")
    add("ebpf_attached_and_sampled", "eBPF kprobe program attached and recorded samples",
        bool(ebpf_data.get("loaded")) and int(ebpf_data.get("links_attached") or 0) > 0 and int(ebpf_data.get("sample_count") or 0) > 0,
        f"loaded={ebpf_data.get('loaded')} links={ebpf_data.get('links_attached')} samples={ebpf_data.get('sample_count')} program_id={ebpf_data.get('program_id')}")
    add("zkperf_register_snapshots", "zkperf recorded x86_64 register snapshots",
        zk_snapshots > 0,
        f"snapshots={zk_snapshots} bytes={zk_regs.stat().st_size if zk_regs.exists() else 0}")
    add("zkperf_perf_counters", "perf recorded hardware counters for the target",
        perf_summary["cycles"] > 0 or perf_summary["instructions"] > 0,
        f"cycles={perf_summary['cycles']} instructions={perf_summary['instructions']} context_switches={perf_summary['context_switches']}")
    add("gui2proof_reachable", "gui2proof-tile health answers up with targets",
        bool(g2p.get("gui2proof_ok")) and bool(g2p.get("gui2proof_targets")),
        f"ok={g2p.get('gui2proof_ok')} targets={','.join(g2p.get('gui2proof_targets') or [])}")
    add("gui2proof_capture_proof_pass", "gui2proof observability capture deep proof is PASS",
        g2p.get("capture_verdict") == "PASS" and int(g2p.get("capture_failed") or 0) == 0,
        f"verdict={g2p.get('capture_verdict')} checks={g2p.get('capture_checks')} passed={g2p.get('capture_passed')} failed={g2p.get('capture_failed')} chain={g2p.get('capture_chain_id')}")

    # The graph links the proof to every artifact hash.
    # Commitment is computed over artifact hashes only, then the graph is written.
    commitment = compute_commitment(artifacts)
    graph_path = bundle / "proof_graph.nt"
    graph_text = build_turtle(sid, artifacts, commitment)
    graph_path.write_text(graph_text, encoding="utf-8")
    artifacts["proof_graph"] = artifact(graph_path, bundle, "proof")

    # Recompute after adding graph? The graph itself records the artifact commitment;
    # artifact manifest commitment remains over the evidence artifacts above.
    add("proof_graph_linked", "N-Triples graph links proof, artifacts, sha256s, and commitment",
        graph_path.exists() and sid in graph_text and all(
            (meta.get("sha256") or "") in graph_text for k, meta in artifacts.items() if k != "proof_graph"),
        f"graph bytes={graph_path.stat().st_size} artifacts={len(artifacts)}")
    verdict = "PASS" if all(c["ok"] for c in checks) else "FAIL"

    proof = {
        "protocol": PROTOCOL,
        "session_id": sid,
        "created_at": now_iso(),
        "target_url": args.url,
        "duration_seconds": seconds,
        "screen": {"width": width, "height": height, "fps": args.fps, "display": display},
        "target_pid": target_pid,
        "commitment": "sha256:" + commitment,
        "verdict": verdict,
        "pass": verdict == "PASS",
        "checks": checks,
        "summary": {
            "checks": len(checks),
            "passed": sum(1 for c in checks if c["ok"]),
            "failed": sum(1 for c in checks if not c["ok"]),
        },
        "artifacts": artifacts,
        "gui2proof": {
            "gui2proof_url": args.gui2proof_url,
            "capture_url": args.capture_url,
            "gui2proof_ok": bool(g2p.get("gui2proof_ok")),
            "capture_verdict": g2p.get("capture_verdict"),
            "capture_chain_id": g2p.get("capture_chain_id"),
            "capture_failed": g2p.get("capture_failed"),
        },
    }
    (bundle / "proof.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    write_index(bundle, proof)
    write_root_index(out_root)

    print(json.dumps({
        "session_id": sid,
        "bundle": str(bundle),
        "commitment": proof["commitment"],
        "verdict": verdict,
        "checks": proof["summary"],
        "recording": str(recording),
    }, indent=2))
    return 0 if verdict == "PASS" else 1


def verify_bundle(bundle: Path) -> dict:
    proof_path = bundle / "proof.json"
    checks = []

    def add(cid: str, what: str, ok: bool, evidence: str):
        checks.append({"id": cid, "what": what, "ok": bool(ok), "evidence": evidence})

    if not proof_path.exists():
        add("proof_json_exists", "proof.json exists", False, f"missing {proof_path}")
        return {"bundle": str(bundle), "verdict": "FAIL", "checks": checks}
    try:
        proof = json.loads(proof_path.read_text(encoding="utf-8"))
    except Exception as exc:
        add("proof_parse", "proof.json parses", False, str(exc))
        return {"bundle": str(bundle), "verdict": "FAIL", "checks": checks}
    add("protocol", "protocol is " + PROTOCOL, proof.get("protocol") == PROTOCOL, str(proof.get("protocol")))
    artifacts = proof.get("artifacts") or {}
    all_ok = True
    for name, meta in artifacts.items():
        p = bundle / str(meta.get("path") or "")
        exists = p.exists()
        actual_size = p.stat().st_size if exists else -1
        actual_hash = sha256_file(p) if exists else None
        ok = (exists and actual_size == meta.get("bytes") and actual_hash == meta.get("sha256"))
        if not ok:
            all_ok = False
        add(f"artifact_{name}", f"{name} exists with recorded bytes and sha256", ok,
            f"path={meta.get('path')} bytes={actual_size}/{meta.get('bytes')} sha={str(actual_hash)[:16]}/{str(meta.get('sha256'))[:16]}")
    # commitment over evidence artifacts (excluding the graph itself)
    evidence = {k: v for k, v in artifacts.items() if k != "proof_graph"}
    commitment = compute_commitment(evidence)
    add("commitment", "artifact commitment matches proof.json",
        proof.get("commitment") == "sha256:" + commitment,
        f"computed=sha256:{commitment[:16]} recorded={str(proof.get('commitment'))[:24]}")
    graph_path = bundle / str((artifacts.get("proof_graph") or {}).get("path") or "proof_graph.nt")
    graph_text = graph_path.read_text(errors="replace") if graph_path.exists() else ""
    add("graph_links_artifacts", "proof_graph.nt links proof, commitment, and artifact hashes",
        bool(graph_text) and proof.get("session_id", "") in graph_text
        and commitment in graph_text
        and all((m.get("sha256") or "") in graph_text for k, m in evidence.items()),
        f"graph={graph_path.name} bytes={len(graph_text)}")
    # Re-check live evidence summaries from artifacts.
    try:
        eb = json.loads((bundle / str(artifacts["ebpf"]["path"])).read_text())
        add("ebpf_samples", "eBPF samples > 0", int(eb.get("sample_count") or 0) > 0,
            f"samples={eb.get('sample_count')} links={eb.get('links_attached')} loaded={eb.get('loaded')}")
    except Exception as exc:
        add("ebpf_samples", "eBPF samples > 0", False, str(exc))
    try:
        regs_path = bundle / str(artifacts["zkperf_regs"]["path"])
        if str(regs_path).endswith(".gz"):
            with gzip.open(regs_path, "rt", errors="replace") as fh:
                regs = fh.read().splitlines()
        else:
            regs = regs_path.read_text(errors="replace").splitlines()
        snap = sum(1 for l in regs if l.strip())
        add("zkperf_snapshots", "zkperf register snapshots > 0", snap > 0, f"snapshots={snap}")
    except Exception as exc:
        add("zkperf_snapshots", "zkperf register snapshots > 0", False, str(exc))
    try:
        perf = parse_perf(bundle / str(artifacts["zkperf_perf"]["path"]))
        add("zkperf_perf", "perf counters recorded", perf["cycles"] > 0 or perf["instructions"] > 0,
            f"cycles={perf['cycles']} instructions={perf['instructions']}")
    except Exception as exc:
        add("zkperf_perf", "perf counters recorded", False, str(exc))
    try:
        tel = parse_telemetry(bundle / str(artifacts["telemetry"]["path"]))
        add("telemetry_samples", "telemetry samples > 0", tel["samples"] > 0,
            f"samples={tel['samples']} peak_rss_kb={tel['peak_rss_kb']}")
    except Exception as exc:
        add("telemetry_samples", "telemetry samples > 0", False, str(exc))
    try:
        g2p = json.loads((bundle / str(artifacts["gui2proof"]["path"])).read_text())
        add("gui2proof_capture", "gui2proof capture proof PASS and gui2proof reachable",
            g2p.get("capture_verdict") == "PASS" and bool(g2p.get("gui2proof_ok")) and int(g2p.get("capture_failed") or 0) == 0,
            f"gui2proof_ok={g2p.get('gui2proof_ok')} verdict={g2p.get('capture_verdict')} failed={g2p.get('capture_failed')}")
    except Exception as exc:
        add("gui2proof_capture", "gui2proof capture proof PASS and gui2proof reachable", False, str(exc))

    ok = all(c["ok"] for c in checks)
    verdict = "PASS" if ok else "FAIL"
    return {
        "bundle": str(bundle),
        "session_id": proof.get("session_id"),
        "commitment": proof.get("commitment"),
        "verified_at": now_iso(),
        "verdict": verdict,
        "pass": ok,
        "summary": {"checks": len(checks), "passed": sum(1 for c in checks if c["ok"]),
                    "failed": sum(1 for c in checks if not c["ok"])},
        "checks": checks,
    }


def cmd_verify(args) -> int:
    bundle = Path(args.bundle).resolve()
    report = verify_bundle(bundle)
    print(json.dumps(report, indent=2))
    return 0 if report.get("verdict") == "PASS" else 1


def write_index(bundle: Path, proof: dict) -> None:
    def esc(v) -> str:
        import html
        return html.escape("" if v is None else str(v))

    rows = "".join(
        f"<tr><td><code>{esc(c['id'])}</code></td><td>{esc(c['what'])}</td>"
        f"<td class=\"{'ok' if c['ok'] else 'bad'}\">{'PASS' if c['ok'] else 'FAIL'}</td>"
        f"<td>{esc(c['evidence'])}</td></tr>"
        for c in proof.get("checks", [])
    )
    art_rows = "".join(
        f"<tr><td>{esc(name)}</td><td><a href=\"{esc(meta.get('path'))}\">{esc(meta.get('path'))}</a></td>"
        f"<td>{esc(meta.get('layer'))}</td><td>{esc(meta.get('bytes'))}</td>"
        f"<td><code>{esc((meta.get('sha256') or '')[:16])}…</code></td></tr>"
        for name, meta in proof.get("artifacts", {}).items()
    )
    g = proof.get("gui2proof", {})
    html_doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Recording Proof · {esc(proof.get('session_id'))}</title>
<style>
:root{{--bg:#0b0f14;--card:#141a24;--line:#283244;--ink:#e6edf7;--dim:#8d9ab5;--acc:#4cc9f0;--ok:#8fe3a8;--bad:#ff8a8a}}
*{{box-sizing:border-box}} body{{margin:0;padding:20px;background:var(--bg);color:var(--ink);font:13px/1.5 ui-monospace,Menlo,monospace}}
h1{{color:var(--acc);font-size:20px}} h2{{color:var(--acc);font-size:14px;border-bottom:1px solid var(--line);padding-bottom:4px}}
table{{width:100%;border-collapse:collapse}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--dim);font-size:11px;text-transform:uppercase}} code{{color:#cfe9f5;word-break:break-all}}
.ok{{color:var(--ok)}} .bad{{color:var(--bad)}} a{{color:var(--acc)}}
video{{max-width:100%;border:1px solid var(--line);border-radius:6px}}
.chips{{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}} .chip{{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:7px 11px}}
.chip b{{display:block;font-size:16px}} .chip span{{color:var(--dim);font-size:11px}}
</style></head><body>
<p><a href="../">← all proofs</a></p>
<h1>Recording Proof · {esc(proof.get('session_id'))}</h1>
<p>target <code>{esc(proof.get('target_url'))}</code> · commitment <code>{esc(proof.get('commitment'))}</code></p>
<div class="chips">
<div class="chip"><b class="{'ok' if proof.get('pass') else 'bad'}">{esc(proof.get('verdict'))}</b><span>verdict</span></div>
<div class="chip"><b>{esc((proof.get('summary') or {}).get('passed'))}/{esc((proof.get('summary') or {}).get('checks'))}</b><span>checks</span></div>
<div class="chip"><b>{esc(proof.get('duration_seconds'))}s</b><span>duration</span></div>
<div class="chip"><b>{esc(g.get('capture_verdict'))}</b><span>gui2proof capture</span></div>
</div>
<h2>screen recording</h2>
<video controls poster="screen/poster.png" src="screen/recording.mp4"></video>
<h2>checks</h2>
<table><thead><tr><th>check</th><th>what</th><th>verdict</th><th>evidence</th></tr></thead><tbody>{rows}</tbody></table>
<h2>artifacts</h2>
<table><thead><tr><th>artifact</th><th>path</th><th>layer</th><th>bytes</th><th>sha256</th></tr></thead><tbody>{art_rows}</tbody></table>
<p><a href="proof.json">proof.json</a> · <a href="proof_graph.nt">proof_graph.nt</a> · <a href="gui2proof.json">gui2proof.json</a></p>
</body></html>
"""
    (bundle / "index.html").write_text(html_doc, encoding="utf-8")


def write_root_index(out_root: Path) -> None:
    sessions = []
    if out_root.exists():
        for d in sorted(out_root.iterdir(), reverse=True):
            p = d / "proof.json"
            if d.is_dir() and p.exists():
                try:
                    pr = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                sessions.append((d.name, pr))
    rows = "".join(
        f"<tr><td><a href=\"{name}/\">{name}</a></td>"
        f"<td class=\"{'ok' if pr.get('pass') else 'bad'}\">{pr.get('verdict')}</td>"
        f"<td><code>{pr.get('commitment')}</code></td>"
        f"<td>{(pr.get('summary') or {}).get('passed')}/{(pr.get('summary') or {}).get('checks')}</td>"
        f"<td>{pr.get('created_at')}</td></tr>"
        for name, pr in sessions
    ) or '<tr><td colspan="5">no recording proofs yet</td></tr>'
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OmniSearch Recording Proofs</title>
<style>body{{background:#0b0f14;color:#e6edf7;font:13px/1.5 ui-monospace,Menlo,monospace;margin:20px}}
h1{{color:#4cc9f0}} table{{width:100%;border-collapse:collapse}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #283244}}
th{{color:#8d9ab5;font-size:11px;text-transform:uppercase}} a{{color:#4cc9f0}} code{{color:#cfe9f5}}
.ok{{color:#8fe3a8}} .bad{{color:#ff8a8a}}</style></head><body>
<h1>OmniSearch Recording Proofs</h1>
<p>Screen recordings connected to telemetry, eBPF, zkperf, and gui2proof evidence.</p>
<table><thead><tr><th>session</th><th>verdict</th><th>commitment</th><th>checks</th><th>created</th></tr></thead><tbody>{rows}</tbody></table>
</body></html>
"""
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "index.html").write_text(doc, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record", help="record a session and build a proof bundle")
    r.add_argument("--url", default="http://127.0.0.1:8090/omnisearch")
    r.add_argument("--html-file", default="", help="render this HTML file instead of fetching --url")
    r.add_argument("--seconds", type=float, default=5.0)
    r.add_argument("--warmup", type=float, default=3.0)
    r.add_argument("--fps", type=int, default=10)
    r.add_argument("--width", type=int, default=1280)
    r.add_argument("--height", type=int, default=800)
    r.add_argument("--session", default="")
    r.add_argument("--out-root", default=str(DEFAULT_OUT_ROOT))
    r.add_argument("--force", action="store_true")
    r.add_argument("--chrome", default="")
    r.add_argument("--gui2proof-url", default=DEFAULT_GUI2PROOF)
    r.add_argument("--capture-url", default=DEFAULT_CAPTURE)
    r.add_argument("--bpf-obj", default=DEFAULT_BPF_OBJ)
    r.add_argument("--ebpf-monitor", default=DEFAULT_EBPF_MONITOR)
    r.add_argument("--zkperf-regs", default=DEFAULT_ZKPERF_REGS)
    r.set_defaults(func=cmd_record)

    v = sub.add_parser("verify", help="re-hash and verify a proof bundle")
    v.add_argument("--bundle", required=True)
    v.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
