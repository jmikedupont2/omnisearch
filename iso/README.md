# OmniSearch OS — bootable NixOS ISO

This directory builds a bootable x86_64 NixOS live ISO carrying the OmniSearch /
pastebin stack, gui2proof, observability capture, the eBPF/zkperf recording
tools, ZOS plugins, and the source trees needed to run and rebuild them.

## What is in the image

Installed under `/opt/omnisearch-os` (with `/home/mdupont/projects/*`,
`/home/mdupont/.local`, `/home/mdupont/zos-server/plugins` and
`/mnt/data3/kant` compatibility links pointing at the read-only image or the
writable `/var/lib` state):

- `kant-pastebin` — the OmniSearch-enabled pastebin binary, patched to NixOS
  glibc with its Nix store libraries
- `omnisearch/` — OmniSearch source, docs, `tools/record_proof.py`,
  `tools/proof_tile.py`, seeded proof bundle and tile mount docs
- `pastebin/` — pastebin Rust source, web UI, scripts, docs, tile sources and
  the ZOS room plugin
- `fast/` — fast tile sources, deploy scripts, observability tools, the
  gui2proof capture bundle and the ZOS plugin cdylibs/manifests/wrappers
- `fast-tiles/` — built tile binaries and cdylibs (`gui2proof-tile`,
  `tile-service`, `libpastebin_zos.so`, `libmdns_zos.so`, ...)
- `zos/` — the ZOS plugin registry and plugin directories
- `bin/` — `kant-pastebin`, `ebpf_monitor`, `zkperf-regs-record`
- `share/zkperf/zkperf_regs.bpf.o`

System packages include Python 3, Chromium, Xvfb, ffmpeg, perf, libbpf/libelf,
curl, jq, git and Nix.

## Services on boot

| service | endpoint |
|---|---|
| `kant-pastebin` (pastebin + OmniSearch + ZOS plugin host/tiles) | `http://127.0.0.1:8090/omnisearch` |
| `gui2proof-tile` | `http://127.0.0.1:8404/api/health` |
| `gui2proof-observability-capture` | `http://127.0.0.1:8412/api/proof` |
| `tile-service` | `http://127.0.0.1:8870/` |

The live image auto-logs in `root` on the console and has `mdupont`
(password `omnisearch`, sudo without password) plus SSH enabled.

## Build

From the host that has the built pastebin binary, fast tiles, ZOS plugins and
proof bundles:

```sh
# 1. Stage the host artifacts into iso/bundle (ignored by git).
./iso/prepare-bundle.sh

# 2. Build the ISO with the repo's build space off the full /tmp tmpfs.
#    Use the path: flake reference because iso/bundle is gitignored and a
#    plain `.#` flake sees only tracked files.
cd iso
TMPDIR=/mnt/data3/nix-tmp nix build --impure \
  'path:/home/mdupont/projects/omnisearch/iso#packages.x86_64-linux.default' \
  --out-link /mnt/data3/kant/isos/omnisearch-os-result
```

The image uses `installation-cd-minimal` equivalents (`profiles/minimal.nix`
plus `iso-image.nix`) rather than the full installer profile, so it carries only
the OmniSearch runtime and its required tools. The output ISO is a Nix store
path; copy it to a durable/public location:

```sh
install -m 644 "$(readlink -f /mnt/data3/kant/isos/omnisearch-os-result)/iso/"*.iso \
  /mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso
sha256sum /mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso \
  > /mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso.sha256
```

## Built artifact

- Local durable copy: `/mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso`
  (1,647,968,256 bytes / 1.6 GiB)
- SHA-256: `d3cca3cbf76991cd1eba6a838218fff00a74bcc431d1b381950dd8b12817374a`
  (`omnisearch-os-0.1.0-x86_64-linux.iso.sha256` beside it)
- Verified ISO 9660 volume ID `OMNISEARCH_OS`, El Torito BIOS and UEFI boot
  images, and MBR/GPT isohybrid geometry.

## Boot

Write the ISO to a USB stick or attach it to a VM (BIOS or UEFI):

```sh
qemu-system-x86_64 -m 4096 -enable-kvm \
  -cdrom /mnt/data3/kant/isos/omnisearch-os-0.1.0-x86_64-linux.iso
```

After boot, verify the stack:

```sh
curl -s http://127.0.0.1:8090/api/omnisearch?q=recording
curl -s http://127.0.0.1:8404/api/health
curl -s http://127.0.0.1:8090/tile/omnisearch-proof/
```

Record a fresh screen+telemetry+eBPF+zkperf+gui2proof proof inside the image:

```sh
/opt/omnisearch-os/omnisearch/tools/record_proof.py record \
  --url http://127.0.0.1:8090/omnisearch --seconds 5
/opt/omnisearch-os/omnisearch/tools/record_proof.py verify \
  --bundle /var/lib/kant/omnisearch/proofs/<session-id>
```

`record_proof.py` uses the compatibility paths:
`/home/mdupont/.local/bin/zkperf-regs-record`,
`/home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o`,
`/home/mdupont/projects/fast/deploy/observability/ebpf_monitor`, and
`/home/mdupont/projects/omnisearch`.

## Notes

- The live environment is ephemeral; `/` and `/var` are tmpfs, while
  `/nix/store` is an overlay over the ISO squashfs. Persist data by mounting a
  disk at `/var/lib/kant-pastebin` or installing NixOS with this configuration
  on a real disk.
- The observability capture service is a read-only verifier of the packaged
  `obs-daisy-20261219-3-links-v1` bundle. Its live deep proof checks the
  original task captures and the tasks shmem pool; those live stores are on the
  builder host, not in the ISO. On the running image `/health` and `/api/proof`
  answer, and `/api/proof` reports exactly which checks pass in the image.
- The prebuilt fast-tiles binaries and the ungoogled Chromium 158 runtime used
  by the recorder are referenced through `builtins.storePath` in this flake
  (the host has them already; the ISO closure includes them). On another host,
  rebuild fast-tiles from `fast/crates`, replace those store paths, or vendor
  the binaries/libraries into `iso/bundle`.
- `record_proof.py` / `gui2proof` see Chromium 158 through
  `/nix/store/i3aw...-chromium-unwrapped-158.../libexec/chromium/chromium`
  and `/home/mdupont/.local/bin/chromium` (wrapping the bundled browser).
- On the live image `isoImage.contents` is mounted under `/iso`; boot-time
  tmpfiles and `omnisearch-os-links.service` create `/opt/omnisearch-os ->
  /iso/opt/omnisearch-os` so all `/opt/omnisearch-os/...` paths work.
