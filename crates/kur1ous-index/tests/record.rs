use kur1ous_index::{
    build_container, Index, KRSRecord, RecordKind, RECORD_SIZE,
};

#[test]
fn record_is_exactly_64_bytes() {
    assert_eq!(std::mem::size_of::<KRSRecord>(), RECORD_SIZE);
    assert_eq!(RECORD_SIZE, 64);
}

#[test]
fn record_round_trips() {
    let hash = [7u8; 32];
    let record = KRSRecord::new(RecordKind::Model.as_byte(), 1, 64, 128, hash);
    let bytes = record.to_bytes();
    assert_eq!(bytes.len(), 64);

    let back = KRSRecord::from_bytes(&bytes).expect("valid record");
    assert_eq!(back, record);
    assert_eq!(back.kind(), RecordKind::Model);
    assert!(back.validate());
}

#[test]
fn rejects_bad_magic() {
    let record = KRSRecord::new(RecordKind::Look.as_byte(), 1, 0, 0, [0u8; 32]);
    let mut bytes = record.to_bytes();
    bytes[0] = b'X';
    assert!(KRSRecord::from_bytes(&bytes).is_none());
}

#[test]
fn kind_codes_are_stable() {
    assert_eq!(RecordKind::from_byte(0x02), RecordKind::Model);
    assert_eq!(RecordKind::Model.as_byte(), 0x02);
    assert_eq!(RecordKind::from_byte(0xFF), RecordKind::Unknown(0xFF));
}

#[test]
fn container_builds_and_reads() {
    let payload = b"hello kur1ous";
    let hash = [9u8; 32];
    let bytes = build_container(RecordKind::Look.as_byte(), 1, payload, hash);

    let index = Index::from_bytes(&bytes);
    let records = index.records().expect("records present");
    assert_eq!(records.len(), 1);
    assert_eq!(records[0].kind(), RecordKind::Look);
    assert_eq!(records[0].hash, hash);
    assert_eq!(index.payload(&records[0]).unwrap(), payload);
}
