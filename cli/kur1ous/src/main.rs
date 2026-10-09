//! `kur1ous` — command-line tool for the `.krs*` format family.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        eprintln!("usage: kur1ous <hash|inspect|diff> ...");
        return ExitCode::from(2);
    }

    match args[1].as_str() {
        "hash" => cmd_hash(&args[2..]),
        "inspect" => cmd_inspect(&args[2..]),
        "diff" => cmd_diff(&args[2..]),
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
            if let Some(header) = index.header() {
                let magic = String::from_utf8_lossy(&header.magic);
                println!(
                    "magic={magic} version={} records={}",
                    header.version, header.record_count
                );
            }
            if let Some(records) = index.records() {
                for (i, record) in records.iter().enumerate() {
                    println!(
                        "[{i}] kind={:?} offset={} size={} hash={}",
                        record.kind(),
                        record.offset,
                        record.size,
                        kur1ous_hash::hex(&record.hash)
                    );
                }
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

    for edit in kur1ous_diff::diff_lines(&a, &b) {
        match edit {
            kur1ous_diff::Edit::Equal(line) => println!("  {line}"),
            kur1ous_diff::Edit::Insert(line) => println!("+ {line}"),
            kur1ous_diff::Edit::Delete(line) => println!("- {line}"),
        }
    }
    ExitCode::SUCCESS
}
