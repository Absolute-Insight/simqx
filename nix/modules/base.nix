# The appliance baseline. Anything interactive, mutable, or network-originating is off:
# the box is commissioned, not administered like a server (S0 §2).
{
  lib,
  config,
  # `egress-deny` (nix/tests/egress.nix) imports this module directly, outside
  # mk-appliance.nix's specialArgs. The module system resolves an unlisted
  # module argument via `config._module.args`, not this pattern's own default
  # (NixOS's applyModuleArgs always looks the name up through specialArgs-or-
  # _module.args, ignoring a plain Nix `?` default here) — so the fallback
  # below is what actually keeps that check evaluable; real appliance builds
  # still get the genuine derivation from mk-appliance.nix's specialArgs.
  rustTools,
  ...
}:
{
  options.simqx.updates.verifyingKeyFile = lib.mkOption {
    type = lib.types.path;
    # Release builds MUST override this: the committed dev key is public knowledge.
    default = ../keys/dev-update.pub;
    description = "Ed25519 verifying key the update stager trusts (SQXU1 manifests).";
  };

  config = {
    # Fallback for evaluation contexts that don't thread rustTools through
    # specialArgs (see the argument comment above); mk-appliance.nix's real
    # specialArgs value is looked up first and never touches this default.
    _module.args.rustTools = lib.mkDefault null;

    system.image.id = "simqx";
    system.stateVersion = "26.05";
    # The test driver's own per-node naming (nixos/lib/testing/network.nix) also sets
    # this via mkDefault (priority 1000), so a plain mkDefault here collides with it
    # instead of losing to it. Priority 1200 sits strictly between that (1000) and the
    # option's own default (mkOptionDefault, 1500), so both cases resolve uniquely: the
    # test driver's per-node name wins inside a VM test, and "simqx" wins everywhere else.
    networking.hostName = lib.mkOverride 1200 "simqx";
    networking.useDHCP = false; # addresses are assigned at commissioning, never leased

    # NixOS enables systemd-timesyncd by default; the sealed image must not contain a
    # unit that originates outbound traffic on its own (S0 §12.3). Commissioning
    # re-enables it against the client's internal NTP server, alongside a matching
    # egress allow-list entry (S0 §2.6).
    services.timesyncd.enable = lib.mkDefault false;

    # The store partition is immutable and updates are whole-image (A/B): there is no
    # nix-daemon, no channels, no switch-to-configuration on the appliance.
    nix.enable = false;
    system.switch.enable = false;

    boot.initrd.systemd.enable = true;
    # The image boots a UKI via systemd-boot; Task 4 builds on this.
    boot.loader.grub.enable = false;

    users.mutableUsers = false;
    users.users.root.hashedPassword = "!";
    # This is the appliance reality — root is locked and the admin key arrives at
    # commissioning; NixOS requires this acknowledgement.
    users.allowNoPasswordLogin = true;
    users.users.simqx-admin = {
      isNormalUser = true;
      extraGroups = [ "wheel" ];
      # Commissioning injects the client sysadmin's key; tests inject via extraModules.
      openssh.authorizedKeys.keys = [ ];
    };

    services.openssh = {
      enable = true;
      settings = {
        PasswordAuthentication = false;
        KbdInteractiveAuthentication = false;
        PermitRootLogin = "no";
      };
      # /etc is tmpfs once the image layout lands (Task 4); host keys live on the data
      # partition so the appliance keeps its identity across reboots.
      hostKeys = [
        {
          path = "/var/lib/simqx/ssh/ssh_host_ed25519_key";
          type = "ed25519";
        }
      ];
    };

    documentation.enable = false;
    environment.defaultPackages = lib.mkForce [ ];
    environment.systemPackages = lib.optional (rustTools != null) rustTools;
    environment.etc."simqx/update-verifying-key.pub".source = config.simqx.updates.verifyingKeyFile;
    time.timeZone = "UTC";
  };
}
