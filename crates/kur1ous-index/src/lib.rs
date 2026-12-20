//! The shared binary index used by every `.krs*` container.
//!
//! A container is laid out as `[header][record × N][payloads]`. This crate
//! owns the header and record definitions, a memory-mapped zero-copy reader,
//! and the builder used by the format crates.

pub mod header;
pub mod member;
#[cfg(feature = "mmap")]
pub mod mmap;
pub mod record;

pub use header::{Header, CONTAINER_MAGIC, HEADER_SIZE};
pub use member::{
    decode_member, encode_member, encode_member_compressed, member_address, Member, MemberError,
};
#[cfg(feature = "mmap")]
pub use mmap::MappedFile;
pub use record::{FLAG_COMPRESSED_ZLIB, KRSRecord, RecordKind, MAGIC, RECORD_SIZE};

use bytemuck::{bytes_of, pod_read_unaligned, try_cast_slice, try_from_bytes};
use flate2::read::ZlibDecoder;
use flate2::write::ZlibEncoder;
use flate2::Compression;
use std::borrow::Cow;
use std::io::{Read, Write};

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
        let header = try_from_bytes::<Header>(self.bytes.get(..HEADER_SIZE)?).ok()?;
        (header.validate() && header.header_size as usize >= HEADER_SIZE).then_some(header)
    }

    /// Alignment-independent copy of the container header, if valid.
    pub fn header_copy(&self) -> Option<Header> {
        let header: Header = pod_read_unaligned(self.bytes.get(..HEADER_SIZE)?);
        (header.validate() && header.header_size as usize >= HEADER_SIZE).then_some(header)
    }

    /// All index records, zero-copy.
    pub fn records(&self) -> Option<&[KRSRecord]> {
        let header = self.header()?;
        let start = header.header_size as usize;
        let table_len = (header.record_count as usize).checked_mul(RECORD_SIZE)?;
        let end = start.checked_add(table_len)?;
        let records = try_cast_slice::<u8, KRSRecord>(self.bytes.get(start..end)?).ok()?;
        records.iter().all(KRSRecord::validate).then_some(records)
    }

    /// Alignment-independent copy of record `index`, if present and valid.
    pub fn record(&self, index: usize) -> Option<KRSRecord> {
        let header = self.header_copy()?;
        if index >= header.record_count as usize {
            return None;
        }
        let offset = (header.header_size as usize).checked_add(index.checked_mul(RECORD_SIZE)?)?;
        let end = offset.checked_add(RECORD_SIZE)?;
        KRSRecord::from_bytes(self.bytes.get(offset..end)?)
    }

    /// The zero-copy payload bytes pointed at by `record`.
    pub fn payload(&self, record: &KRSRecord) -> Option<&'a [u8]> {
        let start = usize::try_from(record.offset).ok()?;
        let len = usize::try_from(record.size).ok()?;
        self.bytes.get(start..start.checked_add(len)?)
    }

    /// The uncompressed payload bytes pointed at by `record`, transparently inflating
    /// zlib-compressed payloads when `record.flags == FLAG_COMPRESSED_ZLIB`.
    ///
    /// Returns `None` if the slice is out of bounds, uses unknown flag bits, or fails zlib
    /// decompression.
    pub fn payload_uncompressed(&self, record: &KRSRecord) -> Option<Cow<'a, [u8]>> {
        let raw = self.payload(record)?;
        match record.flags {
            0 => Some(Cow::Borrowed(raw)),
            FLAG_COMPRESSED_ZLIB => {
                let mut decoder = ZlibDecoder::new(raw);
                let mut out = Vec::new();
                decoder.read_to_end(&mut out).ok()?;
                Some(Cow::Owned(out))
            }
            _ => None,
        }
    }
}

#[cfg(feature = "mmap")]
impl MappedFile {
    /// View this mapped file as a zero-copy [`Index`].
    pub fn index(&self) -> Index<'_> {
        Index::from_bytes(self.as_bytes())
    }
}

/// Build a minimal single-record container for `payload`.
pub fn build_container(kind: u8, version: u16, payload: &[u8], hash: [u8; 32]) -> Vec<u8> {
    build_container_with_flags(kind, 0, version, payload, hash)
}

/// Build a single-record container with explicit record `flags`.
pub fn build_container_with_flags(
    kind: u8,
    flags: u8,
    version: u16,
    payload: &[u8],
    hash: [u8; 32],
) -> Vec<u8> {
    let mut out = Vec::with_capacity(HEADER_SIZE + RECORD_SIZE + payload.len());
    let header = Header::new(1, 1);
    out.extend_from_slice(bytes_of(&header));

    let data_offset = (HEADER_SIZE + RECORD_SIZE) as u64;
    let mut record = KRSRecord::new(kind, version, data_offset, payload.len() as u64, hash);
    record.flags = flags;
    out.extend_from_slice(&record.to_bytes());

    out.extend_from_slice(payload);
    out
}

