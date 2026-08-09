// crates/licence/tests/lifecycle.rs
use chrono::{Duration, TimeZone, Utc};
use ed25519_dalek::SigningKey;
use simqx_licence::decision::{Decision, decide};
use simqx_licence::envelope::{decode_and_verify, encode};
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};
use simqx_licence::renewal::apply_renewal;
use simqx_licence::state::LicenceState;

const NODE: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn state_at(payload: &LicencePayload, now: chrono::DateTime<chrono::Utc>) -> LicenceState {
    match decide(payload, NODE, now) {
        Decision::Valid(eval) => eval.state,
        Decision::NotForThisAppliance => {
            panic!("licence names this node, but decide() returned NotForThisAppliance")
        }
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
    let installed =
        decode_and_verify(&encode(&year_one, &issuer), &issuer.verifying_key()).unwrap();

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
    assert_eq!(
        state_at(&installed, floored_at),
        LicenceState::ReadOnlyFloor
    );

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
