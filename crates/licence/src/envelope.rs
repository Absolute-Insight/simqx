//! Licence file envelope. This is now a thin instantiation of the generic
//! `envelope` crate: `SQXL1` for magic, `LicencePayload` for the payload.
//! The wire format, signature-before-parse discipline and two-stage schema
//! check all live in `envelope`; nothing about them changed here.

use ed25519_dalek::{SigningKey, VerifyingKey};

pub use envelope::EnvelopeError;

use crate::payload::{LicencePayload, SCHEMA_VERSION};

pub const MAGIC: &[u8; 5] = b"SQXL1";

/// Serialise and sign. The signature covers the exact stored bytes
/// (magic ‖ length ‖ payload), so verification never re-canonicalises.
pub fn encode(payload: &LicencePayload, key: &SigningKey) -> Vec<u8> {
    envelope::encode(MAGIC, payload, key)
}

/// Verify fully offline against a baked-in public key (INV-5), then parse.
pub fn decode_and_verify(file: &[u8], key: &VerifyingKey) -> Result<LicencePayload, EnvelopeError> {
    envelope::decode_and_verify(MAGIC, file, key, SCHEMA_VERSION)
}
