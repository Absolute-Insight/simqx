use ed25519_dalek::VerifyingKey;

use crate::decision::{decide, Decision};
use crate::envelope::{decode_and_verify, EnvelopeError};
use crate::payload::LicencePayload;

#[derive(Debug)]
pub enum RenewalError {
    Envelope(EnvelopeError),
    NotForThisAppliance,
    NotAnExtension,
    OrganisationMismatch,
}

/// Validate a candidate renewal file against the licence currently in force.
///
/// On any error the caller keeps `current` — applying a renewal is atomic and
/// a bad file can only be rejected, never leave the appliance worse off.
/// `decide` is reused for the binding check with `current.issued_at` as a
/// time placeholder: only the binding matters here, dates are checked by
/// the extension rule below.
pub fn apply_renewal(
    current: &LicencePayload,
    candidate_file: &[u8],
    key: &VerifyingKey,
    local_tpm_sha256_hex: &str,
) -> Result<LicencePayload, RenewalError> {
    let candidate = decode_and_verify(candidate_file, key).map_err(RenewalError::Envelope)?;

    if matches!(
        decide(&candidate, local_tpm_sha256_hex, current.issued_at),
        Decision::NotForThisAppliance
    ) {
        return Err(RenewalError::NotForThisAppliance);
    }
    if candidate.organisation != current.organisation {
        return Err(RenewalError::OrganisationMismatch);
    }
    if candidate.expires_at <= current.expires_at {
        return Err(RenewalError::NotAnExtension);
    }
    Ok(candidate)
}
