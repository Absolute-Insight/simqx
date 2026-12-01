{
  description = "SIMQX appliance platform — immutable A/B NixOS image";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      applianceVersion = "0.1.0";

      rustTools = import ./nix/lib/rust-tools.nix {
        inherit pkgs;
        inherit (nixpkgs) lib;
      };

      mkUpdateBundle = import ./nix/lib/update-bundle.nix {
        inherit pkgs rustTools;
        devKey = ./nix/keys/dev-update.key;
      };

      mkAppliance = import ./nix/lib/mk-appliance.nix { inherit nixpkgs rustTools; };

      # Test images carry the NixOS test-driver backdoor; shipping images never do.
      # They also carry virtio drivers: the HCL (S0 §6.2) targets real NVMe/SATA
      # hardware, already covered by NixOS's default initrd modules, but booting
      # the same disk image under the test driver's QEMU needs virtio_blk to see
      # it at all — nixpkgs's own qemu-guest.nix profile supplies exactly that.
      instrumentedImageFor =
        version: extraModules:
        (mkAppliance {
          inherit version;
          extraModules = [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
            "${nixpkgs}/nixos/modules/profiles/qemu-guest.nix"
          ]
          ++ extraModules;
        }).config.system.build.image;

      # A signed bundle for any version/variant. Tests pass the instrumentation
      # module; packages.updateBundle passes none.
      updateBundleFor =
        version: extraModules:
        let
          sys = mkAppliance { inherit version extraModules; };
        in
        mkUpdateBundle {
          inherit version;
          image = sys.config.system.build.image;
          uki = sys.config.system.build.uki;
          ukiFile = sys.config.system.boot.loader.ukiFile;
        };
    in
    {
      nixosConfigurations.simqx-one = mkAppliance { version = applianceVersion; };

      packages.${system} = {
        toplevel = self.nixosConfigurations.simqx-one.config.system.build.toplevel;
        applianceImage = self.nixosConfigurations.simqx-one.config.system.build.image;
        inherit rustTools;
        updateBundle = updateBundleFor applianceVersion [ ];

        # Deliberately non-deterministic. scripts/repro_check.sh --self-test proves
        # the reproducibility gate trips on it; if this ever "passes", the gate is
        # broken, not the canary fixed.
        repro-canary = pkgs.runCommand "simqx-repro-canary" { } ''
          date +%s.%N > $out
        '';
      };

      checks.${system} = {
        flake-invariants =
          let
            cfg = self.nixosConfigurations.simqx-one.config;
            afterRepart = "x-systemd.after=systemd-repart.service";
            dataFsck = "systemd-fsck@dev-disk-by\\x2dpartlabel-simqx\\x2ddata.service";
          in
          assert !cfg.nix.enable;
          assert !cfg.system.switch.enable;
          assert cfg.system.image.id == "simqx";
          assert cfg.system.image.version == applianceVersion;
          assert !cfg.users.mutableUsers;
          assert !cfg.services.openssh.settings.PasswordAuthentication;
          assert cfg.services.openssh.settings.PermitRootLogin == "no";
          assert !cfg.networking.useDHCP;
          assert !cfg.systemd.timers."systemd-sysupdate".enable;
          assert !cfg.services.timesyncd.enable;
          # First-boot race: the initrd mounts and the /var fsck on the repart-managed
          # disk must wait for systemd-repart (see nix/modules/image.nix). The fsck
          # unit name is spelled out, not derived, so a wrong escape fails here.
          assert builtins.elem afterRepart cfg.fileSystems."/nix/store".options;
          assert builtins.elem afterRepart cfg.fileSystems."/var".options;
          assert builtins.elem dataFsck cfg.boot.initrd.systemd.services.systemd-repart.before;
          # The orderings above only bind in the initrd, which needs both mounts there.
          assert cfg.fileSystems."/nix/store".neededForBoot;
          assert cfg.fileSystems."/var".neededForBoot;
          pkgs.runCommand "flake-invariants" { } "touch $out";

        egress-deny = import ./nix/tests/egress.nix {
          inherit pkgs;
          modules = [
            ./nix/modules/base.nix
            ./nix/modules/egress.nix
          ];
        };

        image-boots = import ./nix/tests/image-boots.nix {
          inherit pkgs;
          version = applianceVersion;
          image = instrumentedImageFor applianceVersion [ ];
        };

        ab-update = import ./nix/tests/ab-update.nix {
          inherit pkgs;
          v1 = applianceVersion;
          v2 = "0.1.1";
          imageV1 = instrumentedImageFor applianceVersion [ ];
          # bundleV2's UKI is not just staged — this test installs it via
          # sysupdate and then actually boots it, so it needs the same
          # qemu-guest virtio drivers instrumentedImageFor already adds for
          # imageV1 (see that binding's comment): without qemu-guest.nix, the
          # v0.1.1 initrd never sees any virtio-blk device at all under QEMU,
          # and the post-update reboot hangs waiting on every partition
          # device until the test driver's own watchdog panics the kernel.
          bundleV2 = updateBundleFor "0.1.1" [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
            "${nixpkgs}/nixos/modules/profiles/qemu-guest.nix"
          ];
        };

        ab-rollback = import ./nix/tests/ab-rollback.nix {
          inherit pkgs;
          v1 = applianceVersion;
          vBad = "0.1.2";
          imageV1 = instrumentedImageFor applianceVersion [ ];
          bundleBad = updateBundleFor "0.1.2" [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
            "${nixpkgs}/nixos/modules/profiles/qemu-guest.nix"
            { simqx.health.forceFailure = true; }
          ];
        };
      };

      formatter.${system} = pkgs.nixfmt-tree;
    };
}
