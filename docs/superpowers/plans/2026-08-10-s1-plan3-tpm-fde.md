# S1 Plan 3 — TPM Measured Boot + Full-Disk Encryption Implementation Plan

> **Status note (2026-12-01): not started.** This plan was written and merged (PR #3)
> but no task was implemented. SIMQX is superseded by Meridian and archived; the plan is
> kept as a ready design for an air-gapped edition. See the STATUS section of the
> [README](../../../README.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps
> use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The appliance's data-at-rest confidentiality and boot-integrity root — LUKS2
encryption of the mutable data partition, its key released by the TPM only when the boot
chain measures as expected, surviving A/B updates and refusing to release on a tampered
image or foreign hardware (S0 §14.3; Z0/Z1 trust; INV-5; §9 client-held recovery key).

**Architecture:** systemd-stub measures each UKI into **TPM PCR 11** as it boots — a
measurement the stub performs itself, independent of firmware quirks. The `simqx-data`
partition is a LUKS2 container whose key is sealed to the TPM under a **signed PCR-11
policy**: `systemd-measure` predicts and signs the expected PCR-11 value at image-build
time with a per-release PCR-signing key, embedding the signature (`.pcrsig`) and public
key (`.pcrpkey`) in the UKI. On boot, `systemd-cryptsetup` presents the running UKI's
signature to satisfy the policy — so a legitimately-signed A/B update unlocks
automatically, while a tampered image produces a different PCR 11 that no signature
matches and the key is never released. A client-held recovery passphrase occupies a
second LUKS slot; we retain nothing.

**Tech Stack:** systemd 260.2 (`systemd-stub`, `systemd-measure`/`ukify`,
`systemd-cryptenroll`, `systemd-cryptsetup`, `systemd-repart`), NixOS
`boot.initrd.systemd.tpm2` + `boot.loader.uki`/`boot.uki` PCR-signing options, LUKS2
(cryptsetup); NixOS VM tests with `virtualisation.tpm.enable` (swtpm) under OVMF; a small
Rust addition surfacing the TPM identity to the Plan 1 licence layer.

**S1 plan sequence** (recorded in Plan 1's header): ① licence core → ② appliance image
(done) → **③ this plan** → ④ diagnostics bundle → ⑤ backup/restore → ⑥ Pair
failover/split-brain → ⑦ HCL + §14 verification harness.

## Mechanism decision (Rule 2 — options considered)

**Chosen: measured boot via systemd-stub PCR 11 + LUKS2 sealed to a signed PCR-11
policy.** The FDE key binds to a *public key*, not a literal PCR digest, so it releases
for any UKI carrying a valid signature over its own measured PCR 11 — exactly the A/B
update case (each release's UKI is signed at build time). A modified image measures
differently and no signature satisfies the policy → §14.3's "modified image fails key
release," directly. PCR 11 is chosen deliberately over firmware PCRs 0/2/7: the stub
measures it itself, so the mechanism is correct on real hardware *and* reproducible under
the swtpm+OVMF VM driver, where firmware PCRs are environment-dependent. Fully achievable
on the committed `nixos-26.05` pin.

Rejected: **(b) lanzaboote Secure Boot + bind to PCR 7 (SecureBoot state).** Secure Boot
*enforces* what may boot (defence-in-depth over what measured boot already *gates*), but
lanzaboote is nixos-unstable-only and pins its own nixpkgs vintage — importing it adds a
second, independently-versioned nixpkgs to the flake, in tension with S0 §12.1 ("byte-
reproducible from *a* pinned flake") and the single-pin discipline. UEFI Setup-mode key
enrollment is also a physical-access, commissioning-time act. **Deferred as DR-9 below,
revisitable when lanzaboote reaches a release channel; the commissioning plan owns the
enrollment ceremony.** Measured boot already satisfies §14.3 without it.

Rejected: **(c) Clevis/Tang network-bound encryption.** Tang unlock requires an outbound
path to a key server — categorically forbidden by Rule 5 / S0 §12.3 on a sealed
appliance. Non-starter.

**New decision record (append to S0 §10 in this plan's Task 6, PROVENANCE-style):**

> **DR-9 — Boot integrity: TPM measured boot (PCR 11 signed policy) now; Secure Boot
> (lanzaboote) deferred** over (a) measured-boot-only forever, (b) lanzaboote in v1. Signed
> PCR-11 policy delivers update-survivable FDE-key gating on the single 26.05 pin and is
> VM-verifiable; lanzaboote's separately-pinned nixpkgs conflicts with the single-flake
> reproducibility contract and its enforcement is defence-in-depth over gating already
> achieved. Revisit when lanzaboote ships in a NixOS release channel.

## Global Constraints

- **S0 §14.3 (the exit check this plan delivers):** measured boot holds — a modified
  image fails key release; disks are unreadable on foreign hardware. Both are **planted
  violations** that must fail (§14 discipline): the tests tamper and assert no unlock.
- **INV-5:** all keys are TPM-rooted; disks never leave the rack readable; the signing
  chain verifies fully offline. The PCR-signing key and the LUKS recovery key are Ed25519/
  LUKS material handled with the same 0600 + zeroize discipline as Plan 1's licence keys.
- **S0 §9:** client-held recovery key, **no escrow to us** — a recovery slot exists and
  its passphrase is surfaced for client capture; the appliance retains no copy after
  first boot. (The commissioning tool, a later plan, formalises capture; here the design
  must make retention-free handling possible and tested.)
- **A/B survivability (S0 §2.5):** an update to a new signed UKI must auto-unlock the data
  partition with no manual re-enrollment. This is the plan's central correctness test and
  integrates with Plan 2's `ab-update` path.
- **What is encrypted:** the `simqx-data` (/var) partition only — it carries all mutable
  client state (Postgres, audit chain, vectors, fine-tuned weights, host keys, licence
  file, staged updates, machine-id). The store partitions are read-only, reproducible OS
  (no secrets); their *integrity* is what PCR 11 gates, not their confidentiality. The ESP
  is public.
- **Reproducibility (S0 §12.1):** the image still builds byte-reproducibly from the
  pinned flake; the repro gate (Plan 2 Task 9) must stay green. The PCR-signing **public**
  key is committed and baked into the image (like the update verifying key); the
  **private** PCR-signing key is a dev key committed under `nix/keys/` for tests, quarantined
  from release use exactly as `dev-update.key` is (Plan 2 review finding — the release
  ceremony is Plan 7).
- **No new egress; no state outside Postgres** does not apply here (FDE is below the
  datastore) but **no outbound dependency** does — TPM is local hardware.
- **ENGINEERING.md §1** (PROVENANCE.md row same-commit for new subsystems), **§7**
  (naming: `simqx`/`SIMQX`, `simqx.*` options, no inherited names), **§9** (TDD, RED seen
  first). Nix `nix fmt` clean; Rust `cargo fmt`/`clippy -D warnings`/`test`/`deny` clean.
- Commits `feat(appliance): …` / `test(appliance): …`; Co-Authored-By trailer.
- **Version/option drift:** nixpkgs 26.05 / systemd 260.2 option spellings for
  PCR-signed UKIs and repart encryption are pinned to intent here; where a name has moved,
  the failing eval/test names it — fix the reference in place, do not redesign.

## Environment facts (carried from Plan 2, binding on every task)

- Determinate Nix at `/nix/var/nix/profiles/default/bin` — `export PATH=...` in fresh
  shells. Flakes see only git-tracked files: `git add` before every `nix` command.
- VM tests run under KVM via the root nix-daemon; `virtualisation.tpm.enable = true` adds
  swtpm; the driver boots OVMF under `useEFIBoot = true`. First heavy build ~10–30 min;
  Bash timeout 600000, re-run to poll (never park on background monitors).
- The image boots via `nix/tests/image-boots.nix`'s proven node pattern (NIX_DISK_IMAGE,
  overlay headroom, `qemu-guest.nix` in `instrumentedImageFor`). Reuse it; extend for TPM.
- sysupdate CLI is `updatectl`; counted UKIs are named `simqx_<v>+3-0.efi`. The image
  module already points `boot.initrd.systemd.repart.device` at the ESP partlabel.
- Committed dev keys live under `nix/keys/`; keygen writes a `# DEV/TEST ONLY` header and
  0600 mode.

## File structure (end state)

```
nix/modules/fde.nix            # LUKS2 on simqx-data, TPM signed-PCR-11 enrollment, recovery slot
nix/modules/measured-boot.nix  # UKI PCR-11 signing (.pcrsig/.pcrpkey), boot.initrd.systemd.tpm2
nix/keys/dev-pcr-sign.pem      # committed DEV PCR-signing private key (tests/dev only)
nix/keys/dev-pcr-sign.pub.pem  # committed PCR-signing public key (baked into the image)
nix/tests/measured-boot.nix    # spike + core: swtpm, PCR 11 populated, key sealed & released
nix/tests/fde-unlock.nix       # data partition is LUKS2, auto-unlocks under matching PCRs
nix/tests/fde-update.nix       # A/B update to a new signed UKI still auto-unlocks (§2.5)
nix/tests/fde-tamper.nix       # §14.3: modified image + foreign/blank TPM → no key release
nix/tests/fde-recovery.nix     # client recovery passphrase unlocks; appliance retains nothing
crates/tpm-id/                 # reads the TPM identity hash for the Plan 1 licence binding
  Cargo.toml, src/lib.rs, src/bin/simqx-tpm-id.rs, tests/*.rs
docs/superpowers/specs/2026-08-09-simqx-s0-foundation-design.md   # DR-9 appended (Task 6)
flake.nix, nix/lib/mk-appliance.nix, nix/modules/image.nix        # wiring, encrypted repart
PROVENANCE.md, .github/workflows/ci.yml                           # rows + gate wiring
```

---

### Task 1: Measured-boot spike — swtpm, PCR 11, sealed/released secret (DE-RISK FIRST)

The whole plan rests on: (a) the NixOS VM driver's swtpm+OVMF actually lets systemd-stub
populate PCR 11, and (b) a secret sealed to a signed PCR-11 policy is released on a
matching boot and refused on a tampered one. This task proves that end to end with a
throwaway secret (no LUKS yet), so a failure here surfaces before any FDE code is built.
**If the swtpm+OVMF+PCR-11 loop cannot be made to work under the driver after honest
effort, STOP and report BLOCKED — the plan's mechanism needs revisiting, not a workaround.**

**Files:**
- Create: `nix/modules/measured-boot.nix`, `nix/keys/dev-pcr-sign.pem`,
  `nix/keys/dev-pcr-sign.pub.pem`, `nix/tests/measured-boot.nix`
- Modify: `flake.nix`, `nix/lib/mk-appliance.nix`

**Interfaces:**
- Produces: `boot.uki` / `boot.loader.uki` configured so the built UKI carries `.pcrsig`
  (signed expected PCR 11) and `.pcrpkey` (the public key); option
  `simqx.measuredBoot.pcrPublicKey` (path, default `../keys/dev-pcr-sign.pub.pem`, release
  MUST override — same quarantine as the update key); `boot.initrd.systemd.tpm2` enabled;
  `checks.x86_64-linux.measured-boot`.

- [ ] **Step 1: Generate the dev PCR-signing keypair.** Use `openssl genrsa`/`ecparam`
  as `systemd-measure` expects (RSA-2048 or the algorithm `ukify`/`systemd-measure`
  requires in 260.2 — verify against `systemd-measure --help`). Write both files under
  `nix/keys/` with a `# DEV/TEST ONLY` leading comment where the format allows, 0600 on
  the private key. `git add` them.

- [ ] **Step 2: Write the failing test — `nix/tests/measured-boot.nix`.** A single-node
  VM test: `virtualisation.tpm.enable = true`, `useEFIBoot = true`, booting the
  instrumented image. Assertions:
  - PCR 11 is populated and non-zero: `systemd-analyze pcrs 11` (or
    `tpm2_pcrread sha256:11`) shows a non-zero value.
  - The running UKI carries a `.pcrsig` and `.pcrpkey`: inspect via
    `ukify inspect /run/…/current-uki` or read the ESP UKI sections.
  - A secret sealed to the signed policy is **released**: enroll a test secret with
    `systemd-creds encrypt --with-key=tpm2 --tpm2-public-key=<pub>` (or the
    signed-policy equivalent) at first boot, then decrypt it back on the same boot →
    succeeds. This proves the seal/release loop against the running measurement.

  Wire the check in `flake.nix` using `instrumentedImageFor`. Run
  `nix build .#checks.x86_64-linux.measured-boot -L` → RED (module missing / PCR 11 empty).
  Record.

- [ ] **Step 3: Implement `nix/modules/measured-boot.nix`.** Enable systemd-stub PCR
  measurement and PCR-11 signing of the UKI at build time. The exact 26.05 options to
  locate and set (read the nixpkgs `system/boot/uki.nix` / `systemd-stub` / `systemd-boot`
  modules at the pin): the UKI-build must invoke `ukify`/`systemd-measure` with
  `--pcr-private-key`/`--pcr-public-key` so `.pcrsig`/`.pcrpkey` land in the image;
  `boot.initrd.systemd.enable` is already on (base). Add
  `simqx.measuredBoot.pcrPublicKey`. Append the module to `mk-appliance.nix`.

- [ ] **Step 4: GREEN.** `nix build .#checks.x86_64-linux.measured-boot -L` → PASS.
  `nix flake check -L` → all prior checks still pass (adding PCR signing to the UKI
  changes the image; `ab-update`/`ab-rollback`/`image-boots` must survive — a UKI with
  extra sections is still a bootable UKI, but verify). `nix fmt` clean. If a prior VM test
  breaks because the UKI grew or the ESP layout shifted, fix the root cause (likely ESP
  size or a UKI-name assertion), not the assertion.

- [ ] **Step 5: PROVENANCE row + commit.**

```
| `nix/modules/measured-boot.nix`, `nix/modules/fde.nix` (TPM measured boot + FDE) | Authored fresh | S0 §14.3/INV-5, DR-9 |
```

```bash
git add flake.nix nix/ PROVENANCE.md
git commit -m "feat(appliance): measured-boot spike — UKI PCR-11 signing, swtpm seal/release proven"
```

---

### Task 2: LUKS2 on the data partition, TPM-sealed, auto-unlock

Turn `simqx-data` into a LUKS2 container created at first boot, its key sealed to the
signed PCR-11 policy from Task 1, unlocked automatically in initrd. The store/ESP layout
is unchanged.

**Files:**
- Create: `nix/modules/fde.nix`, `nix/tests/fde-unlock.nix`
- Modify: `nix/modules/image.nix` (repart `40-data` becomes encrypted; `/var` mounts the
  mapped device), `flake.nix`, `nix/lib/mk-appliance.nix`

**Interfaces:**
- Consumes: `simqx.measuredBoot.pcrPublicKey`, the UKI `.pcrpkey`/`.pcrsig` from Task 1.
- Produces: `checks.x86_64-linux.fde-unlock`; the data partition presents as LUKS2 and
  `/var` mounts `/dev/mapper/simqx-data`; the initrd unlocks it via TPM with no prompt on
  a matching boot.

- [ ] **Step 1: Write the failing test — `nix/tests/fde-unlock.nix`.** Boot the image with
  swtpm; assert: the raw `simqx-data` partition is LUKS2 (`cryptsetup isLuks` / `blkid`
  TYPE=crypto_LUKS); `/var` is mounted from `/dev/mapper/…`; boot reached
  `multi-user.target` with no manual passphrase (TPM auto-unlock); `systemd-cryptenroll
  --list` (or `cryptsetup luksDump`) shows a `tpm2` token. Run → RED (no fde.nix / repart
  still plaintext).

- [ ] **Step 2: Implement the encrypted data partition.** Two-step first-boot enrollment
  (the robust, controllable path — verify repart's `Encrypt=` capability in systemd 260.2
  and prefer it if it supports signed-policy enrollment directly; otherwise this two-step):
  1. `systemd.repart.partitions."40-data"` gains `Encrypt = "key-file"` or repart creates
     a LUKS2 container with an interim key in initrd.
  2. A first-boot oneshot in `fde.nix` runs `systemd-cryptenroll --tpm2-device=auto
     --tpm2-public-key=<pcrPublicKey> --tpm2-signature=<from running UKI>
     --tpm2-pcrs=11 /dev/…` to add the signed-policy TPM slot, then wipes the interim slot.
  3. `boot.initrd.systemd` unlocks via a crypttab/`environment.etc."crypttab"` entry with
     `tpm2-device=auto,tpm2-signature=<uki path>` options so the initrd presents the
     running UKI's signature.
  Change `nix/modules/image.nix` `/var` to `/dev/mapper/simqx-data`; keep `neededForBoot`.
  Append `fde.nix` to `mk-appliance.nix`.

- [ ] **Step 3: GREEN.** `nix build .#checks.x86_64-linux.fde-unlock -L` → PASS.
  `nix flake check -L` — `image-boots`/`ab-*` now boot an encrypted /var; they must still
  pass (their images gain swtpm via the shared node pattern — update the test node helper
  once, in `nix/tests/` shared config, so every image-booting test gets a TPM). `nix fmt`
  clean.

- [ ] **Step 4: Commit.**

```bash
git add flake.nix nix/
git commit -m "feat(appliance): LUKS2 data partition sealed to TPM signed PCR-11 policy, initrd auto-unlock"
```

---

### Task 3: A/B update survivability (the central correctness test)

Prove S0 §2.5: applying a legitimately-signed A/B update to a *new* UKI still
auto-unlocks the data partition — because the new UKI carries its own valid PCR-11
signature under the same public key — with no re-enrollment.

**Files:**
- Create: `nix/tests/fde-update.nix`
- Modify: `flake.nix`

**Interfaces:**
- Consumes: Plan 2's `updateBundleFor`/`ab-update` mechanics; Tasks 1–2.
- Produces: `checks.x86_64-linux.fde-update`.

- [ ] **Step 1: Write the failing test.** Reuse `ab-update.nix`'s proven media/stage/
  `updatectl update` flow, but on an **encrypted** image and asserting the FDE angle. The
  v2 bundle's UKI is signed with the **same** dev PCR key (the build signs every UKI). Boot
  v1 (encrypted /var auto-unlocked) → stage+apply v2 → reboot → assert: booted
  `IMAGE_VERSION=0.1.1`, `/var` auto-unlocked from `/dev/mapper/…` again (no passphrase
  prompt, no re-enrollment), and the data written under v1 is intact under v2 (write a
  sentinel file to `/var` before the update, read it after). Run → RED (check missing).

- [ ] **Step 2: Wire the check** in `flake.nix` (`updateBundleFor "0.1.1"` with the same
  signing key, instrumented + qemu-guest + swtpm node). Run → GREEN.
  `nix build .#checks.x86_64-linux.fde-update -L` → PASS.

- [ ] **Step 3: Commit.**

```bash
git add flake.nix nix/
git commit -m "test(appliance): A/B update to a new signed UKI auto-unlocks encrypted /var, data survives"
```

---

### Task 4: Tamper and foreign-hardware refusal (S0 §14.3 planted violations)

The exit check proper: a modified boot chain, and the disk on different/blank-TPM
hardware, both fail to release the key. **Fail-on-planted-violation, not happy path.**

**Files:**
- Create: `nix/tests/fde-tamper.nix`
- Modify: `flake.nix`

**Interfaces:**
- Produces: `checks.x86_64-linux.fde-tamper`.

- [ ] **Step 1: Write the failing test** with two planted violations:
  - **Modified image:** boot the encrypted image once to establish the enrollment, then
    boot a variant whose measured component differs — the cleanest VM-reproducible tamper
    is a UKI *not* signed by our PCR key (or with a mutated `.pcrsig`), so PCR 11 no longer
    satisfies the policy. Assert: TPM unlock **fails** (the initrd falls through to the
    recovery prompt / the mapper device never appears / boot does not reach
    `multi-user.target` via the TPM path). The key insight to assert on: the auto-unlock
    path is refused — not that the box bricks.
  - **Foreign/blank TPM:** carry the enrolled LUKS `simqx-data` image to a VM with a
    *fresh* swtpm (blank PCRs / different TPM). Assert: TPM unlock **fails** (no matching
    policy state) → data unreadable without the recovery passphrase.
  Run → RED (check missing; and confirm the test would FAIL if the guard were absent —
  i.e. a happy-path-only image would wrongly unlock).

- [ ] **Step 2: Wire + GREEN.** These tests assert *refusal*, so "GREEN" means the unlock
  is correctly denied. `nix build .#checks.x86_64-linux.fde-tamper -L` → PASS. If a tamper
  variant unexpectedly unlocks, that is a real security failure in Task 1–2's enrollment —
  fix the enrollment (likely the PCR set or signature binding), never the assertion.

- [ ] **Step 3: Commit.**

```bash
git add flake.nix nix/
git commit -m "test(appliance): measured boot refuses key release on tampered image and foreign TPM (S0 §14.3)"
```

---

### Task 5: Client-held recovery passphrase, retention-free (S0 §9)

A second LUKS slot holds a recovery passphrase the client keeps; the appliance generates
it at first boot, surfaces it for capture, and retains no copy. Proves both that recovery
unlock works and that nothing is left on the box.

**Files:**
- Create: `nix/tests/fde-recovery.nix`
- Modify: `nix/modules/fde.nix`

**Interfaces:**
- Produces: option `simqx.fde.recovery.surfacePath` (default a well-known file on `/var`
  or the local console) documenting where first-boot writes the recovery key for capture;
  `checks.x86_64-linux.fde-recovery`. The commissioning tool (later plan) replaces
  surfacing with interactive capture; here it is a documented, tested seam.

- [ ] **Step 1: Write the failing test.** Assert: after first boot, `luksDump` shows a
  second keyslot (passphrase) alongside the tpm2 token; the recovery passphrase can unlock
  the volume (`cryptsetup open --test-passphrase` with the surfaced key); and the
  **retention check** — no copy of the recovery key persists where it must not (it is not
  in the Nix store, not in a world-readable file after the capture window; the design must
  make the retained-nothing property assertable, e.g. the surfaced file is on the
  encrypted volume and removed after a first-boot capture flag, or emitted only to the
  console). Run → RED.

- [ ] **Step 2: Implement the recovery slot** in `fde.nix`: first-boot oneshot generates a
  high-entropy passphrase, adds it as a LUKS keyslot, surfaces it per
  `simqx.fde.recovery.surfacePath`, and ensures no lingering copy (zeroize the generating
  process's buffers; the surfaced artefact is the only copy and its lifecycle is
  documented). GREEN.

- [ ] **Step 3: Commit.**

```bash
git add nix/
git commit -m "feat(appliance): client-held LUKS recovery passphrase, retention-free, with unlock + retention tests"
```

---

### Task 6: TPM identity for the licence binding + DR-9

Surface the appliance's stable TPM identity hash so Plan 1's licence `decide()` has a real
source for `local_tpm_sha256_hex` (today a caller-supplied string). A small Rust tool
reads the TPM's stable public identity (EK or SRK public, per what is stable across
reboots and unique per TPM) and emits its SHA-256 hex. Append DR-9 to the S0 spec.

**Files:**
- Create: `crates/tpm-id/` (`Cargo.toml`, `src/lib.rs`, `src/bin/simqx-tpm-id.rs`,
  `tests/tpm_id.rs`)
- Modify: `Cargo.toml` (workspace member), `flake.nix`/`nix/lib/rust-tools.nix` (build +
  ship the tool), `nix/modules/base.nix` (tool into systemPackages),
  `docs/superpowers/specs/2026-08-09-simqx-s0-foundation-design.md` (DR-9), `PROVENANCE.md`

**Interfaces:**
- Consumes: the licence crate's `decide(payload, local_tpm_sha256_hex, now)` contract
  (unchanged — this only provides the input it expects).
- Produces: `tpm_id::appliance_identity_sha256_hex() -> Result<String, TpmIdError>` reading
  the TPM via the tss/`tpm2` interface available on the appliance; bin `simqx-tpm-id`
  prints the hex; a VM test (swtpm) asserts the hex is stable across two reads and 64 hex
  chars. Keep the licence crate's public API byte-identical.

- [ ] **Step 1: Failing Rust test** — `tests/tpm_id.rs`: the identity hex is 64 lowercase
  hex chars and identical across two calls (determinism). For host-side unit testing
  without a TPM, gate the real-TPM read behind a trait/seam so the parsing/hashing logic
  is testable with a fixture public-key blob; the swtpm VM test exercises the real read.
  `cargo test -p tpm-id` → RED.
- [ ] **Step 2: Implement `crates/tpm-id`** using a maintained Rust TSS binding (verify
  `cargo deny` accepts its licence; if no clean-licensed pure-Rust TSS exists, shell to
  `tpm2_readpublic`/`systemd`'s interface via a thin wrapper and parse — decide at
  implementation, prefer a library). Hash the stable public identity with SHA-256, hex-
  encode lowercase. GREEN. `cargo fmt`/`clippy -D warnings`/`test --workspace`/`deny` all
  green (existing 81 tests unchanged).
- [ ] **Step 3: VM test (swtpm)** — `nix/tests/`… or fold into `measured-boot.nix`: run
  `simqx-tpm-id` twice in the VM, assert equal 64-hex output. Wire the tool into
  `rust-tools.nix` and `base.nix` systemPackages.
- [ ] **Step 4: Append DR-9** to the S0 spec's §10 decision records (the block quoted in
  the Mechanism decision section above). PROVENANCE.md row for `crates/tpm-id`
  (Authored fresh; basis S0 §7.1/INV-5). CI: the `rust` job already builds the workspace;
  confirm `tpm-id` is covered.
- [ ] **Step 5: Commit.**

```bash
git add Cargo.toml Cargo.lock crates/ flake.nix nix/ docs/ PROVENANCE.md
git commit -m "feat(appliance): TPM identity hash for licence binding; DR-9 records the measured-boot decision"
```

---

## Deferred to later plans (recorded)

- **Secure Boot (lanzaboote)** — DR-9; revisit when it reaches a release channel; the
  commissioning plan owns UEFI Setup-mode enrollment.
- **Recovery-key interactive capture** — the commissioning tool replaces Task 5's
  surfaced-file seam with operator capture; retention-free property carries forward.
- **Production PCR-signing ceremony** — Plan 7, alongside the update-signing ceremony;
  the release build asserts `simqx.measuredBoot.pcrPublicKey` is not the committed dev key.
- **Licence `decide()` wiring** — Plan 3 provides the TPM identity hash; the platform layer
  (S2) calls `decide()` with it. Also from Plan 2: the licence clock high-water mark lands
  where the platform first evaluates the licence.
- **From Plan 2 carry-forward, now due:** `stripNixStorePrefix` → `nixStorePrefix = "/"`
  in `image.nix`; revisit `/boot` rw with measured boot in view; `chmod u+w` why-comment
  in `update-bundle.nix`. Fold these into whichever task touches `image.nix`/the bundle.

## Execution notes for the controller

- **Task 1 is a spike** — if swtpm+OVMF+PCR-11 cannot be made to work under the driver
  after honest effort, STOP and report BLOCKED before building Tasks 2–6 on it. The whole
  plan's verification depends on it.
- Tasks are Nix-heavy with subtle systemd/TPM semantics — dispatch on a **standard** model.
  Task 6's Rust core is mechanical once the TSS seam is chosen. VM tests with swtpm add a
  device; boots may be slower than Plan 2's — keep `-L` logs in report files.
- Every image-booting test now needs a TPM node: add swtpm to the **shared** test node
  helper once (Task 2 Step 3) so `image-boots`/`ab-update`/`ab-rollback` keep passing.
- The repro gate (Plan 2 Task 9) must stay green — the committed PCR **public** key is a
  fixed input; nothing in the image may embed a build-time timestamp or the private key.
