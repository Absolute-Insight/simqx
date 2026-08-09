use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::process::Command;

fn signer() -> Command {
    Command::new(env!("CARGO_BIN_EXE_simqx-sign-update"))
}

/// `simqx-stage-update` lives in the sibling `update` crate, which
/// `CARGO_BIN_EXE_*` cannot name directly (that variable only covers
/// binaries of the package under test). `cargo run` resolves it robustly
/// regardless of what has or hasn't already been built in this session.
fn stager(
    media: &std::path::Path,
    staging: &std::path::Path,
    key_file: &std::path::Path,
) -> std::process::Output {
    Command::new(env!("CARGO"))
        .args([
            "run",
            "--quiet",
            "--package",
            "update",
            "--bin",
            "simqx-stage-update",
            "--",
            "--media",
            media.to_str().unwrap(),
            "--staging",
            staging.to_str().unwrap(),
            "--key-file",
            key_file.to_str().unwrap(),
        ])
        .output()
        .unwrap()
}

fn write_bundle_file(dir: &std::path::Path, name: &str, content: &[u8]) {
    fs::write(dir.join(name), content).unwrap();
}

#[test]
fn keygen_writes_a_0600_key_and_a_0644_pub_with_a_dev_warning_header() {
    let dir = tempfile::tempdir().unwrap();
    let out = dir.path().join("dev-update");

    let keygen = signer()
        .args(["keygen", "--out", out.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        keygen.status.success(),
        "keygen failed: {}",
        String::from_utf8_lossy(&keygen.stderr)
    );

    let key_path = dir.path().join("dev-update.key");
    let pub_path = dir.path().join("dev-update.pub");

    let key_mode = fs::metadata(&key_path).unwrap().permissions().mode() & 0o777;
    assert_eq!(
        key_mode, 0o600,
        "key file should be 0600, got 0o{key_mode:o}"
    );
    let pub_mode = fs::metadata(&pub_path).unwrap().permissions().mode() & 0o777;
    assert_eq!(
        pub_mode, 0o644,
        "pub file should be 0644, got 0o{pub_mode:o}"
    );

    let key_text = fs::read_to_string(&key_path).unwrap();
    let pub_text = fs::read_to_string(&pub_path).unwrap();
    assert!(
        key_text.starts_with("# DEV/TEST ONLY"),
        "key file must begin with a DEV/TEST ONLY header, got: {key_text}"
    );
    assert!(
        pub_text.starts_with("# DEV/TEST ONLY"),
        "pub file must begin with a DEV/TEST ONLY header, got: {pub_text}"
    );
}

#[test]
fn keygen_refuses_to_overwrite_an_existing_key() {
    let dir = tempfile::tempdir().unwrap();
    let out = dir.path().join("dev-update");

    assert!(
        signer()
            .args(["keygen", "--out", out.to_str().unwrap()])
            .output()
            .unwrap()
            .status
            .success()
    );
    let second = signer()
        .args(["keygen", "--out", out.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        !second.status.success(),
        "keygen must not clobber an existing key"
    );
}

#[test]
fn a_signed_bundle_is_accepted_by_the_stager() {
    let keys = tempfile::tempdir().unwrap();
    let out = keys.path().join("signing");
    assert!(
        signer()
            .args(["keygen", "--out", out.to_str().unwrap()])
            .output()
            .unwrap()
            .status
            .success()
    );

    let media = tempfile::tempdir().unwrap();
    write_bundle_file(
        media.path(),
        "store.squashfs",
        b"squash-bytes-for-the-image",
    );
    write_bundle_file(media.path(), "uki.efi", b"uki-bytes-for-boot");

    let manifest_path = media.path().join("manifest.sqxu");
    let sign = signer()
        .args([
            "sign",
            "--key",
            keys.path().join("signing.key").to_str().unwrap(),
            "--version",
            "2027.1.0",
            "--dir",
            media.path().to_str().unwrap(),
            "--out",
            manifest_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        sign.status.success(),
        "sign failed: {}",
        String::from_utf8_lossy(&sign.stderr)
    );
    assert!(manifest_path.exists());

    let staging = tempfile::tempdir().unwrap();
    let stage_output = stager(
        media.path(),
        staging.path(),
        &keys.path().join("signing.pub"),
    );
    assert!(
        stage_output.status.success(),
        "stager failed: {}",
        String::from_utf8_lossy(&stage_output.stderr)
    );
    let shown = String::from_utf8_lossy(&stage_output.stdout);
    assert_eq!(shown.trim(), "2027.1.0");
    assert_eq!(
        fs::read(staging.path().join("store.squashfs")).unwrap(),
        b"squash-bytes-for-the-image"
    );
}

#[test]
fn the_stager_rejects_a_bundle_signed_by_a_different_key() {
    let keys_a = tempfile::tempdir().unwrap();
    let keys_b = tempfile::tempdir().unwrap();
    for keys in [&keys_a, &keys_b] {
        assert!(
            signer()
                .args([
                    "keygen",
                    "--out",
                    keys.path().join("signing").to_str().unwrap()
                ])
                .output()
                .unwrap()
                .status
                .success()
        );
    }

    let media = tempfile::tempdir().unwrap();
    write_bundle_file(media.path(), "store.squashfs", b"payload");
    let manifest_path = media.path().join("manifest.sqxu");
    assert!(
        signer()
            .args([
                "sign",
                "--key",
                keys_a.path().join("signing.key").to_str().unwrap(),
                "--version",
                "2027.1.0",
                "--dir",
                media.path().to_str().unwrap(),
                "--out",
                manifest_path.to_str().unwrap(),
            ])
            .output()
            .unwrap()
            .status
            .success()
    );

    let staging = tempfile::tempdir().unwrap();
    let stage_output = stager(
        media.path(),
        staging.path(),
        &keys_b.path().join("signing.pub"),
    );
    assert!(
        !stage_output.status.success(),
        "a bundle signed by the wrong key must be refused"
    );
}

#[test]
fn issued_at_pins_the_timestamp_making_repeat_signing_byte_identical() {
    let keys = tempfile::tempdir().unwrap();
    assert!(
        signer()
            .args([
                "keygen",
                "--out",
                keys.path().join("signing").to_str().unwrap()
            ])
            .output()
            .unwrap()
            .status
            .success()
    );

    let media = tempfile::tempdir().unwrap();
    write_bundle_file(media.path(), "store.squashfs", b"deterministic-payload");
    // Outputs land outside `--dir` so neither run's manifest becomes part of
    // the bundle the other run scans — each invocation must see the exact
    // same directory contents for the byte-identical claim to mean anything.
    let outputs = tempfile::tempdir().unwrap();

    let manifest_a = outputs.path().join("a.sqxu");
    let manifest_b = outputs.path().join("b.sqxu");
    for out in [&manifest_a, &manifest_b] {
        let sign = signer()
            .args([
                "sign",
                "--key",
                keys.path().join("signing.key").to_str().unwrap(),
                "--version",
                "2027.1.0",
                "--dir",
                media.path().to_str().unwrap(),
                "--out",
                out.to_str().unwrap(),
                "--issued-at",
                "2027-01-01T00:00:00Z",
            ])
            .output()
            .unwrap();
        assert!(
            sign.status.success(),
            "{}",
            String::from_utf8_lossy(&sign.stderr)
        );
    }

    let bytes_a = fs::read(&manifest_a).unwrap();
    let bytes_b = fs::read(&manifest_b).unwrap();
    assert_eq!(
        bytes_a, bytes_b,
        "pinning --issued-at must make signing deterministic"
    );
}

#[test]
fn sign_refuses_an_invalid_version() {
    let keys = tempfile::tempdir().unwrap();
    assert!(
        signer()
            .args([
                "keygen",
                "--out",
                keys.path().join("signing").to_str().unwrap()
            ])
            .output()
            .unwrap()
            .status
            .success()
    );
    let media = tempfile::tempdir().unwrap();
    write_bundle_file(media.path(), "store.squashfs", b"payload");

    let sign = signer()
        .args([
            "sign",
            "--key",
            keys.path().join("signing.key").to_str().unwrap(),
            "--version",
            "2027/1.0",
            "--dir",
            media.path().to_str().unwrap(),
            "--out",
            media.path().join("manifest.sqxu").to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        !sign.status.success(),
        "an invalid version must be refused at sign time"
    );
}
