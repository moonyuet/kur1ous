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

#[test]
fn verify_passes_on_compressed_containers_and_inspect_rejects_junk() {
    let pid = std::process::id();
    let look_bytes = std::fs::read(fixture("hero_day.krsz")).expect("read look");
    let compressed_look = kur1ous_index::compress_container(&look_bytes).expect("compress look");
    let comp_path = std::env::temp_dir().join(format!("kur1ous_cli_comp_{pid}.krsz"));
    std::fs::write(&comp_path, &compressed_look).expect("write compressed look");

    let bundle_bytes = std::fs::read(fixture("hero_bundle.krsc")).expect("read bundle");
    let compressed_bundle =
        kur1ous_index::compress_container(&bundle_bytes).expect("compress bundle");
    let bundle_path = std::env::temp_dir().join(format!("kur1ous_cli_comp_bundle_{pid}.krsc"));
    std::fs::write(&bundle_path, &compressed_bundle).expect("write compressed bundle");

    let junk_path = std::env::temp_dir().join(format!("kur1ous_cli_junk_{pid}.txt"));
    std::fs::write(&junk_path, b"not a kur1ous container").expect("write junk");

    for p in [&comp_path, &bundle_path] {
        let out = Command::new(kur1ous_bin())
            .arg("verify")
            .arg(p)
            .output()
            .expect("run verify");
        assert!(
            out.status.success(),
            "verify {} failed: {}",
            p.display(),
            String::from_utf8_lossy(&out.stderr)
        );
    }

    let inspect_junk = Command::new(kur1ous_bin())
        .arg("inspect")
        .arg(&junk_path)
        .output()
        .expect("run inspect");
    assert_eq!(inspect_junk.status.code(), Some(1));

    let _ = std::fs::remove_file(&comp_path);
    let _ = std::fs::remove_file(&bundle_path);
    let _ = std::fs::remove_file(&junk_path);
}

#[test]
fn plan_and_assign_match_case_and_whitespace_consistently() {
    let pid = std::process::id();
    let dir = std::env::temp_dir();

    // Case 1: duplicate exact binding "Skin" should still match slot "skin" (first wins, no false conflict)
    let dup_look = kur1ous_look::Look {
        name: "dup".into(),
        bindings: vec![
            kur1ous_look::MaterialBinding {
                slot: "Skin".into(),
                material_hash: [0x11; 32],
                textures: vec![],
            },
            kur1ous_look::MaterialBinding {
                slot: "Skin".into(),
                material_hash: [0x22; 32],
                textures: vec![],
            },
        ],
    };
    let model = kur1ous_model::Model {
        name: "m".into(),
        geometry: kur1ous_model::PayloadRef {
            hash: [0x33; 32],
            size: 10,
        },
        material_slots: vec![" skin ".into()],
        rig: None,
    };
    let dup_look_path = dir.join(format!("kur1ous_cli_dup_{pid}.krsz"));
    let model_path = dir.join(format!("kur1ous_cli_m_{pid}.krsm"));
    std::fs::write(&dup_look_path, dup_look.encode().expect("encode look")).unwrap();
    std::fs::write(&model_path, model.encode().expect("encode model")).unwrap();

    let out = Command::new(kur1ous_bin())
        .args(["assign"])
        .arg(&dup_look_path)
        .arg(&model_path)
        .arg("--json")
        .output()
        .expect("run assign");
    assert!(out.status.success());
    let assigned: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(assigned[" skin "], serde_json::json!(kur1ous_hash::hex(&[0x11; 32])));

    // Case 2: distinct case variants "Skin" and "skin" match exact without false duplicate_bindings under --strict
    let exact_look = kur1ous_look::Look {
        name: "cases".into(),
        bindings: vec![
            kur1ous_look::MaterialBinding {
                slot: "Skin".into(),
                material_hash: [0x11; 32],
                textures: vec![],
            },
            kur1ous_look::MaterialBinding {
                slot: "skin".into(),
                material_hash: [0x22; 32],
                textures: vec![],
            },
        ],
    };
    let exact_model = kur1ous_model::Model {
        name: "m2".into(),
        geometry: kur1ous_model::PayloadRef {
            hash: [0x33; 32],
            size: 10,
        },
        material_slots: vec!["Skin".into(), "skin".into()],
        rig: None,
    };
    let exact_look_path = dir.join(format!("kur1ous_cli_cases_{pid}.krsz"));
    let exact_model_path = dir.join(format!("kur1ous_cli_m2_{pid}.krsm"));
    std::fs::write(&exact_look_path, exact_look.encode().expect("encode")).unwrap();
    std::fs::write(&exact_model_path, exact_model.encode().expect("encode")).unwrap();

    let strict = Command::new(kur1ous_bin())
        .args(["plan"])
        .arg(&exact_look_path)
        .arg(&exact_model_path)
        .arg("--strict")
        .output()
        .expect("run plan --strict");
    assert!(
        strict.status.success(),
        "strict failed: {}",
        String::from_utf8_lossy(&strict.stdout)
    );

    let _ = std::fs::remove_file(&dup_look_path);
    let _ = std::fs::remove_file(&model_path);
    let _ = std::fs::remove_file(&exact_look_path);
    let _ = std::fs::remove_file(&exact_model_path);
}
