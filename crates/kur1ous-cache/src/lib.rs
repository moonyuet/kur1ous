//! FX cache members: geometry sampled over time, stored once per distinct shape.
//!
//! A cache is a **manifest**. It names a `.krsgeo` payload per frame by content address and never
//! carries the payload itself, which is where content addressing finally pays for itself: a hundred
//! frame cache of a mostly-static object stores **one** payload, because every frame names the same
//! address. Repetition across frames is the expected case here, not an accident.
//!
//! **Compression belongs to the store, not to the payload.** The address is the SHA-256 of the
//! canonical *uncompressed* `.krsgeo` form, so a container may compress a blob on disk as long as it
//! decompresses before hashing. That keeps every cache hash stable while caches shrink — which is why
//! each frame carries `size`: the uncompressed byte cost, so a store can report what dedupe and
//! compression save without reading a payload.
//!
//! **Time is canonical seconds**, the rule `.krsa` set, and the times must **increase**: a cache is a
//! sequence over time, and two entries at one instant are not a sequence. The manifest is the
//! authority on the frame range, so a reader never derives it from a scene's timeline — a host whose
//! playback range is wider than what was cached would otherwise report a longer clip than exists.
//!
//! Extra per-vertex attributes (velocity, seeds) are not here yet. When they land they are further
//! append-only `.krsgeo` sections behind a flag, so an older reader refuses rather than misreads.
//!
//! Point clouds and volumes are deliberately **not** this member: a point cloud is a different
//! payload rather than polygons, and a volume is referenced by path plus hash because OpenVDB and the
//! host own it.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsf` containers claim.
pub const VERSION: u16 = 1;

/// One frame: when it happens, which payload, and what that payload costs uncompressed.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Frame {
    /// Canonical time in seconds.
    pub time: f32,
    /// Content address of the `.krsgeo` payload: the SHA-256 of its canonical payload.
    pub geometry: [u8; 32],
    /// The payload's uncompressed size in bytes.
    pub size: u64,
}

impl Frame {
    /// A frame entry. `size` is the payload's uncompressed cost, not the container's.
    pub fn new(time: f32, geometry: [u8; 32], size: u64) -> Self {
        Self { time, geometry, size }
    }

    /// Whether this frame names the same payload as `other`.
    pub fn same_geometry(&self, other: &Frame) -> bool {
        self.geometry == other.geometry
    }
}

/// A cache: geometry over time, sampled.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Cache {
    pub name: String,
    pub frames: Vec<Frame>,
}

impl Cache {
    pub fn new(name: impl Into<String>, frames: Vec<Frame>) -> Self {
        Self {
            name: name.into(),
            frames,
        }
    }

    /// The frames, in the order they were authored.
    pub fn frames(&self) -> &[Frame] {
        &self.frames
    }

    /// Every time is finite and strictly greater than the one before.
    ///
    /// This is the precondition `encode` refuses to violate: a cache whose times repeat or go
    /// backwards cannot be sampled, and a file that cannot be used fails later and somewhere else.
    pub fn is_ordered(&self) -> bool {
        let mut previous: Option<f32> = None;
        for frame in &self.frames {
            if !frame.time.is_finite() {
                return false;
            }
            if let Some(before) = previous {
                if frame.time <= before {
                    return false;
                }
            }
            previous = Some(frame.time);
        }
        true
    }

    /// The covered span in canonical seconds, as `(start, end)`.
    pub fn span(&self) -> Option<(f32, f32)> {
        Some((self.frames.first()?.time, self.frames.last()?.time))
    }

    /// The frame authored exactly at `time`, if there is one.
    ///
    /// Exact comparison: the manifest's times are the samples a clip asked for, and a caller that
    /// wants the nearest sample should round its own time and ask for that.
    pub fn frame_at(&self, time: f32) -> Option<&Frame> {
        self.frames.iter().find(|frame| frame.time == time)
    }

    /// How many distinct payloads the cache names — the number of blobs a store must hold.
    pub fn unique_geometry(&self) -> usize {
        let mut seen = std::collections::HashSet::with_capacity(self.frames.len());
        for frame in &self.frames {
            seen.insert(frame.geometry);
        }
        seen.len()
    }

