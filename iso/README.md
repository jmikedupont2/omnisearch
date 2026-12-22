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
- SHA-256: `2322c1428918e443e7340e93dc768eb0deb526564bb2d0b7fd3270be02934b81`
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
`/home/mdupont/.local/bin/ebpf_monitor` (falling back to
`/home/mdupont/projects/fast/deploy/observability/ebpf_monitor`), and
`/home/mdupont/projects/omnisearch`.

## Docker image

The same runtime is published as a layered Docker image:

```sh
docker pull h4ckermike/omnisearch-os:0.1.0
docker run --rm -p 8090:8090 -p 8404:8404 -p 8412:8412 -p 8870:8870 \
  h4ckermike/omnisearch-os:0.1.0
```

- Docker Hub: <https://hub.docker.com/r/h4ckermike/omnisearch-os>
- GitHub Actions builds the image from `iso/flake.nix` (`dockerImage`) and
  smoke-tests the running container on every push to `main`; when
  `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` repository secrets are present it
  logs in and pushes `:0.1.0` and `:latest`.
- GitHub release `v0.1.0` carries the ISO, the runtime bundle, and checksums.
- Cloudflare Pages landing page: <https://omnisearch-os.pages.dev/>
- AWS S3 public mirror:
  <https://omnisearch-os-767503528736-us-east-1.s3.amazonaws.com/index.html>
- `.github/workflows/cloud.yml` publishes the landing page to Cloudflare Pages
  on site changes, and mirrors release assets plus `index.html` to S3 on release
  publication or manual `workflow_dispatch` (keeping the same bucket public).
  It uses repository secrets `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`,
  `AWS_ACCESS_KEY_ID`, and `AWS_SECRET_ACCESS_KEY`; secrets are never printed.

## ISO control tile

`tools/iso_control_tile.py` is mounted as the `omnisearch-os` tile (mount file
`deploy/tile-mounts/omnisearch-os.json`). It shows the ISO status and checksum
and accepts authenticated `verify`, `inspect`, `boot`, and `stop` POST actions.
The live tile is at `/tile/omnisearch-os/` on the pastebin. `boot` starts the ISO
headless in QEMU when `qemu-system-x86_64` is installed.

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
