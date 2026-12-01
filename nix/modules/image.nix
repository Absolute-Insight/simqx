# The A/B disk layout (S0 §2.5, DR-2). The image ships slots A (populated) and B
# (_empty); the data partition is created on first boot and grows to fill the disk.
{
  config,
  lib,
  pkgs,
  modulesPath,
  utils,
  ...
}:
let
  version = config.system.image.version;
  # The unit systemd-fstab-generator creates to check /var before mounting it.
  dataFsck = "systemd-fsck@${utils.escapeSystemdPath "/dev/disk/by-partlabel/simqx-data"}.service";
in
{
  # nixpkgs only wires this module in for its own manual (`documentation.nixos.
  # extraModules`); a real system has to import it itself to get `image.repart`.
  imports = [ "${modulesPath}/image/repart.nix" ];

  boot.uki.name = "simqx";
  # boot.loader.grub.enable = false is already set permanently in base.nix.

  image.repart = {
    name = "simqx";
    inherit version; # split artefacts are named simqx_<version>.<SplitName>.raw
    split = true;
    partitions = {
      "10-esp" = {
        contents = {
          "/EFI/BOOT/BOOTX64.EFI".source = "${pkgs.systemd}/lib/systemd/boot/efi/systemd-bootx64.efi";
          "/EFI/Linux/simqx_${version}.efi".source =
            "${config.system.build.uki}/${config.system.boot.loader.ukiFile}";
          # editor no: the boot menu must never be a kernel-cmdline injection point.
          "/loader/loader.conf".source = pkgs.writeText "loader.conf" ''
            timeout 3
            editor no
          '';
        };
        repartConfig = {
          Type = "esp";
          Label = "esp";
          Format = "vfat";
          SizeMinBytes = "1G";
          SplitName = "-";
        };
      };
      "20-store" = {
        storePaths = [ config.system.build.toplevel ];
        stripNixStorePrefix = true;
        repartConfig = {
          Type = "linux-generic";
          Label = "store_${version}";
          Format = "squashfs";
          Minimize = "off";
          SizeMinBytes = "4G";
          SizeMaxBytes = "4G";
          ReadOnly = "yes";
          SplitName = "store";
        };
      };
      "30-empty" = {
        repartConfig = {
          Type = "linux-generic";
          Label = "_empty";
          SizeMinBytes = "4G";
          SizeMaxBytes = "4G";
          SplitName = "-";
        };
      };
    };
  };

  # First boot: systemd-repart creates the data partition in the remaining space.
  # With device left at its null default, repart infers the disk from the device
  # backing "/" — but "/" is tmpfs, which has none. Point it at the ESP instead;
  # repart resolves a partition path to its containing disk on its own.
  boot.initrd.systemd.repart.enable = true;
  boot.initrd.systemd.repart.device = "/dev/disk/by-partlabel/esp";
  systemd.repart.partitions."40-data" = {
    Type = "var";
    Label = "simqx-data";
    Format = "ext4";
  };

  # Every initrd consumer of the repart-managed disk waits for systemd-repart:
  # both mounts and the /var fsck (e2fsck opens the partition exclusively too).
  # Nothing else orders them. Repart works on the whole disk, holding it and
  # re-reading its partition table, and a mount or fsck that opens a partition
  # meanwhile fails with "Can't open blockdev", sending boot to emergency mode.
  # That happens on first boot, and on any boot where repart grows simqx-data
  # into a larger disk. Ordering only, not Requires=: a boot where repart has
  # nothing to do is unaffected. /boot is not needed for boot, so it mounts and
  # is checked in stage 2, long after the initrd repart has finished.
  boot.initrd.systemd.services.systemd-repart.before = [ dataFsck ];
  fileSystems = {
    "/" = {
      fsType = "tmpfs";
      options = [
        "mode=0755"
        "size=2G"
      ];
    };
    "/nix/store" = {
      device = "/dev/disk/by-partlabel/store_${version}";
      fsType = "squashfs";
      options = [
        "ro"
        "x-systemd.after=systemd-repart.service"
      ];
      neededForBoot = true;
    };
    "/var" = {
      device = "/dev/disk/by-partlabel/simqx-data";
      fsType = "ext4";
      options = [ "x-systemd.after=systemd-repart.service" ];
      neededForBoot = true;
    };
    "/boot" = {
      device = "/dev/disk/by-partlabel/esp";
      fsType = "vfat";
    };
  };
}