    /// What the frames cost if every one is stored: the naive total.
    ///
    /// Frame sizes are arbitrary `u64`s from a manifest, so the total saturates at `u64::MAX`
    /// rather than wrapping (or panicking in debug builds) on a malformed or hostile manifest.
    pub fn authored_bytes(&self) -> u64 {
        self.frames.iter().fold(0u64, |total, frame| {
            total.checked_add(frame.size).unwrap_or(u64::MAX)
        })
    }

    /// What the frames cost once identical payloads are stored once.
    pub fn stored_bytes(&self) -> u64 {
        let mut seen = std::collections::HashSet::with_capacity(self.frames.len());
        self.frames
            .iter()
            .filter(|frame| seen.insert(frame.geometry))
            .fold(0u64, |total, frame| {
                total.checked_add(frame.size).unwrap_or(u64::MAX)
            })
    }

    /// The bytes dedupe saves.
    pub fn saved_bytes(&self) -> u64 {
        self.authored_bytes().saturating_sub(self.stored_bytes())
    }

    /// `authored / stored` — `1.0` when nothing repeats, higher when payloads are shared.
    pub fn dedupe_factor(&self) -> f32 {
        let stored = self.stored_bytes();
        if stored == 0 {
            return 1.0;
        }
        self.authored_bytes() as f32 / stored as f32
    }

    /// Validate that this cache is non-empty and its frame times are finite and strictly increasing.
    pub fn validate(&self) -> Result<(), EncodeError> {
        let Some(first) = self.frames.first() else {
            return Err(EncodeError::Empty);
        };
        let _ = first;
        for (index, frame) in self.frames.iter().enumerate() {
            if !frame.time.is_finite() {
                return Err(EncodeError::NonFinite { index });
            }
            if let Some(previous) = index.checked_sub(1).map(|i| self.frames[i].time) {
                if frame.time <= previous {
                    return Err(EncodeError::Unordered {
                        index,
                        previous,
                        found: frame.time,
                    });
                }
            }
        }
        Ok(())
    }

