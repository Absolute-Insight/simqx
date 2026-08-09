use chrono::{Duration, TimeZone, Utc};
use ed25519_dalek::SigningKey;
use simqx_licence::envelope::encode;
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};
use simqx_licence::renewal::{RenewalError, apply_renewal};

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
fn a_renewal_with_the_same_expiry_as_the_current_licence_is_refused() {
    let mut same_expiry = next_year();
    same_expiry.expires_at = current().expires_at;
    let file = encode(&same_expiry, &key());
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
