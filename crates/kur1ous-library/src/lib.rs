//! Library members: a named collection of presets — looks, lights and materials.
//!
//! A library is a **manifest**: it names each preset by content address and says which kind of
//! member it is, so a project can hold one file that lists its palettes and resolve the payloads
//! from a store, exactly as a combo's manifest-only form points at parts that live elsewhere. That
//! is the whole contract — a library is a table of contents, not a container, and it deliberately
//! does not decide precedence, inheritance or which look applies to which model.
//!
//! **Names are unique and order is kept.** A collection that named two entries the same would be a
//! lookup that depends on which one a reader found first, and a palette's order is the artist's:
//! both are format rules, refused on writing rather than discovered on reading.
//!
//! **Kinds are member extensions**, `.krsz`, `.krsx` and `.krsmt`, checked against
//! [`KNOWN_KINDS`]. A typo would otherwise be a preset that never resolves anywhere, and a reader
//! would have no way to tell it from one whose payload is simply missing. A new member kind is one
//! addition here, which is the cost of that check being worth something.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsl` containers claim.
pub const VERSION: u16 = 1;

/// The member extensions a library may name.
///
/// A look, a light rig, or a material — the three things a library collects today. Adding a fourth
/// kind of preset means adding its extension here, deliberately.
pub const KNOWN_KINDS: [&str; 3] = [".krsz", ".krsx", ".krsmt"];

/// One preset: a name, the kind of member, and its content address.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Preset {
    /// The preset's name. Unique within its library, and kept in authored order.
    pub name: String,
    /// The member extension this preset is: one of [`KNOWN_KINDS`].
    pub kind: String,
    /// The content address of the member payload.
    pub address: [u8; 32],
}

impl Preset {
    /// A preset named `name`, of `kind`, addressing `address`.
    pub fn new(name: impl Into<String>, kind: impl Into<String>, address: [u8; 32]) -> Self {
        Self {
            name: name.into(),
            kind: kind.into(),
            address,
        }
    }
}

/// A library: a named collection of presets.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Library {
    pub name: String,
    pub presets: Vec<Preset>,
}

impl Library {
    pub fn new(name: impl Into<String>, presets: Vec<Preset>) -> Self {
        Self {
            name: name.into(),
            presets,
        }
    }

    /// Add a preset, keeping authored order.
    pub fn with(mut self, preset: Preset) -> Self {
        self.presets.push(preset);
        self
    }

    /// The presets, in the order they were authored.
    pub fn presets(&self) -> &[Preset] {
        &self.presets
    }

    /// Every preset name, in order.
    pub fn names(&self) -> Vec<&str> {
        self.presets.iter().map(|preset| preset.name.as_str()).collect()
    }

    /// The preset called `name`, if there is one.
    pub fn preset(&self, name: &str) -> Option<&Preset> {
        self.presets.iter().find(|preset| preset.name == name)
    }

    /// The presets of one kind, in order — what a host builds its palette from.
    pub fn of_kind(&self, kind: &str) -> Vec<&Preset> {
        self.presets
            .iter()
            .filter(|preset| preset.kind == kind)
            .collect()
    }

    /// Whether the library can be used: it has presets, each with a unique non-empty name, a known
    /// kind and a real address.
    ///
    /// A library that fails this refuses to be written rather than failing later, in a lookup, where
    /// the cause is no longer visible.
    pub fn is_consistent(&self) -> bool {
        if self.presets.is_empty() {
            return false;
        }
        let mut seen = std::collections::HashSet::with_capacity(self.presets.len());
        for preset in &self.presets {
            if preset.name.trim().is_empty() || !seen.insert(preset.name.as_str()) {
                return false;
            }
            if !KNOWN_KINDS.contains(&preset.kind.as_str()) {
                return false;
            }
            if preset.address.iter().all(|byte| *byte == 0) {
                return false;
            }
        }
        true
    }

