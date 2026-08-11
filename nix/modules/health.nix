# The boot-assessment gate (S0 §2.5, §14.4). A boot is good when this says so —
# systemd-bless-boot then clears the tries counter. On a counted boot, failure
# reboots into the assessment fallback path; on an uncounted boot (factory image or
# already-blessed entry) failure logs at emergency level and does NOT reboot-loop.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.simqx.health;

  healthScript = pkgs.writeShellApplication {
    name = "simqx-health-check";
    runtimeInputs = [
      pkgs.util-linux # findmnt, lsblk
    ];
    # When forceFailure is set, the `exit 1` below is unconditional and every
    # later check is genuinely unreachable in that build — that is the point
    # of the planted-violation switch, not a bug shellcheck should block on.
    excludeShellChecks = [ "SC2317" ];
    text = ''
      ${lib.optionalString cfg.forceFailure ''
        echo "simqx-health-check: forced failure (simqx.health.forceFailure) — planted violation switch" >&2
        exit 1
      ''}

      # os-release quotes any value that isn't purely alphanumeric (it has dots),
      # so the on-disk line is IMAGE_VERSION="0.1.0" — sourcing the file, which
      # os-release is specified to support, is what actually strips those quotes;
      # a naive `sed 's/^IMAGE_VERSION=//p'` would leave them on and compare
      # store_"0.1.0" against the unquoted partition label store_0.1.0 forever.
      # shellcheck source=/dev/null
      . /etc/os-release
      running_version="$IMAGE_VERSION"

      # The store partition this system runs from must be the one its os-release
      # claims: a mismatch means a half-applied update.
      #
      # On a boot with an extra media disk attached (as in the ab-rollback
      # test), /nix/store shows up TWICE in the mount table — an artefact of
      # the initrd-to-main-system handoff for a `neededForBoot` filesystem —
      # so `findmnt -no SOURCE /nix/store` prints the same device on two
      # identical lines. The brief's `"$(findmnt ...)"` (quoted) turns that
      # into one argument containing a literal newline, which lsblk then
      # reports as "No such file or directory" for the whole two-line string.
      # The device itself is present and correct throughout; `head -n1` is
      # all that is needed once the two lines are known to agree.
      store_dev="$(findmnt -no SOURCE /nix/store | head -n1)"
      store_label="$(lsblk -no PARTLABEL "$store_dev")"
      if [ "$store_label" != "store_$running_version" ]; then
        echo "simqx-health-check: store partition $store_label != running version $running_version" >&2
        exit 1
      fi

      # The data partition must be writable — a read-only /var is a dying disk or a
      # broken mount, and blessing that boot would strand the next update.
      probe="/var/lib/simqx/.health-write-probe"
      if ! (touch "$probe" && rm "$probe"); then
        echo "simqx-health-check: /var is not writable" >&2
        exit 1
      fi

      # No failed units: degraded is not a state to bless. (Deliberately NOT
      # `systemctl is-system-running` — that reports "starting" while this very
      # gate is still a queued job, so it can never come back "running" here.)
      if systemctl --failed --no-legend | grep -q .; then
        echo "simqx-health-check: failed units present:" >&2
        systemctl --failed --no-legend >&2
        exit 1
      fi

      echo "simqx-health-check: ok (version $running_version)"
    '';
  };

  rollbackScript = pkgs.writeShellApplication {
    name = "simqx-boot-rollback";
    runtimeInputs = [
      pkgs.systemd
      pkgs.findutils
    ];
    text = ''
      # Counted boot (tries suffix present on the current version's ESP entry)
      # => reboot so systemd-boot burns a try and eventually falls back.
      # Uncounted boot => there is nothing to fall back to; scream, do not loop.
      #
      # Two things ruled out `bootctl` JSON for this check, both confirmed
      # empirically against this build:
      #   - `bootctl status --json=...` accepts the flag but does not honour
      #     it for the "status" verb — it prints the same plain-text report
      #     regardless of --json=short/pretty/off.
      #   - `bootctl list --json=...` *does* emit real JSON, and the
      #     currently-booted entry is the one with "isSelected": true — but
      #     its "id" field is normalised to the bare "simqx_<v>.efi" and does
      #     NOT carry the "+<left>-<done>" tries suffix even on a counted
      #     boot (observed directly: the very first counted boot of a freshly
      #     installed "+3-0" entry reported id "simqx_0.1.2.efi", no "+", even
      #     though `ls /boot/EFI/Linux` at that same moment shows the real,
      #     suffixed filename). Reading the ESP directory directly is the
      #     reliable source for this; nothing in `bootctl`'s JSON output
      #     preserves the live counter.
      #
      # A single `-name "simqx_$IMAGE_VERSION*.efi"` glob is not boundary-safe:
      # while running 0.1.2 it also matches simqx_0.1.20+3-0.efi, and which of
      # the two FAT directory returns first (deciding counted vs uncounted) is
      # not something this script controls. Two separate, boundary-anchored
      # lookups avoid that: the blessed name has nothing after the version but
      # ".efi", and a counted entry has "+" immediately after it. Blessed
      # takes precedence when (in principle) both existed, because a blessed
      # entry means this boot has nothing to fall back from — the exact
      # uncounted case this gate must never reboot-loop on.
      # shellcheck source=/dev/null
      . /etc/os-release
      blessed="/boot/EFI/Linux/simqx_$IMAGE_VERSION.efi"
      counted="$(find /boot/EFI/Linux -maxdepth 1 -name "simqx_$IMAGE_VERSION+*.efi" -print -quit)"
      if [ -e "$blessed" ]; then
        echo "simqx-boot-rollback: health failed on an uncounted (blessed/factory) boot ($blessed) — manual intervention required" >&2
      elif [ -n "$counted" ]; then
        echo "simqx-boot-rollback: counted boot ($counted) failed health, rebooting toward fallback" >&2
        systemctl reboot
      else
        echo "simqx-boot-rollback: health failed and no ESP entry found for version $IMAGE_VERSION — manual intervention required" >&2
      fi
    '';
  };
