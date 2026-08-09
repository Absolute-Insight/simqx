use chrono::{DateTime, Duration, Utc};

use crate::payload::LicencePayload;

/// S0 §7.1: warnings 60 days out.
pub const WARNING_DAYS: i64 = 60;
/// S0 §7.1: 90 days of full function after expiry.
pub const GRACE_DAYS: i64 = 90;
/// A clock this far before issuance is an anomaly worth alarming on.
const CLOCK_TOLERANCE_HOURS: i64 = 24;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LicenceState {
    Active,
    ExpiryWarning {
        days_left: i64,
    },
    Grace {
        days_left: i64,
    },
    /// Permanent. Data access, export, admin and audit remain; new agent
    /// runs and inference pause. Nothing is ever worse than this.
    ReadOnlyFloor,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Evaluation {
    pub state: LicenceState,
    /// `now` earlier than issuance (beyond tolerance): surface an alert.
    /// Deliberately never worsens the state — an alarm, not a punishment.
    pub clock_anomaly: bool,
}

pub fn evaluate(payload: &LicencePayload, now: DateTime<Utc>) -> Evaluation {
    let clock_anomaly = now + Duration::hours(CLOCK_TOLERANCE_HOURS) < payload.issued_at;

    let warning_opens = payload.expires_at - Duration::days(WARNING_DAYS);
    let floor_arrives = payload.expires_at + Duration::days(GRACE_DAYS);

    let state = if now < warning_opens {
        LicenceState::Active
    } else if now < payload.expires_at {
        LicenceState::ExpiryWarning {
            days_left: (payload.expires_at - now).num_days(),
        }
    } else if now < floor_arrives {
        LicenceState::Grace {
            days_left: (floor_arrives - now).num_days(),
        }
    } else {
        LicenceState::ReadOnlyFloor
    };

    Evaluation {
        state,
        clock_anomaly,
    }
}
