#!/usr/bin/env bash
# Stage the runtime bundle that iso/flake.nix packages into the bootable NixOS ISO.
# The bundle is host-local: it contains the built OmniSearch/pastebin binary,
# the fast-tile binaries, ZOS plugin cdylibs, sources, proofs and observability data.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BUNDLE="$ROOT/iso/bundle"
PASTEBIN=${PASTEBIN_SRC:-/mnt/data3/projects_real/pastebin}
FAST=${FAST_SRC:-/home/mdupont/projects/fast}
OMNI="$ROOT"
PASTEBIN_BIN=${PASTEBIN_BIN:-/mnt/data3/kant/pastebin-tiles-bin/kant-pastebin}
FAST_TILES_STORE=${FAST_TILES_STORE:-/nix/store/j9ddaf13dw4qk5gr4s7xk3xavkk1zasy-fast-tiles-0.1.0}
OBS_BUNDLE=${OBS_BUNDLE:-/mnt/data3/dotagents/observability/obs-daisy-20261219-3-links-v1}
ZKP_OBJ=${ZKP_OBJ:-/home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o}
ZKP_REC=${ZKP_REC:-/home/mdupont/.local/bin/zkperf-regs-record}
EBPF_MON=${EBPF_MON:-$FAST/deploy/observability/ebpf_monitor}

copy_tar() {
    local src=$1 dst=$2
    mkdir -p "$dst"
    tar -C "$src" \
        --exclude='.git' --exclude='target' --exclude='dist' \
        --exclude='__pycache__' --exclude='*.pyc' --exclude='.chromium-profile' \
        -cf - . | tar -C "$dst" -xf -
}

chmod -R u+w "$BUNDLE" 2>/dev/null || true
rm -rf "$BUNDLE"
mkdir -p "$BUNDLE"/{bin,share/zkperf,omnisearch,pastebin,fast,mounts,zos,observability}

# Runtime binaries. The pastebin binary is the deployed OmniSearch build.
install -m 755 "$PASTEBIN_BIN" "$BUNDLE/bin/kant-pastebin"
install -m 755 "$EBPF_MON" "$BUNDLE/bin/ebpf_monitor"
install -m 755 "$ZKP_REC" "$BUNDLE/bin/zkperf-regs-record"
install -m 644 "$ZKP_OBJ" "$BUNDLE/share/zkperf/zkperf_regs.bpf.o"

# Fast tile binaries + tile cdylibs.
if [ -d "$FAST_TILES_STORE" ]; then
    mkdir -p "$BUNDLE/fast-tiles"
    cp -a "$FAST_TILES_STORE/bin" "$BUNDLE/fast-tiles/bin"
    cp -a "$FAST_TILES_STORE/lib" "$BUNDLE/fast-tiles/lib"
    # Nix only records references for paths it can see in the output; list the
    # store paths embedded in the prebuilt Nix-linked tile binaries so the ISO
    # closure includes their RPATH/loader libraries.
    python3 - "$BUNDLE/fast-tiles" <<'PY'
import os, re, pathlib, sys
root = pathlib.Path(sys.argv[1])
pat = re.compile(rb'/nix/store/[a-z0-9]{32}-[A-Za-z0-9+._?=-]+')
found = set()
for p in list((root / 'bin').glob('*')) + list((root / 'lib').glob('*')):
    if not p.is_file():
        continue
    for m in pat.findall(p.read_bytes()):
        s = m.decode()
        if os.path.exists(s) and s != os.path.realpath(root):
            found.add(s)
(root / 'closure.txt').write_text('\n'.join(sorted(found)) + '\n')
print(f'fast-tiles closure refs: {len(found)}')
PY
fi

# OmniSearch source, tools, docs, proof bundles.
for p in README.md docs src tools deploy proofs; do
    [ -e "$OMNI/$p" ] && cp -a "$OMNI/$p" "$BUNDLE/omnisearch/"
done

# Pastebin source and runtime assets.
for p in src web scripts docs static server tiles zos-room-plugin; do
    [ -e "$PASTEBIN/$p" ] && copy_tar "$PASTEBIN/$p" "$BUNDLE/pastebin/$p"
done
for p in Cargo.toml Cargo.lock flake.nix flake.lock build.rs; do
    [ -e "$PASTEBIN/$p" ] && cp -a "$PASTEBIN/$p" "$BUNDLE/pastebin/"
