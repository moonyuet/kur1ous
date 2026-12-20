//! `kur1ous` — command-line tool for the `.krs*` format family.

use std::collections::{BTreeMap, BTreeSet};
use std::process::ExitCode;

use kur1ous_index::{Index, RecordKind};
use kur1ous_layout::Layout;
use kur1ous_look::{Look, MaterialBinding};
use kur1ous_model::Model;
use serde::Serialize;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        eprintln!("usage: kur1ous <hash|inspect|diff|verify|plan|assign> ...");
        return ExitCode::from(2);
    }

    match args[1].as_str() {
        "hash" => cmd_hash(&args[2..]),
        "inspect" => cmd_inspect(&args[2..]),
        "diff" => cmd_diff(&args[2..]),
        "verify" => cmd_verify(&args[2..]),
        "plan" => cmd_plan(&args[2..]),
        "assign" => cmd_assign(&args[2..]),
        other => {
            eprintln!("unknown command: {other}");
            ExitCode::from(2)
        }
    }
}

fn cmd_hash(args: &[String]) -> ExitCode {
    if args.is_empty() {
        eprintln!("hash: missing file");
        return ExitCode::from(2);
    }
    match std::fs::read(&args[0]) {
        Ok(data) => {
            println!("{}  {}", kur1ous_hash::sha256_hex(&data), args[0]);
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("hash: {e}");
            ExitCode::from(1)
        }
    }
}

fn cmd_inspect(args: &[String]) -> ExitCode {
    if args.is_empty() {
        eprintln!("inspect: missing file");
        return ExitCode::from(2);
    }
    match kur1ous_index::MappedFile::open(&args[0]) {
        Ok(mapped) => {
            let index = mapped.index();
            let Some(header) = index.header_copy() else {
                eprintln!("inspect: {}: not a valid kur1ous container", args[0]);
                return ExitCode::from(1);
            };
            let magic = String::from_utf8_lossy(&header.magic);
            println!(
                "magic={magic} version={} records={}",
                header.version, header.record_count
            );
            for i in 0..header.record_count as usize {
                let Some(record) = index.record(i) else {
                    eprintln!("inspect: {}: missing or invalid record {i}", args[0]);
                    return ExitCode::from(1);
                };
                println!(
                    "[{i}] kind={:?} offset={} size={} hash={}",
                    record.kind(),
                    record.offset,
                    record.size,
                    kur1ous_hash::hex(&record.hash)
                );
            }
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("inspect: {e}");
            ExitCode::from(1)
        }
    }
}

fn cmd_diff(args: &[String]) -> ExitCode {
    if args.len() < 2 {
        eprintln!("diff: expected two files");
        return ExitCode::from(2);
    }
    let a = match std::fs::read_to_string(&args[0]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("diff: {e}");
            return ExitCode::from(1);
        }
    };
    let b = match std::fs::read_to_string(&args[1]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("diff: {e}");
            return ExitCode::from(1);
        }
    };

    let edits = match kur1ous_diff::try_diff_lines(&a, &b) {
        Ok(edits) => edits,
        Err(error) => {
            eprintln!("diff: {error}");
            return ExitCode::from(1);
        }
    };
    for edit in edits {
        match edit {
            kur1ous_diff::Edit::Equal(line) => println!("  {line}"),
            kur1ous_diff::Edit::Insert(line) => println!("+ {line}"),
            kur1ous_diff::Edit::Delete(line) => println!("- {line}"),
        }
    }
    ExitCode::SUCCESS
}

