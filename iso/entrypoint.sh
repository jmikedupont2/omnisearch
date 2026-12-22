set -euo pipefail

OS_ROOT=/opt/omnisearch-os
OBS_BUNDLE="$OS_ROOT/observability/obs-daisy-20261219-3-links-v1"

# Keep the same compatibility paths the ISO uses, so pastebin tiles,
# gui2proof and tools/record_proof.py resolve inside the container.
mkdir -p \
  /var/lib/kant /var/lib/kant/omnisearch-plans \
  /var/lib/kant-pastebin /var/lib/kant-pastebin/spool \
  /var/lib/kant/pastebin-cidrefs/tiles/mounts \
  /mnt/data3 \
  /home/mdupont/projects /home/mdupont/zos-server \
  /home/mdupont/.local/bin /home/mdupont/.local/lib/bpf

ln -sfn /var/lib/kant /mnt/data3/kant
ln -sfn "$OS_ROOT/omnisearch" /home/mdupont/projects/omnisearch
ln -sfn "$OS_ROOT/pastebin" /home/mdupont/projects/pastebin
ln -sfn "$OS_ROOT/fast" /home/mdupont/projects/fast
ln -sfn "$OS_ROOT/zos" /home/mdupont/zos-server/plugins
ln -sfn "$OS_ROOT/bin/zkperf-regs-record" /home/mdupont/.local/bin/zkperf-regs-record
ln -sfn "$OS_ROOT/bin/ebpf_monitor" /home/mdupont/.local/bin/ebpf_monitor
ln -sfn /bin/chromium /home/mdupont/.local/bin/chromium
ln -sfn "$OS_ROOT/share/zkperf/zkperf_regs.bpf.o" /home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o
# The capture verifier shells out to letta-ipld-memory for shmem readback; the
# tasks shmem pool is a host service, so in the container an unavailable stub
# lets /health and /api/proof answer with the honest per-check verdict instead
# of crashing the service.
ln -sfn /bin/false /home/mdupont/.local/bin/letta-ipld-memory

for f in "$OS_ROOT"/mounts/*.json; do
  [ -e "$f" ] || continue
  ln -sfn "$f" "/var/lib/kant/pastebin-cidrefs/tiles/mounts/$(basename "$f")"
done

PIDS=()
cleanup() {
  trap - TERM INT
  for pid in "${PIDS[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup TERM INT

# ── Kant Pastebin + OmniSearch (:8090) ────────────────────────────────
( cd "$OS_ROOT/pastebin" && exec env \
  BIND_ADDR=0.0.0.0:8090 \
  UUCP_SPOOL=/var/lib/kant-pastebin/spool \
  BASE_PATH="" \
  BASE_URL=http://127.0.0.1:8090 \
  RUST_LOG=info \
  KANT_TILE_MOUNTS=/var/lib/kant/pastebin-cidrefs/tiles/mounts \
  KANT_HYDRATION_ROOT=/var/lib/kant/pastebin-cidrefs \
  KANT_ARTIFACT="$OS_ROOT/bin/kant-pastebin" \
  KANT_OMNISEARCH_PLAN_DIR=/var/lib/kant/omnisearch-plans \
  KANT_OMNISEARCH_SELF=http://127.0.0.1:8090 \
  KANT_SPARQL_URL=http://127.0.0.1:8088/api/sparql \
  TILES_DIR="$OS_ROOT/fast-tiles/lib" \
  ZOS_PLUGIN_REGISTRY="$OS_ROOT/zos/zos-plugin-registry.json" \
  MESH_DATA_DIR=/var/lib/kant-pastebin \
  MESH_RELAY_ID=kant-pastebin \
  HOME=/var/lib/kant \
  "$OS_ROOT/bin/kant-pastebin" ) &
PIDS+=("$!")

# ── gui2proof tile (:8404) ─────────────────────────────────────────────
GUI2PROOF_TILE_BIND=0.0.0.0 \
GUI2PROOF_TILE_PORT=8404 \
GUI2PROOF_CAPTURE_URL=http://127.0.0.1:8412 \
PASTEBIN_BASE=http://127.0.0.1:8090 \
HOME=/home/mdupont \
  "$OS_ROOT/fast-tiles/bin/gui2proof-tile" --bind 0.0.0.0 --port 8404 &
PIDS+=("$!")

# ── Observability capture (:8412) ──────────────────────────────────────
HOME=/home/mdupont \
  /bin/python3 "$OS_ROOT/fast/deploy/observability/capture_service.py" \
    --bind 0.0.0.0 --port 8412 --bundle "$OBS_BUNDLE" &
PIDS+=("$!")

# ── Tile service (:8870) ───────────────────────────────────────────────
HOME=/var/lib/kant \
  "$OS_ROOT/fast-tiles/bin/tile-service" serve \
    --bind 0.0.0.0 --port 8870 --pastebin http://127.0.0.1:8090 &
PIDS+=("$!")

wait
