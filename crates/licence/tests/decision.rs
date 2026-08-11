use chrono::{TimeZone, Utc};
use simqx_licence::decision::{Decision, decide};
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};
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