in
{
  options.simqx.health.forceFailure = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Force the boot health gate to fail. Exists so S0 §14.4 rollback is a testable, planted violation — never set in a shipped configuration.";
  };

  config = {
    # NixOS's own systemd module (nixos/modules/system/boot/systemd.nix)
    # already ships both "boot-complete.target" unconditionally and
    # "systemd-bless-boot.service" whenever the systemd package is built with
    # bootloader support (true here, confirmed empirically: `bootctl status`
    # reports the "Boot counting" feature) — both land in its default
    # `upstreamSystemUnits` list, concatenated with this option's value.
    # Re-declaring them here duplicates the list entries and the build fails
    # ("failed to create symbolic link ...boot-complete.target: File exists")
    # trying to symlink the same unit twice. Nothing to add.

    # Per systemd's own boot-assessment design (docs/AUTOMATIC_BOOT_ASSESSMENT.md):
    # systemd-bless-boot-generator pulls boot-complete.target into the
    # transaction ONLY when it detects the *current* boot entry is counted —
    # via systemd-bless-boot.service's Requires=boot-complete.target. On an
    # uncounted boot (the factory UKI, or an already-blessed one) nothing
    # requests the target at all, so it stays permanently inactive no matter
    # what Before=/RequiredBy= edges point at it (confirmed empirically: the
    # health-check service ran and logged "ok", yet boot-complete.target never
    # even attempted to start). We want it as a general boot-succeeded signal
    # on every boot, counted or not — so multi-user.target wants it always.
    #
    # A plain `wantedBy = [ "multi-user.target" ]` is not enough on its own —
    # verified empirically (this is not a documentation citation, it's what
    # `systemctl show` and the journal actually reported on this systemd
    # 260.2, both pasted below) — because it reproduces a real ordering cycle
    # every boot:
    #   systemd[1]: multi-user.target: Found ordering cycle:
    #     boot-complete.target/start after simqx-health-check.service/start
    #     after multi-user.target/start - after boot-complete.target
    #   systemd[1]: multi-user.target: Job boot-complete.target/start deleted
    #     to break ordering cycle starting with multi-user.target/start
    # `systemctl show boot-complete.target` in that (broken) configuration:
    #   Before=multi-user.target shutdown.target
    #   After=sysinit.target simqx-health-check.service
    #   DefaultDependencies=yes
    # i.e. boot-complete.target's own DefaultDependencies=yes (the default;
    # its upstream unit file does not set DefaultDependencies=no) is what adds
    # `Before=multi-user.target` to boot-complete.target itself once
    # multi-user.target wants it — closing the loop against health-check's
    # own explicit `before`/`after` edges. Setting DefaultDependencies=false
    # on boot-complete.target removes exactly that: with it in place,
    # `systemctl show boot-complete.target` reports `Before=` empty and
    # `DefaultDependencies=no`, the cycle is gone, and the explicit ordering
    # this target actually needs (After=sysinit.target from upstream,
    # After=simqx-health-check.service from health-check's own `before`) is
    # unaffected, since neither of those is default-dependency-injected.
    systemd.targets.boot-complete = {
      wantedBy = [ "multi-user.target" ];
      unitConfig.DefaultDependencies = false;
    };

    systemd.services.simqx-health-check = {
      description = "SIMQX boot health gate";
      requiredBy = [ "boot-complete.target" ];
      before = [ "boot-complete.target" ];
      after = [ "multi-user.target" ];
      wantedBy = [ "multi-user.target" ];
      onFailure = [ "simqx-boot-rollback.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = lib.getExe healthScript;
      };
    };

    systemd.services.simqx-boot-rollback = {
      description = "SIMQX rollback trigger for counted boots that failed health";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = lib.getExe rollbackScript;
      };
    };
  };
}
