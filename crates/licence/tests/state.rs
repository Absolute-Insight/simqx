use chrono::{Duration, TimeZone, Utc};
use simqx_licence::payload::{LicencePayload, SCHEMA_VERSION, Sku};
use simqx_licence::state::{GRACE_DAYS, LicenceState, WARNING_DAYS, evaluate};

fn licence() -> LicencePayload {
    LicencePayload {
        schema_version: SCHEMA_VERSION,
        licence_id: "0192f3a1-7c6e-7db1-a1b2-3c4d5e6f7a8b".into(),
        organisation: "Example Bank".into(),
        sku: Sku::One,
        named_users: 100,
        issued_at: Utc.with_ymd_and_hms(2027, 1, 1, 0, 0, 0).unwrap(),
        expires_at: Utc.with_ymd_and_hms(2028, 1, 1, 0, 0, 0).unwrap(),
        tpm_bindings: vec!["c".repeat(64)],
        issuer_key_id: "0123456789abcdef".into(),
    }
}

#[test]
fn well_before_expiry_is_active() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS + 1);
    let eval = evaluate(&licence(), now);
    assert_eq!(eval.state, LicenceState::Active);
    assert!(!eval.clock_anomaly);
}

#[test]
fn the_warning_window_opens_sixty_days_out() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS);
    assert_eq!(
        evaluate(&licence(), now).state,
        LicenceState::ExpiryWarning {
            days_left: WARNING_DAYS
        }
    );
}

#[test]
fn expiry_itself_enters_grace_at_full_function() {
    let now = licence().expires_at;
    assert_eq!(
        evaluate(&licence(), now).state,
        LicenceState::Grace {
            days_left: GRACE_DAYS
        }
    );
}

#[test]
fn the_floor_arrives_ninety_days_after_expiry() {
    let now = licence().expires_at + Duration::days(GRACE_DAYS);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::ReadOnlyFloor);
}

#[test]
fn the_floor_is_permanent_and_nothing_is_worse() {
    let now = licence().expires_at + Duration::days(365 * 10);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::ReadOnlyFloor);
}

#[test]
fn a_clock_before_issuance_is_an_anomaly_but_never_degrades_state() {
    let now = licence().issued_at - Duration::days(3);
    let eval = evaluate(&licence(), now);
    assert!(eval.clock_anomaly);
    assert_eq!(
        eval.state,
        LicenceState::Active,
        "an alarm, not a punishment"
    );
}

#[test]
fn one_second_inside_a_boundary_stays_on_the_earlier_side() {
    let now = licence().expires_at - Duration::days(WARNING_DAYS) - Duration::seconds(1);
    assert_eq!(evaluate(&licence(), now).state, LicenceState::Active);
}
