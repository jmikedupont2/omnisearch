{
  description = "OmniSearch OS — a bootable NixOS image with pastebin, OmniSearch, gui2proof, ZOS plugins and proof capture";

  inputs = {
    # Same nixpkgs revision the pastebin flake locks; its chromium closure is
    # already present in the local store for this build.
    nixpkgs.url = "github:NixOS/nixpkgs/0954f7ee2f6bb3dc7d4e3d0d8bcb8fd4bde4cfc5";
  };

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
      lib = nixpkgs.lib;

      # The deployed OmniSearch-enabled pastebin binary is dynamically linked
      # against Ubuntu's loader. autoPatchelf rewrites it onto NixOS glibc and
      # the Nix libraries it actually uses (libc, libm, libgcc_s, liblzma).
      kantPastebin = pkgs.stdenv.mkDerivation {
        pname = "kant-pastebin-omnisearch";
        version = "0.2.0";
        dontUnpack = true;
        nativeBuildInputs = [ pkgs.autoPatchelfHook ];
        buildInputs = [ pkgs.glibc pkgs.libgcc pkgs.xz pkgs.zlib ];
        installPhase = ''
          runHook preInstall
          mkdir -p "$out/bin"
          cp ${./bundle/bin/kant-pastebin} "$out/bin/kant-pastebin"
          chmod +x "$out/bin/kant-pastebin"
          runHook postInstall
        '';
      };

      # Build the monitor from source against the NixOS libbpf so it links
      # libbpf.so.1 instead of the Ubuntu libbpf.so.0 in the host prebuilt.
      ebpfMonitor = pkgs.stdenv.mkDerivation {
        pname = "ebpf-monitor";
        version = "0.1.0";
        dontUnpack = true;
        nativeBuildInputs = [ pkgs.pkg-config ];
        buildInputs = [ pkgs.libbpf pkgs.libelf pkgs.zlib ];
        buildPhase = ''
          runHook preBuild
          gcc -O2 -Wall -o ebpf_monitor ${./bundle/fast/deploy/observability/ebpf_monitor.c} $(pkg-config --cflags --libs libbpf)
          runHook postBuild
        '';
        installPhase = ''
          runHook preInstall
          mkdir -p "$out/bin"
          cp ebpf_monitor "$out/bin/ebpf_monitor"
          runHook postInstall
        '';
      };

      zkperfRegs = pkgs.stdenv.mkDerivation {
        pname = "zkperf-regs-record";
        version = "0.1.0";
        dontUnpack = true;
        nativeBuildInputs = [ pkgs.autoPatchelfHook ];
        buildInputs = [ pkgs.glibc pkgs.libgcc ];
        installPhase = ''
          runHook preInstall
          mkdir -p "$out/bin"
          cp ${./bundle/bin/zkperf-regs-record} "$out/bin/zkperf-regs-record"
          chmod +x "$out/bin/zkperf-regs-record"
          runHook postInstall
        '';
      };

      # Explicit dependencies for the prebuilt fast-tiles binaries. Their
      # interpreter/RPATH points at newer Nix store paths than this nixpkgs
      # pin; builtins.storePath + --impure makes those store paths real build
      # inputs so the ISO closure carries them.
      fastTilesDeps = pkgs.runCommand "fast-tiles-store-deps" { } ''
        mkdir -p $out
        ln -s ${builtins.storePath "/nix/store/3h4ifcg10i9j0kj5c0cmas23v15pc7cl-openssl-3.5.9"} $out/openssl
        ln -s ${builtins.storePath "/nix/store/myhwfdgqm39yms5clinafii9i1nmq43h-gcc-16.2.0-lib"} $out/gcc-lib
        ln -s ${builtins.storePath "/nix/store/r3hvhzl5fxhrgn0rfy5g7rda17702pj4-glibc-2.44-57"} $out/glibc
        chmod -R u+w $out
      '';

      runtime = pkgs.runCommand "omnisearch-os-runtime" {
        nativeBuildInputs = [ pkgs.coreutils pkgs.findutils ];
      } ''
        mkdir -p $out
        cp -a ${./bundle}/. $out/
        chmod -R u+w $out
        # Make the patched binaries the ones on the runtime path.
        install -m 755 ${kantPastebin}/bin/kant-pastebin $out/bin/kant-pastebin
        install -m 755 ${ebpfMonitor}/bin/ebpf_monitor $out/bin/ebpf_monitor
        install -m 755 ${zkperfRegs}/bin/zkperf-regs-record $out/bin/zkperf-regs-record
      '';

      chromiumStore = builtins.storePath "/nix/store/i3aw8mzwbwwhjf4bk1ilidxkhv4qd30w-chromium-unwrapped-158.0.8127.107";
      chromiumPath = "${chromiumStore}/libexec/chromium/chromium";
      chromiumPkg = pkgs.writeShellScriptBin "chromium" ''
        exec ${chromiumPath} "$@"
      '';

      entrypoint = pkgs.writeShellScriptBin "omnisearch-entrypoint"
        (builtins.readFile ./entrypoint.sh);

      dockerRoot = pkgs.buildEnv {
        name = "omnisearch-docker-root";
        paths = [
          runtime
          entrypoint
          chromiumPkg
          pkgs.bash
          pkgs.coreutils
          pkgs.findutils
          pkgs.gnugrep
          pkgs.gnused
          pkgs.gawk
          pkgs.curl
          pkgs.jq
          pkgs.gitMinimal
          pkgs.python3
          pkgs.procps
          pkgs.xz
          pkgs.zlib
          pkgs.libbpf
          pkgs.libelf
          pkgs.perf
          pkgs.xvfb
          pkgs.ffmpeg-headless
          pkgs.cacert
        ];
      };

      # The container runs the same stack as the ISO without systemd; the
      # entrypoint creates compatibility links and supervises the services.
      dockerImage = pkgs.dockerTools.buildLayeredImage {
        name = "omnisearch-os";
        tag = "0.1.0";
        contents = [ dockerRoot fastTilesDeps ];
        extraCommands = ''
          mkdir -p opt usr/bin
          ln -s ${runtime} opt/omnisearch-os
          # Mount docs and helper scripts invoke /usr/bin/python3 and
          # /usr/bin/env; expose the same Nix-built tools via /usr/bin.
          ln -s /bin/python3 usr/bin/python3
          ln -s /bin/env usr/bin/env
          ln -s /bin/bash usr/bin/bash
          ln -s /bin/sh usr/bin/sh
        '';
        config = {
          Cmd = [ "/bin/omnisearch-entrypoint" ];
          WorkingDir = "/opt/omnisearch-os";
          ExposedPorts = {
            "8090/tcp" = { };
            "8404/tcp" = { };
            "8412/tcp" = { };
            "8870/tcp" = { };
          };
          Env = [
            "PATH=/bin"
            "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
          ];
          Labels = {
            "org.opencontainers.image.title" = "OmniSearch OS";
            "org.opencontainers.image.version" = "0.1.0";
            "org.opencontainers.image.source" = "https://github.com/jmikedupont2/omnisearch";
            "org.opencontainers.image.description" = "OmniSearch + pastebin + gui2proof + observability + proof recording stack";
          };
        };
      };
    in {
      packages.${system} = {
        inherit kantPastebin ebpfMonitor zkperfRegs runtime fastTilesDeps dockerImage;
        default = self.nixosConfigurations.omnisearch-os.config.system.build.isoImage;
      };

      nixosConfigurations.omnisearch-os = nixpkgs.lib.nixosSystem {
        system = system;
        specialArgs = {
          inherit runtime kantPastebin ebpfMonitor zkperfRegs fastTilesDeps;
        };
        modules = [
          "${nixpkgs}/nixos/modules/profiles/minimal.nix"
          "${nixpkgs}/nixos/modules/installer/cd-dvd/iso-image.nix"
          ./configuration.nix
        ];
      };
    };
}
