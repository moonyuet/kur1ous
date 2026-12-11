use std::path::PathBuf;
use std::process::Command;

fn kur1ous_bin() -> &'static str {
    env!("CARGO_BIN_EXE_kur1ous")
}

fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/fixtures")
        .join(name)
}

#[test]
fn verify_passes_on_valid_containers_and_bundles() {
    for name in [
        "hero.krsm",
        "hero_day.krsz",
        "hero_bundle.krsc",
        "hero_cache.krsf",
        "hero_library.krsl",
    ] {
        let out = Command::new(kur1ous_bin())
            .arg("verify")
            .arg(fixture(name))
            .output()
            .expect("run kur1ous verify");
        assert!(
            out.status.success(),
            "verify {name} failed: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        let stdout = String::from_utf8_lossy(&out.stdout);
        assert!(stdout.contains("ok   "), "stdout: {stdout}");
    }
}

#[test]
fn verify_fails_on_tampered_container() {
    let mut bytes = std::fs::read(fixture("hero.krsm")).expect("read fixture");
    let last = bytes.len() - 1;
    bytes[last] ^= 0xFF;

    let tmp_path = std::env::temp_dir().join(format!(
        "kur1ous_cli_tampered_{}_{}.krsm",
        std::process::id(),
        bytes.len()
    ));
    std::fs::write(&tmp_path, &bytes).expect("write tampered container");

    let out = Command::new(kur1ous_bin())
        .arg("verify")
        .arg(&tmp_path)
        .output()
        .expect("run kur1ous verify");
    let _ = std::fs::remove_file(&tmp_path);

    assert_eq!(out.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(stderr.contains("FAIL"), "stderr: {stderr}");
    assert!(stderr.contains("hash mismatch"), "stderr: {stderr}");
}

#[test]
fn plan_reports_assigned_missing_strict_json_and_layout() {
    let look = fixture("hero_day.krsz");
    let model = fixture("hero.krsm");
    let layout = fixture("hero_set.krsly");

    let out = Command::new(kur1ous_bin())
        .args(["plan"])
        .arg(&look)
        .arg(&model)
        .output()
        .expect("run plan");
    assert!(out.status.success());
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("assigned: skin <-"), "stdout: {stdout}");
    assert!(stdout.contains("assigned: eyes <-"), "stdout: {stdout}");
    assert!(stdout.contains("missing: cloth"), "stdout: {stdout}");

    let strict = Command::new(kur1ous_bin())
        .args(["plan"])
        .arg(&look)
        .arg(&model)
        .arg("--strict")
        .output()
        .expect("run plan --strict");
    assert_eq!(strict.status.code(), Some(1));

    let json_out = Command::new(kur1ous_bin())
        .args(["plan"])
        .arg(&look)
        .arg(&model)
        .arg("--layout")
        .arg(&layout)
        .arg("--json")
        .output()
        .expect("run plan --layout --json");
    assert!(json_out.status.success());
    let parsed: serde_json::Value =
        serde_json::from_slice(&json_out.stdout).expect("valid plan json");
    let m0 = &parsed["models"][0];
    assert!(m0["assigned"]["skin"].is_string());
    assert!(m0["assigned"]["eyes"].is_string());
    assert_eq!(m0["missing"], serde_json::json!(["cloth"]));
    assert!(parsed["layout"].is_object());
}

#[test]
fn assign_prints_mapping_json_and_respects_strict() {
    let look = fixture("hero_day.krsz");
    let model = fixture("hero.krsm");

    let out = Command::new(kur1ous_bin())
        .args(["assign"])
        .arg(&look)
        .arg(&model)
        .output()
        .expect("run assign");
    assert!(out.status.success());
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("skin <- "), "stdout: {stdout}");
    assert!(stdout.contains("eyes <- "), "stdout: {stdout}");

    let json_out = Command::new(kur1ous_bin())
        .args(["assign"])
        .arg(&look)
        .arg(&model)
        .arg("--json")
        .output()
        .expect("run assign --json");
    assert!(json_out.status.success());
    let parsed: serde_json::Value =
        serde_json::from_slice(&json_out.stdout).expect("valid assign json");
    assert!(parsed["skin"].is_string());
    assert!(parsed["eyes"].is_string());
    assert!(parsed.get("cloth").is_none());

    let strict = Command::new(kur1ous_bin())
        .args(["assign"])
        .arg(&look)
        .arg(&model)
        .arg("--strict")
        .output()
        .expect("run assign --strict");
    assert_eq!(strict.status.code(), Some(1));
}
