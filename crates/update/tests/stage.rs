use std::fs;
use std::path::Path;

use chrono::Utc;
use ed25519_dalek::SigningKey;
use envelope::EnvelopeError;
use sha2::{Digest, Sha256};
use update::manifest::{BundleFile, SCHEMA_VERSION, UPDATE_MAGIC, UpdateManifest};
use update::stage::{StageError, stage};

fn key() -> SigningKey {
    SigningKey::from_bytes(&[11u8; 32])
}

fn other_key() -> SigningKey {
    SigningKey::from_bytes(&[22u8; 32])
}

fn sha256_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

/// Write `files` (name, content) onto `media`, plus a validly signed manifest
/// naming them all with their true size and hash.
fn write_media(media: &Path, version: &str, files: &[(&str, &[u8])], key: &SigningKey) {
    let mut bundle_files = Vec::new();
    for (name, content) in files {
        fs::write(media.join(name), content).unwrap();
        bundle_files.push(BundleFile {
            name: (*name).to_string(),
            sha256_hex: sha256_hex(content),
            size: content.len() as u64,
        });
    }
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: version.to_string(),
        issued_at: Utc::now(),
        files: bundle_files,
    };
    let raw = envelope::encode(UPDATE_MAGIC, &manifest, key);
    fs::write(media.join("manifest.sqxu"), raw).unwrap();
}

fn write_manifest_only(media: &Path, manifest: &UpdateManifest, key: &SigningKey) {
    let raw = envelope::encode(UPDATE_MAGIC, manifest, key);
    fs::write(media.join("manifest.sqxu"), raw).unwrap();
}

#[test]
fn the_happy_path_stages_every_file() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    write_media(
        media.path(),
        "2027.1.0",
        &[
            ("store.squashfs", b"squash-bytes"),
            ("uki.efi", b"uki-bytes"),
        ],
        &key(),
    );

    let staged = stage(media.path(), staging.path(), &key().verifying_key()).unwrap();
    assert_eq!(staged.version, "2027.1.0");
    assert_eq!(staged.files.len(), 2);
    assert_eq!(
        fs::read(staging.path().join("store.squashfs")).unwrap(),
        b"squash-bytes"
    );
    assert_eq!(
        fs::read(staging.path().join("uki.efi")).unwrap(),
        b"uki-bytes"
    );
    // The incoming staging area never survives a successful run.
    assert!(!staging.path().join(".incoming-2027.1.0").exists());
}

#[test]
fn a_missing_manifest_file_is_an_io_error() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::Io(_))));
}

#[test]
fn a_tampered_manifest_byte_is_refused_before_any_file_is_touched() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    write_media(
        media.path(),
        "2027.1.0",
        &[("store.squashfs", b"squash-bytes")],
        &key(),
    );

    let mut raw = fs::read(media.path().join("manifest.sqxu")).unwrap();
    let target = raw.len() / 2;
    raw[target] ^= 0x01;
    fs::write(media.path().join("manifest.sqxu"), &raw).unwrap();

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::Envelope(_))));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_wrong_key_surfaces_as_envelope_bad_signature() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    write_media(
        media.path(),
        "2027.1.0",
        &[("store.squashfs", b"squash-bytes")],
        &key(),
    );

    let result = stage(media.path(), staging.path(), &other_key().verifying_key());
    assert!(matches!(
        result,
        Err(StageError::Envelope(EnvelopeError::BadSignature))
    ));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_bad_version_is_rejected() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    write_media(
        media.path(),
        "2027/1.0",
        &[("store.squashfs", b"squash-bytes")],
        &key(),
    );

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::BadVersion(v)) if v == "2027/1.0"));
}

#[test]
fn an_empty_manifest_is_rejected() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::EmptyManifest)));
}

#[test]
fn a_path_traversal_file_name_is_rejected_before_any_io() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "../../etc/shadow".into(),
            sha256_hex: "a".repeat(64),
            size: 4,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());
    // Deliberately do NOT create ../../etc/shadow relative to media: if the
    // implementation tried any I/O on this name before validating it, the
    // test process itself would be reaching outside the tempdir.

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::BadFileName(n)) if n == "../../etc/shadow"));
    // No incoming directory was ever created: validation happened before I/O.
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_bare_slash_file_name_is_rejected() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "boot/x".into(),
            sha256_hex: "a".repeat(64),
            size: 4,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::BadFileName(n)) if n == "boot/x"));
}

