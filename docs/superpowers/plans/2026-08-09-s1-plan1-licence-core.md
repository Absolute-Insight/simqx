# S1 Plan 1 — Rust Workspace Bootstrap + Offline Licence Core

> **Status note (2026-12-01): landed** in PR #3 (`crates/licence`,
> `crates/licence-issuer`; plan 2 later extracted its envelope into `crates/envelope`). The checkboxes below were never ticked;
> the merged code and its tests are the record. SIMQX is superseded by Meridian and
> archived; see the STATUS section of the [README](../../../README.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish the SIMQX Rust workspace and deliver the offline licence subsystem — signed licence files, TPM binding, the expiry ladder with a permanent read-only floor, renewal rules, and the issuer CLI — as pure, fully-tested logic.

**Architecture:** Two crates. `simqx-licence` is the appliance-side library: parse and verify a signed licence file entirely offline, bind it to a TPM identity, and evaluate the expiry state machine (`Active → ExpiryWarning → Grace → ReadOnlyFloor`, never further). `simqx-licence-issuer` is our off-site CLI that generates signing keys and issues licence files; it is never shipped on an appliance. All time-dependent logic takes `now` as a parameter — nothing reads the wall clock internally, so every state is testable.

**Tech Stack:** Rust (edition 2024), ed25519-dalek 2 (signatures), chrono 0.4 (UTC timestamps), serde/serde_json (payload), sha2 (key ids / TPM digests), clap 4 (CLI), cargo-deny (dependency licence gate).

**S1 plan sequence (this is Plan 1):** ① licence core (this plan) → ② NixOS flake, A/B image, release closure archive → ③ TPM measured boot + FDE integration → ④ diagnostics bundle → ⑤ backup/restore + tombstone replay → ⑥ Pair failover + split-brain protection → ⑦ HCL acceptance test + S0 §14 verification harness. Each later plan gets written after its predecessor lands.

## Global Constraints

Copied from `docs/superpowers/specs/2026-08-09-simqx-s0-foundation-design.md`:

- **Offline verification (INV-5):** licence signature verification uses no network, no OCSP, no CRL — a public key baked into the appliance image is the only trust input.
- **Expiry ladder (§7.1):** warnings begin **60 days** before expiry; **90-day** grace after expiry at full function; then a **permanent read-only floor**. Nothing ever bricks, and no state is worse than the floor.
- **Pair licences name both TPMs (§7.1):** `tpm_bindings` carries one entry for a One, two for a Pair; each node checks only for its own identity in the list.
- **Never-brick beats fail-closed here:** an invalid *renewal* file leaves the current licence in force; a clock anomaly raises an alarm but never worsens the state.
- **Dependency licences:** Apache-2.0 / MIT-class only, enforced by `cargo deny check licenses` from the first dependency (the model-licence-gate pattern, pointed at crates).
- **No egress:** these crates perform no network I/O of any kind.
- **Timestamps are `DateTime<Utc>`** everywhere; naive datetimes are banned.
- The existing Python tree is the retired prototype; do not modify it. All new code lives under `crates/`.

---

### Task 1: Cargo workspace bootstrap

**Files:**
- Create: `Cargo.toml` (workspace root)
- Create: `rust-toolchain.toml`
- Create: `crates/licence/Cargo.toml`
- Create: `crates/licence/src/lib.rs`
- Modify: `.gitignore` (append Rust section)

**Interfaces:**
- Consumes: nothing.
- Produces: a building workspace with package `simqx-licence` (lib name `simqx_licence`) that later tasks add modules to; workspace-level dependency versions under `[workspace.dependencies]`.

- [ ] **Step 1: Write the workspace root `Cargo.toml`**

```toml
[workspace]
resolver = "3"
members = ["crates/licence"]

[workspace.package]
edition = "2024"
license = "LicenseRef-SIMQX-Proprietary"
publish = false

[workspace.dependencies]
chrono = { version = "0.4", default-features = false, features = ["clock", "serde"] }
ed25519-dalek = "2"
serde = { version = "1", features = ["derive"] }
serde_json = "1"
sha2 = "0.10"
hex = "0.4"
```

- [ ] **Step 2: Write `rust-toolchain.toml`**

```toml
[toolchain]
channel = "stable"
components = ["rustfmt", "clippy"]
```

(The exact interpreter pin arrives with the NixOS flake in Plan 2; record `rustc --version` in this task's commit message.)

- [ ] **Step 3: Write `crates/licence/Cargo.toml`**

```toml
[package]
name = "simqx-licence"
version = "0.1.0"
edition.workspace = true
license.workspace = true
publish.workspace = true

[lib]
name = "simqx_licence"

[dependencies]
chrono.workspace = true
ed25519-dalek.workspace = true
serde.workspace = true
serde_json.workspace = true
sha2.workspace = true
hex.workspace = true
```

- [ ] **Step 4: Write `crates/licence/src/lib.rs`**

```rust
//! Offline licence verification and lifecycle for SIMQX appliances.
//!
//! Everything here is pure: no network, no clock reads, no filesystem.
//! The caller supplies bytes, keys, the local TPM identity, and `now`.
```

- [ ] **Step 5: Append to `.gitignore`**

```gitignore
# Rust
/target/
```

- [ ] **Step 6: Verify the workspace builds and the (empty) test suite runs**

Run: `cargo test --workspace`
Expected: compiles; `running 0 tests ... test result: ok`

- [ ] **Step 7: Commit**

```bash
git add Cargo.toml rust-toolchain.toml crates/ .gitignore
git commit -m "feat(s1): bootstrap the Rust workspace with the simqx-licence crate"
```

---

### Task 2: Dependency licence gate

**Files:**
- Create: `deny.toml`

**Interfaces:**
- Consumes: the workspace from Task 1.
- Produces: `cargo deny check licenses` as the command every later task (and CI, in Plan 7) runs.

- [ ] **Step 1: Install cargo-deny if absent**

Run: `cargo deny --version || cargo install cargo-deny --locked`
Expected: a version string.

- [ ] **Step 2: Write `deny.toml`**

```toml
# Dependency licence gate (S0 §7.2 pattern, pointed at crates).
# Only cleanly permissive licences may ship on an appliance.
[licenses]
allow = [
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "Unicode-3.0",
    "Zlib",
]

[bans]
multiple-versions = "warn"
```

- [ ] **Step 3: Run the gate and verify it passes on the current tree**

Run: `cargo deny check licenses`
Expected: `licenses ok`

- [ ] **Step 4: Verify the gate fails on a planted violation**

Temporarily remove `"BSD-3-Clause"` from the allow list, run `cargo deny check licenses`, and confirm it **fails** (ed25519-dalek is BSD-3-Clause). Restore the line. A gate that has never failed is a gate nobody has checked.

- [ ] **Step 5: Commit**

```bash
git add deny.toml
git commit -m "feat(s1): dependency licence gate — permissive licences only, checked by cargo-deny"
```

---

### Task 3: Licence payload types

**Files:**
- Create: `crates/licence/src/payload.rs`
- Modify: `crates/licence/src/lib.rs` (add `pub mod payload;`)
- Test: `crates/licence/tests/payload.rs`

**Interfaces:**
- Consumes: nothing.
- Produces: `payload::LicencePayload` (all fields `pub`), `payload::Sku` (`One | Pair | Rack`), `payload::SCHEMA_VERSION: u32` — used by every later task exactly as declared here.

- [ ] **Step 1: Write the failing tests**

```rust
// crates/licence/tests/payload.rs
use chrono::{TimeZone, Utc};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};

fn sample() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".to_string(),
        organisation: "Example Provincial Treasury".to_string(),
        sku: Sku::Pair,
        named_users: 250,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec!["a".repeat(64), "b".repeat(64)],
        issuer_key_id: "0123456789abcdef".to_string(),
    }
}

#[test]
fn payload_round_trips_through_json() {
    let json = serde_json::to_vec(&sample()).unwrap();
    let back: LicencePayload = serde_json::from_slice(&json).unwrap();
    assert_eq!(back, sample());
}

#[test]
fn unknown_fields_are_rejected_not_ignored() {
    let mut value = serde_json::to_value(sample()).unwrap();
    value["smuggled"] = serde_json::json!("anything");
    let result: Result<LicencePayload, _> = serde_json::from_value(value);
    assert!(result.is_err(), "a field the schema does not declare must fail, not vanish");
}

#[test]
fn sku_serialises_as_its_name() {
    assert_eq!(serde_json::to_string(&Sku::One).unwrap(), "\"One\"");
}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cargo test -p simqx-licence --test payload`
Expected: FAIL — `could not find `payload` in `simqx_licence``

- [ ] **Step 3: Write the implementation**

```rust
// crates/licence/src/payload.rs
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum Sku {
    One,
    Pair,
    Rack,
}

/// The signed content of a licence file. Field order is stable; the signature
/// covers the exact stored bytes (see `envelope`), so no canonicalisation is
/// ever needed.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LicencePayload {
    pub schema_version: u32,
    pub licence_id: String,
    pub organisation: String,
    pub sku: Sku,
    pub named_users: u32,
    pub issued_at: DateTime<Utc>,
    pub expires_at: DateTime<Utc>,
    /// SHA-256 (lowercase hex) of each bound TPM EK public key.
    /// One entry for a One, two for a Pair (S0 §7.1).
    pub tpm_bindings: Vec<String>,
    pub issuer_key_id: String,
}
```

Add to `lib.rs`: `pub mod payload;`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cargo test -p simqx-licence --test payload`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add crates/licence
git commit -m "feat(s1): licence payload schema — versioned, unknown-field-rejecting"
```

---

### Task 4: Signed envelope — encode, decode, verify offline

**Files:**
- Create: `crates/licence/src/envelope.rs`
- Modify: `crates/licence/src/lib.rs` (add `pub mod envelope;`)
- Test: `crates/licence/tests/envelope.rs`

**Interfaces:**
- Consumes: `payload::LicencePayload`.
- Produces:
  - `envelope::encode(payload: &LicencePayload, key: &ed25519_dalek::SigningKey) -> Vec<u8>`
  - `envelope::decode_and_verify(file: &[u8], key: &ed25519_dalek::VerifyingKey) -> Result<LicencePayload, EnvelopeError>`
  - `envelope::EnvelopeError` (`BadMagic`, `Truncated`, `BadSignature`, `BadJson(String)`, `UnsupportedSchema(u32)`)
  - File layout: `b"SQXL1"` ‖ payload length (u32 LE) ‖ payload JSON bytes ‖ 64-byte Ed25519 signature. The signature covers magic ‖ length ‖ payload — the exact stored bytes.

- [ ] **Step 1: Write the failing tests**

```rust
// crates/licence/tests/envelope.rs
use chrono::{TimeZone, Utc};
use ed25519_dalek::SigningKey;
use simqx_licence::envelope::{decode_and_verify, encode, EnvelopeError};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};

fn key() -> SigningKey {
    SigningKey::from_bytes(&[7u8; 32])
}

fn other_key() -> SigningKey {
    SigningKey::from_bytes(&[9u8; 32])
}

fn sample() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Mining Group".into(),
        sku: Sku::One,
        named_users: 100,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec!["c".repeat(64)],
        issuer_key_id: "0123456789abcdef".into(),
    }
}

#[test]
fn a_signed_file_round_trips() {
    let file = encode(&sample(), &key());
    let back = decode_and_verify(&file, &key().verifying_key()).unwrap();
    assert_eq!(back, sample());
}

#[test]
fn a_tampered_payload_fails_verification() {
    let mut file = encode(&sample(), &key());
    // Flip one byte inside the JSON payload region (after magic + length).
    let target = 5 + 4 + 10;
    file[target] ^= 0x01;
    assert!(matches!(
        decode_and_verify(&file, &key().verifying_key()),
        Err(EnvelopeError::BadSignature) | Err(EnvelopeError::BadJson(_))
    ));
}

#[test]
fn the_wrong_public_key_is_refused() {
    let file = encode(&sample(), &key());
    assert!(matches!(
        decode_and_verify(&file, &other_key().verifying_key()),
        Err(EnvelopeError::BadSignature)
    ));
}

#[test]
fn truncation_is_refused() {
    let file = encode(&sample(), &key());
    assert!(matches!(
        decode_and_verify(&file[..file.len() - 10], &key().verifying_key()),
        Err(EnvelopeError::Truncated)
    ));
}

#[test]
fn a_foreign_file_is_refused_by_magic() {
    assert!(matches!(
        decode_and_verify(b"not a licence at all, honestly", &key().verifying_key()),
        Err(EnvelopeError::BadMagic)
    ));
}

#[test]
fn a_future_schema_version_is_refused_loudly() {
    let mut payload = sample();
    payload.schema_version = 999;
    let file = encode(&payload, &key());
    assert!(matches!(
        decode_and_verify(&file, &key().verifying_key()),
        Err(EnvelopeError::UnsupportedSchema(999))
    ));
}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cargo test -p simqx-licence --test envelope`
Expected: FAIL — `could not find `envelope` in `simqx_licence``

- [ ] **Step 3: Write the implementation**

```rust
// crates/licence/src/envelope.rs
use ed25519_dalek::{Signature, Signer, SigningKey, Verifier, VerifyingKey};

use crate::payload::{LicencePayload, SCHEMA_VERSION};

pub const MAGIC: &[u8; 5] = b"SQXL1";
const SIGNATURE_LEN: usize = 64;

#[derive(Debug)]
pub enum EnvelopeError {
    BadMagic,
    Truncated,
    BadSignature,
    BadJson(String),
    UnsupportedSchema(u32),
}

/// Serialise and sign. The signature covers the exact stored bytes
/// (magic ‖ length ‖ payload), so verification never re-canonicalises.
pub fn encode(payload: &LicencePayload, key: &SigningKey) -> Vec<u8> {
    let body = serde_json::to_vec(payload).expect("payload is always serialisable");
    let mut file = Vec::with_capacity(MAGIC.len() + 4 + body.len() + SIGNATURE_LEN);
    file.extend_from_slice(MAGIC);
    file.extend_from_slice(&(body.len() as u32).to_le_bytes());
    file.extend_from_slice(&body);
    let signature = key.sign(&file);
    file.extend_from_slice(&signature.to_bytes());
    file
}

/// Verify fully offline against a baked-in public key (INV-5), then parse.
pub fn decode_and_verify(file: &[u8], key: &VerifyingKey) -> Result<LicencePayload, EnvelopeError> {
    if file.len() < MAGIC.len() + 4 {
        return Err(if file.starts_with(&MAGIC[..file.len().min(MAGIC.len())]) {
            EnvelopeError::Truncated
        } else {
            EnvelopeError::BadMagic
        });
    }
    if &file[..MAGIC.len()] != MAGIC {
        return Err(EnvelopeError::BadMagic);
    }
    let mut len_bytes = [0u8; 4];
    len_bytes.copy_from_slice(&file[MAGIC.len()..MAGIC.len() + 4]);
    let body_len = u32::from_le_bytes(len_bytes) as usize;

    let signed_end = MAGIC.len() + 4 + body_len;
    let total = signed_end + SIGNATURE_LEN;
    if file.len() < total {
        return Err(EnvelopeError::Truncated);
    }

    let mut sig_bytes = [0u8; SIGNATURE_LEN];
    sig_bytes.copy_from_slice(&file[signed_end..total]);
    let signature = Signature::from_bytes(&sig_bytes);
    key.verify(&file[..signed_end], &signature)
        .map_err(|_| EnvelopeError::BadSignature)?;

    let payload: LicencePayload = serde_json::from_slice(&file[MAGIC.len() + 4..signed_end])
        .map_err(|error| EnvelopeError::BadJson(error.to_string()))?;
    if payload.schema_version != SCHEMA_VERSION {
        return Err(EnvelopeError::UnsupportedSchema(payload.schema_version));
    }
    Ok(payload)
}
```

Add to `lib.rs`: `pub mod envelope;`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cargo test -p simqx-licence --test envelope`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add crates/licence
git commit -m "feat(s1): signed licence envelope — offline Ed25519 verification over exact stored bytes"
```

---

### Task 5: Expiry state machine

**Files:**
- Create: `crates/licence/src/state.rs`
- Modify: `crates/licence/src/lib.rs` (add `pub mod state;`)
- Test: `crates/licence/tests/state.rs`

**Interfaces:**
- Consumes: `payload::LicencePayload`.
- Produces:
  - `state::LicenceState` (`Active`, `ExpiryWarning { days_left: i64 }`, `Grace { days_left: i64 }`, `ReadOnlyFloor`)
  - `state::Evaluation { pub state: LicenceState, pub clock_anomaly: bool }`
  - `state::evaluate(payload: &LicencePayload, now: chrono::DateTime<chrono::Utc>) -> Evaluation`
  - Constants `state::WARNING_DAYS: i64 = 60`, `state::GRACE_DAYS: i64 = 90`.

- [ ] **Step 1: Write the failing tests**

```rust
// crates/licence/tests/state.rs
use chrono::{Duration, TimeZone, Utc};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};
use simqx_licence::state::{evaluate, LicenceState, GRACE_DAYS, WARNING_DAYS};

fn licence() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Bank".into(),
        sku: Sku::One,
        named_users: 100,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec!["c".repeat(64)],
        issuer_key_id: "0123456789abcdef".into(),
    }
}

#[test]
fn well_before_expiry_is_active() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS + 1);
    let eval = evaluate(&licence(), now);
    assert_eq!(eval.state, LicenceState::Active);
    assert!(!eval.clock_anomaly);
}

#[test]
fn the_warning_window_opens_sixty_days_out() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS);
    assert_eq!(
        evaluate(&licence(), now).state,
        LicenceState::ExpiryWarning { days_left: WARNING_DAYS }
    );
}

#[test]
fn expiry_itself_enters_grace_at_full_function() {
    let now = licence().expires_at;
    assert_eq!(
        evaluate(&licence(), now).state,
        LicenceState::Grace { days_left: GRACE_DAYS }
    );
}

#[test]
fn the_floor_arrives_ninety_days_after_expiry() {
    let now = licence().expires_at + Duration::days(GRACE_DAYS);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::ReadOnlyFloor);
}

#[test]
fn the_floor_is_permanent_and_nothing_is_worse() {
    let now = licence().expires_at + Duration::days(365 * 10);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::ReadOnlyFloor);
}

#[test]
fn a_clock_before_issuance_is_an_anomaly_but_never_degrades_state() {
    let now = licence().issued_at - Duration::days(3);
    let eval = evaluate(&licence(), now);
    assert!(eval.clock_anomaly);
    assert_eq!(eval.state, LicenceState::Active, "an alarm, not a punishment");
}

#[test]
fn one_second_inside_a_boundary_stays_on_the_earlier_side() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS) - Duration::seconds(1);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::Active);
}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cargo test -p simqx-licence --test state`
Expected: FAIL — `could not find `state` in `simqx_licence``

- [ ] **Step 3: Write the implementation**

```rust
// crates/licence/src/state.rs
use chrono::{DateTime, Duration, Utc};

use crate::payload::LicencePayload;

/// S0 §7.1: warnings 60 days out.
pub const WARNING_DAYS: i64 = 60;
/// S0 §7.1: 90 days of full function after expiry.
pub const GRACE_DAYS: i64 = 90;
/// A clock this far before issuance is an anomaly worth alarming on.
const CLOCK_TOLERANCE_HOURS: i64 = 24;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LicenceState {
    Active,
    ExpiryWarning { days_left: i64 },
    Grace { days_left: i64 },
    /// Permanent. Data access, export, admin and audit remain; new agent
    /// runs and inference pause. Nothing is ever worse than this.
    ReadOnlyFloor,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Evaluation {
    pub state: LicenceState,
    /// `now` earlier than issuance (beyond tolerance): surface an alert.
    /// Deliberately never worsens the state — an alarm, not a punishment.
    pub clock_anomaly: bool,
}

pub fn evaluate(payload: &LicencePayload, now: DateTime<Utc>) -> Evaluation {
    let clock_anomaly = now + Duration::hours(CLOCK_TOLERANCE_HOURS) < payload.issued_at;

    let warning_opens = payload.expires_at - Duration::days(WARNING_DAYS);
    let floor_arrives = payload.expires_at + Duration::days(GRACE_DAYS);

    let state = if now < warning_opens {
        LicenceState::Active
    } else if now < payload.expires_at {
        LicenceState::ExpiryWarning {
            days_left: (payload.expires_at - now).num_days(),
        }
    } else if now < floor_arrives {
        LicenceState::Grace {
            days_left: (floor_arrives - now).num_days(),
        }
    } else {
        LicenceState::ReadOnlyFloor
    };

    Evaluation { state, clock_anomaly }
}
```

Add to `lib.rs`: `pub mod state;`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cargo test -p simqx-licence --test state`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add crates/licence
git commit -m "feat(s1): expiry ladder — 60-day warning, 90-day grace, permanent read-only floor"
```

---

### Task 6: TPM binding decision

**Files:**
- Create: `crates/licence/src/decision.rs`
- Modify: `crates/licence/src/lib.rs` (add `pub mod decision;`)
- Test: `crates/licence/tests/decision.rs`

**Interfaces:**
- Consumes: `payload::LicencePayload`, `state::{evaluate, Evaluation}`.
- Produces:
  - `decision::Decision` (`Valid(state::Evaluation)`, `NotForThisAppliance`)
  - `decision::decide(payload: &LicencePayload, local_tpm_sha256_hex: &str, now: chrono::DateTime<chrono::Utc>) -> Decision`
  - Binding rule: the local TPM digest must appear in `tpm_bindings` (case-insensitive hex); each Pair node checks only itself.

- [ ] **Step 1: Write the failing tests**

```rust
// crates/licence/tests/decision.rs
use chrono::{TimeZone, Utc};
use simqx_licence::decision::{decide, Decision};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};
use simqx_licence::state::LicenceState;

const NODE_A: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const NODE_B: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
const STRANGER: &str = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";

fn pair_licence() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Department".into(),
        sku: Sku::Pair,
        named_users: 250,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec![NODE_A.to_string(), NODE_B.to_string()],
        issuer_key_id: "0123456789abcdef".into(),
    }
}

#[test]
fn each_pair_node_finds_itself_in_the_licence() {
    let now = Utc.with_ymd_and_hms(2027, 6, 1, 0, 0, 0).unwrap();
    for node in [NODE_A, NODE_B] {
        match decide(&pair_licence(), node, now) {
            Decision::Valid(eval) => assert_eq!(eval.state, LicenceState::Active),
            Decision::NotForThisAppliance => panic!("{node} is named in the licence"),
        }
    }
}

#[test]
fn a_foreign_tpm_is_refused_regardless_of_dates() {
    let now = Utc.with_ymd_and_hms(2027, 6, 1, 0, 0, 0).unwrap();
    assert!(matches!(
        decide(&pair_licence(), STRANGER, now),
        Decision::NotForThisAppliance
    ));
}

#[test]
fn hex_case_does_not_matter() {
    let now = Utc.with_ymd_and_hms(2027, 6, 1, 0, 0, 0).unwrap();
    let shouty = NODE_A.to_uppercase();
    assert!(matches!(
        decide(&pair_licence(), &shouty, now),
        Decision::Valid(_)
    ));
}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cargo test -p simqx-licence --test decision`
Expected: FAIL — `could not find `decision` in `simqx_licence``

- [ ] **Step 3: Write the implementation**

```rust
// crates/licence/src/decision.rs
use chrono::{DateTime, Utc};

use crate::payload::LicencePayload;
use crate::state::{evaluate, Evaluation};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Valid(Evaluation),
    /// The licence is genuine but names other hardware. The never-brick
    /// guarantee covers lapse, not a licence for a different machine.
    NotForThisAppliance,
}

pub fn decide(payload: &LicencePayload, local_tpm_sha256_hex: &str, now: DateTime<Utc>) -> Decision {
    let local = local_tpm_sha256_hex.to_ascii_lowercase();
    let bound = payload
        .tpm_bindings
        .iter()
        .any(|binding| binding.to_ascii_lowercase() == local);
    if !bound {
        return Decision::NotForThisAppliance;
    }
    Decision::Valid(evaluate(payload, now))
}
```

Add to `lib.rs`: `pub mod decision;`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cargo test -p simqx-licence --test decision`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add crates/licence
git commit -m "feat(s1): TPM binding decision — each node checks itself, foreign hardware refused"
```

---

### Task 7: Renewal application rules

**Files:**
- Create: `crates/licence/src/renewal.rs`
- Modify: `crates/licence/src/lib.rs` (add `pub mod renewal;`)
- Test: `crates/licence/tests/renewal.rs`

**Interfaces:**
- Consumes: `envelope::decode_and_verify`, `decision::decide`, `payload::LicencePayload`.
- Produces:
  - `renewal::RenewalError` (`Envelope(envelope::EnvelopeError)`, `NotForThisAppliance`, `NotAnExtension`, `OrganisationMismatch`)
  - `renewal::apply_renewal(current: &LicencePayload, candidate_file: &[u8], key: &ed25519_dalek::VerifyingKey, local_tpm_sha256_hex: &str) -> Result<LicencePayload, RenewalError>`
  - Contract: **a failed renewal changes nothing** — the caller keeps `current` on any `Err`. A renewal must verify, name this TPM, keep the organisation, and extend `expires_at`. SKU changes (e.g. One → Pair) are allowed.

- [ ] **Step 1: Write the failing tests**

```rust
// crates/licence/tests/renewal.rs
use chrono::{Duration, TimeZone, Utc};
use ed25519_dalek::SigningKey;
use simqx_licence::envelope::encode;
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};
use simqx_licence::renewal::{apply_renewal, RenewalError};

const NODE: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn key() -> SigningKey {
    SigningKey::from_bytes(&[7u8; 32])
}

fn current() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Utility".into(),
        sku: Sku::One,
        named_users: 100,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec![NODE.to_string()],
        issuer_key_id: "0123456789abcdef".into(),
    }
}

fn next_year() -> LicencePayload {
    let mut renewed = current();
    renewed.licence_id = "0193a4b2-8d7f-7ec2-b2c3-4d5e6f7a8b9c".into();
    renewed.issued_at = Utc.with_ymd_and_hms(2027, 12, 1, 0, 0, 0).unwrap();
    renewed.expires_at = current().expires_at + Duration::days(365);
    renewed
}

#[test]
fn a_valid_renewal_replaces_the_current_licence() {
    let file = encode(&next_year(), &key());
    let applied = apply_renewal(&current(), &file, &key().verifying_key(), NODE).unwrap();
    assert_eq!(applied, next_year());
}

#[test]
fn a_renewal_that_does_not_extend_expiry_is_refused() {
    let mut stale = next_year();
    stale.expires_at = current().expires_at - Duration::days(30);
    let file = encode(&stale, &key());
    assert!(matches!(
        apply_renewal(&current(), &file, &key().verifying_key(), NODE),
        Err(RenewalError::NotAnExtension)
    ));
}

#[test]
fn a_renewal_for_another_organisation_is_refused() {
    let mut foreign = next_year();
    foreign.organisation = "Somebody Else Entirely".into();
    let file = encode(&foreign, &key());
    assert!(matches!(
        apply_renewal(&current(), &file, &key().verifying_key(), NODE),
        Err(RenewalError::OrganisationMismatch)
    ));
}

#[test]
fn a_renewal_for_other_hardware_is_refused() {
    let mut elsewhere = next_year();
    elsewhere.tpm_bindings = vec!["d".repeat(64)];
    let file = encode(&elsewhere, &key());
    assert!(matches!(
        apply_renewal(&current(), &file, &key().verifying_key(), NODE),
        Err(RenewalError::NotForThisAppliance)
    ));
}

#[test]
fn a_forged_renewal_is_refused_and_changes_nothing() {
    let forger = SigningKey::from_bytes(&[9u8; 32]);
    let file = encode(&next_year(), &forger);
    assert!(matches!(
        apply_renewal(&current(), &file, &key().verifying_key(), NODE),
        Err(RenewalError::Envelope(_))
    ));
}

#[test]
fn an_upgrade_from_one_to_pair_is_a_valid_renewal() {
    let mut upgrade = next_year();
    upgrade.sku = Sku::Pair;
    upgrade.tpm_bindings = vec![NODE.to_string(), "b".repeat(64)];
    let file = encode(&upgrade, &key());
    let applied = apply_renewal(&current(), &file, &key().verifying_key(), NODE).unwrap();
    assert_eq!(applied.sku, Sku::Pair);
}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cargo test -p simqx-licence --test renewal`
Expected: FAIL — `could not find `renewal` in `simqx_licence``

- [ ] **Step 3: Write the implementation**

```rust
// crates/licence/src/renewal.rs
use ed25519_dalek::VerifyingKey;

use crate::decision::{decide, Decision};
use crate::envelope::{decode_and_verify, EnvelopeError};
use crate::payload::LicencePayload;

#[derive(Debug)]
pub enum RenewalError {
    Envelope(EnvelopeError),
    NotForThisAppliance,
    NotAnExtension,
    OrganisationMismatch,
}

/// Validate a candidate renewal file against the licence currently in force.
///
/// On any error the caller keeps `current` — applying a renewal is atomic and
/// a bad file can only be rejected, never leave the appliance worse off.
/// `decide` is reused for the binding check with `current.issued_at` as a
/// time placeholder: only the binding matters here, dates are checked by
/// the extension rule below.
pub fn apply_renewal(
    current: &LicencePayload,
    candidate_file: &[u8],
    key: &VerifyingKey,
    local_tpm_sha256_hex: &str,
) -> Result<LicencePayload, RenewalError> {
    let candidate = decode_and_verify(candidate_file, key).map_err(RenewalError::Envelope)?;

    if matches!(
        decide(&candidate, local_tpm_sha256_hex, current.issued_at),
        Decision::NotForThisAppliance
    ) {
        return Err(RenewalError::NotForThisAppliance);
    }
    if candidate.organisation != current.organisation {
        return Err(RenewalError::OrganisationMismatch);
    }
    if candidate.expires_at <= current.expires_at {
        return Err(RenewalError::NotAnExtension);
    }
    Ok(candidate)
}
```

Add to `lib.rs`: `pub mod renewal;`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cargo test -p simqx-licence --test renewal`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add crates/licence
git commit -m "feat(s1): renewal rules — atomic, extension-only, organisation- and TPM-checked"
```

---

### Task 8: Issuer CLI

**Files:**
- Create: `crates/licence-issuer/Cargo.toml`
- Create: `crates/licence-issuer/src/main.rs`
- Modify: `Cargo.toml` (add `"crates/licence-issuer"` to `members`; add `clap` and `getrandom` to `[workspace.dependencies]`)
- Test: `crates/licence-issuer/tests/cli.rs`

**Interfaces:**
- Consumes: `simqx_licence::{payload, envelope}`.
- Produces: the `simqx-licence-issuer` binary — **our off-site tool, never shipped on an appliance**:
  - `keygen --out-dir <dir>` → writes `signing.key.hex` (32-byte Ed25519 seed, hex) and `signing.pub.hex`; prints the key id (first 16 hex chars of SHA-256 of the public key bytes).
  - `issue --signing-key <file> --org <name> --sku one|pair|rack --named-users <n> --tpm <hex64> (repeatable) --expires <YYYY-MM-DD> --out <file>` → writes a signed licence file; `issued_at` = now; `licence_id` = UUIDv7-format from timestamp+randomness.
  - `verify --pubkey <file> --file <file>` → exit 0 and print the payload JSON, exit 1 on any verification error.

- [ ] **Step 1: Add workspace entries**

In the root `Cargo.toml`, extend:

```toml
[workspace]
resolver = "3"
members = ["crates/licence", "crates/licence-issuer"]
```

and add to `[workspace.dependencies]`:

```toml
clap = { version = "4", features = ["derive"] }
getrandom = "0.2"
```

- [ ] **Step 2: Write `crates/licence-issuer/Cargo.toml`**

```toml
[package]
name = "simqx-licence-issuer"
version = "0.1.0"
edition.workspace = true
license.workspace = true
publish.workspace = true

[[bin]]
name = "simqx-licence-issuer"
path = "src/main.rs"

[dependencies]
simqx-licence = { path = "../licence" }
chrono.workspace = true
clap.workspace = true
ed25519-dalek.workspace = true
getrandom.workspace = true
hex.workspace = true
serde_json.workspace = true
sha2.workspace = true

[dev-dependencies]
tempfile = "3"
```

(`tempfile` is MIT/Apache — run `cargo deny check licenses` after adding.)

- [ ] **Step 3: Write the failing CLI test**

```rust
// crates/licence-issuer/tests/cli.rs
use std::process::Command;

fn issuer() -> Command {
    Command::new(env!("CARGO_BIN_EXE_simqx-licence-issuer"))
}

#[test]
fn keygen_issue_verify_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    let dir_path = dir.path().to_str().unwrap();

    let keygen = issuer().args(["keygen", "--out-dir", dir_path]).output().unwrap();
    assert!(keygen.status.success(), "keygen failed: {}", String::from_utf8_lossy(&keygen.stderr));

    let licence_path = dir.path().join("example.sqxl");
    let issue = issuer()
        .args([
            "issue",
            "--signing-key", &format!("{dir_path}/signing.key.hex"),
            "--org", "Example Municipality",
            "--sku", "pair",
            "--named-users", "250",
            "--tpm", &"a".repeat(64),
            "--tpm", &"b".repeat(64),
            "--expires", "2028-06-30",
            "--out", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(issue.status.success(), "issue failed: {}", String::from_utf8_lossy(&issue.stderr));

    let verify = issuer()
        .args([
            "verify",
            "--pubkey", &format!("{dir_path}/signing.pub.hex"),
            "--file", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(verify.status.success());
    let shown = String::from_utf8_lossy(&verify.stdout);
    assert!(shown.contains("Example Municipality"));
    assert!(shown.contains("Pair"));
}

#[test]
fn verify_refuses_a_licence_signed_by_another_key() {
    let dir = tempfile::tempdir().unwrap();
    let dir_path = dir.path().to_str().unwrap();
    let other = tempfile::tempdir().unwrap();
    let other_path = other.path().to_str().unwrap();

    for path in [dir_path, other_path] {
        assert!(issuer().args(["keygen", "--out-dir", path]).output().unwrap().status.success());
    }

    let licence_path = dir.path().join("forged.sqxl");
    assert!(issuer()
        .args([
            "issue",
            "--signing-key", &format!("{other_path}/signing.key.hex"),
            "--org", "Example Municipality",
            "--sku", "one",
            "--named-users", "100",
            "--tpm", &"a".repeat(64),
            "--expires", "2028-06-30",
            "--out", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap()
        .status
        .success());

    let verify = issuer()
        .args([
            "verify",
            "--pubkey", &format!("{dir_path}/signing.pub.hex"),
            "--file", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(!verify.status.success(), "a foreign signature must fail verification");
}
```

- [ ] **Step 4: Run the test to verify it fails**

Run: `cargo test -p simqx-licence-issuer --test cli`
Expected: FAIL — the binary does not exist yet (compile error for the missing `main.rs`).

- [ ] **Step 5: Write the CLI**

```rust
// crates/licence-issuer/src/main.rs
use std::fs;
use std::path::PathBuf;
use std::process::ExitCode;

use chrono::{NaiveDate, TimeZone, Utc};
use clap::{Parser, Subcommand, ValueEnum};
use ed25519_dalek::{SigningKey, VerifyingKey};
use sha2::{Digest, Sha256};
use simqx_licence::envelope::{decode_and_verify, encode};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};

#[derive(Parser)]
#[command(name = "simqx-licence-issuer", about = "Issue SIMQX appliance licences (off-site tool)")]
struct Cli {
    #[command(subcommand)]
    command: CommandLine,
}

#[derive(Subcommand)]
enum CommandLine {
    /// Generate a signing keypair.
    Keygen {
        #[arg(long)]
        out_dir: PathBuf,
    },
    /// Issue a signed licence file.
    Issue {
        #[arg(long)]
        signing_key: PathBuf,
        #[arg(long)]
        org: String,
        #[arg(long, value_enum)]
        sku: SkuArg,
        #[arg(long)]
        named_users: u32,
        /// SHA-256 hex of a bound TPM EK public key; repeat for a Pair.
        #[arg(long, required = true)]
        tpm: Vec<String>,
        /// Expiry date (UTC midnight), e.g. 2028-06-30.
        #[arg(long)]
        expires: NaiveDate,
        #[arg(long)]
        out: PathBuf,
    },
    /// Verify a licence file against a public key and print its payload.
    Verify {
        #[arg(long)]
        pubkey: PathBuf,
        #[arg(long)]
        file: PathBuf,
    },
}

#[derive(Clone, Copy, ValueEnum)]
enum SkuArg {
    One,
    Pair,
    Rack,
}

impl From<SkuArg> for Sku {
    fn from(value: SkuArg) -> Self {
        match value {
            SkuArg::One => Sku::One,
            SkuArg::Pair => Sku::Pair,
            SkuArg::Rack => Sku::Rack,
        }
    }
}

fn key_id(key: &VerifyingKey) -> String {
    let digest = Sha256::digest(key.to_bytes());
    hex::encode(digest)[..16].to_string()
}

fn read_signing_key(path: &PathBuf) -> Result<SigningKey, String> {
    let text = fs::read_to_string(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let bytes = hex::decode(text.trim()).map_err(|error| format!("bad key hex: {error}"))?;
    let seed: [u8; 32] = bytes.try_into().map_err(|_| "signing key must be 32 bytes".to_string())?;
    Ok(SigningKey::from_bytes(&seed))
}

fn licence_id(now_millis: u64) -> String {
    // UUIDv7 layout: 48-bit unix-ms timestamp, then version/variant, then randomness.
    let mut random = [0u8; 10];
    getrandom::getrandom(&mut random).expect("OS randomness");
    let mut bytes = [0u8; 16];
    bytes[..6].copy_from_slice(&now_millis.to_be_bytes()[2..8]);
    bytes[6] = 0x70 | (random[0] & 0x0F);
    bytes[7] = random[1];
    bytes[8] = 0x80 | (random[2] & 0x3F);
    bytes[9..16].copy_from_slice(&random[3..10]);
    let hexed = hex::encode(bytes);
    format!(
        "{}-{}-{}-{}-{}",
        &hexed[..8], &hexed[8..12], &hexed[12..16], &hexed[16..20], &hexed[20..]
    )
}

fn run() -> Result<(), String> {
    match Cli::parse().command {
        CommandLine::Keygen { out_dir } => {
            let mut seed = [0u8; 32];
            getrandom::getrandom(&mut seed).expect("OS randomness");
            let key = SigningKey::from_bytes(&seed);
            fs::create_dir_all(&out_dir).map_err(|error| error.to_string())?;
            fs::write(out_dir.join("signing.key.hex"), hex::encode(seed)).map_err(|error| error.to_string())?;
            fs::write(
                out_dir.join("signing.pub.hex"),
                hex::encode(key.verifying_key().to_bytes()),
            )
            .map_err(|error| error.to_string())?;
            println!("key id: {}", key_id(&key.verifying_key()));
            Ok(())
        }
        CommandLine::Issue { signing_key, org, sku, named_users, tpm, expires, out } => {
            let key = read_signing_key(&signing_key)?;
            for binding in &tpm {
                if binding.len() != 64 || hex::decode(binding).is_err() {
                    return Err(format!("--tpm must be 64 hex chars, got: {binding}"));
                }
            }
            let now = Utc::now();
            let expiry = Utc
                .from_utc_datetime(&expires.and_hms_opt(0, 0, 0).expect("midnight exists"));
            if expiry <= now {
                return Err("--expires must be in the future".to_string());
            }
            let payload = LicencePayload {
                schema_version: SCHEMA_VERSION,
                licence_id: licence_id(now.timestamp_millis() as u64),
                organisation: org,
                sku: sku.into(),
                named_users,
                issued_at: now,
                expires_at: expiry,
                tpm_bindings: tpm.iter().map(|t| t.to_ascii_lowercase()).collect(),
                issuer_key_id: key_id(&key.verifying_key()),
            };
            fs::write(&out, encode(&payload, &key)).map_err(|error| error.to_string())?;
            println!("issued {} to {}", payload.licence_id, out.display());
            Ok(())
        }
        CommandLine::Verify { pubkey, file } => {
            let text = fs::read_to_string(&pubkey).map_err(|error| error.to_string())?;
            let bytes = hex::decode(text.trim()).map_err(|error| format!("bad pubkey hex: {error}"))?;
            let array: [u8; 32] = bytes.try_into().map_err(|_| "pubkey must be 32 bytes".to_string())?;
            let key = VerifyingKey::from_bytes(&array).map_err(|error| error.to_string())?;
            let contents = fs::read(&file).map_err(|error| error.to_string())?;
            let payload = decode_and_verify(&contents, &key).map_err(|error| format!("{error:?}"))?;
            println!("{}", serde_json::to_string_pretty(&payload).expect("payload serialises"));
            Ok(())
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::FAILURE
        }
    }
}
```

- [ ] **Step 6: Run the CLI tests and the licence gate**

Run: `cargo test -p simqx-licence-issuer --test cli && cargo deny check licenses`
Expected: 2 passed; `licenses ok`

- [ ] **Step 7: Commit**

```bash
git add Cargo.toml crates/licence-issuer
git commit -m "feat(s1): issuer CLI — keygen, issue, verify; never shipped on an appliance"
```

---

### Task 9: End-to-end lifecycle test

**Files:**
- Test: `crates/licence/tests/lifecycle.rs`

**Interfaces:**
- Consumes: everything above — this is the logic-layer demonstration of S0 §14 check 5 (expiry → grace → read-only floor; offline renewal restores Active).

- [ ] **Step 1: Write the test**

```rust
// crates/licence/tests/lifecycle.rs
use chrono::{Duration, TimeZone, Utc};
use ed25519_dalek::SigningKey;
use simqx_licence::decision::{decide, Decision};
use simqx_licence::envelope::{decode_and_verify, encode};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};
use simqx_licence::renewal::apply_renewal;
use simqx_licence::state::LicenceState;

const NODE: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn state_at(payload: &LicencePayload, now: chrono::DateTime<chrono::Utc>) -> LicenceState {
    match decide(payload, NODE, now) {
        Decision::Valid(eval) => eval.state,
        Decision::NotForThisAppliance => panic!("licence names this node"),
    }
}

#[test]
fn a_licence_lives_through_its_whole_life_and_renewal_brings_it_back() {
    let issuer = SigningKey::from_bytes(&[42u8; 32]);
    let year_one = LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Metro".into(),
        sku: Sku::One,
        named_users: 100,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec![NODE.to_string()],
        issuer_key_id: "cafecafecafecafe".into(),
    };

    // Commissioning: the file on disk verifies offline.
    let installed = decode_and_verify(&encode(&year_one, &issuer), &issuer.verifying_key()).unwrap();

    // Mid-year: fully active.
    let mid_year = Utc.with_ymd_and_hms(2027, 6, 1, 0, 0, 0).unwrap();
    assert_eq!(state_at(&installed, mid_year), LicenceState::Active);

    // Procurement is slow: warnings, then expiry, then grace, then the floor.
    let expires = installed.expires_at;
    assert!(matches!(
        state_at(&installed, expires - Duration::days(30)),
        LicenceState::ExpiryWarning { .. }
    ));
    assert!(matches!(
        state_at(&installed, expires + Duration::days(45)),
        LicenceState::Grace { .. }
    ));
    let floored_at = expires + Duration::days(120);
    assert_eq!(state_at(&installed, floored_at), LicenceState::ReadOnlyFloor);

    // The renewal file arrives by email — the channel does not matter, the
    // signature does — and is applied on the floor. Function returns.
    let mut year_two = installed.clone();
    year_two.licence_id = "0193a4b2-8d7f-7ec2-b2c3-4d5e6f7a8b9c".into();
    year_two.issued_at = expires + Duration::days(119);
    year_two.expires_at = expires + Duration::days(365);
    let renewal_file = encode(&year_two, &issuer);

    let renewed = apply_renewal(&installed, &renewal_file, &issuer.verifying_key(), NODE).unwrap();
    assert_eq!(state_at(&renewed, floored_at), LicenceState::Active);
}
```

- [ ] **Step 2: Run the test to verify it passes**

Run: `cargo test -p simqx-licence --test lifecycle`
Expected: 1 passed. (This test composes only existing behaviour; if it fails, an earlier task's contract is wrong — fix there, not here.)

- [ ] **Step 3: Run the full workspace suite and the licence gate**

Run: `cargo test --workspace && cargo deny check licenses`
Expected: all tests pass; `licenses ok`

- [ ] **Step 4: Commit**

```bash
git add crates/licence/tests/lifecycle.rs
git commit -m "test(s1): licence lifecycle end to end — floor is survivable, renewal is offline"
```

---

## Plan self-review record

- **Spec coverage:** §7.1 ladder values (60/90, permanent floor) → Task 5; TPM binding incl. Pair → Task 6; renewal by any channel, atomic → Tasks 7/9; offline verification (INV-5) → Task 4; dependency licence gate → Task 2. Out of scope for Plan 1, deliberately: reading the *real* TPM EK (Plan 3), enforcement wiring of `ReadOnlyFloor` into services (the services arrive in S2/S3), NixOS packaging (Plan 2).
- **Types:** `LicencePayload`/`Sku`/`SCHEMA_VERSION` (Task 3), `EnvelopeError` (Task 4), `LicenceState`/`Evaluation`/`evaluate` (Task 5), `Decision`/`decide` (Task 6), `RenewalError`/`apply_renewal` (Task 7) — signatures in later tasks match their producing task verbatim.
- **Placeholders:** none; every step carries its code.