fn verify_bytes(bytes: &[u8]) -> Result<usize, String> {
    let index = Index::from_bytes(bytes);
    let header = index
        .header_copy()
        .ok_or_else(|| "invalid container header".to_string())?;
    let count = header.record_count as usize;
    let mut first_kind = None;

    for i in 0..count {
        let record = index
            .record(i)
            .ok_or_else(|| format!("missing or invalid record {i}"))?;
        if i == 0 {
            first_kind = Some(record.kind());
        }
        let payload = index.payload_uncompressed(&record).ok_or_else(|| {
            format!(
                "record {i} ({:?}) payload out of range, corrupted, or uses unsupported flags ({:#x})",
                record.kind(),
                record.flags
            )
        })?;
        let found = kur1ous_hash::sha256(&payload);
        if found != record.hash {
            return Err(format!(
                "record {i} ({:?}) hash mismatch: expected {}, found {}",
                record.kind(),
                kur1ous_hash::hex(&record.hash),
                kur1ous_hash::hex(&found),
            ));
        }
    }

    if count > 1 {
        match first_kind {
            Some(RecordKind::Combo) => {
                kur1ous_combo::unpack(bytes).map_err(|e| format!("combo bundle: {e}"))?;
            }
            Some(RecordKind::Cache) => {
                kur1ous_cache::Cache::unpack(bytes).map_err(|e| format!("cache bundle: {e}"))?;
            }
            Some(RecordKind::Library) => {
                kur1ous_library::Library::unpack(bytes)
                    .map_err(|e| format!("library bundle: {e}"))?;
            }
            _ => {}
        }
    }

    Ok(count)
}

fn cmd_verify(args: &[String]) -> ExitCode {
    if args.is_empty() {
        eprintln!("verify: missing file");
        return ExitCode::from(2);
    }

    let mut failed = false;
    for path in args {
        match std::fs::read(path)
            .map_err(|e| e.to_string())
            .and_then(|bytes| verify_bytes(&bytes))
        {
            Ok(records) => println!("ok   {path} ({records} records)"),
            Err(err) => {
                eprintln!("FAIL {path}: {err}");
                failed = true;
            }
        }
    }

    if failed {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}

#[derive(Serialize)]
struct ModelMatchReport {
    model: String,
    assigned: BTreeMap<String, String>,
    missing: Vec<String>,
    conflicts: BTreeMap<String, Vec<String>>,
    duplicate_bindings: BTreeMap<String, usize>,
}

#[derive(Serialize)]
struct PlanReport {
    look: String,
    case_sensitive: bool,
    models: Vec<ModelMatchReport>,
    unused_bindings: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    layout: Option<LayoutReport>,
}

#[derive(Serialize)]
struct LayoutReport {
    name: String,
    placed_models: Vec<String>,
    missing_models: Vec<String>,
}

struct SlotMatchOutcome {
    report: ModelMatchReport,
    used_indices: Vec<usize>,
}

fn fold_slot(slot: &str) -> String {
    slot.trim().to_lowercase()
}

fn find_duplicate_bindings(bindings: &[MaterialBinding]) -> BTreeMap<String, usize> {
    let mut counts: BTreeMap<String, usize> = BTreeMap::new();
    for binding in bindings {
        *counts.entry(binding.slot.clone()).or_insert(0) += 1;
    }
    counts.into_iter().filter(|(_, count)| *count > 1).collect()
}

fn match_look_to_model(look: &Look, model: &Model, case_sensitive: bool) -> SlotMatchOutcome {
    let mut exact: BTreeMap<&str, Vec<usize>> = BTreeMap::new();
    let mut folded: BTreeMap<String, Vec<usize>> = BTreeMap::new();
    for (idx, binding) in look.bindings.iter().enumerate() {
        let entries = exact.entry(binding.slot.as_str()).or_default();
        let is_first = entries.is_empty();
        entries.push(idx);
        if !case_sensitive && is_first {
            folded
                .entry(fold_slot(&binding.slot))
                .or_default()
                .push(idx);
        }
    }

    let duplicate_bindings = find_duplicate_bindings(&look.bindings);
    let mut assigned = BTreeMap::new();
    let mut missing = Vec::new();
    let mut conflicts = BTreeMap::new();
    let mut used_indices = Vec::new();

    for slot in &model.material_slots {
        if let Some(indices) = exact.get(slot.as_str()) {
            let idx = indices[0];
            assigned.insert(
                slot.clone(),
                kur1ous_hash::hex(&look.bindings[idx].material_hash),
            );
            used_indices.push(idx);
            continue;
        }
        if !case_sensitive {
            if let Some(indices) = folded.get(&fold_slot(slot)) {
                if indices.len() == 1 {
                    let idx = indices[0];
                    assigned.insert(
                        slot.clone(),
                        kur1ous_hash::hex(&look.bindings[idx].material_hash),
                    );
                    used_indices.push(idx);
                } else {
                    let candidates = indices
                        .iter()
                        .map(|&idx| look.bindings[idx].slot.clone())
                        .collect();
                    conflicts.insert(slot.clone(), candidates);
                }
                continue;
            }
        }
        missing.push(slot.clone());
    }

    SlotMatchOutcome {
        report: ModelMatchReport {
            model: model.name.clone(),
            assigned,
            missing,
            conflicts,
            duplicate_bindings,
        },
        used_indices,
    }
}

fn load_look(path: &str) -> Result<Look, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{path}: {e}"))?;
    Look::decode(&bytes).map_err(|e| format!("{path}: {e}"))
}

