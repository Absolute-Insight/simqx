{
  description = "SIMQX appliance platform — immutable A/B NixOS image";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      applianceVersion = "0.1.0";
      mkAppliance = import ./nix/lib/mk-appliance.nix { inherit nixpkgs; };
    in
    {
      nixosConfigurations.simqx-one = mkAppliance { version = applianceVersion; };

      packages.${system} = {
        toplevel = self.nixosConfigurations.simqx-one.config.system.build.toplevel;
      };

      checks.${system} = {
        flake-invariants =
          let
            cfg = self.nixosConfigurations.simqx-one.config;
          in
          assert !cfg.nix.enable;
          assert !cfg.system.switch.enable;
          assert cfg.system.image.id == "simqx";
          assert cfg.system.image.version == applianceVersion;
          assert !cfg.users.mutableUsers;
          assert !cfg.services.openssh.settings.PasswordAuthentication;
          assert cfg.services.openssh.settings.PermitRootLogin == "no";
          assert !cfg.networking.useDHCP;
          pkgs.runCommand "flake-invariants" { } "touch $out";

        egress-deny = import ./nix/tests/egress.nix {
          inherit pkgs;
          modules = [
            ./nix/modules/base.nix
            ./nix/modules/egress.nix
          ];
        };
      };

      formatter.${system} = pkgs.nixfmt-tree;
    };
}
