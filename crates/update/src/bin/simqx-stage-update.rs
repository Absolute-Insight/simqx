//! Verify an update bundle's signed manifest and stage it atomically.
//! Thin over `update::stage::stage`: prints the staged version on success,
//! exits 0/1.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::Parser;
use ed25519_dalek::VerifyingKey;
use update::stage::stage;

#[derive(Parser)]
#[command(
    name = "simqx-stage-update",
    about = "Verify a signed SIMQX update bundle and stage it atomically"
)]
struct Cli {
    /// Directory holding manifest.sqxu and the bundle files it names.
    #[arg(long)]
    media: PathBuf,
    /// Directory the verified files are staged into.
    #[arg(long)]
    staging: PathBuf,
    /// Public key file (hex, optionally preceded by `#` comment lines).
    #[arg(long)]
    key_file: PathBuf,
}

fn read_verifying_key(path: &Path) -> Result<VerifyingKey, String> {
    let text = fs::read_to_string(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let hex_line = text
        .lines()
        .map(str::trim)
        .find(|line| !line.is_empty() && !line.starts_with('#'))
        .ok_or_else(|| format!("{}: no key line found", path.display()))?;
    let bytes = hex::decode(hex_line).map_err(|error| format!("bad key hex: {error}"))?;
    let array: [u8; 32] = bytes
        .try_into()
        .map_err(|_| "public key must be 32 bytes".to_string())?;
    VerifyingKey::from_bytes(&array).map_err(|error| error.to_string())
}

fn run() -> Result<String, String> {
    let cli = Cli::parse();
    let key = read_verifying_key(&cli.key_file)?;
    let staged = stage(&cli.media, &cli.staging, &key).map_err(|error| format!("{error:?}"))?;
    Ok(staged.version)
}

fn main() -> ExitCode {
    match run() {
        Ok(version) => {
            println!("{version}");
            ExitCode::SUCCESS
        }
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::FAILURE
        }
    }
}
