use chrono::{DateTime, Utc};

use crate::payload::LicencePayload;
use crate::state::{Evaluation, evaluate};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Valid(Evaluation),
    /// The licence is genuine but names other hardware. The never-brick
    /// guarantee covers lapse, not a licence for a different machine.
    NotForThisAppliance,
}

pub fn decide(
    payload: &LicencePayload,
    local_tpm_sha256_hex: &str,
    now: DateTime<Utc>,
) -> Decision {
    let local = local_tpm_sha256_hex.to_ascii_lowercase();
    let bound = payload
        .tpm_bindings
        .iter()
        .any(|binding| binding.to_ascii_lowercase() == local);
    if !bound {
        return Decision::NotForThisAppliance;
    }
    Decision::Valid(evaluate(payload, now))
}
