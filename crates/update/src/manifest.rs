//! The `SQXU1` update manifest: what an update bundle claims to contain, and
//! the two charset rules (S0 §7.3) that keep a version string and a bundle
//! file name from ever being interpreted as a path.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

pub const UPDATE_MAGIC: &[u8; 5] = b"SQXU1";
pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpdateManifest {
    pub schema_version: u32,
    pub version: String,
    pub issued_at: DateTime<Utc>,
    pub files: Vec<BundleFile>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleFile {
    pub name: String,
    pub sha256_hex: String,
    pub size: u64,
}

/// The `sysupdate` `@v` charset: ASCII alphanumerics, `.` and `_`.
pub fn valid_version(v: &str) -> bool {
    !v.is_empty()
        && v.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'_')
}

/// No `/`, no bare `.` or `..` — a name that can never mean "elsewhere".
pub fn valid_file_name(n: &str) -> bool {
    !n.is_empty()
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'+' | b'-'))
        && n != "."
        && n != ".."
}
