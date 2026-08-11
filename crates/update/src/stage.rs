//! Atomic, verifying stager for a `SQXU1` update bundle.
//!
//! The order of operations here is the security property: the manifest's
//! Ed25519 signature is checked before a single byte of its JSON is parsed;
//! structural validation (charset rules, non-empty file list) happens before
//! any file I/O; and every bundle file is copied and fully verified into a
//! hidden `.incoming-<version>` directory before anything is renamed into
//! the staging directory proper. A failure at any point removes the
//! incoming directory, so the staging directory never shows a partial or
//! unverified update.

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};

use ed25519_dalek::VerifyingKey;
use envelope::EnvelopeError;
use sha2::{Digest, Sha256};

use crate::manifest::{
    BundleFile, SCHEMA_VERSION, UPDATE_MAGIC, UpdateManifest, valid_file_name, valid_version,
};

const MANIFEST_FILE_NAME: &str = "manifest.sqxu";
const COPY_BUFFER_LEN: usize = 64 * 1024;

#[derive(Debug)]
pub enum StageError {
    Io(io::Error),
    Envelope(EnvelopeError),
    BadVersion(String),
    EmptyManifest,
    BadFileName(String),
    FileMismatch {
        name: String,
    },
    /// The manifest names a symlink, directory, FIFO, socket or device
    /// instead of a regular file. Media is attacker-controlled content; a
    /// symlink here could point the (privileged) stager at an arbitrary
    /// readable path, and a FIFO could block the process forever.
    NotARegularFile {
        name: String,
    },
    /// Something already occupies a manifest name in `staging`. Refused
    /// before any file is moved, so a colliding name never leaves a partial
    /// promote behind.
    StagingCollision {
        name: String,
    },
}

impl From<io::Error> for StageError {
    fn from(error: io::Error) -> Self {
        StageError::Io(error)
    }
}

impl From<EnvelopeError> for StageError {
    fn from(error: EnvelopeError) -> Self {
        StageError::Envelope(error)
    }
}

#[derive(Debug, Clone)]
pub struct StagedUpdate {
    pub version: String,
    pub files: Vec<PathBuf>,
}

pub fn stage(media: &Path, staging: &Path, key: &VerifyingKey) -> Result<StagedUpdate, StageError> {
    // 1. Signature first, before trusting a single byte of the manifest — but
    // first, reject anything that isn't a plain file *before* opening it.
    // `symlink_metadata` — unlike `metadata`/`File::open` — never follows the
    // final path component, so a symlink planted on media (a confused-deputy
    // read: point it at any path this privileged process can read) or a FIFO
    // (blocks the process forever) or a device node (unbounded read) is
    // caught here instead of being opened. Same TOCTOU residue as the
    // per-file check in `copy_and_verify` below: a check-then-open against a
    // read-only mount supplied by the caller (S0 §7.3), so nothing can
    // rewrite what this path names between the two syscalls.
    let manifest_path = media.join(MANIFEST_FILE_NAME);
    let file_type = fs::symlink_metadata(&manifest_path)?.file_type();
    if !file_type.is_file() {
        return Err(StageError::NotARegularFile {
            name: MANIFEST_FILE_NAME.to_string(),
        });
    }
    let raw = fs::read(&manifest_path)?;
    let manifest: UpdateManifest =
        envelope::decode_and_verify(UPDATE_MAGIC, &raw, key, SCHEMA_VERSION)?;

    // 2. Structural validation before any file I/O.
    if !valid_version(&manifest.version) {
        return Err(StageError::BadVersion(manifest.version));
    }
    if manifest.files.is_empty() {
        return Err(StageError::EmptyManifest);
    }
    for f in &manifest.files {
        if !valid_file_name(&f.name) {
            return Err(StageError::BadFileName(f.name.clone()));
        }
    }

    // 3. Copy everything into a hidden incoming dir, verifying size + SHA-256
    //    as we stream. A mismatch anywhere aborts with the incoming dir
    //    removed — the staging dir proper never sees a partial or
    //    unverified update.
    let incoming = staging.join(format!(".incoming-{}", manifest.version));
    if let Err(error) = copy_and_verify(media, &incoming, &manifest) {
        let _ = fs::remove_dir_all(&incoming);
        return Err(error);
    }

    // 4. Only after every file verified: rename each incoming file into
    //    <staging>/, fsync the staging dir, remove the incoming dir.
    if let Err(error) = promote(staging, &incoming, &manifest) {
        let _ = fs::remove_dir_all(&incoming);
        return Err(error);
    }

    let files = manifest
        .files
        .iter()
        .map(|f| staging.join(&f.name))
        .collect();
    Ok(StagedUpdate {
        version: manifest.version,
        files,
    })
}

