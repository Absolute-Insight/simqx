{ nixpkgs }:
{
  version,
  extraModules ? [ ],
}:
nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  modules = [
    ../modules/base.nix
    ../modules/egress.nix
    { system.image.version = version; }
  ]
  ++ extraModules;
}
