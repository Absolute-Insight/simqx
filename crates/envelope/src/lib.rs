//! Generic signed-envelope wire format shared by every SIMQX offline artefact
//! (licence files, update manifests, …): magic ‖ u32-LE length ‖ JSON ‖
//! Ed25519 signature over the exact stored bytes. The magic and the payload
//! type are the only things that differ between callers; the format,
//! ordering and validation discipline are fixed here in one place.

use ed25519_dalek::{Signature, Signer, SigningKey, Verifier, VerifyingKey};
use serde::Serialize;
use serde::de::DeserializeOwned;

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
pub fn encode(magic: &[u8; 5], payload: &impl Serialize, key: &SigningKey) -> Vec<u8> {
    let body = serde_json::to_vec(payload).expect("payload is always serialisable");
    let mut file = Vec::with_capacity(magic.len() + 4 + body.len() + SIGNATURE_LEN);
    file.extend_from_slice(magic);
    file.extend_from_slice(&(body.len() as u32).to_le_bytes());
    file.extend_from_slice(&body);
    let signature = key.sign(&file);
    file.extend_from_slice(&signature.to_bytes());
    file
}

/// Verify fully offline against a baked-in public key (INV-5), then parse.
pub fn decode_and_verify<P: DeserializeOwned>(
    magic: &[u8; 5],
    file: &[u8],
    key: &VerifyingKey,
    supported_schema: u32,
) -> Result<P, EnvelopeError> {
    if file.len() < magic.len() + 4 {
        return Err(if file.starts_with(&magic[..file.len().min(magic.len())]) {
            EnvelopeError::Truncated
        } else {
            EnvelopeError::BadMagic
        });
    }
    if &file[..magic.len()] != magic {
        return Err(EnvelopeError::BadMagic);
    }
    let mut len_bytes = [0u8; 4];
    len_bytes.copy_from_slice(&file[magic.len()..magic.len() + 4]);
    let body_len = u32::from_le_bytes(len_bytes) as usize;

    let signed_end = magic
        .len()
        .checked_add(4)
        .and_then(|x| x.checked_add(body_len))
        .ok_or(EnvelopeError::Truncated)?;
    let total = signed_end
        .checked_add(SIGNATURE_LEN)
        .ok_or(EnvelopeError::Truncated)?;
    if file.len() != total {
        return Err(EnvelopeError::Truncated);
    }

    let mut sig_bytes = [0u8; SIGNATURE_LEN];
    sig_bytes.copy_from_slice(&file[signed_end..total]);
    let signature = Signature::from_bytes(&sig_bytes);
    key.verify(&file[..signed_end], &signature)
        .map_err(|_| EnvelopeError::BadSignature)?;

    // Two-stage parse: check schema version before full parse to distinguish
    // forward-incompatibility (new schema) from corruption (new fields in old schema).
    let value: serde_json::Value = serde_json::from_slice(&file[magic.len() + 4..signed_end])
        .map_err(|error| EnvelopeError::BadJson(error.to_string()))?;
    let schema_version_u64 = value
        .get("schema_version")
        .and_then(|v| v.as_u64())
        .ok_or_else(|| EnvelopeError::BadJson("missing or invalid schema_version".into()))?;
    let schema_version = u32::try_from(schema_version_u64)
        .map_err(|_| EnvelopeError::BadJson("schema_version out of range".into()))?;
    if schema_version != supported_schema {
        return Err(EnvelopeError::UnsupportedSchema(schema_version));
    }
    let payload: P =
        serde_json::from_value(value).map_err(|error| EnvelopeError::BadJson(error.to_string()))?;
    Ok(payload)
}