fn copy_and_verify(
    media: &Path,
    incoming: &Path,
    manifest: &UpdateManifest,
) -> Result<(), StageError> {
    fs::create_dir_all(incoming)?;
    for f in &manifest.files {
        let source_path = media.join(&f.name);
        // Reject anything that isn't a plain file *before* opening it.
        // `symlink_metadata` — unlike `metadata`/`File::open` — never follows
        // the final path component, so a symlink planted on media (a
        // confused-deputy read: point it at any path this privileged process
        // can read) or a FIFO (blocks the process forever) is caught here
        // instead of being opened.
        //
        // This is a check-then-open, not a single atomic operation, so it
        // has TOCTOU residue in principle: the metadata check and the open
        // below are two syscalls, and something could change what
        // `source_path` names in between. That residue requires an attacker
        // able to mutate the contents of `media` while `stage()` is running;
        // `media` is a read-only mount supplied by the caller (S0 §7.3), so
        // nothing this process — or anything else — can write to it during
        // the call. If that assumption ever stops holding, this check stops
        // being sufficient.
        let file_type = fs::symlink_metadata(&source_path)
            .map_err(|_| StageError::FileMismatch {
                name: f.name.clone(),
            })?
            .file_type();
        if !file_type.is_file() {
            return Err(StageError::NotARegularFile {
                name: f.name.clone(),
            });
        }
        let mut source = File::open(&source_path).map_err(|_| StageError::FileMismatch {
            name: f.name.clone(),
        })?;
        let mut dest = File::create(incoming.join(&f.name))?;

        let mut hasher = Sha256::new();
        let mut total: u64 = 0;
        let mut buffer = [0u8; COPY_BUFFER_LEN];
        loop {
            let read = source.read(&mut buffer)?;
            if read == 0 {
                break;
            }
            let chunk = &buffer[..read];
            hasher.update(chunk);
            dest.write_all(chunk)?;
            total += read as u64;
            if total > f.size {
                return Err(StageError::FileMismatch {
                    name: f.name.clone(),
                });
            }
        }
        dest.sync_all()?;

        if total != f.size {
            return Err(StageError::FileMismatch {
                name: f.name.clone(),
            });
        }
        let digest_hex = hex::encode(hasher.finalize());
        if !digest_hex.eq_ignore_ascii_case(&f.sha256_hex) {
            return Err(StageError::FileMismatch {
                name: f.name.clone(),
            });
        }
    }
    Ok(())
}

fn promote(staging: &Path, incoming: &Path, manifest: &UpdateManifest) -> Result<(), StageError> {
    fs::create_dir_all(staging)?;

    // Phase 1: refuse to promote at all if any manifest name is already
    // occupied in staging — checked for every file before any rename, so a
    // collision can never leave some files promoted and others not.
    for f in &manifest.files {
        if staging.join(&f.name).symlink_metadata().is_ok() {
            return Err(StageError::StagingCollision {
                name: f.name.clone(),
            });
        }
    }

    // Phase 2: rename every file. If one fails partway (e.g. a cross-device
    // staging dir, or something racing us despite the read-only-media
    // assumption above), roll back the ones already moved so staging is
    // restored to exactly its pre-call state rather than left holding a
    // partial update.
    let mut promoted: Vec<&BundleFile> = Vec::with_capacity(manifest.files.len());
    for f in &manifest.files {
        match fs::rename(incoming.join(&f.name), staging.join(&f.name)) {
            Ok(()) => promoted.push(f),
            Err(error) => {
                for done in promoted.into_iter().rev() {
                    let _ = fs::rename(staging.join(&done.name), incoming.join(&done.name));
                }
                return Err(StageError::Io(error));
            }
        }
    }

    File::open(staging)?.sync_all()?;
    fs::remove_dir_all(incoming)?;
    Ok(())
}
