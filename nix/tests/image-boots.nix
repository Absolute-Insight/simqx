# Boots the real repart image (instrumented variant) under UEFI and proves the layout:
# read-only store, tmpfs root, versioned partition labels, os-release version stamp.
#
# `virtualisation.diskImage` cannot point straight at `image`: reading the pinned
# nixpkgs's own nixos/modules/virtualisation/qemu-vm.nix shows the driver only
# creates a disk when the target path does *not* already exist — pointed at a Nix
# store path, it would open our immutable build output for read-write directly,
# not copy it. The pinned nixpkgs's own nixos/tests/appliance-repart-image*.nix
# tests solve this the supported way: build a throwaway qcow2 overlay backed by
# the store image (`qemu-img create -b … -F raw`) and point the driver at that via
# the `NIX_DISK_IMAGE` env var, which the qemu-vm module reads in preference to
# `virtualisation.diskImage`. The overlay lives in a real tmp file, so the store
# artefact is never opened for write.
{
  pkgs,
  image,
  version,
}:
pkgs.testers.runNixOSTest {
  name = "image-boots";

  nodes.machine =
    { lib, ... }:
    {
      # This node's own NixOS closure is never booted; it only drives qemu. The
      # system under test is `image`, booted from the overlay set up in
      # testScript below. A real "/" satisfies NixOS's own assertions for
      # evaluating this node; `virtualisation.fileSystems = mkVMOverride { }`
      # stops the qemu-vm module's auto-generated root fs from clobbering it
      # (same technique as nixpkgs's own appliance-repart-image-verity-store.nix).
      virtualisation.fileSystems = lib.mkVMOverride { };
      fileSystems."/" = {
        fsType = "tmpfs";
        options = [ "mode=0755" ];
      };

      boot.loader.grub.enable = false;

      virtualisation = {
        directBoot.enable = false;
        mountHostNixStore = false;
        useEFIBoot = true;
        useDefaultFilesystems = false;
      };
    };

  testScript =
    { nodes, ... }:
    ''
      import os
      import subprocess
      import tempfile

      # The shipped image is sized to its populated partitions only; on real
      # hardware it lands on a larger disk, and first boot's systemd-repart
      # claims the remainder for simqx-data. A qcow2 overlay exactly the size
      # of the backing raw image has no such remainder, so repart fails with
      # "Can't fit requested partitions into available free space" — give the
      # overlay headroom the backing file doesn't have.
      overlay = tempfile.NamedTemporaryFile()
      subprocess.run(
          [
              "${nodes.machine.virtualisation.qemu.package}/bin/qemu-img",
              "create",
              "-f",
              "qcow2",
              "-b",
              "${image}/simqx_${version}.raw",
              "-F",
              "raw",
              overlay.name,
              "12G",
          ],
          check=True,
      )
      os.environ["NIX_DISK_IMAGE"] = overlay.name

      machine.start()
      machine.wait_for_unit("multi-user.target")

      # The version stamp is the ground truth every later A/B assertion reads.
      # NixOS's os-release generator quotes any value that isn't purely
      # alphanumeric (nixos/modules/misc/version.nix's needsEscaping); "0.1.0"
      # has dots, so the line on disk is IMAGE_VERSION="0.1.0", not unquoted.
      machine.succeed("grep -q '^IMAGE_VERSION=\"${version}\"$' /etc/os-release")

      # Store partition: correct label, squashfs, mounted read-only at /nix/store.
      machine.succeed("lsblk -no PARTLABEL $(findmnt -no SOURCE /nix/store) | grep -qx 'store_${version}'")
      machine.succeed("findmnt -no OPTIONS /nix/store | grep -q '\\bro\\b'")

      # Planted violation: writing into the store must fail even for root.
      machine.fail("touch /nix/store/.simqx-write-probe")

      # Root is tmpfs; /var is the persistent data partition, grown on first boot.
      machine.succeed("findmnt -no FSTYPE / | grep -qx tmpfs")
      machine.succeed("lsblk -no PARTLABEL $(findmnt -no SOURCE /var) | grep -qx 'simqx-data'")

      # The B slot exists and is empty, ready for sysupdate.
      machine.succeed("lsblk -o PARTLABEL | grep -qx '_empty'")

      # ESP carries exactly the factory UKI, unnumbered (= permanently blessed fallback).
      machine.succeed("test -e /boot/EFI/Linux/simqx_${version}.efi")
    '';
}
