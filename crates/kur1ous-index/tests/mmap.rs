#![cfg(feature = "mmap")]

use kur1ous_index::{build_container, MappedFile, RecordKind};

#[test]
fn mapped_file_reads_zero_copy() {
    let payload = vec![0xABu8; 4096];
    let container = build_container(RecordKind::Model.as_byte(), 1, &payload, [0u8; 32]);

    let path = std::env::temp_dir().join(format!("kur1ous-mmap-{}.krsm", std::process::id()));
    std::fs::write(&path, &container).expect("write temp container");

    let mapped = MappedFile::open(&path).expect("map temp container");
    let index = mapped.index();
    let record = &index.records().expect("records")[0];

    assert_eq!(record.kind(), RecordKind::Model);
    assert_eq!(index.payload(record).unwrap().len(), 4096);

    let _ = std::fs::remove_file(&path);
}