#[test]
fn a_missing_bundle_file_is_a_file_mismatch() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: "a".repeat(64),
            size: 4,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());
    // store.squashfs deliberately does not exist on media.

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::FileMismatch { name }) if name == "store.squashfs"));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_wrong_size_is_a_file_mismatch() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let content = b"actual content, 19b";
    fs::write(media.path().join("store.squashfs"), content).unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: sha256_hex(content),
            size: content.len() as u64 + 1, // wrong on purpose
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::FileMismatch { name }) if name == "store.squashfs"));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_wrong_hash_is_a_file_mismatch() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let content = b"actual content";
    fs::write(media.path().join("store.squashfs"), content).unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: "f".repeat(64), // wrong on purpose
            size: content.len() as u64,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::FileMismatch { name }) if name == "store.squashfs"));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_truncated_bundle_file_on_media_is_a_file_mismatch() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let full_content = b"this is the full intended content";
    let truncated = &full_content[..10];
    // Manifest promises the full file's size and hash...
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: sha256_hex(full_content),
            size: full_content.len() as u64,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());
    // ...but the file that actually landed on media is truncated.
    fs::write(media.path().join("store.squashfs"), truncated).unwrap();

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::FileMismatch { name }) if name == "store.squashfs"));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_hash_failure_on_the_second_file_leaves_zero_files_staged() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let good = b"good file content";
    let bad = b"bad file content";
    fs::write(media.path().join("first.bin"), good).unwrap();
    fs::write(media.path().join("second.bin"), bad).unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![
            BundleFile {
                name: "first.bin".into(),
                sha256_hex: sha256_hex(good),
                size: good.len() as u64,
            },
            BundleFile {
                name: "second.bin".into(),
                sha256_hex: "0".repeat(64), // wrong on purpose
                size: bad.len() as u64,
            },
        ],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::FileMismatch { name }) if name == "second.bin"));
    // The first file verified fine, but atomicity means it must not be
    // visible either: nothing is staged unless everything verifies.
    assert!(dir_is_empty(staging.path()));
    assert!(!staging.path().join(".incoming-2027.1.0").exists());
}

#[test]
fn a_symlinked_source_file_is_rejected_before_any_bytes_land_in_staging() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let secret = tempfile::tempdir().unwrap();
    let secret_content = b"attacker wants this read, not shipped as an update";
    fs::write(secret.path().join("target"), secret_content).unwrap();

    // The symlink's target matches the manifest's declared size and hash
    // exactly, so a pass here would prove the rejection is about file
    // *type*, not content — this is a confused-deputy read, not a hash
    // mismatch, and must be caught before the file is ever opened.
    std::os::unix::fs::symlink(
        secret.path().join("target"),
        media.path().join("store.squashfs"),
    )
    .unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![BundleFile {
            name: "store.squashfs".into(),
            sha256_hex: sha256_hex(secret_content),
            size: secret_content.len() as u64,
        }],
    };
    write_manifest_only(media.path(), &manifest, &key());

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(
        matches!(result, Err(StageError::NotARegularFile { name }) if name == "store.squashfs")
    );
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_symlinked_manifest_file_is_rejected_before_any_bytes_land_in_staging() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let secret = tempfile::tempdir().unwrap();

    // Build a completely valid bundle first — a real manifest, validly signed,
    // naming a file that's actually present with the right size and hash.
    write_media(
        media.path(),
        "2027.1.0",
        &[("store.squashfs", b"squash-bytes")],
        &key(),
    );

    // Move those genuine, validly-signed envelope bytes to a target outside
    // media, then replace media/manifest.sqxu with a symlink to them. The
    // target is byte-for-byte what a legitimate manifest.sqxu would contain,
    // so a pass here would prove the rejection is about file *type*, not
    // content validity — this is a confused-deputy read (or, on a FIFO,
    // a hang), and must be caught before the manifest is ever opened.
    let raw = fs::read(media.path().join("manifest.sqxu")).unwrap();
    fs::write(secret.path().join("target"), &raw).unwrap();
    fs::remove_file(media.path().join("manifest.sqxu")).unwrap();
    std::os::unix::fs::symlink(
        secret.path().join("target"),
        media.path().join("manifest.sqxu"),
    )
    .unwrap();

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::NotARegularFile { name }) if name == "manifest.sqxu"));
    assert!(dir_is_empty(staging.path()));
}

#[test]
fn a_staging_collision_aborts_before_any_rename_and_promotes_nothing() {
    let media = tempfile::tempdir().unwrap();
    let staging = tempfile::tempdir().unwrap();
    let first = b"first file content";
    let second = b"second file content";
    fs::write(media.path().join("first.bin"), first).unwrap();
    fs::write(media.path().join("second.bin"), second).unwrap();
    let manifest = UpdateManifest {
        schema_version: SCHEMA_VERSION,
        version: "2027.1.0".into(),
        issued_at: Utc::now(),
        files: vec![
            BundleFile {
                name: "first.bin".into(),
                sha256_hex: sha256_hex(first),
                size: first.len() as u64,
            },
            BundleFile {
                name: "second.bin".into(),
                sha256_hex: sha256_hex(second),
                size: second.len() as u64,
            },
        ],
    };
    write_manifest_only(media.path(), &manifest, &key());

    // Something already occupies where the second file would land — a
    // directory, so it's unambiguous that nothing was promoted onto it.
    fs::create_dir(staging.path().join("second.bin")).unwrap();

    let result = stage(media.path(), staging.path(), &key().verifying_key());
    assert!(matches!(result, Err(StageError::StagingCollision { name }) if name == "second.bin"));
    // The pre-existing directory is untouched (this test doesn't claim
    // staging is empty, only that nothing from the manifest was promoted):
    // no manifest-named regular file exists anywhere in staging, and the
    // collision site is still the directory that was there before.
    assert!(staging.path().join("second.bin").is_dir());
    assert!(!staging.path().join("first.bin").exists());
}

fn dir_is_empty(dir: &Path) -> bool {
    fs::read_dir(dir).unwrap().next().is_none()
}
