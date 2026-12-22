# Recording proofs — screen + telemetry + eBPF + zkperf + gui2proof

`tools/record_proof.py` records the OmniSearch GUI and turns the recording plus
runtime evidence into one verifiable proof bundle.

## What a bundle contains

| artifact | layer | evidence |
|---|---|---|
| `screen/recording.mp4` | screen | Xvfb virtual display + Chromium + `ffmpeg -f x11grab` H.264 recording |
| `screen/poster.png` | screen | frame extracted from the recording |
| `screen/target.html` | screen | the page rendered on the virtual display |
| `telemetry.jsonl` | telemetry | `/proc` descendant samples: PIDs, RSS, threads, process count |
| `ebpf.json` | eBPF | `zkperf_regs.bpf.o` kprobe program loaded, links attached, sample count |
| `zkperf-regs.jsonl.gz` | zkperf | x86_64 register snapshots from `zkperf-regs-record` (compressed deterministically) |
| `zkperf-perf.txt` | zkperf | `perf stat` counters: cycles, instructions, context-switches, page-faults, branches |
| `gui2proof.json` | gui2proof | gui2proof-tile `/api/health`, `/api/targets`, `/api/status` + observability-capture `/api/proof` |
| `proof_graph.nt` | proof | N-Triples linking the proof to every artifact path, byte count, sha256, and commitment |
| `proof.json` | proof | manifest, checks, `sha256:` commitment, verdict |
| `index.html` | proof | human-readable proof page with the embedded video |

The proof commitment is the SHA-256 of the canonical, sorted
`(artifact, sha256, bytes)` manifest. `proof_graph.nt` records the same
commitment and all artifact hashes as RDF triples.

## Usage

```sh
# Record 5 seconds of the live OmniSearch page, sample every layer, and emit a proof.
tools/record_proof.py record \
  --url http://127.0.0.1:8090/omnisearch \
  --seconds 5

# Verify the bundle from disk (re-hashes every artifact and re-checks evidence).
tools/record_proof.py verify --bundle proofs/<session-id>
```

Default endpoints:

- gui2proof-tile: `http://127.0.0.1:8404`
- observability deep-proof capture: `http://127.0.0.1:8412`

## How the layers are captured

1. `urllib` fetches the target page HTML; `Xvfb` starts a virtual display and
   Chromium renders the page in `--app` mode.
2. Monitors attach to the Chromium target PID:
   - `ebpf_monitor` (root via `sudo -n`) loads `zkperf_regs.bpf.o` and attaches
     `on_kprobe` to sleep/epoll/poll functions.
   - `zkperf-regs-record` records x86_64 register snapshots.
   - `perf stat` records hardware counters.
3. `ffmpeg` records the Xvfb display with `x11grab`; a telemetry thread samples
   `/proc` descendants every 250 ms.
4. gui2proof evidence is collected from the live `gui2proof-tile` and the
   `gui2proof-observability-capture` deep-proof service.
5. Checks are evaluated fail-closed: a missing recording, zero telemetry
   samples, unattached/zero-sample eBPF, zero zkperf snapshots/counters, or a
   non-PASS gui2proof proof makes the bundle `FAIL`.

## Checks

A recording proof verifies:

- screen recording exists, is non-empty, has a video stream and positive duration
- poster frame exists
- telemetry has descendant samples and positive peak RSS
- eBPF loaded, attached links > 0, sample count > 0
- zkperf register snapshots > 0
- perf counters recorded
- gui2proof is reachable and its capture proof is PASS with zero failures
- `proof_graph.nt` links the proof to every artifact hash and commitment
- every artifact matches its recorded size and SHA-256

## Live example

`proofs/demo-omnisearch-20261222/` is a live recording of the deployed
OmniSearch page:

```sh
tools/record_proof.py verify --bundle proofs/demo-omnisearch-20261222
```

The proof bundle is also mounted as the `omnisearch-proof` tile
(`deploy/tile-mounts/omnisearch-proof.json`) through `tools/proof_tile.py`, an
exec provider that serves the proof pages, JSON/N-Triples, and base64-encoded
binary recordings (`video/mp4`, `image/png`, gzipped snapshots). OmniSearch
discovers and searches the proof page through its HTML fallback, and the proof
page's video points back at the mounted recording.
