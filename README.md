# OmniSearch

OmniSearch adds one search surface over every tile/website mounted in the
pastebin, plus a SPARQL leg against the local Letta IPLD memory endpoint. Every
query is planned with per-step costs, committed by SHA-256 before execution, and
every result names the plan and step it came from.

The implementation lives in the pastebin Rust source as `src/omnisearch.rs`
(here at [`src/omnisearch.rs`](src/omnisearch.rs)).

## Contract

- A tile/website may implement `GET /tile/<name>/api/search?q=<query>` returning
  JSON `{"results": [{"title", "preview", "url", "score", ...}]}`.
- If that API is absent or fails, OmniSearch renders the mount's root page and
  same-mount HTML links (bounded by the page budget), strips markup, and
  searches the visible text.
- The query planner commits to a costed plan before execution. The commitment
  is the SHA-256 of the pre-execution plan; `plan_id` is
  `omni-<first 16 hex chars>`.
- When enabled (default), a `sparql:letta` step queries
  `KANT_SPARQL_URL` (default `http://127.0.0.1:8088/api/sparql`).
- Every result includes a `cost_plan` with `plan_id`, `commitment`, `step_id`,
  `estimated_cost`, `actual_ms`, and `executed`.

Full details are in [`docs/OMNISEARCH.md`](docs/OMNISEARCH.md).

## Routes

| Route | Purpose |
|---|---|
| `GET /api/omnisearch?q=...` | Plan, execute, return results + executed plan |
| `GET /api/omnisearch/plan/{plan_id}` | Read a committed plan |
| `GET /omnisearch` | Browser UI |
| `GET /tile/omnisearch` | Builtin tile view |

## Live deployment

The tile mount is [`deploy/tile-mounts/omnisearch.json`](deploy/tile-mounts/omnisearch.json),
installed at `/mnt/data3/kant/pastebin-cidrefs/tiles/mounts/omnisearch.json`.
Committed plans are persisted under `KANT_OMNISEARCH_PLAN_DIR` (default
`/mnt/data3/kant/omnisearch-plans`), which must be writable by the `kant`
service user.

## Recording proofs

`tools/record_proof.py` records a GUI session and connects the recordings to a
verifiable proof:

- **screen** — Xvfb + Chromium + `ffmpeg -f x11grab` H.264 recording and poster
- **telemetry** — `/proc` descendant samples (PIDs, RSS, threads)
- **eBPF** — `zkperf_regs.bpf.o` kprobe attach and sample count
- **zkperf** — register snapshots plus `perf stat` hardware counters
- **gui2proof** — live `gui2proof-tile` health/targets/status and the
  observability-capture deep proof
- **proof** — `proof.json` with SHA-256 commitment, `proof_graph.nt`, and an
  HTML proof page

```sh
tools/record_proof.py record --url http://127.0.0.1:8090/omnisearch --seconds 5
tools/record_proof.py verify --bundle proofs/<session-id>
```

See [`docs/PROOF_RECORDING.md`](docs/PROOF_RECORDING.md). The generated proof
bundle is exposed as the `omnisearch-proof` tile
(`deploy/tile-mounts/omnisearch-proof.json`).

## Example

```sh
curl -s 'http://127.0.0.1:8090/api/omnisearch?q=rust&limit=10'
curl -s 'http://127.0.0.1:8090/api/omnisearch?q=rust&plan_only=1'
curl -s 'http://127.0.0.1:8090/api/omnisearch/plan/<plan_id>'
curl -s http://127.0.0.1:8090/tile/omnisearch
```
