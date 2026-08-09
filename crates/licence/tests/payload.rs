use chrono::{TimeZone, Utc};
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};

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
    assert!(
        result.is_err(),
        "a field the schema does not declare must fail, not vanish"
    );
}

#[test]
fn sku_serialises_as_its_name() {
    assert_eq!(serde_json::to_string(&Sku::One).unwrap(), "\"One\"");
}
