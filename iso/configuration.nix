{ config, pkgs, lib, runtime, kantPastebin, ebpfMonitor, zkperfRegs, fastTilesDeps, ... }:

let
  osRoot = "/opt/omnisearch-os";
  obsBundle = "/opt/omnisearch-os/observability/obs-daisy-20261219-3-links-v1";
  # The already-present ungoogled Chromium 158 closure is ~1 GB; the default
  # nixpkgs chromium wrapper pulls a 3.3 GB closure. Keep the image buildable
  # on the local store and point the recorder at the proven browser.
  chromiumStore = builtins.storePath "/nix/store/i3aw8mzwbwwhjf4bk1ilidxkhv4qd30w-chromium-unwrapped-158.0.8127.107";
  chromiumPath = "${chromiumStore}/libexec/chromium/chromium";
  chromiumPkg = pkgs.writeShellScriptBin "chromium" ''
    exec ${chromiumPath} "$@"
  '';
in

{
  # Keep the image small enough to build on a nearly full store.
  documentation.enable = lib.mkForce false;
  documentation.man.enable = lib.mkForce false;
  documentation.doc.enable = lib.mkForce false;
  hardware.enableAllHardware = lib.mkForce false;
  boot.loader.grub.memtest86.enable = lib.mkForce false;

  networking.hostName = "omnisearch-os";
  networking.firewall.enable = true;
  networking.firewall.allowedTCPPorts = [ 8090 8404 8412 8870 ];
  services.openssh.enable = true;
  services.openssh.settings.PermitRootLogin = "yes";

  # Boot to a root console automatically; the live image is disposable.
  services.getty.autologinUser = lib.mkForce "root";

  users.groups.kant = { gid = 901; };
  users.users.kant = {
    isSystemUser = true;
    uid = 901;
    group = "kant";
    home = "/var/lib/kant";
    createHome = true;
    shell = "${pkgs.bash}/bin/bash";
  };
  users.users.mdupont = {
    isNormalUser = true;
    uid = 1000;
    group = "mdupont";
    extraGroups = [ "wheel" "video" "audio" "render" "kvm" "input" ];
    home = "/home/mdupont";
    createHome = true;
    initialPassword = "omnisearch";
    shell = "${pkgs.bash}/bin/bash";
  };
  users.groups.mdupont.gid = 1000;
  security.sudo.wheelNeedsPassword = false;

  # The live ISO is read-only; /var is a writable overlay/tmpfs, and the
  # /home/mdupont + /mnt/data3 + /opt compatibility links make the existing
  # absolute paths used by the pastebin, OmniSearch, gui2proof and proof tools
  # resolve to the packaged runtime.
  systemd.tmpfiles.rules = [
    "d /var/lib/kant 0755 kant kant -"
    "d /var/lib/kant/omnisearch-plans 0775 kant kant -"
    "d /var/lib/kant-pastebin 0755 kant kant -"
    "d /var/lib/kant-pastebin/spool 0775 kant kant -"
    "d /mnt/data3 0755 root root -"
    # isoImage.contents live at /iso/opt/omnisearch-os on a NixOS live ISO.
    "d /opt 0755 root root -"
    "L+ /opt/omnisearch-os - - - - /iso/opt/omnisearch-os"
    # Exec tile mounts and record_proof.py use /usr/bin/python3 and /usr/bin/env.
    "d /usr 0755 root root -"
    "d /usr/bin 0755 root root -"
    "L+ /usr/bin/python3 - - - - ${pkgs.python3}/bin/python3"
    "L+ /usr/bin/env - - - - ${pkgs.coreutils}/bin/env"
    "L+ /usr/bin/bash - - - - ${pkgs.bash}/bin/bash"
    "L+ /usr/bin/sh - - - - ${pkgs.bash}/bin/sh"
    "d /home/mdupont 0755 mdupont mdupont -"
    "d /home/mdupont/projects 0755 mdupont mdupont -"
    "L+ /home/mdupont/projects/omnisearch - - - - ${osRoot}/omnisearch"
    "L+ /home/mdupont/projects/pastebin - - - - ${osRoot}/pastebin"
    "L+ /home/mdupont/projects/fast - - - - ${osRoot}/fast"
    "d /home/mdupont/zos-server 0755 mdupont mdupont -"
    "L+ /home/mdupont/zos-server/plugins - - - - ${osRoot}/zos"
    "d /home/mdupont/.local 0755 mdupont mdupont -"
    "d /home/mdupont/.local/bin 0755 mdupont mdupont -"
    "d /home/mdupont/.local/lib 0755 mdupont mdupont -"
    "d /home/mdupont/.local/lib/bpf 0755 mdupont mdupont -"
    "L+ /home/mdupont/.local/bin/zkperf-regs-record - - - - ${osRoot}/bin/zkperf-regs-record"
    "L+ /home/mdupont/.local/bin/ebpf_monitor - - - - ${osRoot}/bin/ebpf_monitor"
    "L+ /home/mdupont/.local/bin/chromium - - - - ${chromiumPkg}/bin/chromium"
    # Capture verifier shmem tool is host-only; make it fail closed as an absent executable.
    "L+ /home/mdupont/.local/bin/letta-ipld-memory - - - - ${pkgs.coreutils}/bin/false"
    "L+ /home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o - - - - ${osRoot}/share/zkperf/zkperf_regs.bpf.o"
    "L+ /mnt/data3/kant - - - - /var/lib/kant"
    "d /var/lib/kant/pastebin-cidrefs 0755 kant kant -"
    "d /var/lib/kant/pastebin-cidrefs/tiles 0755 kant kant -"
    "d /var/lib/kant/pastebin-cidrefs/tiles/mounts 0775 kant kant -"
    "L+ /var/lib/kant/pastebin-cidrefs/tiles/mounts/omnisearch.json - - - - ${osRoot}/mounts/omnisearch.json"
    "L+ /var/lib/kant/pastebin-cidrefs/tiles/mounts/omnisearch-proof.json - - - - ${osRoot}/mounts/omnisearch-proof.json"
    "L+ /var/lib/kant/pastebin-cidrefs/tiles/mounts/gui2proof.json - - - - ${osRoot}/mounts/gui2proof.json"
    "L+ /var/lib/kant/pastebin-cidrefs/tiles/mounts/terrars.json - - - - ${osRoot}/mounts/terrars.json"
    "L+ /var/lib/kant/pastebin-cidrefs/tiles/mounts/omnisearch-os.json - - - - ${osRoot}/mounts/omnisearch-os.json"
  ];

  environment.systemPackages = [
    pkgs.bash
    pkgs.coreutils
    pkgs.curl
    pkgs.jq
    pkgs.git
    pkgs.nix
    pkgs.python3
    pkgs.xz
    pkgs.zlib
    pkgs.libbpf
    pkgs.libelf
    pkgs.perf
    chromiumPkg
    pkgs.xvfb
    pkgs.ffmpeg
    pkgs.sudo
    pkgs.util-linux
    # The OmniSearch OS runtime tree, its patched binaries and the fast tiles.
    runtime
    kantPastebin
    ebpfMonitor
    zkperfRegs
  ];

  image.baseName = lib.mkForce "omnisearch-os-0.1.0-x86_64-linux";
  image.fileName = lib.mkForce "omnisearch-os-0.1.0-x86_64-linux.iso";
  isoImage.volumeID = lib.mkForce "OMNISEARCH_OS";
  isoImage.edition = lib.mkForce "omnisearch";
  isoImage.makeEfiBootable = lib.mkForce true;
  isoImage.makeUsbBootable = lib.mkForce true;
  isoImage.squashfsCompression = lib.mkForce "zstd -Xcompression-level 3";

  # Put the runtime tree at /opt/omnisearch-os and keep every Nix-store
  # dependency of the patched binaries in the squashfs.
  isoImage.contents = [
    { source = runtime; target = "/opt/omnisearch-os"; }
  ];
  isoImage.storeContents = [
    runtime
    fastTilesDeps
    kantPastebin
    ebpfMonitor
    zkperfRegs
    chromiumPkg
    pkgs.xvfb
    pkgs.ffmpeg
    pkgs.perf
    pkgs.libbpf
    pkgs.libelf
    pkgs.python3
  ];

  # Extra symlinks that live under the generated /home and /var trees.
  systemd.services.omnisearch-os-links = {
    description = "OmniSearch OS compatibility links";
    wantedBy = [ "multi-user.target" ];
    before = [ "kant-pastebin.service" "gui2proof-tile.service" "gui2proof-observability-capture.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.bash}/bin/bash -c ${lib.escapeShellArg ''
        set -eu
        mkdir -p /opt /home/mdupont/.local/bin /home/mdupont/.local/lib/bpf /home/mdupont/zos-server
        ln -sfn /iso/opt/omnisearch-os /opt/omnisearch-os
        ln -sfn ${runtime}/bin/zkperf-regs-record /home/mdupont/.local/bin/zkperf-regs-record
        ln -sfn ${runtime}/bin/ebpf_monitor /home/mdupont/.local/bin/ebpf_monitor
        ln -sfn ${chromiumPkg}/bin/chromium /home/mdupont/.local/bin/chromium
        ln -sfn ${runtime}/share/zkperf/zkperf_regs.bpf.o /home/mdupont/.local/lib/bpf/zkperf_regs.bpf.o
        ln -sfn ${osRoot}/zos /home/mdupont/zos-server/plugins
      ''}";
    };
  };

  # ── Kant Pastebin + OmniSearch (:8090) ────────────────────────────────
  systemd.services.kant-pastebin = {
    description = "Kant Pastebin + OmniSearch (:8090)";
    after = [ "network.target" "omnisearch-os-links.service" ];
    wants = [ "omnisearch-os-links.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      BIND_ADDR = "0.0.0.0:8090";
      UUCP_SPOOL = "/var/lib/kant-pastebin/spool";
      BASE_PATH = "";
      BASE_URL = "http://127.0.0.1:8090";
      RUST_LOG = "info";
      KANT_TILE_MOUNTS = "/mnt/data3/kant/pastebin-cidrefs/tiles/mounts";
      KANT_HYDRATION_ROOT = "/var/lib/kant/pastebin-cidrefs";
      KANT_ARTIFACT = "${kantPastebin}/bin/kant-pastebin";
      KANT_OMNISEARCH_PLAN_DIR = "/var/lib/kant/omnisearch-plans";
      KANT_OMNISEARCH_SELF = "http://127.0.0.1:8090";
      KANT_SPARQL_URL = "http://127.0.0.1:8088/api/sparql";
      TILES_DIR = "${osRoot}/fast-tiles/lib";
      ZOS_PLUGIN_REGISTRY = "${osRoot}/zos/zos-plugin-registry.json";
      MESH_DATA_DIR = "/var/lib/kant-pastebin";
      MESH_RELAY_ID = "kant-pastebin";
      HOME = "/var/lib/kant";
    };
    serviceConfig = {
      Type = "simple";
      User = "kant";
      Group = "kant";
      WorkingDirectory = "${osRoot}/pastebin";
      ExecStart = "${kantPastebin}/bin/kant-pastebin";
      Restart = "always";
      RestartSec = "5";
      StandardOutput = "journal";
      StandardError = "journal";
      NoNewPrivileges = true;
      PrivateTmp = true;
      ProtectSystem = "full";
      ReadWritePaths = [ "/var/lib/kant" "/var/lib/kant-pastebin" ];
    };
  };

  # ── gui2proof tile (:8404) ─────────────────────────────────────────────
  systemd.services.gui2proof-tile = {
    description = "Gui2Proof headless-browser proof runner tile (:8404)";
    after = [ "network.target" "kant-pastebin.service" ];
    wants = [ "kant-pastebin.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      GUI2PROOF_TILE_BIND = "0.0.0.0";
      GUI2PROOF_TILE_PORT = "8404";
      GUI2PROOF_CAPTURE_URL = "http://127.0.0.1:8412";
      PASTEBIN_BASE = "http://127.0.0.1:8090";
      HOME = "/home/mdupont";
    };
    serviceConfig = {
      Type = "simple";
      User = "mdupont";
      Group = "mdupont";
      WorkingDirectory = "/home/mdupont";
      ExecStart = "${osRoot}/fast-tiles/bin/gui2proof-tile --bind 0.0.0.0 --port 8404";
      Restart = "always";
      RestartSec = "5";
      StandardOutput = "journal";
      StandardError = "journal";
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };

  # ── Observability deep-proof capture service (:8412) ─────────────────
  systemd.services.gui2proof-observability-capture = {
    description = "Gui2Proof observability capture service (:8412)";
    after = [ "network.target" "omnisearch-os-links.service" ];
    wants = [ "omnisearch-os-links.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      HOME = "/home/mdupont";
    };
    serviceConfig = {
      Type = "simple";
      User = "mdupont";
      Group = "mdupont";
      WorkingDirectory = "${osRoot}/fast";
      ExecStart = "${pkgs.python3}/bin/python3 ${osRoot}/fast/deploy/observability/capture_service.py --bind 0.0.0.0 --port 8412 --bundle ${obsBundle}";
      Restart = "always";
      RestartSec = "5";
      StandardOutput = "journal";
      StandardError = "journal";
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };

  # ── Tile service (:8870) ───────────────────────────────────────────────
  systemd.services.tile-service = {
    description = "Tile service — pastebin tiles as a ZOS plugin (:8870)";
    after = [ "network.target" "kant-pastebin.service" ];
    wants = [ "kant-pastebin.service" ];
    wantedBy = [ "multi-user.target" ];
    environment = {
      HOME = "/var/lib/kant";
    };
    serviceConfig = {
      Type = "simple";
      User = "kant";
      Group = "kant";
      ExecStart = "${osRoot}/fast-tiles/bin/tile-service serve --bind 0.0.0.0 --port 8870 --pastebin http://127.0.0.1:8090";
      Restart = "always";
      RestartSec = "5";
      StandardOutput = "journal";
      StandardError = "journal";
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };

  # A small login banner makes the running endpoints obvious on first boot.
  systemd.services.omnisearch-os-banner = {
    description = "OmniSearch OS boot banner";
    wantedBy = [ "multi-user.target" ];
    after = [ "kant-pastebin.service" "gui2proof-tile.service" "gui2proof-observability-capture.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.writeShellScript "omnisearch-os-banner" ''
        cat >/etc/issue <<'EOF'
OmniSearch OS 0.1.0
  Pastebin + OmniSearch : http://127.0.0.1:8090/omnisearch  (also :8090/tile/omnisearch)
  Proof bundle tile     : http://127.0.0.1:8090/tile/omnisearch-proof/
  gui2proof tile        : http://127.0.0.1:8404/api/health
  Observability capture : http://127.0.0.1:8412/api/proof
  Sources               : /opt/omnisearch-os/{omnisearch,pastebin,fast}
  Record a proof        : /opt/omnisearch-os/omnisearch/tools/record_proof.py record --url http://127.0.0.1:8090/omnisearch --seconds 5
EOF
      ''}";
    };
  };

  system.stateVersion = "25.11";
}
