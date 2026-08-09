# The update path end to end, with its planted violation: tampered media stages
# nothing (INV-5), good media applies atomically and boots the new version.
#
# The node config follows nix/tests/image-boots.nix's proven mechanics, not the
# plan's literal `virtualisation.diskImage = "${imageV1}/..."` sketch: pointed
# straight at a Nix store path, the qemu-vm module would open our immutable
# build output for read-write. The `NIX_DISK_IMAGE`-backed qcow2 overlay (with
# first-boot repart headroom) and the `virtualisation.fileSystems = mkVMOverride
# { }` / real tmpfs "/" combination are exactly that file's discovery, reused
# verbatim here.
{
  pkgs,
  imageV1,
  bundleV2,
  v1,
  v2,
}:
let
  mkMedia =
    name: root:
    pkgs.runCommand name { nativeBuildInputs = [ pkgs.squashfsTools ]; } ''
      mkdir root && cp ${root}/* root/
      mksquashfs root $out -all-root -no-fragments
    '';

  goodMedia = mkMedia "update-media-good" bundleV2;

  tamperedMedia =
    pkgs.runCommand "update-media-tampered" { nativeBuildInputs = [ pkgs.squashfsTools ]; }
      ''
        mkdir root && cp ${bundleV2}/* root/ && chmod -R u+w root
        # Flip one byte mid-payload: the manifest hash must catch it.
        printf '\x5a' | dd of=root/simqx_${v2}.store.raw bs=1 seek=65536 conv=notrunc
        mksquashfs root $out -all-root -no-fragments
      '';
in
pkgs.testers.runNixOSTest {
  name = "ab-update";

  nodes.machine =
    { lib, ... }:
    {
      # This node's own NixOS closure is never booted; it only drives qemu. The
      # system under test is `imageV1`, booted from the overlay set up in
      # testScript below. A real "/" satisfies NixOS's own assertions for
      # evaluating this node; `virtualisation.fileSystems = mkVMOverride { }`
      # stops the qemu-vm module's auto-generated root fs from clobbering it
      # (same technique as image-boots.nix / nixpkgs's own
      # appliance-repart-image-verity-store.nix).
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
        # Extra virtio-blk media disks alongside the root drive image-boots.nix
        # already establishes via NIX_DISK_IMAGE. Which /dev/vdX each lands on
        # is not asserted here (qemu-vm.nix always forces `if=none` regardless
        # of the driveExtraOpts value below and attaches root first via its
        # own module config) — the test script discovers them by probing for
        # unpartitioned squashfs block devices instead of hard-coding names.
        qemu.drives = [
          {
            file = "${tamperedMedia}";
            driveExtraOpts = {
              format = "raw";
              "if" = "virtio";
              readonly = "on";
            };
          }
          {
            file = "${goodMedia}";
            driveExtraOpts = {
              format = "raw";
              "if" = "virtio";
              readonly = "on";
            };
          }
        ];
      };
    };

  testScript =
    { nodes, ... }:
    ''
      import os
      import subprocess
      import tempfile

      # Same headroom rationale as image-boots.nix: the shipped image is sized
      # to its populated partitions only, and first boot's systemd-repart
      # claims the remainder for simqx-data. This test additionally *stages*
      # an update into that data partition, and the stager's copy-and-verify
      # pass reads the source with a plain `Read`/`write_all` loop — it has no
      # sparse-hole awareness, so the store transfer's nominal 4G size (fixed
      # by image.nix's SizeMinBytes = SizeMaxBytes) lands on disk as 4G of
      # real, non-sparse bytes even though the squashfs payload inside it is
      # far smaller. 12G (image-boots.nix's figure, which never stages
      # anything) leaves simqx-data too small for that; 20G leaves it ~10G
      # after the esp/store/_empty partitions, comfortably clearing one
      # staged update.
      overlay = tempfile.NamedTemporaryFile()
      subprocess.run(
          [
              "${nodes.machine.virtualisation.qemu.package}/bin/qemu-img",
              "create",
              "-f",
              "qcow2",
              "-b",
              "${imageV1}/simqx_${v1}.raw",
              "-F",
              "raw",
              overlay.name,
              "20G",
          ],
          check=True,
      )
      os.environ["NIX_DISK_IMAGE"] = overlay.name

      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.succeed("grep -q '^IMAGE_VERSION=\"${v1}\"$' /etc/os-release")
      machine.succeed("mkdir -p /run/simqx/media /var/lib/simqx/updates")

      # Discover the two media disks empirically: they are the only whole
      # block devices carrying a bare squashfs filesystem (no partition
      # table), unlike the root disk's GPT-partitioned /dev/vda. Sorted name
      # order matches declaration order (tampered drive listed before good),
      # since both come from the same `qemu.drives` list value.
      machine.succeed("udevadm settle")
      media = sorted(
          machine.succeed(
              "lsblk -rno NAME,FSTYPE,TYPE | awk '$2==\"squashfs\" && $3==\"disk\" {print $1}'"
          ).split()
      )
      assert len(media) == 2, f"expected exactly two squashfs media disks, got {media!r}"
      tampered_dev, good_dev = (f"/dev/{name}" for name in media)

      # Planted violation: tampered media is refused outright, nothing staged.
      machine.succeed(f"mount -t squashfs -o ro {tampered_dev} /run/simqx/media")
      machine.fail(
          "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
          " --key-file /etc/simqx/update-verifying-key.pub"
      )
      machine.succeed("test -z \"$(ls -A /var/lib/simqx/updates)\"")
      machine.succeed("umount /run/simqx/media")

      # Good media stages, sysupdate applies.
      machine.succeed(f"mount -t squashfs -o ro {good_dev} /run/simqx/media")
      machine.succeed(
          "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
          " --key-file /etc/simqx/update-verifying-key.pub | grep -qx '${v2}'"
      )
      # This systemd (260.2, the pin) fronts sysupdate.d transfers with the
      # `updatectl` CLI, not `systemd-sysupdate`: the latter (and
      # systemd-sysupdated) ship only under lib/systemd/, never linked into
      # PATH, while `updatectl` is the bin/ entry point — the same tool
      # nixpkgs's own nixos/tests/systemd-sysupdate.nix drives.
      machine.succeed("updatectl list")
      machine.succeed("updatectl update")

      # Atomic outcome, before reboot: B slot carries the new label, ESP carries the
      # counted new UKI, and the running system is still untouched v1.
      #
      # The written name carries both counters, "+<TriesLeft>-<TriesDone>",
      # not the bare "+<TriesLeft>" the plan sketched: update.nix's "20-uki"
      # transfer sets both TriesLeft and TriesDone, and systemd-sysupdate's
      # boot-counting convention encodes both once both are tracked — a
      # suffix-less name (like the factory simqx_${v1}.efi) is reserved for
      # entries with no tries-tracking at all. Confirmed against the actual
      # install log: "Successfully installed ... as
      # '/boot/EFI/Linux/simqx_${v2}+3-0.efi'".
      machine.succeed("lsblk -o PARTLABEL | grep -qx 'store_${v2}'")
      machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${v2}+3-0\\.efi$'")
      machine.succeed("grep -q '^IMAGE_VERSION=\"${v1}\"$' /etc/os-release")

      # Reboot lands on the new version (systemd-boot sorts versions, tries permitting).
      machine.shutdown()
      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.succeed("grep -q '^IMAGE_VERSION=\"${v2}\"$' /etc/os-release")
    '';
}
