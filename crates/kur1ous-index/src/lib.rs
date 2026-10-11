//! The shared binary index used by every `.krs*` container.
//!
//! A container is laid out as `[header][record × N][payloads]`. This crate
//! owns the header and record definitions, a memory-mapped zero-copy reader,
//! and the builder used by the format crates.

pub mod header;
pub mod member;
pub mod mmap;
pub mod record;

pub use header::{Header, CONTAINER_MAGIC, HEADER_SIZE};
pub use member::{decode_member, encode_member, member_address, Member, MemberError};
pub use mmap::MappedFile;
pub use record::{KRSRecord, RecordKind, MAGIC, RECORD_SIZE};

use bytemuck::{bytes_of, try_cast_slice, try_from_bytes};

/// Zero-copy view over a `.krs*` container's bytes.
#[derive(Clone, Copy)]
pub struct Index<'a> {
    bytes: &'a [u8],
}

impl<'a> Index<'a> {
    /// Borrow a container from an in-memory byte slice.
    pub fn from_bytes(bytes: &'a [u8]) -> Self {
        Self { bytes }
    }

    /// The raw container bytes.
    pub fn bytes(&self) -> &'a [u8] {
        self.bytes
    }

    /// The container header, if the magic and length are valid.
    pub fn header(&self) -> Option<&Header> {
        try_from_bytes::<Header>(self.bytes.get(..HEADER_SIZE)?).ok()
    }

    /// All index records, zero-copy.
    pub fn records(&self) -> Option<&[KRSRecord]> {
        let header = self.header()?;
        let start = header.header_size as usize;
        let end = start.checked_add(header.record_count as usize * RECORD_SIZE)?;
        try_cast_slice::<u8, KRSRecord>(self.bytes.get(start..end)?).ok()
    }

    /// The zero-copy payload bytes pointed at by `record`.
    pub fn payload(&self, record: &KRSRecord) -> Option<&'a [u8]> {
        let start = usize::try_from(record.offset).ok()?;
        let len = usize::try_from(record.size).ok()?;
        self.bytes.get(start..start.checked_add(len)?)
    }
}

impl MappedFile {
    /// View this mapped file as a zero-copy [`Index`].
    pub fn index(&self) -> Index<'_> {
        Index::from_bytes(self.as_bytes())
    }
}

/// Build a minimal single-record container for `payload`.
pub fn build_container(kind: u8, version: u16, payload: &[u8], hash: [u8; 32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(HEADER_SIZE + RECORD_SIZE + payload.len());
    let header = Header::new(1, 1);
    out.extend_from_slice(bytes_of(&header));

    let data_offset = (HEADER_SIZE + RECORD_SIZE) as u64;
    let record = KRSRecord::new(kind, version, data_offset, payload.len() as u64, hash);
    out.extend_from_slice(&record.to_bytes());

    out.extend_from_slice(payload);
    out
}

/// Return the payload of the first record of the expected kind, if present.
pub fn first_payload<'a>(bytes: &'a [u8], expected: RecordKind) -> Option<&'a [u8]> {
    let index = Index::from_bytes(bytes);
    let record = index.records()?.first()?;
    if record.kind() != expected {
        return None;
    }
    index.payload(record)
}
