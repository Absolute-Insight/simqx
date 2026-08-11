use chrono::{TimeZone, Utc};
use ed25519_dalek::{Signer, SigningKey};
use simqx_licence::envelope::{EnvelopeError, decode_and_verify, encode};
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};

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
    // Build a future-schema envelope with unknown fields to test that
    // version check happens before full parse (distinguishing schema version
    // from corruption).
    let mut value = serde_json::to_value(sample()).expect("sample is serializable");
    value["schema_version"] = serde_json::json!(999);
    value["new_capability"] = serde_json::json!("future feature");

    let body = serde_json::to_vec(&value).expect("value is serializable");
    let mut file = Vec::with_capacity(5 + 4 + body.len() + 64);
    file.extend_from_slice(b"SQXL1");
    file.extend_from_slice(&(body.len() as u32).to_le_bytes());
    file.extend_from_slice(&body);
    let signature = key().sign(&file);
    file.extend_from_slice(&signature.to_bytes());

    assert!(matches!(
        decode_and_verify(&file, &key().verifying_key()),
        Err(EnvelopeError::UnsupportedSchema(999))
    ));
}

#[test]
fn an_empty_file_is_refused() {
    assert!(matches!(
        decode_and_verify(b"", &key().verifying_key()),
        Err(EnvelopeError::Truncated)
    ));
}

#[test]
fn a_short_prefix_is_refused_as_truncated() {
    let file = encode(&sample(), &key());
    let prefix = &file[..7]; // Partial magic + length prefix
    assert!(matches!(
        decode_and_verify(prefix, &key().verifying_key()),
        Err(EnvelopeError::Truncated)
    ));
}

#[test]
fn a_short_non_magic_input_is_refused() {
    assert!(matches!(
        decode_and_verify(b"XY", &key().verifying_key()),
        Err(EnvelopeError::BadMagic)
    ));
}

#[test]
fn trailing_bytes_after_a_valid_envelope_are_refused() {
    let mut file = encode(&sample(), &key());
    file.extend_from_slice(b"junk");
    assert!(matches!(
        decode_and_verify(&file, &key().verifying_key()),
        Err(EnvelopeError::Truncated)
    ));
}