fn load_model(path: &str) -> Result<Model, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{path}: {e}"))?;
    Model::decode(&bytes).map_err(|e| format!("{path}: {e}"))
}

fn load_layout(path: &str) -> Result<Layout, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{path}: {e}"))?;
    Layout::decode(&bytes).map_err(|e| format!("{path}: {e}"))
}

struct CommonFlags {
    case_sensitive: bool,
    strict: bool,
    json: bool,
    layout: Option<String>,
    positionals: Vec<String>,
}

fn parse_match_flags(args: &[String], allow_layout: bool) -> Result<CommonFlags, String> {
    let mut flags = CommonFlags {
        case_sensitive: false,
        strict: false,
        json: false,
        layout: None,
        positionals: Vec::new(),
    };
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--case-sensitive" => flags.case_sensitive = true,
            "--strict" => flags.strict = true,
            "--json" => flags.json = true,
            "--layout" if allow_layout => {
                i += 1;
                let value = args
                    .get(i)
                    .ok_or_else(|| "missing value after --layout".to_string())?;
                flags.layout = Some(value.clone());
            }
            flag if flag.starts_with('-') => return Err(format!("unknown flag: {flag}")),
            pos => flags.positionals.push(pos.to_string()),
        }
        i += 1;
    }
    Ok(flags)
}

fn is_model_incomplete(report: &ModelMatchReport) -> bool {
    !report.missing.is_empty()
        || !report.conflicts.is_empty()
        || !report.duplicate_bindings.is_empty()
}

