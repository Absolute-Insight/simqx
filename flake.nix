{
  description = "SIMQX appliance platform — immutable A/B NixOS image";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      applianceVersion = "0.1.0";
    in
    {
      nixosConfigurations = { };

      packages.${system} = { };

      checks.${system} = { };

      formatter.${system} = pkgs.nixfmt-tree;
    };
}