fn zlib_compress_if_smaller(payload: &[u8]) -> Option<Vec<u8>> {
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(payload).ok()?;
    let compressed = encoder.finish().ok()?;
    (compressed.len() < payload.len()).then_some(compressed)
}

/// Build a single-record container, zlib-compressing `payload` when smaller while keeping `hash`
/// equal to the uncompressed payload's SHA-256.
pub fn build_container_compressed(
    kind: u8,
    version: u16,
    payload: &[u8],
    hash: [u8; 32],
) -> Vec<u8> {
    if let Some(compressed) = zlib_compress_if_smaller(payload) {
        return build_container_with_flags(kind, FLAG_COMPRESSED_ZLIB, version, &compressed, hash);
    }
    build_container(kind, version, payload, hash)
}

fn rewrite_container(bytes: &[u8], compress: bool) -> Option<Vec<u8>> {
    let index = Index::from_bytes(bytes);
    let header = index.header_copy()?;
    let count = usize::try_from(header.record_count).ok()?;
    let table_len = count.checked_mul(RECORD_SIZE)?;
    let records_start = header.header_size as usize;
    if records_start.checked_add(table_len)? > bytes.len() {
        return None;
    }
    let mut records_out: Vec<(KRSRecord, Vec<u8>)> = Vec::with_capacity(count);
    let mut offset = (HEADER_SIZE.checked_add(table_len)?) as u64;

    for i in 0..count {
        let mut record = index.record(i)?;
        let uncompressed = index.payload_uncompressed(&record)?.into_owned();
        if kur1ous_hash::sha256(&uncompressed) != record.hash {
            return None;
        }
        let (flags, stored) = if compress {
            match zlib_compress_if_smaller(&uncompressed) {
                Some(compressed) => (FLAG_COMPRESSED_ZLIB, compressed),
                None => (0, uncompressed),
            }
        } else {
            (0, uncompressed)
        };
        record.flags = flags;
        record.offset = offset;
        record.size = stored.len() as u64;
        offset = offset.checked_add(record.size)?;
        records_out.push((record, stored));
    }

    let mut out = Vec::with_capacity(usize::try_from(offset).ok()?);
    out.extend_from_slice(bytes_of(&Header::new(header.version, header.record_count)));
    for (record, _) in &records_out {
        out.extend_from_slice(&record.to_bytes());
    }
    for (_, payload) in records_out {
        out.extend_from_slice(&payload);
    }
    Some(out)
}

/// Re-pack every record in `bytes` using zlib compression when smaller, preserving uncompressed
/// `record.hash` content addresses. Returns `None` if the container or any record hash is invalid.
pub fn compress_container(bytes: &[u8]) -> Option<Vec<u8>> {
    rewrite_container(bytes, true)
}

/// Re-pack every record in `bytes` with uncompressed payloads (`flags = 0`), verifying each record
/// hash. Returns `None` if the container or any record hash is invalid.
pub fn decompress_container(bytes: &[u8]) -> Option<Vec<u8>> {
    rewrite_container(bytes, false)
}

/// Return the payload of the first record of the expected kind, if present.
pub fn first_payload<'a>(bytes: &'a [u8], expected: RecordKind) -> Option<&'a [u8]> {
    let index = Index::from_bytes(bytes);
    let record = index.record(0)?;
    if record.kind() != expected {
        return None;
    }
    index.payload(&record)
}

/// One record to write into a multi-record container.
#[derive(Clone, Copy, Debug)]
pub struct RecordSpec<'a> {
    /// The kind of this payload: the same code a single-record member would carry.
    pub kind: RecordKind,
    /// The member version this payload was written at.
    pub version: u16,
    /// The payload bytes, hashed on the way in.
    pub payload: &'a [u8],
}

impl<'a> RecordSpec<'a> {
    /// A record of `kind` at `version` holding `payload`.
    pub const fn new(kind: RecordKind, version: u16, payload: &'a [u8]) -> Self {
        Self {
            kind,
            version,
            payload,
        }
    }
}