fn cmd_plan(args: &[String]) -> ExitCode {
    let parsed = match parse_match_flags(args, true) {
        Ok(flags) => flags,
        Err(err) => {
            eprintln!("plan: {err}");
            return ExitCode::from(2);
        }
    };
    if parsed.positionals.len() < 2 {
        eprintln!("usage: kur1ous plan <look.krsz> <model.krsm>... [--layout <set.krsly>] [--case-sensitive] [--strict] [--json]");
        return ExitCode::from(2);
    }

    let look = match load_look(&parsed.positionals[0]) {
        Ok(look) => look,
        Err(err) => {
            eprintln!("plan: {err}");
            return ExitCode::from(1);
        }
    };
    let mut models = Vec::new();
    for path in &parsed.positionals[1..] {
        match load_model(path) {
            Ok(model) => models.push(model),
            Err(err) => {
                eprintln!("plan: {err}");
                return ExitCode::from(1);
            }
        }
    }

    let layout = match &parsed.layout {
        Some(path) => match load_layout(path) {
            Ok(layout) => Some(layout),
            Err(err) => {
                eprintln!("plan: {err}");
                return ExitCode::from(1);
            }
        },
        None => None,
    };

    let mut used = BTreeSet::new();
    let mut model_reports = Vec::with_capacity(models.len());
    for model in &models {
        let outcome = match_look_to_model(&look, model, parsed.case_sensitive);
        used.extend(outcome.used_indices);
        model_reports.push(outcome.report);
    }
    let unused_bindings: Vec<String> = look
        .bindings
        .iter()
        .enumerate()
        .filter(|(idx, _)| !used.contains(idx))
        .map(|(_, binding)| binding.slot.clone())
        .collect();

    let layout_report = layout.map(|l| {
        let known_models: BTreeSet<&str> = models.iter().map(|m| m.name.as_str()).collect();
        let mut placed_models = Vec::new();
        let mut missing_models = Vec::new();
        for node in &l.nodes {
            if let Some(model_name) = &node.model {
                if known_models.contains(model_name.as_str()) {
                    placed_models.push(model_name.clone());
                } else {
                    missing_models.push(model_name.clone());
                }
            }
        }
        LayoutReport {
            name: l.name,
            placed_models,
            missing_models,
        }
    });

    let incomplete = model_reports.iter().any(is_model_incomplete)
        || layout_report
            .as_ref()
            .is_some_and(|l| !l.missing_models.is_empty());

    let report = PlanReport {
        look: look.name,
        case_sensitive: parsed.case_sensitive,
        models: model_reports,
        unused_bindings,
        layout: layout_report,
    };

    if parsed.json {
        println!(
            "{}",
            serde_json::to_string_pretty(&report).expect("plan serialization cannot fail")
        );
    } else {
        println!("Look: {}", report.look);
        for m in &report.models {
            println!("Model: {}", m.model);
            for (slot, hash) in &m.assigned {
                println!("  assigned: {slot} <- {hash}");
            }
            if !m.missing.is_empty() {
                println!("  missing: {}", m.missing.join(", "));
            }
            for (slot, candidates) in &m.conflicts {
                println!("  conflict: {slot} -> {}", candidates.join(", "));
            }
            for (slot, count) in &m.duplicate_bindings {
                println!("  duplicate binding: {slot} ({count}x)");
            }
        }
        if !report.unused_bindings.is_empty() {
            println!("Unused bindings: {}", report.unused_bindings.join(", "));
        }
        if let Some(l) = &report.layout {
            println!("Layout: {}", l.name);
            if !l.placed_models.is_empty() {
                println!("  placed models: {}", l.placed_models.join(", "));
            }
            if !l.missing_models.is_empty() {
                println!("  missing models: {}", l.missing_models.join(", "));
            }
        }
    }

    if parsed.strict && incomplete {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}

fn cmd_assign(args: &[String]) -> ExitCode {
    let parsed = match parse_match_flags(args, false) {
        Ok(flags) => flags,
        Err(err) => {
            eprintln!("assign: {err}");
            return ExitCode::from(2);
        }
    };
    if parsed.positionals.len() != 2 {
        eprintln!(
            "usage: kur1ous assign <look.krsz> <model.krsm> [--case-sensitive] [--strict] [--json]"
        );
        return ExitCode::from(2);
    }

    let look = match load_look(&parsed.positionals[0]) {
        Ok(look) => look,
        Err(err) => {
            eprintln!("assign: {err}");
            return ExitCode::from(1);
        }
    };
    let model = match load_model(&parsed.positionals[1]) {
        Ok(model) => model,
        Err(err) => {
            eprintln!("assign: {err}");
            return ExitCode::from(1);
        }
    };

    let outcome = match_look_to_model(&look, &model, parsed.case_sensitive);
    let incomplete = is_model_incomplete(&outcome.report);

    if parsed.json {
        println!(
            "{}",
            serde_json::to_string_pretty(&outcome.report.assigned)
                .expect("assign serialization cannot fail")
        );
    } else {
        for (slot, hash) in &outcome.report.assigned {
            println!("{slot} <- {hash}");
        }
    }

    if parsed.strict && incomplete {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}