    /// Validate presets before encoding or bundling.
    pub fn validate(&self) -> Result<(), EncodeError> {
        if self.presets.is_empty() {
            return Err(EncodeError::Empty);
        }
        // Names for the whole library first: a duplicate is a structural mistake, so it is reported
        // before an address anything would be looked up by - the first error should be the one worth
        // fixing, not the first one a field happens to sit in.
        let mut seen = std::collections::HashSet::with_capacity(self.presets.len());
        for (index, preset) in self.presets.iter().enumerate() {
            if preset.name.trim().is_empty() {
                return Err(EncodeError::EmptyName { index });
            }
            if !seen.insert(preset.name.as_str()) {
                return Err(EncodeError::DuplicateName {
                    index,
                    name: preset.name.clone(),
                });
            }
        }
        for (index, preset) in self.presets.iter().enumerate() {
            if !KNOWN_KINDS.contains(&preset.kind.as_str()) {
                return Err(EncodeError::UnknownKind {
                    index,
                    kind: preset.kind.clone(),
                });
            }
            if preset.address.iter().all(|byte| *byte == 0) {
                return Err(EncodeError::ZeroAddress { index });
            }
        }
        Ok(())
    }

    /// Build a complete `.krsl` container.
    ///
    /// The library is checked first, so one that cannot be read is refused before any byte is
    /// written; the error names the first thing wrong with it.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        self.validate()?;
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a library cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// A library with no presets lists nothing.
    Empty,
    /// A preset's name is empty, so nothing can look it up.
    EmptyName { index: usize },
    /// Two presets share a name, so a lookup depends on which came first.
    DuplicateName { index: usize, name: String },
    /// A preset's kind is not a member extension a library collects.
    UnknownKind { index: usize, kind: String },
    /// A preset's address is all zeroes, which names nothing.
    ZeroAddress { index: usize },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::Empty => write!(f, "a library needs at least one preset"),
            Self::EmptyName { index } => {
                write!(f, "preset {index} has an empty name, so nothing can look it up")
            }
            Self::DuplicateName { index, name } => write!(
                f,
                "preset {index} is named {name:?}, which is already in the library: names are unique"
            ),
            Self::UnknownKind { index, kind } => write!(
                f,
                "preset {index} is a {kind:?}, which is not one of {}",
                KNOWN_KINDS.join(", ")
            ),
            Self::ZeroAddress { index } => {
                write!(f, "preset {index} has an all-zero address, which names nothing")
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

// `decode`, `address` and the `Member` impl from the shared macro; `encode` stays here because a
// library validates its presets before writing, so it takes the `no_encode` form.
kur1ous_index::member_impl!(Library, RecordKind::Library, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn address(byte: u8) -> [u8; 32] {
        [byte; 32]
    }

    fn hero_library() -> Library {
        Library::new(
            "hero_library",
            vec![
                Preset::new("hero_day", ".krsz", address(1)),
                Preset::new("studio_soft", ".krsx", address(2)),
                Preset::new("skin", ".krsmt", address(3)),
            ],
        )
    }

    #[test]
    fn a_library_round_trips() {
        let library = hero_library();
        let written = library.encode().expect("encodes");
        assert_eq!(Library::decode(&written).expect("decodes"), library);
        let index = kur1ous_index::Index::from_bytes(&written);
        assert_eq!(
            index.records().expect("records")[0].kind(),
            RecordKind::Library,
            "kind is 0x06"
        );
    }

    #[test]
    fn presets_keep_their_order_and_their_lookups() {
        let library = hero_library();
        assert_eq!(library.names(), vec!["hero_day", "studio_soft", "skin"]);
        assert_eq!(library.preset("studio_soft").map(|preset| preset.kind.as_str()), Some(".krsx"));
        assert!(library.preset("missing").is_none());
        assert_eq!(
            library
                .of_kind(".krsmt")
                .iter()
                .map(|preset| preset.name.as_str())
                .collect::<Vec<_>>(),
            vec!["skin"]
        );
    }

    #[test]
    fn an_empty_library_is_refused() {
        let library = Library::new("empty", Vec::new());
        assert!(!library.is_consistent());
        let error = library.encode().expect_err("a library with no presets lists nothing");
        assert!(error.to_string().contains("at least one preset"), "{error}");
    }

    #[test]
    fn duplicate_names_are_refused_and_named() {
        let library = Library::new(
            "dupes",
            vec![
                Preset::new("hero", ".krsz", address(1)),
                Preset::new("hero", ".krsx", address(2)),
            ],
        );
        assert!(!library.is_consistent());
        let error = library.encode().expect_err("two presets with one name");
        assert!(error.to_string().contains("unique"), "{error}");
        assert!(error.to_string().contains("hero"), "{error}");
    }

    #[test]
    fn empty_names_are_refused() {
        let library = Library::new("blank", vec![Preset::new("  ", ".krsz", address(1))]);
        assert!(!library.is_consistent());
        assert!(library.encode().is_err());
    }

    #[test]
    fn an_unknown_kind_is_refused() {
        let library = Library::new("odd", vec![Preset::new("thing", ".krsq", address(1))]);
        assert!(!library.is_consistent());
        let error = library.encode().expect_err("a kind no member has");
        assert!(error.to_string().contains(".krsq"), "{error}");
        assert!(error.to_string().contains(".krsz"), "the error says what is allowed: {error}");
    }

    #[test]
    fn a_placeholder_address_is_refused() {
        let library = Library::new("nothing", vec![Preset::new("empty", ".krsz", [0u8; 32])]);
        assert!(!library.is_consistent());
        let error = library.encode().expect_err("an all-zero address names nothing");
        assert!(error.to_string().contains("all-zero"), "{error}");
    }

    #[test]
    fn the_address_is_the_payload_hash_and_follows_the_presets() {
        let library = hero_library();
        assert_eq!(library.address().unwrap(), hero_library().address().unwrap());
        let mut other = hero_library();
        other.presets[0].address = address(9);
        assert_ne!(library.address().unwrap(), other.address().unwrap());
    }

    #[test]
    fn a_library_is_not_another_member() {
        let written = hero_library().encode().unwrap();
        let error = Library::decode(&written[..4]).expect_err("a stub is not a container");
        assert!(error.to_string().contains("krsl"), "{error}");
    }
}


// -- The bundled form -------------------------------------------------------
//
// A library is normally a table of contents: presets naming payloads that live in a store. Bundling
// puts those payloads in the same container, one record per distinct address in first-appearance
// order, each under the kind its preset declares. The manifest's addresses still do the naming, so
// `unpack` proves the bundle carries exactly what the presets reference.

use kur1ous_index::{build_container_multi, Index, RecordSpec};

/// Why a library could not be bundled or unbundled.
#[derive(Debug)]
pub enum BundleError {
    /// The manifest could not be encoded.
    Encode(EncodeError),
    /// The manifest could not be decoded.
    Member(MemberError),
    /// The first record is not a library manifest.
    NotALibrary,
    /// A record's kind is not the kind of the preset that names it.
    RecordOrder,
    /// A preset names a payload the bundle does not carry.
    MissingPayload([u8; 32]),
    /// The bundle carries a payload no preset names.
    UnreferencedPayload([u8; 32]),
    /// A payload's bytes do not hash to the address the preset names.
    AddressMismatch { expected: [u8; 32], found: [u8; 32] },
}

impl std::fmt::Display for BundleError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            BundleError::Encode(error) => write!(formatter, "{error}"),
            BundleError::Member(error) => write!(formatter, "{error}"),
            BundleError::NotALibrary => write!(formatter, "the first record is not a library manifest"),
            BundleError::RecordOrder => {
                write!(formatter, "a record's kind is not the kind its preset declares")
            }
            BundleError::MissingPayload(address) => write!(formatter, "no payload for {}", hex(address)),
            BundleError::UnreferencedPayload(address) => {
                write!(formatter, "payload {} is named by no preset", hex(address))
            }
            BundleError::AddressMismatch { expected, found } => write!(
                formatter,
                "payload hashes to {} but the preset names {}",
                hex(found),
                hex(expected)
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

/// The record kind a preset's extension declares.
fn kind_of(extension: &str) -> Option<RecordKind> {
    match extension {
        ".krsz" => Some(RecordKind::Look),
        ".krsx" => Some(RecordKind::Light),
        ".krsmt" => Some(RecordKind::Material),
        _ => None,
    }
}

impl Library {
    /// The distinct preset addresses, in first-appearance order, with the kind each declares.
    pub fn unique_presets(&self) -> Vec<([u8; 32], RecordKind)> {
        let mut seen: Vec<([u8; 32], RecordKind)> = Vec::new();
        for preset in &self.presets {
            let Some(kind) = kind_of(&preset.kind) else {
                continue;
            };
            if !seen.iter().any(|(address, _)| *address == preset.address) {
                seen.push((preset.address, kind));
            }
        }
        seen
    }

    /// One container: the manifest record, then each distinct payload once, in preset order.
    pub fn bundle(&self, payloads: &[([u8; 32], &[u8])]) -> Result<Vec<u8>, BundleError> {
        self.validate()?;
        let manifest = serde_json::to_vec(self).map_err(MemberError::from)?;
        let mut records = vec![RecordSpec::new(RecordKind::Library, VERSION, &manifest)];
        let mut carried: Vec<(RecordKind, Vec<u8>)> = Vec::new();
        for (address, kind) in self.unique_presets() {
            let bytes = payloads
                .iter()
                .find(|(candidate, _)| *candidate == address)
                .map(|(_, bytes)| *bytes)
                .ok_or(BundleError::MissingPayload(address))?;
            let found = kur1ous_hash::sha256(bytes);
            if found != address {
                return Err(BundleError::AddressMismatch { expected: address, found });
            }
            carried.push((kind, bytes.to_vec()));
        }
        for (kind, bytes) in &carried {
            records.push(RecordSpec::new(*kind, VERSION, bytes));
        }
        Ok(build_container_multi(&records))
    }

    /// Read a bundle back: the manifest and its payloads, in the order the presets first named them.
    pub fn unpack(bytes: &[u8]) -> Result<(Library, Vec<([u8; 32], Vec<u8>)>), BundleError> {
        let index = Index::from_bytes(bytes);
        let header = index.header_copy().ok_or(BundleError::NotALibrary)?;
        let count = header.record_count as usize;
        let first = index.record(0).ok_or(BundleError::NotALibrary)?;
        if first.kind() != RecordKind::Library {
            return Err(BundleError::NotALibrary);
        }
        let manifest = index.payload_uncompressed(&first).ok_or(BundleError::NotALibrary)?;
        let manifest_hash = kur1ous_hash::sha256(&manifest);
        if manifest_hash != first.hash {
            return Err(BundleError::Member(MemberError::HashMismatch {
                kind: RecordKind::Library,
                expected: first.hash,
                found: manifest_hash,
            }));
        }
        let library: Library = serde_json::from_slice(&manifest).map_err(MemberError::from)?;
        library.validate()?;

        let expected = library.unique_presets();
        if count - 1 != expected.len() {
            return Err(BundleError::RecordOrder);
        }
        let mut payloads: Vec<([u8; 32], Vec<u8>)> = Vec::new();
        for (i, (address, kind)) in expected.iter().enumerate() {
            let record = index.record(i + 1).ok_or(BundleError::RecordOrder)?;
            if record.kind() != *kind {
                return Err(BundleError::RecordOrder);
            }
            let payload = index.payload_uncompressed(&record).ok_or(BundleError::RecordOrder)?;
            let found = kur1ous_hash::sha256(&payload);
            if found != record.hash {
                return Err(BundleError::Member(MemberError::HashMismatch {
                    kind: record.kind(),
                    expected: record.hash,
                    found,
                }));
            }
            if found != *address {
                return Err(BundleError::AddressMismatch { expected: *address, found });
            }
            payloads.push((*address, payload.into_owned()));
        }
        Ok((library, payloads))
    }
}

#[cfg(test)]
mod bundle_tests {
    use super::*;
    use kur1ous_index::record_kinds;

    fn library(look: [u8; 32], light: [u8; 32], material: [u8; 32]) -> Library {
        Library::new(
            "bundle",
            vec![
                Preset::new("day", ".krsz", look),
                Preset::new("soft", ".krsx", light),
                Preset::new("skin", ".krsmt", material),
                Preset::new("day_again", ".krsz", look),
            ],
        )
    }

    fn payloads() -> ((Vec<u8>, Vec<u8>, Vec<u8>), ([u8; 32], [u8; 32], [u8; 32])) {
        let (look, light, material) = (b"look payload".to_vec(), b"light payload".to_vec(), b"material payload".to_vec());
        let addresses = (
            kur1ous_hash::sha256(&look),
            kur1ous_hash::sha256(&light),
            kur1ous_hash::sha256(&material),
        );
        ((look, light, material), addresses)
    }

    #[test]
    fn a_bundle_round_trips_and_carries_each_payload_once() {
        let ((look, light, material), (look_address, light_address, material_address)) = payloads();
        let library = library(look_address, light_address, material_address);
        let bundled = library
            .bundle(&[(look_address, &look), (light_address, &light), (material_address, &material)])
            .expect("bundles");
        assert_eq!(
            record_kinds(&bundled).expect("kinds"),
            vec![RecordKind::Library, RecordKind::Look, RecordKind::Light, RecordKind::Material]
        );
        let (read, payloads) = Library::unpack(&bundled).expect("unpacks");
        assert_eq!(read, library);
        assert_eq!(
            payloads,
            vec![
                (look_address, look),
                (light_address, light),
                (material_address, material)
            ]
        );
    }

    #[test]
    fn a_missing_or_mismatched_payload_is_refused() {
        let ((look, light, _material), (look_address, light_address, material_address)) = payloads();
        let library = library(look_address, light_address, material_address);
        assert!(matches!(
            library.bundle(&[(look_address, &look), (light_address, &light)]).unwrap_err(),
            BundleError::MissingPayload(address) if address == material_address
        ));
        assert!(matches!(
            library
                .bundle(&[(look_address, b"wrong"), (light_address, &light), (material_address, b"m")])
                .unwrap_err(),
            BundleError::AddressMismatch { expected, .. } if expected == look_address
        ));
    }

    #[test]
    fn unpack_refuses_the_wrong_kind_and_a_foreign_record() {
        let ((look, _light, _material), (look_address, light_address, material_address)) = payloads();
        let library = library(look_address, light_address, material_address);
        let wrong_kind = build_container_multi(&[
            RecordSpec::new(RecordKind::Library, VERSION, &serde_json::to_vec(&library).expect("manifest")),
            RecordSpec::new(RecordKind::Light, VERSION, &look),
            RecordSpec::new(RecordKind::Light, VERSION, b"l"),
            RecordSpec::new(RecordKind::Material, VERSION, b"m"),
        ]);
        assert!(matches!(Library::unpack(&wrong_kind).unwrap_err(), BundleError::RecordOrder));
        let not_a_library = build_container_multi(&[RecordSpec::new(RecordKind::Cache, VERSION, b"{}")]);
        assert!(matches!(Library::unpack(&not_a_library).unwrap_err(), BundleError::NotALibrary));
    }

    #[test]
    fn bundle_manifest_decodes_directly_compresses_and_refuses_tampered_manifest() {
        let look = b"repetitive_look_payload_".repeat(12);
        let light = b"repetitive_light_payload_".repeat(12);
        let material = b"repetitive_material_payload_".repeat(12);
        let (look_addr, light_addr, mat_addr) = (
            kur1ous_hash::sha256(&look),
            kur1ous_hash::sha256(&light),
            kur1ous_hash::sha256(&material),
        );
        let lib = library(look_addr, light_addr, mat_addr);
        let bundled = lib
            .bundle(&[(look_addr, &look), (light_addr, &light), (mat_addr, &material)])
            .expect("bundles");

        assert_eq!(Library::decode(&bundled).expect("decode bundle manifest"), lib);
        let compressed = kur1ous_index::compress_container(&bundled).expect("compresses");
        let (read, payloads) = Library::unpack(&compressed).expect("unpacks compressed");
        assert_eq!(read, lib);
        assert_eq!(payloads, vec![(look_addr, look), (light_addr, light), (mat_addr, material)]);

        let mut tampered = bundled;
        let pos = tampered.windows(6).position(|w| w == b"bundle").expect("name");
        tampered[pos] = b'B';
        assert!(matches!(
            Library::unpack(&tampered),
            Err(BundleError::Member(MemberError::HashMismatch { kind: RecordKind::Library, .. }))
        ));
    }
}
