//! Offline licence verification and lifecycle for SIMQX appliances.
//!
//! Everything here is pure: no network, no clock reads, no filesystem.
//! The caller supplies bytes, keys, the local TPM identity, and `now`.

pub mod decision;
pub mod envelope;
pub mod payload;
pub mod renewal;
pub mod state;
