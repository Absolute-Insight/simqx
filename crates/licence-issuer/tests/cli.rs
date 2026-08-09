use std::process::Command;

fn issuer() -> Command {
    Command::new(env!("CARGO_BIN_EXE_simqx-licence-issuer"))
}

#[test]
fn keygen_issue_verify_round_trip() {
    let dir = tempfile::tempdir().unwrap();
    let dir_path = dir.path().to_str().unwrap();

    let keygen = issuer().args(["keygen", "--out-dir", dir_path]).output().unwrap();
    assert!(keygen.status.success(), "keygen failed: {}", String::from_utf8_lossy(&keygen.stderr));

    let licence_path = dir.path().join("example.sqxl");
    let issue = issuer()
        .args([
            "issue",
            "--signing-key", &format!("{dir_path}/signing.key.hex"),
            "--org", "Example Municipality",
            "--sku", "pair",
            "--named-users", "250",
            "--tpm", &"a".repeat(64),
            "--tpm", &"b".repeat(64),
            "--expires", "2028-06-30",
            "--out", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(issue.status.success(), "issue failed: {}", String::from_utf8_lossy(&issue.stderr));

    let verify = issuer()
        .args([
            "verify",
            "--pubkey", &format!("{dir_path}/signing.pub.hex"),
            "--file", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(verify.status.success());
    let shown = String::from_utf8_lossy(&verify.stdout);
    assert!(shown.contains("Example Municipality"));
    assert!(shown.contains("Pair"));
}

#[test]
fn verify_refuses_a_licence_signed_by_another_key() {
    let dir = tempfile::tempdir().unwrap();
    let dir_path = dir.path().to_str().unwrap();
    let other = tempfile::tempdir().unwrap();
    let other_path = other.path().to_str().unwrap();

    for path in [dir_path, other_path] {
        assert!(issuer().args(["keygen", "--out-dir", path]).output().unwrap().status.success());
    }

    let licence_path = dir.path().join("forged.sqxl");
    assert!(issuer()
        .args([
            "issue",
            "--signing-key", &format!("{other_path}/signing.key.hex"),
            "--org", "Example Municipality",
            "--sku", "one",
            "--named-users", "100",
            "--tpm", &"a".repeat(64),
            "--expires", "2028-06-30",
            "--out", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap()
        .status
        .success());

    let verify = issuer()
        .args([
            "verify",
            "--pubkey", &format!("{dir_path}/signing.pub.hex"),
            "--file", licence_path.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(!verify.status.success(), "a foreign signature must fail verification");
}
