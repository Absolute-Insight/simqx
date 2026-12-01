# S1 Plan 2 — Appliance Image: NixOS Flake, Immutable A/B, Release Closure Implementation Plan

> **Status note (2026-12-01): landed** in PR #3 (`nix/`, `crates/envelope`,
> `crates/update`, `crates/update-signer`, `scripts/repro_check.sh`, `scripts/release_closure.sh`). The
> checkboxes below were never ticked; the merged code and its VM tests are the record.
> SIMQX is superseded by Meridian and archived; see the STATUS section of the
> [README](../../../README.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps
> use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The appliance's operating chassis — a pinned NixOS flake that builds an
immutable A/B disk image with signed offline updates, automatic rollback on failed boot
health, and a per-release closure archive whose reproducibility CI verifies rather than
assumes (S0 §2.5, §5.6; exit checks §14.4 and the §14.2/§14.9 planted-violation seeds).

**Architecture:** `image.repart` builds a GPT image — ESP + versioned read-only squashfs
store partition + empty B slot + a data partition created on first boot. The system boots
a UKI via systemd-boot; `systemd-sysupdate` writes updates into the inactive slot and
installs the new UKI with boot-assessment tries counters; `systemd-bless-boot` marks a
boot good only after a SIMQX health gate passes, otherwise the box reboots back onto the
previous blessed version. Update bundles arrive on locally attached media and are staged
only after an Ed25519-signed manifest (same envelope discipline as the Plan 1 licence
file) verifies fully offline — INV-5.

**Tech Stack:** Nix flakes pinned to `nixos-26.05`; `image.repart`, `boot.uki`,
`systemd.sysupdate`, systemd Automatic Boot Assessment, nftables; Rust (edition 2024,
existing workspace) for the update manifest signer/verifier; NixOS VM tests
(`pkgs.testers.runNixOSTest`) under KVM.

**S1 plan sequence** (recorded in Plan 1's header, unchanged): ① licence core (done) →
**② this plan** → ③ TPM measured boot + FDE → ④ diagnostics bundle → ⑤ backup/restore →
⑥ Pair failover/split-brain → ⑦ HCL + §14 verification harness. Each later plan is
written after its predecessor lands.

## Host prerequisites (once, before Task 1)

The dev host (WSL2) has no Nix and the user is not in the `kvm` group. Both need the
user's sudo password, so they run these themselves:

```bash
curl --proto '=https' --tlsv1.2 -sSf -L https://install.determinate.systems/nix | sh -s -- install
sudo usermod -aG kvm evo    # VM tests; /dev/kvm exists (crw-rw---- root:kvm), then open a new shell
```

The first `nix build` of a NixOS system downloads a few GB from cache.nixos.org into
`/nix` (716 GB free on `/`). This is build-host traffic; the *appliance* has no egress
(S0 §12.3 governs the product, not the build farm).

## Mechanism decision (Rule 2 — options considered)

**Chosen: `image.repart` + UKI + systemd-boot tries counters + `systemd.sysupdate`.**
The established NixOS appliance pattern (nixcademy A/B series; the
`applicative-systems/nixos-appliance-ota-update` demonstrator; x86.lol write-up):
versioned squashfs store partitions with `_empty` B slot, UKIs named `simqx_<v>.efi` in
the ESP, sysupdate `InstancesMax=2` for atomic slot rotation, systemd Automatic Boot
Assessment for rollback. Every component is upstream systemd, exercised by upstream
tests, and survivable for a decade of field versions.

Rejected: **(b) NixOS generations + the `boot.loader.systemd-boot` boot-counting module**
— generation rollback shares one mutable store partition, which is not "immutable A/B"
(DR-2), and the nixpkgs boot-counting module has a merge/revert/reinstate history
(PR #84204 → #447173) that makes it a shakier base than plain systemd tries-counting on
UKI files. **(c) A hand-rolled Rust A/B flasher** writing raw slots and flipping boot
entries — reimplements what sysupdate already does atomically, and hand-rolling the
atomic-swap layer is exactly the kind of code DR-6's reasoning says not to write when a
single-binary systemd component ships it.

**Signing decision inside the chosen mechanism:** sysupdate's native GPG verification
applies to `url-*` sources, and a sealed appliance has none. Updates therefore verify
*before* staging: an Ed25519-signed manifest (magic `SQXU1`, the Plan 1 envelope format
generalised) is checked by a Rust staging tool; sysupdate then consumes the verified
staging directory with `Verify=no`. One key discipline (Ed25519, offline, TPM-rooted
storage in Plan 3) across licence and update — INV-5's "signing chain … verifies fully
offline" with a single mechanism, no GPG keyring to manage.

## Global Constraints

Copied from S0 / ENGINEERING.md; every task's requirements include these.

- **S0 §12.1:** reproducible byte-for-byte from a pinned flake. `flake.lock` is
  committed; the reproducibility gate (Task 9) is CI-enforced, not aspirational.
- **S0 §12.3:** No egress. The appliance image may not contain a unit, timer, or
  default route that originates outbound traffic; nftables output policy is `drop`.
- **S0 §2.5:** A/B updates are atomic with automatic rollback on a failed health check;
  the full build closure is archived per release so a rebuild needs no network.
- **S0 §14 discipline:** checks must **fail on a planted violation**, not merely pass on
  the happy path. Each VM test in this plan carries at least one planted violation.
- **INV-5:** the signing chain for image/update/licence verifies fully offline.
- **ENGINEERING.md §1:** a commit that adds or moves a subsystem updates PROVENANCE.md
  in the same commit. `nix/` + `flake.nix` is a new subsystem (Task 1); so are the new
  crates (Task 5).
- **ENGINEERING.md §7:** package/product names are `simqx`/SIMQX; env vars `SIMQX_*`;
  no identifier or string names the inherited project.
- **ENGINEERING.md §9:** the failing test is written and *seen to fail* before the
  implementation.
- **Rust:** existing workspace conventions from Plan 1 — edition 2024,
  `license = "LicenseRef-SIMQX-Proprietary"`, `publish = false`, workspace deps,
  `cargo fmt`/`clippy -D warnings`/`cargo deny` all clean at every commit.
- **Version strings** (`system.image.version`, manifest `version`) match
  `^[A-Za-z0-9._]+$` — sysupdate's `@v` pattern charset. Dev sequence in this plan:
  `0.1.0` (factory), `0.1.1` (good update), `0.1.2` (health-broken update).
- **Nix code style:** `nixfmt-rfc-style` via `nix fmt`; CI diffs must be empty.
- **Commits:** `feat(appliance): …` / `test(appliance): …`; Co-Authored-By trailer per
  repo convention.
- **Option namespace:** everything we invent lives under `simqx.*` NixOS options.
- Nix option names in this plan are pinned against nixos-26.05. If an option has moved,
  the failing check names it — fix the option reference in place; do not redesign the
  task around it.

## File structure (end state)

```
flake.nix, flake.lock              # pinned nixos-26.05; all outputs
nix/lib/mk-appliance.nix           # { version, extraModules ? [] } -> nixosSystem
nix/modules/base.nix               # appliance basics: no nix on box, hardened ssh, users
nix/modules/egress.nix             # nftables default-deny + simqx.network.egressAllow
nix/modules/image.nix              # image.repart layout, UKI, filesystems, first-boot data partition
nix/modules/update.nix             # systemd.sysupdate transfers, staging dir, verifier wiring
nix/modules/health.nix             # boot-complete gate, bless-boot, rollback trigger
nix/keys/dev-update.key|.pub       # committed DEV-ONLY signing pair for tests/dev bundles
nix/tests/egress.nix               # checks.egress-deny
nix/tests/image-boots.nix          # checks.image-boots
nix/tests/ab-update.nix            # checks.ab-update (incl. tamper refusal)
nix/tests/ab-rollback.nix          # checks.ab-rollback (S0 §14.4)
crates/envelope/                   # generic SQX?1 Ed25519 envelope (extracted from licence)
crates/update/                     # UpdateManifest + verifier lib + bin simqx-stage-update
crates/update-signer/              # bin simqx-sign-update (keygen, sign)
scripts/release_closure.sh         # closure archive + manifest per release
scripts/repro_check.sh             # reproducibility gate with --self-test
.github/workflows/ci.yml           # + rust job, + appliance job
```

---

### Task 1: Flake skeleton, CI foundations, provenance row

The flake exists with pinned inputs and empty checks; CI gains the missing `rust` job
(Plan 1's 36 tests currently run nowhere in CI) and an `appliance` job running
`nix flake check`.

**Files:**
- Create: `flake.nix`
- Modify: `.gitignore`, `.github/workflows/ci.yml`, `PROVENANCE.md`
- Commit includes generated `flake.lock`

**Interfaces:**
- Produces: flake outputs skeleton (`nixosConfigurations`, `packages`, `checks`,
  `formatter` for `x86_64-linux`); `applianceVersion = "0.1.0"` let-binding every later
  task reads; CI jobs `rust` and `appliance`.

- [ ] **Step 1: See the toolchain and the gap fail/exist**

Run: `nix flake check` → fails (`nix: command not found` means the host prerequisite was
skipped — STOP and report BLOCKED; `error: … does not provide … flake.nix` is the
expected red). Run: `grep -c cargo .github/workflows/ci.yml` → `0` (the Rust CI gap is
real).

- [ ] **Step 2: Write `flake.nix`**

```nix
{
  description = "SIMQX appliance platform — immutable A/B NixOS image";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      applianceVersion = "0.1.0";
      mkAppliance = import ./nix/lib/mk-appliance.nix { inherit nixpkgs; };
    in
    {
      nixosConfigurations = { };

      packages.${system} = { };

      checks.${system} = { };

      formatter.${system} = pkgs.nixfmt-rfc-style;
    };
}
```

(`mkAppliance` is bound but unused until Task 2 — create `nix/lib/mk-appliance.nix` in
Task 2, and omit the binding here if `nix flake check` complains about the missing file;
in that case add it in Task 2 instead.)

- [ ] **Step 3: Lock and verify**

Run: `nix flake lock` then `nix flake check -L` → PASS. Run `nix fmt flake.nix` and
confirm no diff churn.

- [ ] **Step 4: Ignore Nix build artefacts**

Append to `.gitignore`:

```
# Nix build outputs
result
result-*
/out/
```

- [ ] **Step 5: Add the two CI jobs**

In `.github/workflows/ci.yml`, add:

```yaml
  rust:
    name: Rust workspace
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: dtolnay/rust-toolchain@stable
        with:
          components: rustfmt, clippy
      - uses: Swatinem/rust-cache@v2
      - run: cargo fmt --all --check
      - run: cargo clippy --workspace --all-targets -- -D warnings
      - run: cargo test --workspace
      # The dependency-licence gate for the Rust half of the codebase, mirroring
      # scripts/licence_gate.py for Python: the allow list is third-party-only,
      # first-party crates are ignored via private.ignore.
      - uses: EmbarkStudios/cargo-deny-action@v2

  appliance:
    name: Appliance image
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      # NixOS VM tests need KVM; GitHub's Linux runners expose /dev/kvm but not
      # world-usable — this udev rule is the documented enablement.
      - name: Enable KVM
        run: |
          echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm.rules
          sudo udevadm control --reload-rules
          sudo udevadm trigger --name-match=kvm
      - uses: DeterminateSystems/nix-installer-action@v20
      - uses: nix-community/cache-nix-action@v6
        with:
          primary-key: nix-${{ runner.os }}-${{ hashFiles('flake.nix', 'flake.lock', 'nix/**', 'Cargo.lock') }}
          restore-prefixes-first-match: nix-${{ runner.os }}-
      - name: Formatting
        run: |
          nix fmt
          git diff --exit-code
      - run: nix flake check -L
```

(Action versions: use the current major of each at implementation time; pin by major
tag as shown.)

- [ ] **Step 6: Verify what is verifiable locally**

Run: `cargo fmt --all --check && cargo clippy --workspace --all-targets -- -D warnings
&& cargo test --workspace` → all green (these are the exact commands CI will run).
Run: `python3 -c "import yaml,sys; yaml.safe_load(open('.github/workflows/ci.yml'))"` →
no output (well-formed).

- [ ] **Step 7: Provenance row**

Append to the PROVENANCE.md table, same commit (ENGINEERING.md §1):

```
| `flake.nix`, `nix/` | Appliance image platform (NixOS A/B) | Authored fresh | S0 §2.5/§5.6, DR-2 |
```

- [ ] **Step 8: Commit**

```bash
git add flake.nix flake.lock .gitignore .github/workflows/ci.yml PROVENANCE.md
git commit -m "feat(appliance): flake skeleton pinned to nixos-26.05; rust and appliance CI jobs"
```

---

### Task 2: Base appliance system

A minimal, hardened appliance system that evaluates and builds: no Nix tooling on the
box, no mutable users, keyed SSH only. The `flake-invariants` check pins these as
eval-time assertions.

**Files:**
- Create: `nix/lib/mk-appliance.nix`, `nix/modules/base.nix`
- Modify: `flake.nix`

**Interfaces:**
- Consumes: `applianceVersion`, `mkAppliance` binding from Task 1.
- Produces: `mkAppliance { version, extraModules ? [] } -> nixosSystem`;
  `nixosConfigurations.simqx-one`; `packages.x86_64-linux.toplevel`;
  `checks.x86_64-linux.flake-invariants`. Modules list inside `mk-appliance.nix` grows
  in Tasks 3/4/7/8 — each task appends its module there.

- [ ] **Step 1: Write the failing check**

In `flake.nix`, add to `checks.${system}`:

```nix
      checks.${system} = {
        flake-invariants =
          let
            cfg = self.nixosConfigurations.simqx-one.config;
          in
          assert !cfg.nix.enable;
          assert !cfg.system.switch.enable;
          assert cfg.system.image.id == "simqx";
          assert cfg.system.image.version == applianceVersion;
          assert !cfg.users.mutableUsers;
          assert !cfg.services.openssh.settings.PasswordAuthentication;
          assert cfg.services.openssh.settings.PermitRootLogin == "no";
          assert !cfg.networking.useDHCP;
          pkgs.runCommand "flake-invariants" { } "touch $out";
      };
```

Run: `nix flake check -L` → FAIL (`simqx-one` missing).

- [ ] **Step 2: Implement `nix/lib/mk-appliance.nix`**

```nix
{ nixpkgs }:
{
  version,
  extraModules ? [ ],
}:
nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  modules = [
    ../modules/base.nix
    { system.image.version = version; }
  ] ++ extraModules;
}
```

- [ ] **Step 3: Implement `nix/modules/base.nix`**

```nix
# The appliance baseline. Anything interactive, mutable, or network-originating is off:
# the box is commissioned, not administered like a server (S0 §2).
{ lib, ... }:
{
  system.image.id = "simqx";
  system.stateVersion = "26.05";
  # mkDefault: the VM test driver names nodes and needs to override this per node.
  networking.hostName = lib.mkDefault "simqx";
  networking.useDHCP = false; # addresses are assigned at commissioning, never leased

  # The store partition is immutable and updates are whole-image (A/B): there is no
  # nix-daemon, no channels, no switch-to-configuration on the appliance.
  nix.enable = false;
  system.switch.enable = false;

  boot.initrd.systemd.enable = true;

  users.mutableUsers = false;
  users.users.root.hashedPassword = "!";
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
  time.timeZone = "UTC";
}
```

- [ ] **Step 4: Wire the flake**

In `flake.nix`:

```nix
      nixosConfigurations.simqx-one = mkAppliance { version = applianceVersion; };

      packages.${system} = {
        toplevel = self.nixosConfigurations.simqx-one.config.system.build.toplevel;
      };
```

- [ ] **Step 5: Verify**

Run: `nix flake check -L` → PASS. Run: `nix build .#toplevel -L` → builds (first run
downloads; subsequent runs are cached). Run `nix fmt` → no diff.

- [ ] **Step 6: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): base system — no nix on box, immutable users, keyed ssh only"
```

---

### Task 3: Egress default-deny

The Rule 5 wall, in the image from the first boot: nftables `output` policy `drop`
including DNS, with a typed allow-list option for commissioning (S0 §2.6). The VM test
plants violations (outbound HTTP, outbound DNS) and proves them dead, and proves the
allow-list works.

**Files:**
- Create: `nix/modules/egress.nix`, `nix/tests/egress.nix`
- Modify: `flake.nix`, `nix/lib/mk-appliance.nix` (append `../modules/egress.nix`)

**Interfaces:**
- Produces: option `simqx.network.egressAllow` — list of
  `{ address : str, port : u16, protocol : "tcp"|"udp" }`;
  `checks.x86_64-linux.egress-deny`.

- [ ] **Step 1: Write the failing test — `nix/tests/egress.nix`**

```nix
# S0 §14.2 seed: zero non-allow-listed egress, including DNS, proven by planted
# violations — an appliance that can reach out is the failure this test exists to catch.
{ pkgs, modules }:
pkgs.testers.runNixOSTest {
  name = "egress-deny";

  nodes = {
    sealed =
      { ... }:
      {
        imports = modules;
        virtualisation.vlans = [ 1 ];
      };

    allowlisted =
      { nodes, ... }:
      {
        imports = modules;
        virtualisation.vlans = [ 1 ];
        simqx.network.egressAllow = [
          {
            address = nodes.peer.networking.primaryIPAddress;
            port = 80;
            protocol = "tcp";
          }
        ];
      };

    peer =
      { ... }:
      {
        virtualisation.vlans = [ 1 ];
        services.nginx.enable = true;
        services.nginx.virtualHosts.localhost.locations."/".return = "200 'peer-ok'";
        networking.firewall.allowedTCPPorts = [ 80 ];
      };
  };

  testScript =
    { nodes, ... }:
    let
      peerIp = nodes.peer.networking.primaryIPAddress;
    in
    ''
      start_all()
      for m in (sealed, allowlisted, peer):
          m.wait_for_unit("multi-user.target")
      sealed.wait_for_unit("nftables.service")

      # Planted violation 1: outbound HTTP from the sealed node must die.
      sealed.fail("curl --max-time 5 -sSf http://${peerIp}/")

      # Planted violation 2: outbound DNS must die too — DNS is the classic leak.
      sealed.fail("timeout 5 ${pkgs.dnsutils}/bin/dig @${peerIp} example.org")

      # The drop is visible, not silent: the kernel log carries the audit prefix.
      sealed.succeed("journalctl -k --no-pager | grep -q simqx-egress-drop")

      # Inbound management SSH still answers (established/related return path works).
      peer.succeed("${pkgs.netcat}/bin/nc -z sealed 22")

      # A commissioned allow-list entry is the one hole, and it works.
      allowlisted.succeed("curl --max-time 5 -sSf http://${peerIp}/ | grep -q peer-ok")
      # ...and only that hole: a different port on the same peer is still dead.
      allowlisted.fail("timeout 5 ${pkgs.netcat}/bin/nc -z ${peerIp} 443")
    '';
}
```

Wire in `flake.nix` (`checks.${system}`):

```nix
        egress-deny = import ./nix/tests/egress.nix {
          inherit pkgs;
          modules = [
            ./nix/modules/base.nix
            ./nix/modules/egress.nix
          ];
        };
```

Run: `nix flake check -L` → FAIL (`egress.nix` missing).

- [ ] **Step 2: Implement `nix/modules/egress.nix`**

```nix
# Rule 5 / S0 §12.3: the appliance originates nothing. Output policy is drop —
# including DNS — with named allow-list holes punched at commissioning (S0 §2.6).
{ config, lib, ... }:
let
  cfg = config.simqx.network;
  allowRule =
    e: "ip daddr ${e.address} ${e.protocol} dport ${toString e.port} accept";
in
{
  options.simqx.network.egressAllow = lib.mkOption {
    description = "Commissioned egress allow-list: client DBs, IdP, SMTP, syslog, NTP, PKI, backup target.";
    default = [ ];
    type = lib.types.listOf (
      lib.types.submodule {
        options = {
          address = lib.mkOption { type = lib.types.str; };
          port = lib.mkOption { type = lib.types.port; };
          protocol = lib.mkOption {
            type = lib.types.enum [
              "tcp"
              "udp"
            ];
          };
        };
      }
    );
  };

  config = {
    networking.firewall.enable = false; # replaced wholesale by the explicit ruleset
    networking.nftables.enable = true;
    networking.nftables.tables.simqx-sealed = {
      family = "inet";
      content = ''
        chain input {
          type filter hook input priority filter; policy drop;
          iifname "lo" accept
          ct state established,related accept
          ct state invalid drop
          tcp dport 22 accept
          ip protocol icmp icmp type echo-request accept
          ip6 nexthdr icmpv6 icmpv6 type { echo-request, nd-neighbor-solicit, nd-neighbor-advert } accept
        }
        chain forward {
          type filter hook forward priority filter; policy drop;
        }
        chain output {
          type filter hook output priority filter; policy drop;
          oifname "lo" accept
          ct state established,related accept
          ${lib.concatMapStringsSep "\n          " allowRule cfg.egressAllow}
          log prefix "simqx-egress-drop " counter drop
        }
      '';
    };
  };
}
```

- [ ] **Step 3: Append the module in `nix/lib/mk-appliance.nix`**

`../modules/egress.nix` joins the modules list.

- [ ] **Step 4: Verify**

Run: `nix build .#checks.x86_64-linux.egress-deny -L` → PASS (VM test; needs
`/dev/kvm`). Run `nix flake check -L` → PASS. `nix fmt` → no diff.

- [ ] **Step 5: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): egress default-deny including DNS, commissioned allow-list, planted-violation test"
```

---

### Task 4: A/B repart image with UKI boot

The actual disk image: ESP (1G) with systemd-boot and the versioned UKI, a 4G read-only
squashfs store partition labelled `store_0.1.0`, a 4G `_empty` B slot, and a data
partition created on first boot to fill the disk. Root is tmpfs; `/var` is the data
partition; `/nix/store` mounts read-only from the versioned partition.

**Files:**
- Create: `nix/modules/image.nix`, `nix/tests/image-boots.nix`
- Modify: `flake.nix`, `nix/lib/mk-appliance.nix` (append `../modules/image.nix`)

**Interfaces:**
- Consumes: `mkAppliance` (test builds an *instrumented* image variant via
  `extraModules`).
- Produces: `packages.x86_64-linux.applianceImage` (repart image, `split = true`, so the
  output dir contains both the full `simqx_0.1.0.raw` and the split
  `simqx_0.1.0.store.raw` update artefact); GPT labels `esp`, `store_<v>`, `_empty`,
  `simqx-data`; UKI file `simqx_<v>.efi`; an `instrumentedImageFor version extraModules`
  helper in `flake.nix` reused by Tasks 5–8's tests; `checks.x86_64-linux.image-boots`.

- [ ] **Step 1: Write the failing test — `nix/tests/image-boots.nix`**

```nix
# Boots the real repart image (instrumented variant) under UEFI and proves the layout:
# read-only store, tmpfs root, versioned partition labels, os-release version stamp.
{ pkgs, image, version }:
pkgs.testers.runNixOSTest {
  name = "image-boots";

  nodes.machine =
    { ... }:
    {
      virtualisation = {
        directBoot.enable = false;
        mountHostNixStore = false;
        useEFIBoot = true;
        # Boot the built appliance image, not a driver-synthesised disk. The driver
        # CoW-copies it, so the store artefact stays pristine.
        diskImage = "${image}/simqx_${version}.raw";
        useDefaultFilesystems = false;
      };
    };

  testScript = ''
    machine.start()
    machine.wait_for_unit("multi-user.target")

    # The version stamp is the ground truth every later A/B assertion reads.
    machine.succeed("grep -q '^IMAGE_VERSION=${version}$' /etc/os-release")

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
```

Wire in `flake.nix`:

```nix
      # Test images carry the NixOS test-driver backdoor; shipping images never do.
      instrumentedImageFor =
        version: extraModules:
        (mkAppliance {
          inherit version;
          extraModules = [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
          ] ++ extraModules;
        }).config.system.build.image;
```

(as a `let`-binding next to `mkAppliance`), plus:

```nix
        applianceImage = self.nixosConfigurations.simqx-one.config.system.build.image;
```

in `packages.${system}`, and in `checks.${system}`:

```nix
        image-boots = import ./nix/tests/image-boots.nix {
          inherit pkgs;
          version = applianceVersion;
          image = instrumentedImageFor applianceVersion [ ];
        };
```

Run: `nix flake check -L` → FAIL (`image.nix` missing / no `system.build.image`).

- [ ] **Step 2: Implement `nix/modules/image.nix`**

```nix
# The A/B disk layout (S0 §2.5, DR-2). The image ships slots A (populated) and B
# (_empty); the data partition is created on first boot and grows to fill the disk.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  version = config.system.image.version;
in
{
  boot.uki.name = "simqx";
  boot.loader.grub.enable = false;

  image.repart = {
    name = "simqx";
    inherit version; # split artefacts are named simqx_<version>.<SplitName>.raw
    split = true;
    partitions = {
      "10-esp" = {
        contents = {
          "/EFI/BOOT/BOOTX64.EFI".source =
            "${pkgs.systemd}/lib/systemd/boot/efi/systemd-bootx64.efi";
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
  boot.initrd.systemd.repart.enable = true;
  systemd.repart.partitions."40-data" = {
    Type = "var";
    Label = "simqx-data";
    Format = "ext4";
  };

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
      options = [ "ro" ];
      neededForBoot = true;
    };
    "/var" = {
      device = "/dev/disk/by-partlabel/simqx-data";
      fsType = "ext4";
      neededForBoot = true;
    };
    "/boot" = {
      device = "/dev/disk/by-partlabel/esp";
      fsType = "vfat";
    };
  };
}
```

- [ ] **Step 3: Append the module in `nix/lib/mk-appliance.nix`; wire flake outputs from Step 1**

- [ ] **Step 4: Verify**

Run: `nix build .#applianceImage -L` → the output contains `simqx_0.1.0.raw` and
`simqx_0.1.0.store.raw` (confirm both: `ls result/`). Run:
`nix build .#checks.x86_64-linux.image-boots -L` → PASS. `nix flake check -L` → PASS.

If the driver refuses the pre-built `diskImage`, the fallback with identical assertions
is to drive `qemu` directly from a `runCommand` check over the serial console (OVMF via
`pkgs.OVMF.fd`, `-snapshot`, expect-style matching on the os-release banner) — but
exhaust the `virtualisation.diskImage` route first; it is the supported one.

- [ ] **Step 5: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): A/B repart image — versioned squashfs store, UKI boot, first-boot data partition"
```

---

### Task 5: The `SQXU1` update manifest — envelope generalised, signer and verifier crates

Pure Rust, fully testable on this host today. The Plan 1 envelope becomes a generic
crate; the update manifest reuses it with magic `SQXU1`; `simqx-sign-update` signs a
bundle directory, `simqx-stage-update` verifies media and stages files atomically.

**Files:**
- Create: `crates/envelope/` (`Cargo.toml`, `src/lib.rs`, `tests/envelope.rs`)
- Create: `crates/update/` (`Cargo.toml`, `src/lib.rs`, `src/manifest.rs`,
  `src/stage.rs`, `src/bin/simqx-stage-update.rs`, `tests/{manifest,stage}.rs`)
- Create: `crates/update-signer/` (`Cargo.toml`, `src/main.rs`, `tests/cli.rs`)
- Modify: `Cargo.toml` (workspace members), `crates/licence/src/envelope.rs` (delegate
  to `envelope` crate; public API unchanged), `crates/licence/Cargo.toml`,
  `PROVENANCE.md`
- Create: `nix/keys/dev-update.key`, `nix/keys/dev-update.pub` (generated by the new
  keygen; **dev/test only** — the header comment in both files must say so)

**Interfaces:**
- Consumes: Plan 1's envelope wire format (magic ‖ u32-LE len ‖ JSON ‖ Ed25519 sig over
  the exact stored bytes; signature verified before any parse; two-stage
  schema-version check), key-file format (hex seed, 0600) and zeroization discipline
  from `crates/licence-issuer`.
- Produces:
  - `envelope::encode(magic: &[u8; 5], payload: &impl Serialize, key: &SigningKey) -> Vec<u8>`
  - `envelope::decode_and_verify<P: DeserializeOwned>(magic: &[u8; 5], file: &[u8], key: &VerifyingKey, supported_schema: u32) -> Result<P, EnvelopeError>`
  - `update::manifest::{UPDATE_MAGIC: &[u8;5] = b"SQXU1", SCHEMA_VERSION: u32 = 1, UpdateManifest { schema_version: u32, version: String, issued_at: DateTime<Utc>, files: Vec<BundleFile> }, BundleFile { name: String, sha256_hex: String, size: u64 }}` — `#[serde(deny_unknown_fields)]` on both
  - `update::stage::stage(media: &Path, staging: &Path, key: &VerifyingKey) -> Result<StagedUpdate, StageError>` where `StagedUpdate { version: String, files: Vec<PathBuf> }`
  - Bins: `simqx-sign-update` (subcommands `keygen`, `sign --key K --version V --dir D --out M [--issued-at RFC3339]`), `simqx-stage-update --media M --staging S --key-file PUB`
  - Manifest file name on media: `manifest.sqxu`.

Validation rules (each is a failing-test-first case):
- `version` must match `^[A-Za-z0-9._]+$` (sysupdate `@v` charset) — reject otherwise.
- `BundleFile.name` must match `^[A-Za-z0-9._+-]+$` — no `/`, no `..`; a manifest naming
  `../../boot/x` is a path-traversal attempt and is rejected before any I/O.
- Staging verifies signature → then, per file: existence, exact `size`, exact SHA-256 —
  any mismatch aborts with nothing staged.
- Atomicity: files copy to `<staging>/.incoming-<version>/`, fsync, then rename into
  place one by one; a hash failure on file N leaves zero files visible in staging.
- Signature over a tampered manifest byte, a truncated file, and a wrong key all yield
  distinct `StageError` variants (`Envelope`, `FileMismatch { name }`, — wrong key
  surfaces as `Envelope(BadSignature)`).

Core of `crates/update/src/manifest.rs` (the envelope generalisation in
`crates/envelope` keeps the *existing* `crates/licence/src/envelope.rs` logic verbatim
with `magic`/payload-type made parameters — that file is the reference implementation,
in this repo):

```rust
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

pub const UPDATE_MAGIC: &[u8; 5] = b"SQXU1";
pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpdateManifest {
    pub schema_version: u32,
    pub version: String,
    pub issued_at: DateTime<Utc>,
    pub files: Vec<BundleFile>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleFile {
    pub name: String,
    pub sha256_hex: String,
    pub size: u64,
}

pub fn valid_version(v: &str) -> bool {
    !v.is_empty() && v.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'_')
}

pub fn valid_file_name(n: &str) -> bool {
    !n.is_empty()
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'+' | b'-'))
        && n != "."
        && n != ".."
}
```

Core of `stage()` in `crates/update/src/stage.rs` — the order of operations is the
security property, keep it exactly:

```rust
pub fn stage(media: &Path, staging: &Path, key: &VerifyingKey) -> Result<StagedUpdate, StageError> {
    // 1. Signature first, before trusting a single byte of the manifest.
    let raw = fs::read(media.join("manifest.sqxu"))?;
    let manifest: UpdateManifest =
        envelope::decode_and_verify(UPDATE_MAGIC, &raw, key, SCHEMA_VERSION)?;

    // 2. Structural validation before any file I/O.
    if !valid_version(&manifest.version) {
        return Err(StageError::BadVersion(manifest.version));
    }
    if manifest.files.is_empty() {
        return Err(StageError::EmptyManifest);
    }
    for f in &manifest.files {
        if !valid_file_name(&f.name) {
            return Err(StageError::BadFileName(f.name.clone()));
        }
    }

    // 3. Copy everything into a hidden incoming dir, verifying size + SHA-256 as we
    //    stream. A mismatch anywhere aborts with the incoming dir removed — the
    //    staging dir proper never sees a partial or unverified update.
    let incoming = staging.join(format!(".incoming-{}", manifest.version));
    // ...create incoming; for each file: stream-copy media/<name> -> incoming/<name>,
    //    hashing with sha2; compare byte count to f.size and digest to f.sha256_hex
    //    (case-insensitive hex, like the licence TPM check); fsync each file...
    // 4. Only after every file verified: rename each incoming file into <staging>/,
    //    fsync the staging dir, remove the incoming dir.
}
```

(The elided stream-copy/rename bodies are ordinary `std::fs`/`sha2` code the tests in
Step 4 fully specify; on any error path, `incoming` is removed before returning.)

- [ ] **Step 1: Failing tests for the generic envelope** — port
  `crates/licence/tests/envelope.rs` cases to `crates/envelope/tests/envelope.rs`
  against the generic API with a toy payload type (round-trip, bad magic, truncated,
  trailing bytes, tampered byte, wrong key, unsupported schema, unknown field). Run:
  `cargo test -p envelope` → FAIL (crate missing).
- [ ] **Step 2: Implement `crates/envelope`** by generalising the existing
  `crates/licence/src/envelope.rs` logic (checked_add length arithmetic, exact-length
  check, signature-before-parse, two-stage schema parse). Run: `cargo test -p envelope`
  → PASS.
- [ ] **Step 3: Delegate the licence crate to it** — `licence::envelope::{encode,
  decode_and_verify}` keep their exact signatures and `EnvelopeError` re-export
  (`pub use envelope::EnvelopeError;`), internals call the generic crate with
  `b"SQXL1"`. Run: `cargo test --workspace` → all Plan 1 tests still green, unchanged.
- [ ] **Step 4: Failing tests for manifest validation and staging** (the rule list
  above, one test per rule, plus the happy path over tempdirs). Run:
  `cargo test -p update` → FAIL.
- [ ] **Step 5: Implement `crates/update`** (manifest, stage, thin bin over
  `stage()` with exit code 0/1 and staged-version on stdout). PASS.
- [ ] **Step 6: Failing CLI tests for the signer** (`tests/cli.rs`, black-box like
  Plan 1's issuer tests): keygen writes 0600 key/0644 pub with dev-warning header;
  `sign` over a fixture dir produces a manifest that `simqx-stage-update` accepts;
  `--issued-at` pins the timestamp (byte-identical manifest on repeat run — the nix
  build in Task 6 depends on this determinism). Run → FAIL.
- [ ] **Step 7: Implement `crates/update-signer`** reusing the issuer's key-handling
  discipline (OpenOptions create_new + mode 0o600, zeroized seed material on all
  paths). PASS.
- [ ] **Step 8: Generate the committed dev keypair**:
  `cargo run -p update-signer -- keygen --out nix/keys/dev-update` (writes
  `dev-update.key` + `dev-update.pub`; both begin with a `# DEV/TEST ONLY` line —
  keygen writes that header itself).
- [ ] **Step 9: Full verification**: `cargo fmt --all --check`,
  `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace`,
  `cargo deny check`. All green.
- [ ] **Step 10: PROVENANCE.md rows** for the three crates (Authored fresh; basis S0
  §7.3/INV-5), same commit.
- [ ] **Step 11: Commit**

```bash
git add Cargo.toml Cargo.lock crates/ nix/keys/ PROVENANCE.md
git commit -m "feat(appliance): SQXU1 update manifest — generic envelope, signer, atomic verifying stager"
```

---

### Task 6: Nix builds the Rust tools and the signed update bundle

The flake builds the workspace bins; `packages.updateBundle` assembles
`simqx_<v>.store.raw` + `simqx_<v>.efi` + a dev-key-signed `manifest.sqxu`. The verifier
and the dev public key land in the image.

**Files:**
- Create: `nix/lib/rust-tools.nix`, `nix/lib/update-bundle.nix`
- Modify: `flake.nix`, `nix/modules/base.nix` (verifier package + key into the image)

**Interfaces:**
- Consumes: Task 4's split image artefacts and `instrumentedImageFor`; Task 5's bins and
  dev keys.
- Produces: `rustTools` package (bins `simqx-stage-update`, `simqx-sign-update`);
  `updateBundleFor version extraModules` flake-level helper → derivation whose output
  contains exactly `simqx_<v>.store.raw`, `simqx_<v>.efi`, `manifest.sqxu`;
  `packages.x86_64-linux.updateBundle` (= `updateBundleFor applianceVersion [ ]`);
  option `simqx.updates.verifyingKeyFile` (path, default `nix/keys/dev-update.pub`)
  rendered to `/etc/simqx/update-verifying-key.pub`.

- [ ] **Step 1: Failing build** — wire `packages.rustTools` and
  `packages.updateBundle` into `flake.nix` first (referencing the two new files), run
  `nix build .#updateBundle -L` → FAIL (files missing).

- [ ] **Step 2: Implement `nix/lib/rust-tools.nix`**

```nix
{ pkgs, lib }:
pkgs.rustPlatform.buildRustPackage {
  pname = "simqx-tools";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [
      ../../Cargo.toml
      ../../Cargo.lock
      ../../crates
    ];
  };
  cargoLock.lockFile = ../../Cargo.lock;
  cargoBuildFlags = [
    "-p"
    "update"
    "-p"
    "update-signer"
  ];
}
```

- [ ] **Step 3: Implement `nix/lib/update-bundle.nix`**

```nix
# A signed update bundle: the split store partition image, the UKI, and the SQXU1
# manifest over both. Signed at build time with the committed DEV key — release
# bundles are re-signed by scripts/release_closure.sh with the production key.
# --issued-at is pinned so the bundle is byte-reproducible.
{
  pkgs,
  rustTools,
  devKey,
}:
{
  version,
  image,
  uki,
  ukiFile,
}:
pkgs.runCommand "simqx-update-bundle-${version}" { } ''
  mkdir -p $out
  cp ${image}/simqx_${version}.store.raw $out/
  cp ${uki}/${ukiFile} $out/simqx_${version}.efi
  chmod u+w $out/*
  ${rustTools}/bin/simqx-sign-update sign \
    --key ${devKey} \
    --version ${version} \
    --dir $out \
    --out $out/manifest.sqxu \
    --issued-at 1970-01-01T00:00:00Z
''
```

- [ ] **Step 4: Wire `flake.nix`** — in the `let` block:

```nix
      rustTools = import ./nix/lib/rust-tools.nix {
        inherit pkgs;
        inherit (nixpkgs) lib;
      };

      mkUpdateBundle = import ./nix/lib/update-bundle.nix {
        inherit pkgs rustTools;
        devKey = ./nix/keys/dev-update.key;
      };

      # A signed bundle for any version/variant. Tests pass the instrumentation
      # module; packages.updateBundle passes none.
      updateBundleFor =
        version: extraModules:
        let
          sys = mkAppliance { inherit version extraModules; };
        in
        mkUpdateBundle {
          inherit version;
          image = sys.config.system.build.image;
          uki = sys.config.system.build.uki;
          ukiFile = sys.config.system.boot.loader.ukiFile;
        };
```

and in `packages.${system}`:

```nix
        rustTools = rustTools;
        updateBundle = updateBundleFor applianceVersion [ ];
```

- [ ] **Step 5: Verifier and key into the image.** `mk-appliance.nix` gains the tools
  as a `specialArgs` pass-through:

```nix
{ nixpkgs, rustTools }:
{
  version,
  extraModules ? [ ],
}:
nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  specialArgs = { inherit rustTools; };
  modules = [
    # ...existing list unchanged...
  ] ++ extraModules;
}
```

(the `flake.nix` call site becomes
`mkAppliance = import ./nix/lib/mk-appliance.nix { inherit nixpkgs rustTools; };`).
`nix/modules/base.nix` takes `rustTools` in its header (`{ lib, config, rustTools, ... }`)
and gains:

```nix
  options.simqx.updates.verifyingKeyFile = lib.mkOption {
    type = lib.types.path;
    # Release builds MUST override this: the committed dev key is public knowledge.
    default = ../keys/dev-update.pub;
    description = "Ed25519 verifying key the update stager trusts (SQXU1 manifests).";
  };
```

with, in its `config` section (base.nix becomes an `options`/`config`-structured
module in this step):

```nix
    environment.systemPackages = [ rustTools ];
    environment.etc."simqx/update-verifying-key.pub".source =
      config.simqx.updates.verifyingKeyFile;
```

- [ ] **Step 6: Verify**

`nix build .#updateBundle -L` → output has exactly the three files; run the round-trip
proof on the host:

```bash
nix build .#rustTools -o result-tools
mkdir -p /tmp/stage-probe && ./result-tools/bin/simqx-stage-update \
  --media result --staging /tmp/stage-probe --key-file nix/keys/dev-update.pub
```

→ exit 0, staged version `0.1.0` printed. Reproducibility spot-check (Task 9 automates
it): `nix build .#updateBundle --rebuild` → no determinism error. `nix flake check -L`
still green.

- [ ] **Step 7: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): nix-built rust tools and dev-signed reproducible update bundle"
```

---

### Task 7: sysupdate A/B transfers and the update test

`systemd-sysupdate` consumes the verified staging directory: store partition into the
`_empty`/oldest slot, UKI into the ESP with tries counters. The VM test walks the real
path — media in, tampered media refused, good media staged, update applied, reboot into
the new version.

**Files:**
- Create: `nix/modules/update.nix`, `nix/tests/ab-update.nix`
- Modify: `flake.nix`, `nix/lib/mk-appliance.nix` (append `../modules/update.nix`)

**Interfaces:**
- Consumes: `updateBundleFor`, `instrumentedImageFor`, staging contract from Task 5
  (`/var/lib/simqx/updates`, media at `/run/simqx/media`).
- Produces: `checks.x86_64-linux.ab-update`; sysupdate transfer definitions every later
  plan's update path rides on; no auto-update timer (updates are an explicit
  maintenance action, S0 §7.3).

- [ ] **Step 1: Write the failing test — `nix/tests/ab-update.nix`**

```nix
# The update path end to end, with its planted violation: tampered media stages
# nothing (INV-5), good media applies atomically and boots the new version.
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
    { ... }:
    {
      virtualisation = {
        directBoot.enable = false;
        mountHostNixStore = false;
        useEFIBoot = true;
        diskImage = "${imageV1}/simqx_${v1}.raw";
        useDefaultFilesystems = false;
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

  testScript = ''
    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("grep -q '^IMAGE_VERSION=${v1}$' /etc/os-release")
    machine.succeed("mkdir -p /run/simqx/media /var/lib/simqx/updates")

    # Planted violation: tampered media is refused outright, nothing staged.
    machine.succeed("mount -t squashfs -o ro /dev/vdb /run/simqx/media")
    machine.fail(
        "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
        " --key-file /etc/simqx/update-verifying-key.pub"
    )
    machine.succeed("test -z \"$(ls -A /var/lib/simqx/updates)\"")
    machine.succeed("umount /run/simqx/media")

    # Good media stages, sysupdate applies.
    machine.succeed("mount -t squashfs -o ro /dev/vdc /run/simqx/media")
    machine.succeed(
        "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
        " --key-file /etc/simqx/update-verifying-key.pub | grep -qx '${v2}'"
    )
    machine.succeed("systemd-sysupdate list")
    machine.succeed("systemd-sysupdate update")

    # Atomic outcome, before reboot: B slot carries the new label, ESP carries the
    # counted new UKI, and the running system is still untouched v1.
    machine.succeed("lsblk -o PARTLABEL | grep -qx 'store_${v2}'")
    machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${v2}+3\\.efi$'")
    machine.succeed("grep -q '^IMAGE_VERSION=${v1}$' /etc/os-release")

    # Reboot lands on the new version (systemd-boot sorts versions, tries permitting).
    machine.shutdown()
    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("grep -q '^IMAGE_VERSION=${v2}$' /etc/os-release")
  '';
}
```

Wire in `flake.nix` `checks`:

```nix
        ab-update = import ./nix/tests/ab-update.nix {
          inherit pkgs;
          v1 = applianceVersion;
          v2 = "0.1.1";
          imageV1 = instrumentedImageFor applianceVersion [ ];
          bundleV2 = updateBundleFor "0.1.1" [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
          ];
        };
```

Run → FAIL (`update.nix` module missing; `systemd-sysupdate` not present).

- [ ] **Step 2: Implement `nix/modules/update.nix`**

```nix
# systemd-sysupdate over the *verified* staging directory (the stager is the INV-5
# gate; sysupdate is the atomic apply). No timer: an update is an explicit
# maintenance action (S0 §7.3), never background behaviour on a sealed appliance.
{ config, ... }:
{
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
          Path = "auto";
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
```

- [ ] **Step 3: Append module; verify**

`nix build .#checks.x86_64-linux.ab-update -L` → PASS. `nix flake check -L` → PASS.
`nix fmt` → no diff.

- [ ] **Step 4: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): sysupdate A/B transfers over verified staging; tamper-refusal and update test"
```

---

### Task 8: Boot assessment — health gate, bless, automatic rollback (S0 §14.4)

A boot is good only when the SIMQX health gate says so. Good ⇒ `systemd-bless-boot`
strips the tries counter. Bad on a counted boot ⇒ deliberate reboot; after 3 tries
systemd-boot falls back to the previous blessed UKI. Bad on an uncounted (factory /
already-blessed) boot ⇒ loud logging, **no** reboot loop.

**Files:**
- Create: `nix/modules/health.nix`, `nix/tests/ab-rollback.nix`
- Modify: `flake.nix`, `nix/lib/mk-appliance.nix` (append `../modules/health.nix`)

**Interfaces:**
- Consumes: Task 7's update path (the rollback test applies a v3 bundle).
- Produces: option `simqx.health.forceFailure` (bool, default `false` — the planted
  violation switch, exists precisely so §14.4 is testable); units
  `simqx-health-check.service`, `simqx-boot-rollback.service`;
  `checks.x86_64-linux.ab-rollback`. Plan 4 (diagnostics) extends the health script's
  checks; the gate wiring here is what it plugs into.

- [ ] **Step 1: Write the failing test — `nix/tests/ab-rollback.nix`**

```nix
# S0 §14.4 verbatim: "An A/B update applies atomically and rolls back automatically
# on an induced health failure." v3 ships with simqx.health.forceFailure = true.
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
    { ... }:
    {
      virtualisation = {
        directBoot.enable = false;
        mountHostNixStore = false;
        useEFIBoot = true;
        diskImage = "${imageV1}/simqx_${v1}.raw";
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

  testScript = ''
    machine.start()
    machine.wait_for_unit("multi-user.target")

    # v1 is a healthy, uncounted factory boot: the gate passes and nothing reboots.
    machine.wait_for_unit("boot-complete.target")

    machine.succeed("mkdir -p /run/simqx/media /var/lib/simqx/updates")
    machine.succeed("mount -t squashfs -o ro /dev/vdb /run/simqx/media")
    machine.succeed(
        "simqx-stage-update --media /run/simqx/media --staging /var/lib/simqx/updates"
        " --key-file /etc/simqx/update-verifying-key.pub"
    )
    machine.succeed("systemd-sysupdate update")
    machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${vBad}+3\\.efi$'")

    # Reboot into the poisoned version. Its health gate fails; the rollback unit
    # reboots on counted boots; after three strikes systemd-boot falls back to v1.
    # We do not orchestrate the intermediate reboots — that is the point.
    machine.shutdown()
    machine.start()
    machine.wait_for_console_text("simqx-health-check")
    # The final, settled state must be v1 again:
    machine.wait_until_succeeds(
        "grep -q '^IMAGE_VERSION=${v1}$' /etc/os-release", timeout=600
    )
    machine.wait_for_unit("boot-complete.target")

    # The bad UKI is spent (0 tries left) — systemd-boot will never pick it again.
    machine.succeed("ls /boot/EFI/Linux | grep -q '^simqx_${vBad}+0-3\\.efi$'")
    # And v1's factory UKI remains the unnumbered blessed one.
    machine.succeed("test -e /boot/EFI/Linux/simqx_${v1}.efi")
  '';
}
```

Wire in `flake.nix` `checks`:

```nix
        ab-rollback = import ./nix/tests/ab-rollback.nix {
          inherit pkgs;
          v1 = applianceVersion;
          vBad = "0.1.2";
          imageV1 = instrumentedImageFor applianceVersion [ ];
          bundleBad = updateBundleFor "0.1.2" [
            "${nixpkgs}/nixos/modules/testing/test-instrumentation.nix"
            { simqx.health.forceFailure = true; }
          ];
        };
```

Run → FAIL (no `simqx.health.forceFailure` option, no `boot-complete.target` wiring).

Note on the driver and unattended reboots: the qemu process survives a guest reboot, so
the sequence "vBad boots → health fails → `FailureAction`-style reboot ×3 → v1 boots"
happens inside one `machine.start()`. `wait_until_succeeds` polls through the backdoor
as each boot comes up; the final settle assertion is version v1 plus
`boot-complete.target`. If the backdoor connection wedges across the automatic reboots,
split the wait into `machine.wait_for_console_text("Welcome to")` markers counted per
boot — same assertions, more patience.

- [ ] **Step 2: Implement `nix/modules/health.nix`**

```nix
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
    text = ''
      ${lib.optionalString cfg.forceFailure ''
        echo "simqx-health-check: forced failure (simqx.health.forceFailure) — planted violation switch" >&2
        exit 1
      ''}

      # The store partition this system runs from must be the one its os-release
      # claims: a mismatch means a half-applied update.
      running_version="$(sed -n 's/^IMAGE_VERSION=//p' /etc/os-release)"
      store_label="$(lsblk -no PARTLABEL "$(findmnt -no SOURCE /nix/store)")"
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
      pkgs.jq
    ];
    text = ''
      # Counted boot (tries suffix present) => reboot so systemd-boot burns a try and
      # eventually falls back. Uncounted boot => there is nothing to fall back to;
      # scream, do not loop.
      tries="$(bootctl status --json=short | jq -r '.currentEntry // empty' )"
      case "$tries" in
        *+*)
          echo "simqx-boot-rollback: counted boot failed health, rebooting toward fallback" >&2
          systemctl reboot
          ;;
        *)
          echo "simqx-boot-rollback: health failed on an uncounted (blessed/factory) boot — manual intervention required" >&2
          ;;
      esac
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
    systemd.additionalUpstreamSystemUnits = [
      "boot-complete.target"
      "systemd-bless-boot.service"
    ];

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
```

Implementation notes the test will enforce: `bootctl status --json=short` field names
(`currentEntry`) and the exact tries-suffix parsing may need adjusting against systemd
in 26.05 — the rollback test is the arbiter. Blessing depends on
`systemd-bless-boot-generator` pulling `systemd-bless-boot.service` into counted boots;
if NixOS filters that generator out of its systemd package, re-enable it explicitly —
the symptom is a tries counter that never clears on a healthy counted boot. Bless
coverage lives in this task's test: v1 reaching `boot-complete.target` proves the gate
wiring, and vBad ending at `+0-3` proves the counted path burned its tries instead of
being blessed.

- [ ] **Step 3: Append module; verify**

`nix build .#checks.x86_64-linux.ab-rollback -L` → PASS (budget ~10 min: five boots).
Re-run `nix build .#checks.x86_64-linux.ab-update -L` — Task 7's test now also exercises
the bless path on its final boot; it must still pass with health.nix in the module list.
`nix flake check -L` → PASS.

- [ ] **Step 4: Commit**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): boot health gate, bless-boot, automatic A/B rollback per S0 §14.4"
```

---

### Task 9: Release closure archive and the reproducibility gate

S0 §2.5's two enforcement artefacts: `scripts/release_closure.sh` produces the
per-release archive (closure store + manifest + hashes — the thing the diagnostics
bundle's closure hash points back to), and `scripts/repro_check.sh` is the CI gate that
*fails on a planted violation* (an intentionally non-deterministic build), then verifies
the real targets.

**Files:**
- Create: `scripts/release_closure.sh`, `scripts/repro_check.sh`
- Modify: `flake.nix` (the `repro-canary` package), `.github/workflows/ci.yml`
  (appliance job steps)

**Interfaces:**
- Consumes: `packages.{toplevel,applianceImage,updateBundle}`.
- Produces: `packages.x86_64-linux.repro-canary` (deliberately non-reproducible —
  exists only as the gate's self-test target); the two scripts; CI enforcement. Plan 4's
  diagnostics bundle will embed the closure hash this script records.

- [ ] **Step 1: The canary and the failing self-test**

In `flake.nix` `packages.${system}`:

```nix
        # Deliberately non-deterministic. scripts/repro_check.sh --self-test proves
        # the reproducibility gate trips on it; if this ever "passes", the gate is
        # broken, not the canary fixed.
        repro-canary = pkgs.runCommand "simqx-repro-canary" { } ''
          date +%s.%N > $out
        '';
```

Write `scripts/repro_check.sh`:

```bash
#!/usr/bin/env bash
# Reproducibility is a tested property, not a slogan (S0 §13). `nix build --rebuild`
# rebuilds a target and fails if the output differs from the store copy.
#
#   repro_check.sh --self-test          the gate must FAIL on the planted canary
#   repro_check.sh <installable>...     the gate must PASS on real targets
set -euo pipefail

if [[ "${1:-}" == "--self-test" ]]; then
  nix build .#repro-canary -L
  if nix build .#repro-canary --rebuild 2>/dev/null; then
    echo "repro gate BROKEN: the planted non-deterministic canary passed --rebuild" >&2
    exit 1
  fi
  echo "repro gate self-test ok: canary tripped it"
  exit 0
fi

[[ $# -ge 1 ]] || { echo "usage: $0 --self-test | <installable>..." >&2; exit 2; }
for target in "$@"; do
  nix build "$target" -L
  nix build "$target" --rebuild -L
  echo "reproducible: $target"
done
```

Run: `chmod +x scripts/repro_check.sh && ./scripts/repro_check.sh --self-test` → FAIL
(canary package not defined yet if script written first — write script, see it fail,
then add the canary and see the self-test pass; that is this task's red/green).

- [ ] **Step 2: `scripts/release_closure.sh`**

```bash
#!/usr/bin/env bash
# The per-release closure archive (S0 §2.5): everything needed to rebuild and re-serve
# this release offline, years later, plus the manifest whose closure hash the
# diagnostics bundle (Plan 4) carries. Usage: release_closure.sh <outdir>
set -euo pipefail

outdir="${1:?usage: release_closure.sh <outdir>}"
mkdir -p "$outdir"

targets=(.#toplevel .#applianceImage .#updateBundle)
declare -A outpaths
for t in "${targets[@]}"; do
  nix build "$t" -L
  outpaths[$t]="$(nix path-info "$t")"
done

# The closure itself, as a file:// binary cache any future nix can substitute from.
nix copy --to "file://$outdir/closure" "${targets[@]}"

# The manifest: every store path + narHash in the closure, and the toplevel hash that
# names this release.
nix path-info --recursive --json "${targets[@]}" > "$outdir/closure-manifest.json"
python3 - "$outdir" <<'EOF'
import json, sys, pathlib
out = pathlib.Path(sys.argv[1])
paths = json.loads((out / "closure-manifest.json").read_text())
entries = paths if isinstance(paths, list) else list(paths.values())
print(f"closure paths: {len(entries)}")
EOF

for t in "${targets[@]}"; do
  # Completeness proof: the archived store can answer for the target on its own.
  nix path-info --store "file://$outdir/closure" "${outpaths[$t]}" > /dev/null
  echo "archived: $t -> ${outpaths[$t]}"
done

echo "release closure archived to $outdir"
```

Run: `chmod +x scripts/release_closure.sh && ./scripts/release_closure.sh /tmp/simqx-release-probe`
→ completes; `closure-manifest.json` non-empty; the three `path-info --store` proofs
pass. (Delete the probe dir after.)

- [ ] **Step 3: CI wiring**

Append to the `appliance` job in `.github/workflows/ci.yml`:

```yaml
      - name: Reproducibility gate must trip on the planted canary
        run: ./scripts/repro_check.sh --self-test
      - name: Reproducibility of the release targets
        run: ./scripts/repro_check.sh .#toplevel .#updateBundle
      - name: Release closure archive completes
        run: ./scripts/release_closure.sh "$RUNNER_TEMP/closure-probe"
```

(`.#applianceImage` is excluded from the CI `--rebuild` pass only if runner minutes make
the double image build unreasonable — measure it once; if a full second build stays
under ~15 minutes cached, include it. Record the outcome in the ledger either way.)

- [ ] **Step 4: Verify locally**

`./scripts/repro_check.sh --self-test` → self-test ok. `./scripts/repro_check.sh
.#toplevel .#updateBundle` → reproducible. Ruff/mypy untouched (no Python files changed
— the heredoc lives inside bash). `nix fmt` → no diff.

- [ ] **Step 5: Commit**

```bash
git add flake.nix scripts/ .github/workflows/ci.yml
git commit -m "feat(appliance): release closure archive and self-testing reproducibility gate"
```

---

## Deferred to later plans (recorded, not lost)

- **Plan 3 (TPM/FDE):** LUKS on `simqx-data` with TPM-sealed keys; Secure Boot /
  measured boot over the UKI; TPM-rooted storage for the update verifying key;
  machine-id persistence across the tmpfs root; the licence clock high-water mark.
- **Plan 4 (diagnostics):** the bundle embeds `closure-manifest.json`'s toplevel hash;
  health script grows SMART/GPU/thermal checks behind the same gate unit.
- **Commissioning tool** (later S1 plan or S2): static IPs, `egressAllow` entries,
  sysadmin SSH keys, production verifying key — today these are `extraModules`.
- **Production signing ceremony** (Plan 7 with the §14 harness): release bundles
  re-signed with the production key via `release_closure.sh`; a release-build assert
  that `simqx.updates.verifyingKeyFile` is not the committed dev key.
- **Staging-dir cleanup** after a blessed update (small; fold into Plan 4's health
  extensions).

## Execution notes for the controller

- Tasks 1–4 and 6–9 are Nix-heavy: dispatch on a **standard** model (integration
  judgment, option-name drift). Task 5 is pure Rust with complete specifications —
  **cheap** model. Tasks 7–8 VM-test debugging may need patience with 5–10 minute
  check runs; keep `-L` logs in the report files, not in chat.
- Nothing in this plan runs without Nix on the host. If `nix --version` fails at
  Task 1 Step 1, stop and report BLOCKED with the prerequisite command.
- VM tests need `/dev/kvm` access (the `usermod` prerequisite). `nix build` of a check
  without KVM falls back to emulation and may time out — treat a silent 10× slowdown
  as the kvm group membership missing.