done
for p in "$PASTEBIN"/README*; do
    [ -e "$p" ] && cp -a "$p" "$BUNDLE/pastebin/"
done

# Fast sources + deploy scripts, observability tools and ZOS plugins.
for p in crates deploy docs; do
    [ -e "$FAST/$p" ] && copy_tar "$FAST/$p" "$BUNDLE/fast/$p"
done
for p in README.md INDEX.md Makefile; do
    [ -e "$FAST/$p" ] && cp -a "$FAST/$p" "$BUNDLE/fast/"
done
for f in "$FAST"/deploy/bin/*; do
    [ -x "$f" ] && cp -a "$f" "$BUNDLE/fast/deploy/bin/$(basename "$f")"
done

# Observability proof bundle used by the capture service.
if [ -d "$OBS_BUNDLE" ]; then
    copy_tar "$OBS_BUNDLE" "$BUNDLE/observability/$(basename "$OBS_BUNDLE")"
fi

# Seed tile mounts with paths valid inside the ISO compatibility tree.
cp -a "$OMNI/deploy/tile-mounts/omnisearch.json" "$BUNDLE/mounts/"
cp -a "$OMNI/deploy/tile-mounts/omnisearch-proof.json" "$BUNDLE/mounts/"
cp -a "$OMNI/deploy/tile-mounts/omnisearch-os.json" "$BUNDLE/mounts/"
cat > "$BUNDLE/mounts/gui2proof.json" <<'JSON'
{
  "protocol": "kant-tile/1",
  "name": "gui2proof",
  "title": "gui2proof \u00b7 proof runner",
  "version": "0.1.0",
  "description": "Live local gui2proof-tile service: /api/health, /api/targets, /api/status, /api/proof. The Rust service listens on 127.0.0.1:8404 inside the image.",
  "provider": {
    "kind": "http",
    "base": "http://127.0.0.1:8404",
    "timeout_ms": 15000
  },
  "a11y": [],
  "tags": ["gui2proof", "proof", "tiles"],
  "source": "crates/gui2proof-tile"
}
JSON
cat > "$BUNDLE/mounts/terrars.json" <<'JSON'
{
  "protocol": "kant-tile/1",
  "name": "terrars",
  "title": "terrars \u00b7 ZOS declarer plugin",
  "version": "0.1.0",
  "description": "ZOS FFI plugin \u2014 the fast declarer measured and rendered as a tile, with plan/verify/emit actions gated by write.",
  "provider": {
    "kind": "cdylib",
    "path": "/home/mdupont/projects/fast/deploy/zos-plugins/terrars/libzos_plugin_terrars.so",
    "op": "terrars_tile"
  },
  "a11y": [],
  "tags": ["zos", "plugin", "terrars", "declare"],
  "source": "deploy/zos-plugins/terrars"
}
JSON

# ZOS plugin registry (the same shape discover-plugins.sh writes).
python3 - "$BUNDLE" <<'PY'
import json, pathlib, sys
bundle = pathlib.Path(sys.argv[1])
plugins_dir = bundle / "fast/deploy/zos-plugins"
entries = []
for manifest_path in sorted(plugins_dir.glob("*/manifest.json")):
    manifest = json.loads(manifest_path.read_text())
    plugin_dir = manifest_path.parent
    name = manifest.get("name", plugin_dir.name)
    binary = manifest.get("binary", "")
    if binary:
        binary = binary.replace("/home/mdupont/projects/fast/deploy/zos-plugins", "/home/mdupont/projects/fast/deploy/zos-plugins")
    entries.append({
        "name": name,
        "version": manifest.get("version", "0.1.0"),
        "description": manifest.get("description", ""),
        "type": manifest.get("type", "tool"),
        "path": str(plugin_dir),
        "manifest": str(manifest_path),
        "binary": binary,
        "integration": manifest.get("integration", {}),
    })
(bundle / "zos" / "zos-plugin-registry.json").write_text(json.dumps(entries, indent=2) + "\n")
print(f"staged {len(entries)} ZOS plugins")
PY

# No source-control metadata in the staged bundle.
find "$BUNDLE" -name '.git' -type d -prune -exec rm -rf {} +
printf 'bundle staged at %s\n' "$BUNDLE"
du -sh "$BUNDLE"
