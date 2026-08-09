# S0 §14.4 verbatim: "An A/B update applies atomically and rolls back automatically
# on an induced health failure." vBad ships with simqx.health.forceFailure = true.
#
# Node config, media handling, staging and the updatectl invocation all follow
# ab-update.nix's proven mechanics (see that file's header comment for why): a
# qcow2 overlay over the immutable image, a tmpfs "/" so the qemu-vm module's
# auto-generated root doesn't clobber the real one, and squashfs media disks
# discovered dynamically rather than by hard-coded /dev name.
{
  pkgs,
  imageV1,
  bundleBad,
  v1,
  vBad,
}:
let
  mkMedia =
    name: root:
    pkgs.runCommand name { nativeBuildInputs = [ pkgs.squashfsTools ]; } ''
      mkdir root && cp ${root}/* root/
      mksquashfs root $out -all-root -no-fragments
    '';

  badMedia = mkMedia "update-media-bad-health" bundleBad;
in
pkgs.testers.runNixOSTest {
  name = "ab-rollback";

  nodes.machine =
    { lib, ... }:
    {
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
        qemu.drives = [
          {
            file = "${badMedia}";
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

      # Same headroom rationale as ab-update.nix: the stager's copy-and-verify
      # pass has no sparse-hole awareness, so the staged store transfer lands as
      # real, non-sparse bytes on the data partition. 20G leaves simqx-data
      # comfortably large enough for one staged update.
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

      # v1 is a healthy, uncounted factory boot: the gate passes and nothing
      # reboots. This is the uncounted-boot guard's positive exercise — it also
      # proves the health-check -> boot-complete.target wiring itself.
      machine.wait_for_unit("boot-complete.target")

      machine.succeed("mkdir -p /run/simqx/media /var/lib/simqx/updates")

      # Discover the media disk empirically, same technique as ab-update.nix:
      # it is the only whole block device carrying a bare squashfs filesystem.
      machine.succeed("udevadm settle")
      media = machine.succeed(
          "lsblk -rno NAME,FSTYPE,TYPE | awk '$2==\"squashfs\" && $3==\"disk\" {print $1}'"
      ).split()
      assert len(media) == 1, f"expected exactly one squashfs media disk, got {media!r}"
      bad_dev = f"/dev/{media[0]}"

      machine.succeed(f"mount -t squashfs -o ro {bad_dev} /run/simqx/media")
      machine.succeed(
          "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
          " --key-file /etc/simqx/update-verifying-key.pub | grep -qx '${vBad}'"
      )
      # This systemd (260.2) fronts sysupdate.d transfers with the `updatectl`
      # CLI, not `systemd-sysupdate` (see ab-update.nix's comment on this).
      machine.succeed("updatectl list")
      machine.succeed("updatectl update")

      # Atomic outcome, before reboot: counted UKI installed with full tries,
      # exactly as update.nix's "20-uki" transfer writes it (TriesLeft=3,
      # TriesDone=0 explicitly, hence "+3-0" and never the bare "+3" a naive
      # reading of systemd-sysupdate's docs might suggest).
      machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${vBad}+3-0\\.efi$'")
      machine.succeed("grep -q '^IMAGE_VERSION=\"${v1}\"$' /etc/os-release")

      # Reboot into the poisoned version. Its health gate fails (forceFailure);
      # simqx-boot-rollback reboots on each counted boot; systemd-boot decrements
      # the tries counter at each selection, and after three such attempts the
      # entry is spent and systemd-boot falls back to the unnumbered v1 UKI. The
      # whole sequence — three counted boots, three rollback-triggered reboots,
      # then the v1 fallback boot — happens inside this one qemu process. We do
      # not orchestrate the intermediate reboots — that is the point.
      #
      # Two driver details this needs, neither of which is the default:
      #   - `allow_reboot=True` on this start(): the driver launches qemu with
      #     `-no-reboot` otherwise, under which a guest-initiated
      #     `systemctl reboot` exits qemu instead of resetting it.
      #   - a manual reconnect loop: `machine.reboot()` (the driver's own
      #     helper for a *driver-triggered* reboot) sets `machine.connected =
      #     False` so the next call re-handshakes the backdoor. Our reboots are
      #     triggered autonomously from inside the guest instead, so the driver
      #     doesn't know to expect them; calling `wait_until_succeeds` directly
      #     hit a bare BrokenPipeError against the stale connection. Catching
      #     that (and other connection-level errors) and forcing the same
      #     `connected = False` / `connect()` re-handshake reproduces what
      #     `machine.reboot()` does for the driver-initiated case.
      machine.shutdown()
      machine.start(allow_reboot=True)

      import time as _time

      def wait_for_v1_settled(timeout=600):
          deadline = _time.time() + timeout
          while _time.time() < deadline:
              try:
                  if not machine.connected:
                      machine.connect()
                  status, _out = machine.execute(
                      "grep -q '^IMAGE_VERSION=\"${v1}\"$' /etc/os-release"
                  )
                  if status == 0:
                      return
              except Exception:
                  machine.connected = False
              _time.sleep(2)
          raise Exception("machine did not settle on v1 (${v1}) within " + str(timeout) + "s")

      # The final, settled state must be v1 again:
      wait_for_v1_settled(timeout=600)
      machine.wait_for_unit("boot-complete.target")

      # The bad UKI is spent (0 tries left) — systemd-boot will never pick it
      # again.
      machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${vBad}+0-3\\.efi$'")
      # And v1's factory UKI remains the unnumbered blessed one.
      machine.succeed("test -e /boot/EFI/Linux/simqx_${v1}.efi")
    '';
}