    /// Build a complete `.krsf` container.
    ///
    /// An empty cache and an unordered one are refused before any byte is written, for the same
    /// reason `.krsb` refuses shapes that disagree: the file has to be usable or absent.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        self.validate()?;
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a cache cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// A cache with no frames describes nothing.
    Empty,
    /// A frame's time does not increase: it repeats or goes backwards.
    Unordered {
        index: usize,
        previous: f32,
        found: f32,
    },
    /// A frame's time is not a finite number.
    NonFinite { index: usize },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::Empty => write!(f, "an FX cache needs at least one frame"),
            Self::Unordered {
                index,
                previous,
                found,
            } => write!(
                f,
                "frame {index} is at {found} s, which does not come after {previous} s: a cache's times must increase"
            ),
            Self::NonFinite { index } => {
                write!(f, "frame {index} has a time that is not a finite number")
            }
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<MemberError> for EncodeError {
    fn from(error: MemberError) -> Self {
        Self::Member(error)
    }
}

// `decode`, `address` and the `Member` impl from the shared macro; `encode` stays here because this
// member checks its frames before writing, so it takes the `no_encode` form.
kur1ous_index::member_impl!(Cache, RecordKind::Cache, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn address(byte: u8) -> [u8; 32] {
        [byte; 32]
    }

    /// Four frames, two distinct payloads: the shape dedupe exists for.
    fn hero_cache() -> Cache {
        Cache::new(
            "hero_cache",
            vec![
                Frame::new(0.0, address(1), 100),
                Frame::new(0.1, address(2), 120),
                Frame::new(0.2, address(2), 120),
                Frame::new(0.3, address(1), 100),
            ],
        )
    }

    #[test]
    fn a_cache_round_trips() {
        let cache = hero_cache();
        let bytes = cache.encode().expect("encodes");
        assert_eq!(Cache::decode(&bytes).expect("decodes"), cache);
    }

    #[test]
    fn the_span_is_the_authored_range_not_a_scene_range() {
        let cache = hero_cache();
        assert_eq!(cache.span(), Some((0.0, 0.3)));
        assert_eq!(cache.frame_at(0.2).map(|frame| frame.size), Some(120));
        assert!(cache.frame_at(0.25).is_none(), "no frame was authored there");
    }

    #[test]
    fn repeats_are_allowed_and_dedupe_says_what_they_save() {
        let cache = hero_cache();
        assert!(cache.is_ordered());
        assert_eq!(cache.unique_geometry(), 2);
        assert_eq!(cache.authored_bytes(), 440);
        assert_eq!(cache.stored_bytes(), 220);
        assert_eq!(cache.saved_bytes(), 220);
        assert!((cache.dedupe_factor() - 2.0).abs() < 1e-6);
    }

    #[test]
    fn a_static_object_over_many_frames_costs_one_payload() {
        let frames = (0..100)
            .map(|index| Frame::new(index as f32 / 24.0, address(7), 500))
            .collect();
        let cache = Cache::new("static", frames);
        assert_eq!(cache.unique_geometry(), 1);
        assert_eq!(cache.stored_bytes(), 500);
        assert_eq!(cache.authored_bytes(), 50_000);
        assert!((cache.dedupe_factor() - 100.0).abs() < 1e-3);
        assert!(cache.encode().is_ok());
    }

    #[test]
    fn times_must_increase_and_the_error_names_the_frame() {
        let unordered = Cache::new(
            "bad",
            vec![Frame::new(0.2, address(1), 10), Frame::new(0.1, address(1), 10)],
        );
        assert!(!unordered.is_ordered());
        let error = unordered.encode().expect_err("backwards times are refused");
        assert!(error.to_string().contains("frame 1"), "{error}");
        assert!(error.to_string().contains("must increase"), "{error}");
    }

    #[test]
    fn a_repeated_time_is_refused_too() {
        let repeated = Cache::new(
            "bad",
            vec![Frame::new(0.0, address(1), 10), Frame::new(0.0, address(2), 10)],
        );
        assert!(!repeated.is_ordered());
        assert!(repeated.encode().is_err());
    }

    #[test]
    fn an_empty_cache_is_refused() {
        let empty = Cache::new("empty", Vec::new());
        assert!(empty.span().is_none());
        let error = empty.encode().expect_err("a cache with no frames says nothing");
        assert!(error.to_string().contains("at least one frame"), "{error}");
    }

    #[test]
    fn a_non_finite_time_is_refused() {
        let broken = Cache::new("bad", vec![Frame::new(f32::NAN, address(1), 10)]);
        assert!(!broken.is_ordered());
        assert!(broken.encode().is_err());
    }

    #[test]
    fn the_address_is_the_payload_hash_and_follows_the_manifest() {
        let cache = hero_cache();
        assert_eq!(cache.address().unwrap(), hero_cache().address().unwrap());
        let mut other = hero_cache();
        other.frames[2].size = 121;
        assert_ne!(cache.address().unwrap(), other.address().unwrap());
    }

    #[test]
    fn a_cache_is_not_another_member() {
        let bytes = hero_cache().encode().unwrap();
        let error = Cache::decode(&bytes[..4]).expect_err("a stub is not a container");
        assert!(error.to_string().contains("krsf"), "{error}");
    }
}


// -- The bundled form -------------------------------------------------------
//
// A cache normally leaves its payloads in a store beside it. Bundling puts them in the same
// container, the way a combo embeds its geometry, and keeps the manifest's addressing: every frame
// still names its geometry by content address, so `unpack` proves the bundle carries exactly the
// payloads the manifest references - no more, no fewer, each hashing to the address a frame names,
// and each the uncompressed size that frame declared.

use kur1ous_index::{build_container_multi, Index, RecordSpec};

/// Why a cache could not be bundled or unbundled.
#[derive(Debug)]
pub enum BundleError {
    /// The manifest could not be encoded.
    Encode(EncodeError),
    /// The manifest could not be decoded.
    Member(MemberError),
    /// The first record is not a cache manifest.
    NotACache,
    /// A record after the manifest is not geometry, or the same payload appears twice.
    RecordOrder,
    /// A frame names a payload the bundle does not carry.
    MissingPayload([u8; 32]),
    /// The bundle carries a payload no frame names.
    UnreferencedPayload([u8; 32]),
    /// A payload's bytes do not hash to the address the manifest names.
    AddressMismatch { expected: [u8; 32], found: [u8; 32] },
    /// A frame's declared uncompressed size and its payload's length disagree.
    SizeMismatch { address: [u8; 32], declared: u64, found: u64 },
}

impl std::fmt::Display for BundleError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            BundleError::Encode(error) => write!(formatter, "{error}"),
            BundleError::Member(error) => write!(formatter, "{error}"),
            BundleError::NotACache => write!(formatter, "the first record is not a cache manifest"),
            BundleError::RecordOrder => write!(formatter, "the records are not the manifest's payloads"),
            BundleError::MissingPayload(address) => {
                write!(formatter, "no payload for {}", hex(address))
            }
            BundleError::UnreferencedPayload(address) => {
                write!(formatter, "payload {} is named by no frame", hex(address))
            }
            BundleError::AddressMismatch { expected, found } => write!(
                formatter,
                "payload hashes to {} but the manifest names {}",
                hex(found),
                hex(expected)
            ),
            BundleError::SizeMismatch { address, declared, found } => write!(
                formatter,
                "payload {} is {found} bytes, the frame declared {declared}",
                hex(address)
            ),
        }
    }
}