/// Build a container holding several records, each with its own kind.
///
/// The layout has always allowed this - `[header][record x N][payloads]` - but only the
/// single-record builder existed, so no crate could write a bundle. A combo (model + look + light)
/// is the first thing that needs it, and a cache's manifest-plus-payloads the second, which is why
/// this lives beside [`build_container`] rather than inside the combo crate.
///
/// Every payload is hashed on the way in, so the address rule is the same per record as it is for a
/// member of its own: the SHA-256 of the payload. A bundle can therefore hold a payload once and
/// refer to it twice, though this builder writes what it is given.
pub fn build_container_multi(records: &[RecordSpec<'_>]) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(bytes_of(&Header::new(1, records.len() as u32)));

    let mut offset = (HEADER_SIZE + records.len() * RECORD_SIZE) as u64;
    for spec in records {
        let record = KRSRecord::new(
            spec.kind.as_byte(),
            spec.version,
            offset,
            spec.payload.len() as u64,
            kur1ous_hash::sha256(spec.payload),
        );
        out.extend_from_slice(&record.to_bytes());
        offset += spec.payload.len() as u64;
    }
    for spec in records {
        out.extend_from_slice(spec.payload);
    }
    out
}

/// The payload of the first record of `kind`, wherever it sits in the container.
///
/// [`first_payload`] asks only about the first record, which is right for a member that is its own
/// kind; a bundle holds several kinds and has to be searched.
pub fn payload_of_kind<'a>(bytes: &'a [u8], kind: RecordKind) -> Option<&'a [u8]> {
    let index = Index::from_bytes(bytes);
    let header = index.header_copy()?;
    for i in 0..header.record_count as usize {
        let record = index.record(i)?;
        if record.kind() == kind {
            return index.payload(&record);
        }
    }
    None
}

/// The kinds a container holds, in record order.
pub fn record_kinds(bytes: &[u8]) -> Option<Vec<RecordKind>> {
    let index = Index::from_bytes(bytes);
    let header = index.header_copy()?;
    (0..header.record_count as usize)
        .map(|i| index.record(i).map(|record| record.kind()))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bundle() -> Vec<u8> {
        build_container_multi(&[
            RecordSpec::new(RecordKind::Combo, 1, b"{}"),
            RecordSpec::new(RecordKind::Model, 2, b"{\"a\":1}"),
            RecordSpec::new(RecordKind::Look, 3, b"look-payload"),
        ])
    }

    #[test]
    fn a_bundle_lists_every_record_in_order() {
        let bytes = bundle();
        let index = Index::from_bytes(&bytes);
        assert_eq!(index.header().expect("header").record_count, 3);
        assert_eq!(
            record_kinds(&bytes),
            Some(vec![RecordKind::Combo, RecordKind::Model, RecordKind::Look])
        );
        assert_eq!(payload_of_kind(&bytes, RecordKind::Model), Some(&b"{\"a\":1}"[..]));
        assert_eq!(
            payload_of_kind(&bytes, RecordKind::Look),
            Some(&b"look-payload"[..])
        );
        assert_eq!(payload_of_kind(&bytes, RecordKind::Light), None);
    }

    #[test]
    fn each_payload_sits_where_its_record_says_and_is_addressed_by_its_hash() {
        let bytes = bundle();
        let index = Index::from_bytes(&bytes);
        let payloads: [&[u8]; 3] = [b"{}", b"{\"a\":1}", b"look-payload"];
        let mut expected_offset = HEADER_SIZE + 3 * RECORD_SIZE;
        for (record, payload) in index.records().expect("records").iter().zip(payloads) {
            assert_eq!(record.offset as usize, expected_offset);
            assert_eq!(record.size as usize, payload.len());
            assert_eq!(record.hash, kur1ous_hash::sha256(payload));
            assert_eq!(index.payload(record), Some(payload));
            expected_offset += payload.len();
        }
        assert_eq!(bytes.len(), expected_offset, "no padding between payloads");
    }

    #[test]
    fn versions_are_per_record_not_per_container() {
        let bytes = bundle();
        let index = Index::from_bytes(&bytes);
        let versions: Vec<u16> = index
            .records()
            .expect("records")
            .iter()
            .map(|record| record.version)
            .collect();
        assert_eq!(versions, vec![1, 2, 3]);
    }

    #[test]
    fn the_first_record_still_answers_first_payload() {
        let bytes = bundle();
        assert_eq!(first_payload(&bytes, RecordKind::Combo), Some(&b"{}"[..]));
        assert_eq!(first_payload(&bytes, RecordKind::Model), None, "it is not first");
        assert_eq!(payload_of_kind(&bytes, RecordKind::Model), Some(&b"{\"a\":1}"[..]));
    }

    #[test]
    fn a_malformed_record_count_is_refused_before_allocating() {
        let bytes = bytes_of(&Header::new(1, u32::MAX)).to_vec();
        assert_eq!(bytes.len(), HEADER_SIZE);
        assert!(compress_container(&bytes).is_none());
        assert!(decompress_container(&bytes).is_none());
    }

    #[test]
    fn an_empty_bundle_is_a_valid_empty_container() {
        let bytes = build_container_multi(&[]);
        let index = Index::from_bytes(&bytes);
        assert_eq!(index.header().expect("header").record_count, 0);
        assert_eq!(index.records().expect("records").len(), 0);
        assert_eq!(record_kinds(&bytes), Some(Vec::new()));
        assert_eq!(payload_of_kind(&bytes, RecordKind::Model), None);
    }
}
