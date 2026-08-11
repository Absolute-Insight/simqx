# systemd-sysupdate over the *verified* staging directory (the stager is the INV-5
# gate; sysupdate is the atomic apply). No timer: an update is an explicit
# maintenance action (S0 §7.3), never background behaviour on a sealed appliance.
{ config, pkgs, ... }:
let
  # The "10-store" transfer's Target.Path must name the *whole* disk device
  # node directly. "auto" is no use here — it resolves from the block device
  # backing the root filesystem, and ours is deliberately tmpfs (image.nix);
  # a partition path is no use either — sysupdate rejects it outright ("has
  # no GPT disk label, not suitable"), it does not walk up to the parent disk
  # the way systemd-repart's own `device=` already does for the same
  # by-partlabel symlink. No path under /dev is stable across the HCL's
  # virtio/NVMe/SATA controllers (by-id symlinks are keyed by a serial that
  # differs per physical unit), so there is no static string to put in the
  # transfer file. This unit resolves it once, empirically, at boot — from
  # the ESP's own HCL-neutral by-partlabel symlink, the same anchor
  # image.nix's initrd repart already trusts — and publishes a stable path
  # the static transfer definition can reference instead.
  systemDiskSymlink = "/run/simqx/system-disk";
in
{
  systemd.services."simqx-system-disk-symlink" = {
    description = "Resolve the whole disk carrying the appliance's A/B partitions";
    wantedBy = [ "multi-user.target" ];
    after = [
      "systemd-tmpfiles-setup.service"
      "dev-disk-by\\x2dpartlabel-esp.device"
    ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = pkgs.writeShellScript "simqx-system-disk-symlink" ''
        set -euo pipefail
        esp=$(${pkgs.coreutils}/bin/readlink -f /dev/disk/by-partlabel/esp)
        disk=$(${pkgs.util-linux}/bin/lsblk -no pkname "$esp")
        ${pkgs.coreutils}/bin/ln -sf "/dev/$disk" ${systemDiskSymlink}
      '';
    };
  };

  # systemd-sysupdated is D-Bus/socket-activated, not pulled in by
  # multi-user.target itself — an engineer could in principle run `updatectl`
  # before the oneshot above has run. Pulling it in as a dependency of the
  # activated service, rather than only ordering after it, closes that race.
  systemd.services.systemd-sysupdated = {
    wants = [ "simqx-system-disk-symlink.service" ];
    after = [ "simqx-system-disk-symlink.service" ];
  };

  systemd.sysupdate = {
    enable = true;
    transfers = {
      "10-store" = {
        Source = {
          Type = "regular-file";
          Path = "/var/lib/simqx/updates";
          MatchPattern = [ "simqx_@v.store.raw" ];
        };
        Target = {
          Type = "partition";
          Path = systemDiskSymlink;
          MatchPattern = "store_@v";
          MatchPartitionType = "linux-generic";
          InstancesMax = 2;
          ReadOnly = "yes";
        };
        Transfer = {
          Verify = "no"; # verification happened at staging, against the SQXU1 manifest
        };
      };
      "20-uki" = {
        Source = {
          Type = "regular-file";
          Path = "/var/lib/simqx/updates";
          MatchPattern = [ "simqx_@v.efi" ];
        };
        Target = {
          Type = "regular-file";
          Path = "/EFI/Linux";
          PathRelativeTo = "boot";
          MatchPattern = [
            "simqx_@v+@l-@d.efi"
            "simqx_@v+@l.efi"
            "simqx_@v.efi"
          ];
          Mode = "0444";
          TriesLeft = 3;
          TriesDone = 0;
          InstancesMax = 2;
        };
        Transfer = {
          Verify = "no";
        };
      };
    };
  };

  # sysupdate ships with a periodic timer; a sealed appliance does not phone anywhere,
  # and even local scans happen only when an engineer runs the update.
  systemd.timers."systemd-sysupdate".enable = false;

  systemd.tmpfiles.rules = [
    "d /var/lib/simqx/updates 0750 root root -"
    "d /run/simqx 0750 root root -"
  ];
}