impl std::error::Error for BundleError {}

impl From<EncodeError> for BundleError {
    fn from(error: EncodeError) -> Self {
        BundleError::Encode(error)
    }
}

impl From<MemberError> for BundleError {
    fn from(error: MemberError) -> Self {
        BundleError::Member(error)
    }
}

fn hex(address: &[u8; 32]) -> String {
    address.iter().map(|byte| format!("{byte:02x}")).collect()
}

impl Cache {
    /// The distinct payload addresses this cache names, in first-appearance order.
    pub fn unique_addresses(&self) -> Vec<[u8; 32]> {
        let mut seen: Vec<[u8; 32]> = Vec::new();
        for frame in &self.frames {
            if !seen.contains(&frame.geometry) {
                seen.push(frame.geometry);
            }
        }
        seen
    }

    /// One container: the manifest record, then each distinct payload once, in first-appearance order.
    pub fn bundle(&self, payloads: &[([u8; 32], &[u8])]) -> Result<Vec<u8>, BundleError> {
        self.validate()?;
        let manifest = serde_json::to_vec(self).map_err(MemberError::from)?;
        let mut records = vec![RecordSpec::new(RecordKind::Cache, VERSION, &manifest)];
        let mut carried: Vec<Vec<u8>> = Vec::new();
        for address in self.unique_addresses() {
            let bytes = payloads
                .iter()
                .find(|(candidate, _)| *candidate == address)
                .map(|(_, bytes)| *bytes)
                .ok_or(BundleError::MissingPayload(address))?;
            let found = kur1ous_hash::sha256(bytes);
            if found != address {
                return Err(BundleError::AddressMismatch { expected: address, found });
            }
            for frame in self.frames.iter().filter(|frame| frame.geometry == address) {
                if frame.size != bytes.len() as u64 {
                    return Err(BundleError::SizeMismatch {
                        address,
                        declared: frame.size,
                        found: bytes.len() as u64,
                    });
                }
            }
            carried.push(bytes.to_vec());
        }
        for bytes in &carried {
            records.push(RecordSpec::new(RecordKind::Geometry, VERSION, bytes));
        }
        Ok(build_container_multi(&records))
    }

