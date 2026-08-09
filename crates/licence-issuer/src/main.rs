use std::fs;
use std::path::PathBuf;
use std::process::ExitCode;

use chrono::{NaiveDate, TimeZone, Utc};
use clap::{Parser, Subcommand, ValueEnum};
use ed25519_dalek::{SigningKey, VerifyingKey};
use sha2::{Digest, Sha256};
use simqx_licence::envelope::{decode_and_verify, encode};
use simqx_licence::payload::{LicencePayload, Sku, SCHEMA_VERSION};

#[derive(Parser)]
#[command(name = "simqx-licence-issuer", about = "Issue SIMQX appliance licences (off-site tool)")]
struct Cli {
    #[command(subcommand)]
    command: CommandLine,
}

#[derive(Subcommand)]
enum CommandLine {
    /// Generate a signing keypair.
    Keygen {
        #[arg(long)]
        out_dir: PathBuf,
    },
    /// Issue a signed licence file.
    Issue {
        #[arg(long)]
        signing_key: PathBuf,
        #[arg(long)]
        org: String,
        #[arg(long, value_enum)]
        sku: SkuArg,
        #[arg(long)]
        named_users: u32,
        /// SHA-256 hex of a bound TPM EK public key; repeat for a Pair.
        #[arg(long, required = true)]
        tpm: Vec<String>,
        /// Expiry date (UTC midnight), e.g. 2028-06-30.
        #[arg(long)]
        expires: NaiveDate,
        #[arg(long)]
        out: PathBuf,
    },
    /// Verify a licence file against a public key and print its payload.
    Verify {
        #[arg(long)]
        pubkey: PathBuf,
        #[arg(long)]
        file: PathBuf,
    },
}

#[derive(Clone, Copy, ValueEnum)]
enum SkuArg {
    One,
    Pair,
    Rack,
}

impl From<SkuArg> for Sku {
    fn from(value: SkuArg) -> Self {
        match value {
            SkuArg::One => Sku::One,
            SkuArg::Pair => Sku::Pair,
            SkuArg::Rack => Sku::Rack,
        }
    }
}

fn key_id(key: &VerifyingKey) -> String {
    let digest = Sha256::digest(key.to_bytes());
    hex::encode(digest)[..16].to_string()
}

fn read_signing_key(path: &PathBuf) -> Result<SigningKey, String> {
    let text = fs::read_to_string(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let bytes = hex::decode(text.trim()).map_err(|error| format!("bad key hex: {error}"))?;
    let seed: [u8; 32] = bytes.try_into().map_err(|_| "signing key must be 32 bytes".to_string())?;
    Ok(SigningKey::from_bytes(&seed))
}

fn licence_id(now_millis: u64) -> String {
    // UUIDv7 layout: 48-bit unix-ms timestamp, then version/variant, then randomness.
    let mut random = [0u8; 10];
    getrandom::getrandom(&mut random).expect("OS randomness");
    let mut bytes = [0u8; 16];
    bytes[..6].copy_from_slice(&now_millis.to_be_bytes()[2..8]);
    bytes[6] = 0x70 | (random[0] & 0x0F);
    bytes[7] = random[1];
    bytes[8] = 0x80 | (random[2] & 0x3F);
    bytes[9..16].copy_from_slice(&random[3..10]);
    let hexed = hex::encode(bytes);
    format!(
        "{}-{}-{}-{}-{}",
        &hexed[..8], &hexed[8..12], &hexed[12..16], &hexed[16..20], &hexed[20..]
    )
}

fn run() -> Result<(), String> {
    match Cli::parse().command {
        CommandLine::Keygen { out_dir } => {
            let mut seed = [0u8; 32];
            getrandom::getrandom(&mut seed).expect("OS randomness");
            let key = SigningKey::from_bytes(&seed);
            fs::create_dir_all(&out_dir).map_err(|error| error.to_string())?;
            fs::write(out_dir.join("signing.key.hex"), hex::encode(seed)).map_err(|error| error.to_string())?;
            fs::write(
                out_dir.join("signing.pub.hex"),
                hex::encode(key.verifying_key().to_bytes()),
            )
            .map_err(|error| error.to_string())?;
            println!("key id: {}", key_id(&key.verifying_key()));
            Ok(())
        }
        CommandLine::Issue { signing_key, org, sku, named_users, tpm, expires, out } => {
            let key = read_signing_key(&signing_key)?;
            for binding in &tpm {
                if binding.len() != 64 || hex::decode(binding).is_err() {
                    return Err(format!("--tpm must be 64 hex chars, got: {binding}"));
                }
            }
            let now = Utc::now();
            let expiry = Utc
                .from_utc_datetime(&expires.and_hms_opt(0, 0, 0).expect("midnight exists"));
            if expiry <= now {
                return Err("--expires must be in the future".to_string());
            }
            let payload = LicencePayload {
                schema_version: SCHEMA_VERSION,
                licence_id: licence_id(now.timestamp_millis() as u64),
                organisation: org,
                sku: sku.into(),
                named_users,
                issued_at: now,
                expires_at: expiry,
                tpm_bindings: tpm.iter().map(|t| t.to_ascii_lowercase()).collect(),
                issuer_key_id: key_id(&key.verifying_key()),
            };
            fs::write(&out, encode(&payload, &key)).map_err(|error| error.to_string())?;
            println!("issued {} to {}", payload.licence_id, out.display());
            Ok(())
        }
        CommandLine::Verify { pubkey, file } => {
            let text = fs::read_to_string(&pubkey).map_err(|error| error.to_string())?;
            let bytes = hex::decode(text.trim()).map_err(|error| format!("bad pubkey hex: {error}"))?;
            let array: [u8; 32] = bytes.try_into().map_err(|_| "pubkey must be 32 bytes".to_string())?;
            let key = VerifyingKey::from_bytes(&array).map_err(|error| error.to_string())?;
            let contents = fs::read(&file).map_err(|error| error.to_string())?;
            let payload = decode_and_verify(&contents, &key).map_err(|error| format!("{error:?}"))?;
            println!("{}", serde_json::to_string_pretty(&payload).expect("payload serialises"));
            Ok(())
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::FAILURE
        }
    }
}
