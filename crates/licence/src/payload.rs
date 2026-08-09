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
