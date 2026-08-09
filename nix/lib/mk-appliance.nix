{ nixpkgs, rustTools }:
{
  version,
  extraModules ? [ ],
}:
nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  specialArgs = { inherit rustTools; };
  modules = [
    ../modules/base.nix
    ../modules/egress.nix
    ../modules/image.nix
    { system.image.version = version; }
  ]
  ++ extraModules;
}