    /// Read a bundle back: the manifest and its payloads, in the order the manifest first named them.
    pub fn unpack(bytes: &[u8]) -> Result<(Cache, Vec<([u8; 32], Vec<u8>)>), BundleError> {
        let index = Index::from_bytes(bytes);
        let header = index.header_copy().ok_or(BundleError::NotACache)?;
        let count = header.record_count as usize;
        let first = index.record(0).ok_or(BundleError::NotACache)?;
        if first.kind() != RecordKind::Cache {
            return Err(BundleError::NotACache);
        }
        let manifest = index.payload_uncompressed(&first).ok_or(BundleError::NotACache)?;
        let manifest_hash = kur1ous_hash::sha256(&manifest);
        if manifest_hash != first.hash {
            return Err(BundleError::Member(MemberError::HashMismatch {
                kind: RecordKind::Cache,
                expected: first.hash,
                found: manifest_hash,
            }));
        }
        let cache: Cache = serde_json::from_slice(&manifest).map_err(MemberError::from)?;
        cache.validate()?;

        let expected_order = cache.unique_addresses();
        let mut payloads: Vec<([u8; 32], Vec<u8>)> = Vec::new();
        for i in 1..count {
            let record = index.record(i).ok_or(BundleError::RecordOrder)?;
            if record.kind() != RecordKind::Geometry {
                return Err(BundleError::RecordOrder);
            }
            let payload = index.payload_uncompressed(&record).ok_or(BundleError::RecordOrder)?;
            let address = kur1ous_hash::sha256(&payload);
            if address != record.hash {
                return Err(BundleError::Member(MemberError::HashMismatch {
                    kind: RecordKind::Geometry,
                    expected: record.hash,
                    found: address,
                }));
            }
            if !cache.frames.iter().any(|frame| frame.geometry == address) {
                return Err(BundleError::UnreferencedPayload(address));
            }
            if payloads.iter().any(|(candidate, _)| *candidate == address) {
                return Err(BundleError::RecordOrder);
            }
            if expected_order.get(payloads.len()) != Some(&address) {
                return Err(BundleError::RecordOrder);
            }
            for frame in cache.frames.iter().filter(|frame| frame.geometry == address) {
                if frame.size != payload.len() as u64 {
                    return Err(BundleError::SizeMismatch {
                        address,
                        declared: frame.size,
                        found: payload.len() as u64,
                    });
                }
            }
            payloads.push((address, payload.into_owned()));
        }
        for address in expected_order {
            if !payloads.iter().any(|(candidate, _)| *candidate == address) {
                return Err(BundleError::MissingPayload(address));
            }
        }
        Ok((cache, payloads))
    }
}

#[cfg(test)]
mod bundle_tests {
    use super::*;

    fn sample() -> (Cache, Vec<u8>, Vec<u8>) {
        let still = b"still payload".to_vec();
        let moved = b"moved payload".to_vec();
        let (still_address, moved_address) = (kur1ous_hash::sha256(&still), kur1ous_hash::sha256(&moved));
        let frame = |time: f32, address: [u8; 32], bytes: &[u8]| Frame::new(time, address, bytes.len() as u64);
        let cache = Cache::new(
            "bundle",
            vec![
                frame(0.0, still_address, &still),
                frame(0.5, moved_address, &moved),
                frame(1.0, still_address, &still),
            ],
        );
        (cache, still, moved)
    }

    #[test]
    fn a_bundle_round_trips_and_carries_each_payload_once() {
        let (cache, still, moved) = sample();
        let (still_address, moved_address) = (kur1ous_hash::sha256(&still), kur1ous_hash::sha256(&moved));
        let bundled = cache
            .bundle(&[(still_address, &still), (moved_address, &moved)])
            .expect("bundles");
        assert_eq!(
            kur1ous_index::record_kinds(&bundled).expect("kinds"),
            vec![RecordKind::Cache, RecordKind::Geometry, RecordKind::Geometry]
        );
        let (read, payloads) = Cache::unpack(&bundled).expect("unpacks");
        assert_eq!(read, cache);
        assert_eq!(payloads, vec![(still_address, still), (moved_address, moved)]);
    }

    #[test]
    fn a_missing_or_mismatched_payload_is_refused() {
        let (cache, still, moved) = sample();
        let (still_address, moved_address) = (kur1ous_hash::sha256(&still), kur1ous_hash::sha256(&moved));
        assert!(matches!(
            cache.bundle(&[(still_address, &still)]).unwrap_err(),
            BundleError::MissingPayload(address) if address == moved_address
        ));
        assert!(matches!(
            cache.bundle(&[(still_address, b"wrong"), (moved_address, &moved)]).unwrap_err(),
            BundleError::AddressMismatch { expected, found }
                if expected == still_address && found == kur1ous_hash::sha256(b"wrong")
        ));
    }

    #[test]
    fn a_point_cloud_cannot_be_a_cache_frame() {
        let payload = br#"{"name":"points","points":[[0.0,0.0,0.0]]}"#;
        let address = kur1ous_hash::sha256(payload);
        let cache = Cache::new("clouds", vec![Frame::new(0.0, address, payload.len() as u64)]);
        let manifest = serde_json::to_vec(&cache).expect("manifest");
        let bundled = build_container_multi(&[
            RecordSpec::new(RecordKind::Cache, VERSION, &manifest),
            RecordSpec::new(RecordKind::PointCloud, VERSION, payload),
        ]);
        assert!(matches!(Cache::unpack(&bundled).unwrap_err(), BundleError::RecordOrder));
    }

