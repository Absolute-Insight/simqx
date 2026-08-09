use chrono::{TimeZone, Utc};
use ed25519_dalek::SigningKey;
use envelope::EnvelopeError;
use update::manifest::{
    BundleFile, SCHEMA_VERSION, UPDATE_MAGIC, UpdateManifest, valid_file_name, valid_version,
};

fn key() -> SigningKey {
    SigningKey::from_bytes(&[3u8; 32])
}

fn sample() -> UpdateManifest {
    UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: "a".repeat(64),
            size: 1024,
        }],
    }
}

#[test]
fn a_signed_manifest_round_trips() {
    let file = envelope::encode(UPDATE_MAGIC, &sample(), &key());
    let back: UpdateManifest =
        envelope::decode_and_verify(UPDATE_MAGIC, &file, &key().verifying_key(), SCHEMA_VERSION)
            .unwrap();
    assert_eq!(back.version, sample().version);
    assert_eq!(back.files.len(), 1);
}

#[test]
fn an_unknown_field_on_the_manifest_is_rejected() {
    let mut value = serde_json::to_value(sample()).unwrap();
    value["smuggled"] = serde_json::json!("anything");
    let result: Result<UpdateManifest, _> = serde_json::from_value(value);
    assert!(result.is_err());
}

#[test]
fn an_unknown_field_on_a_bundle_file_is_rejected() {
    let mut value = serde_json::to_value(sample()).unwrap();
    value["files"][0]["extra"] = serde_json::json!("anything");
    let result: Result<UpdateManifest, _> = serde_json::from_value(value);
    assert!(result.is_err());
}

#[test]
fn a_wrong_key_is_refused_as_bad_signature() {
    let file = envelope::encode(UPDATE_MAGIC, &sample(), &key());
    let other = SigningKey::from_bytes(&[4u8; 32]);
    let result: Result<UpdateManifest, _> =
        envelope::decode_and_verify(UPDATE_MAGIC, &file, &other.verifying_key(), SCHEMA_VERSION);
    assert!(matches!(result, Err(EnvelopeError::BadSignature)));
}

#[test]
fn valid_versions_accept_the_sysupdate_at_v_charset() {
    assert!(valid_version("2027.1.0"));
    assert!(valid_version("v1_2_3"));
    assert!(valid_version("A"));
}

#[test]
fn version_rejects_empty_string() {
    assert!(!valid_version(""));
}

#[test]
fn version_rejects_a_slash() {
    assert!(!valid_version("2027/1"));
}

#[test]
fn version_rejects_shell_metacharacters() {
    assert!(!valid_version("2027;rm -rf /"));
    assert!(!valid_version("2027 1"));
}

#[test]
fn valid_file_names_accept_the_declared_charset() {
    assert!(valid_file_name("store.squashfs"));
    assert!(valid_file_name("boot+uki-1.0_final"));
}

#[test]
fn file_name_rejects_empty_string() {
    assert!(!valid_file_name(""));
}

#[test]
fn file_name_rejects_a_path_separator() {
    assert!(!valid_file_name("boot/x"));
    assert!(!valid_file_name("../../etc/shadow"));
    assert!(!valid_file_name("../../boot/x"));
}

#[test]
fn file_name_rejects_dot_and_dot_dot_exactly() {
    assert!(!valid_file_name("."));
    assert!(!valid_file_name(".."));
}
