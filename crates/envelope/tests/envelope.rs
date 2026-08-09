use ed25519_dalek::{Signer, SigningKey};
use envelope::{EnvelopeError, decode_and_verify, encode};
use serde::{Deserialize, Serialize};

const MAGIC: &[u8; 5] = b"TOYX1";
const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ToyPayload {
    schema_version: u32,
    message: String,
}

fn key() -> SigningKey {
    SigningKey::from_bytes(&[7u8; 32])
}

fn other_key() -> SigningKey {
    SigningKey::from_bytes(&[9u8; 32])
}

fn sample() -> ToyPayload {
    ToyPayload {
        schema_version: SCHEMA_VERSION,
        message: "hello, envelope".into(),
    }
}

#[test]
fn a_signed_file_round_trips() {
    let file = encode(MAGIC, &sample(), &key());
    let back: ToyPayload =
        decode_and_verify(MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION).unwrap();
    assert_eq!(back, sample());
}

#[test]
fn a_tampered_payload_fails_verification() {
    let mut file = encode(MAGIC, &sample(), &key());
    // Flip one byte inside the JSON payload region (after magic + length).
    let target = 5 + 4 + 10;
    file[target] ^= 0x01;
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(
        result,
        Err(EnvelopeError::BadSignature) | Err(EnvelopeError::BadJson(_))
    ));
}

#[test]
fn the_wrong_public_key_is_refused() {
    let file = encode(MAGIC, &sample(), &key());
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, &file, &other_key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::BadSignature)));
}

#[test]
fn truncation_is_refused() {
    let file = encode(MAGIC, &sample(), &key());
    let result: Result<ToyPayload, _> = decode_and_verify(
        MAGIC,
        &file[..file.len() - 10],
        &key().verifying_key(),
        SCHEMA_VERSION,
    );
    assert!(matches!(result, Err(EnvelopeError::Truncated)));
}

#[test]
fn a_foreign_file_is_refused_by_magic() {
    let result: Result<ToyPayload, _> = decode_and_verify(
        MAGIC,
        b"not a toy envelope at all, honestly",
        &key().verifying_key(),
        SCHEMA_VERSION,
    );
    assert!(matches!(result, Err(EnvelopeError::BadMagic)));
}

#[test]
fn a_future_schema_version_is_refused_loudly() {
    // Build a future-schema envelope with unknown fields to test that the
    // version check happens before the full parse (distinguishing schema
    // version from corruption).
    let mut value = serde_json::to_value(sample()).expect("sample is serializable");
    value["schema_version"] = serde_json::json!(999);
    value["new_capability"] = serde_json::json!("future feature");

    let body = serde_json::to_vec(&value).expect("value is serializable");
    let mut file = Vec::with_capacity(5 + 4 + body.len() + 64);
    file.extend_from_slice(MAGIC);
    file.extend_from_slice(&(body.len() as u32).to_le_bytes());
    file.extend_from_slice(&body);
    let signature = key().sign(&file);
    file.extend_from_slice(&signature.to_bytes());

    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::UnsupportedSchema(999))));
}

#[test]
fn an_unknown_field_at_the_supported_schema_is_refused() {
    // Same schema version, but a field the payload type does not declare —
    // `deny_unknown_fields` on the payload must reject this after the
    // schema-version gate passes, not silently ignore it.
    let mut value = serde_json::to_value(sample()).expect("sample is serializable");
    value["smuggled"] = serde_json::json!("anything");

    let body = serde_json::to_vec(&value).expect("value is serializable");
    let mut file = Vec::with_capacity(5 + 4 + body.len() + 64);
    file.extend_from_slice(MAGIC);
    file.extend_from_slice(&(body.len() as u32).to_le_bytes());
    file.extend_from_slice(&body);
    let signature = key().sign(&file);
    file.extend_from_slice(&signature.to_bytes());

    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::BadJson(_))));
}

#[test]
fn an_empty_file_is_refused() {
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, b"", &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::Truncated)));
}

#[test]
fn a_short_prefix_is_refused_as_truncated() {
    let file = encode(MAGIC, &sample(), &key());
    let prefix = &file[..7]; // Partial magic + length prefix
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, prefix, &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::Truncated)));
}

#[test]
fn a_short_non_magic_input_is_refused() {
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, b"XY", &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::BadMagic)));
}

#[test]
fn trailing_bytes_after_a_valid_envelope_are_refused() {
    let mut file = encode(MAGIC, &sample(), &key());
    file.extend_from_slice(b"junk");
    let result: Result<ToyPayload, _> =
        decode_and_verify(MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::Truncated)));
}