    #[test]
    fn unpack_refuses_a_payload_no_frame_names_and_a_wrong_first_record() {
        let (cache, still, moved) = sample();
        let (still_address, moved_address) = (kur1ous_hash::sha256(&still), kur1ous_hash::sha256(&moved));
        let bundled = cache
            .bundle(&[(still_address, &still), (moved_address, &moved)])
            .expect("bundles");
        let extra = kur1ous_hash::sha256(b"extra");
        let with_extra = build_container_multi(&[
            RecordSpec::new(RecordKind::Cache, VERSION, &serde_json::to_vec(&cache).expect("manifest")),
            RecordSpec::new(RecordKind::Geometry, VERSION, &still),
            RecordSpec::new(RecordKind::Geometry, VERSION, b"extra"),
        ]);
        assert!(matches!(
            Cache::unpack(&with_extra).unwrap_err(),
            BundleError::UnreferencedPayload(address) if address == extra
        ));
        let not_a_cache = build_container_multi(&[RecordSpec::new(RecordKind::Look, VERSION, b"{}")]);
        assert!(matches!(Cache::unpack(&not_a_cache).unwrap_err(), BundleError::NotACache));
        assert_eq!(Cache::unpack(&bundled).expect("still reads").0, cache);
    }

    #[test]
    fn bundle_manifest_decodes_directly_compresses_and_enforces_order_and_all_frame_sizes() {
        let still = b"repetitive_still_geometry_".repeat(12);
        let moved = b"repetitive_moved_geometry_".repeat(12);
        let (still_address, moved_address) = (kur1ous_hash::sha256(&still), kur1ous_hash::sha256(&moved));
        let cache = Cache::new(
            "bundle",
            vec![
                Frame::new(0.0, still_address, still.len() as u64),
                Frame::new(0.5, moved_address, moved.len() as u64),
                Frame::new(1.0, still_address, still.len() as u64),
            ],
        );
        let bundled = cache
            .bundle(&[(still_address, &still), (moved_address, &moved)])
            .expect("bundles");

        // Record 0 is canonical JSON, so Cache::decode works directly on the bundle.
        assert_eq!(Cache::decode(&bundled).expect("decode bundle manifest"), cache);
        let compressed = kur1ous_index::compress_container(&bundled).expect("compresses");
        let (read, payloads) = Cache::unpack(&compressed).expect("unpacks compressed");
        assert_eq!(read, cache);
        assert_eq!(payloads, vec![(still_address, still.clone()), (moved_address, moved.clone())]);

        // Tampered manifest is refused.
        let mut tampered = bundled.clone();
        let pos = tampered.windows(6).position(|w| w == b"bundle").expect("name");
        tampered[pos] = b'B';
        assert!(matches!(
            Cache::unpack(&tampered),
            Err(BundleError::Member(MemberError::HashMismatch { kind: RecordKind::Cache, .. }))
        ));

        // Swapped geometry record order is refused.
        let manifest = serde_json::to_vec(&cache).expect("manifest");
        let swapped = build_container_multi(&[
            RecordSpec::new(RecordKind::Cache, VERSION, &manifest),
            RecordSpec::new(RecordKind::Geometry, VERSION, &moved),
            RecordSpec::new(RecordKind::Geometry, VERSION, &still),
        ]);
        assert!(matches!(Cache::unpack(&swapped), Err(BundleError::RecordOrder)));

        // Wrong size on a *later* frame referencing the same address is refused.
        let bad_second = Cache::new(
            "bad_size",
            vec![
                Frame::new(0.0, still_address, still.len() as u64),
                Frame::new(1.0, still_address, 999),
            ],
        );
        assert!(matches!(
            bad_second.bundle(&[(still_address, &still)]),
            Err(BundleError::SizeMismatch { declared: 999, .. })
        ));

    #[test]
    fn byte_totals_saturate_instead_of_overflowing() {
        let cache = Cache::new(
            "huge",
            vec![
                Frame::new(0.0, [1u8; 32], u64::MAX),
                Frame::new(1.0, [2u8; 32], 1),
            ],
        );
        assert_eq!(cache.authored_bytes(), u64::MAX);
        assert_eq!(cache.stored_bytes(), u64::MAX);
        assert_eq!(cache.saved_bytes(), 0);
    }

    }
}
