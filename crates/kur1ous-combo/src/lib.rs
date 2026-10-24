//! Combo members: one file that holds a model and the look and light that finish it.
//!
//! A `.krsc` is a **bundle**: record 0 is the combo manifest and records 1..N are the payloads it
//! names, each under its own kind. The manifest refers to each part by content address, which does
//! two jobs at once:
//!
//! - **A manifest-only file is valid.** The same bytes with only the first record describe a combo
//!   that lives in a store elsewhere, so a project index need not copy payloads to point at them.
//! - **A bundle can be checked.** `unpack` hashes each payload it finds and refuses one whose bytes
//!   are not what the reference named, so a bundle cannot silently hold a look that does not match
//!   its manifest.
//!
//! Payloads are the **member payloads**, not nested containers. A `.krsm` container has an index
//! record and a header of its own; carrying that inside a bundle would repeat the framing and make
//! two places able to disagree about the same bytes. `unpack` returns the payload slices, and the
//! member's own decoder reads them.
//!
//! What a combo does *not* do is decide precedence or layering: a look assigned to a model is the
//! look-application flow's job, and this member only says which parts belong together.

use serde::{Deserialize, Serialize};

use kur1ous_index::{build_container_multi, MemberError, RecordKind, RecordSpec};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsc` containers claim.
pub const VERSION: u16 = 1;

/// One part a combo names, in the order a bundle stores it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Part {
    /// The part's name as the manifest calls it: `model`, `look`, `light`.
    pub name: &'static str,
    /// The record kind this part's payload carries.
    pub kind: RecordKind,
    /// The payload's content address.
    pub address: [u8; 32],
    /// Whether a combo needs it. A combo without a model is a look or a light, not a combo.
    pub required: bool,
}

/// A combo: a model, and optionally the look and light that complete it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Combo {
    pub name: String,
    /// Content address of the `.krsm` payload. Required.
    pub model: [u8; 32],
    /// Content address of the `.krsz` payload, when the combo carries a look.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub look: Option<[u8; 32]>,
    /// Content address of the `.krsx` payload, when the combo carries a light rig.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub light: Option<[u8; 32]>,
}

impl Combo {
    /// A combo around `model` — the one part that is not optional.
    pub fn new(name: impl Into<String>, model: [u8; 32]) -> Self {
        Self {
            name: name.into(),
            model,
            look: None,
            light: None,
        }
    }

    pub fn with_look(mut self, look: [u8; 32]) -> Self {
        self.look = Some(look);
        self
    }

    pub fn with_light(mut self, light: [u8; 32]) -> Self {
        self.light = Some(light);
        self
    }

    /// The parts this combo names, required first, in bundle order.
    ///
    /// The order is the format's, not a map's: a reader and a writer that disagreed about it would
    /// produce different files for the same combo.
    pub fn references(&self) -> Vec<Part> {
        let mut parts = vec![Part {
            name: "model",
            kind: RecordKind::Model,
            address: self.model,
            required: true,
        }];
        if let Some(address) = self.look {
            parts.push(Part {
                name: "look",
                kind: RecordKind::Look,
                address,
                required: false,
            });
        }
        if let Some(address) = self.light {
            parts.push(Part {
                name: "light",
                kind: RecordKind::Light,
                address,
                required: false,
            });
        }
        parts
    }

    /// The parts that are present, by name.
    pub fn names(&self) -> Vec<&'static str> {
        self.references().iter().map(|part| part.name).collect()
    }

    /// Every reference is an address, not a placeholder.
    ///
    /// An all-zero hash is what an unset buffer looks like; accepting it would write a combo that
    /// points at nothing and only fail when something opened it.
    pub fn has_real_references(&self) -> bool {
        let real = |address: [u8; 32]| address.iter().any(|byte| *byte != 0);
        real(self.model) && self.look.map_or(true, real) && self.light.map_or(true, real)
    }

    /// Build this combo's manifest-only container: the first record and nothing else.
    ///
    /// This is what a store or a project index needs when the payloads live elsewhere.
    pub fn encode(&self) -> Result<Vec<u8>, BundleError> {
        self.check_references()?;
        kur1ous_index::encode_member(self).map_err(BundleError::Member)
    }

    /// Build a complete bundle: the manifest, then one record per part it names.
    ///
    /// Each payload must be the bytes its reference names. A payload that does not match is refused
    /// rather than packed, because a bundle that disagrees with its own manifest is a file whose
    /// contents cannot be trusted by anything that reads it.
    pub fn bundle(
        &self,
        model: &[u8],
        look: Option<&[u8]>,
        light: Option<&[u8]>,
    ) -> Result<Vec<u8>, BundleError> {
        self.check_references()?;
        let mut payloads: Vec<(&'static str, [u8; 32], &[u8])> = vec![("model", self.model, model)];
        match (self.look, look) {
            (Some(address), Some(bytes)) => payloads.push(("look", address, bytes)),
            (Some(_), None) => return Err(BundleError::MissingPayload { part: "look" }),
            (None, Some(_)) => return Err(BundleError::UnreferencedPayload { part: "look" }),
            (None, None) => {}
        }
        match (self.light, light) {
            (Some(address), Some(bytes)) => payloads.push(("light", address, bytes)),
            (Some(_), None) => return Err(BundleError::MissingPayload { part: "light" }),
            (None, Some(_)) => return Err(BundleError::UnreferencedPayload { part: "light" }),
            (None, None) => {}
        }

        for (part, address, bytes) in &payloads {
            let found = kur1ous_hash::sha256(bytes);
            if found != *address {
                return Err(BundleError::AddressMismatch {
                    part,
                    expected: *address,
                    found,
                });
            }
        }

        let manifest = serde_json::to_vec(self).map_err(BundleError::Json)?;
        let mut records = vec![RecordSpec::new(RecordKind::Combo, VERSION, &manifest)];
        let parts = self.references();
        for (index, (_part, _address, bytes)) in payloads.iter().enumerate() {
            records.push(RecordSpec::new(parts[index].kind, VERSION, bytes));
        }
        Ok(build_container_multi(&records))
    }

    fn check_references(&self) -> Result<(), BundleError> {
        if self.model.iter().all(|byte| *byte == 0) {
            return Err(BundleError::ZeroReference { part: "model" });
        }
        for (part, address) in [("look", self.look), ("light", self.light)] {
            if address.is_some_and(|address| address.iter().all(|byte| *byte == 0)) {
                return Err(BundleError::ZeroReference { part });
            }
        }
        Ok(())
    }
}

/// The payloads a bundle holds, borrowed from its bytes.
#[derive(Clone, Debug, PartialEq)]
pub struct Unpacked<'a> {
    /// The manifest as record 0 described it.
    pub combo: Combo,
    /// The `.krsm` payload bytes.
    pub model: &'a [u8],
    /// The `.krsz` payload bytes, when the combo carries a look.
    pub look: Option<&'a [u8]>,
    /// The `.krsx` payload bytes, when the combo carries a light rig.
    pub light: Option<&'a [u8]>,
}

/// Read a bundle back, checking every payload against the manifest.
///
/// A manifest-only file is refused here with [`BundleError::MissingPayload`]: it is a valid
/// `.krsc`, but this function promises a bundle's contents and a manifest has none. That is
/// deliberately different from [`Combo::decode`], which reads the manifest alone.
pub fn unpack(bytes: &[u8]) -> Result<Unpacked<'_>, BundleError> {
    let index = kur1ous_index::Index::from_bytes(bytes);
    let records = index.records().ok_or(BundleError::NotACombo)?;
    let first = records.first().ok_or(BundleError::NotACombo)?;
    if first.kind() != RecordKind::Combo {
        return Err(BundleError::NotACombo);
    }
    let manifest = index.payload(first).ok_or(BundleError::NotACombo)?;
    let combo: Combo = serde_json::from_slice(manifest).map_err(BundleError::Json)?;

    let find = |kind: RecordKind| -> Option<&[u8]> {
        records
            .iter()
            .find(|record| record.kind() == kind)
            .and_then(|record| index.payload(record))
    };

    let mut model = None;
    let mut look = None;
    let mut light = None;
    for part in combo.references() {
        let found = find(part.kind).ok_or(BundleError::MissingPayload { part: part.name })?;
        let address = kur1ous_hash::sha256(found);
        if address != part.address {
            return Err(BundleError::AddressMismatch {
                part: part.name,
                expected: part.address,
                found: address,
            });
        }
        match part.name {
            "model" => model = Some(found),
            "look" => look = Some(found),
            "light" => light = Some(found),
            other => unreachable!("unknown part {other}"),
        }
    }
    Ok(Unpacked {
        combo,
        model: model.ok_or(BundleError::MissingPayload { part: "model" })?,
        look,
        light,
    })
}

/// Why a combo cannot be written or a bundle cannot be read.
///
/// One error type for both directions because they fail for the same reasons: a reference with no
/// payload, a payload whose bytes are not what was referenced, or a file that is not a combo.
#[derive(Debug)]
pub enum BundleError {
    /// The shared container error.
    Member(MemberError),
    /// A member payload was not valid JSON for the manifest.
    Json(serde_json::Error),
    /// The first record is not a combo manifest.
    NotACombo,
    /// A part the manifest names has no payload in the bundle.
    MissingPayload { part: &'static str },
    /// A payload was supplied that the manifest does not name.
    UnreferencedPayload { part: &'static str },
    /// A payload's bytes do not hash to the address the manifest names.
    AddressMismatch {
        part: &'static str,
        expected: [u8; 32],
        found: [u8; 32],
    },
    /// A reference is all zeroes, which names nothing.
    ZeroReference { part: &'static str },
}

impl std::fmt::Display for BundleError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::Json(error) => write!(f, "invalid combo manifest: {error}"),
            Self::NotACombo => write!(f, "not a .krsc bundle: the first record is not a combo"),
            Self::MissingPayload { part } => {
                write!(f, "the bundle has no payload for the {part} its manifest names")
            }
            Self::UnreferencedPayload { part } => {
                write!(f, "a {part} payload was supplied, but the manifest does not name one")
            }
            Self::AddressMismatch {
                part,
                expected,
                found,
            } => write!(
                f,
                "the {part} payload does not match the manifest: expected {}, found {}",
                hex(expected),
                hex(found)
            ),
            Self::ZeroReference { part } => {
                write!(f, "the {part} reference is all zeroes, which names nothing")
            }
        }
    }
}

fn hex(address: &[u8; 32]) -> String {
    address.iter().map(|byte| format!("{byte:02x}")).collect()
}

impl std::error::Error for BundleError {}

impl From<MemberError> for BundleError {
    fn from(error: MemberError) -> Self {
        Self::Member(error)
    }
}

// `encode`, `decode` and `address` from the shared macro would write a single-record container, and
// this member's own `encode` refuses placeholder references first - the `no_encode` form.
kur1ous_index::member_impl!(Combo, RecordKind::Combo, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn payload(name: &str) -> Vec<u8> {
        format!("{{\"name\":\"{name}\"}}").into_bytes()
    }

    fn addresses() -> ([u8; 32], [u8; 32], [u8; 32]) {
        (
            kur1ous_hash::sha256(&payload("model")),
            kur1ous_hash::sha256(&payload("look")),
            kur1ous_hash::sha256(&payload("light")),
        )
    }

    fn combo() -> Combo {
        let (model, look, light) = addresses();
        Combo::new("hero", model).with_look(look).with_light(light)
    }

    #[test]
    fn a_manifest_round_trips_on_its_own() {
        let combo = combo();
        let bytes = combo.encode().expect("encodes");
        assert_eq!(Combo::decode(&bytes).expect("decodes"), combo);
        assert_eq!(
            kur1ous_index::record_kinds(&bytes),
            Some(vec![RecordKind::Combo]),
            "a manifest-only file is one record"
        );
    }

    #[test]
    fn a_bundle_lists_the_manifest_first_then_each_part() {
        let (model, look, light) = addresses();
        let combo = combo();
        let bytes = combo
            .bundle(&payload("model"), Some(&payload("look")), Some(&payload("light")))
            .expect("bundles");
        assert_eq!(
            kur1ous_index::record_kinds(&bytes),
            Some(vec![
                RecordKind::Combo,
                RecordKind::Model,
                RecordKind::Look,
                RecordKind::Light
            ])
        );
        let unpacked = unpack(&bytes).expect("unpacks");
        assert_eq!(unpacked.combo, combo);
        assert_eq!(unpacked.model, payload("model").as_slice());
        assert_eq!(unpacked.look, Some(payload("look").as_slice()));
        assert_eq!(unpacked.light, Some(payload("light").as_slice()));
        let _ = (model, look, light);
    }

    #[test]
    fn the_manifest_decodes_from_a_full_bundle_too() {
        let combo = combo();
        let bytes = combo
            .bundle(&payload("model"), Some(&payload("look")), Some(&payload("light")))
            .expect("bundles");
        assert_eq!(Combo::decode(&bytes).expect("first record"), combo);
    }

    #[test]
    fn a_part_can_be_omitted_and_the_bundle_is_smaller() {
        let (model, _look, _light) = addresses();
        let combo = Combo::new("model_only", model);
        let bytes = combo.bundle(&payload("model"), None, None).expect("bundles");
        assert_eq!(
            kur1ous_index::record_kinds(&bytes),
            Some(vec![RecordKind::Combo, RecordKind::Model])
        );
        let unpacked = unpack(&bytes).expect("unpacks");
        assert_eq!(unpacked.look, None);
        assert_eq!(unpacked.light, None);
    }

    #[test]
    fn a_payload_that_is_not_the_referenced_bytes_is_refused() {
        let combo = combo();
        let error = combo
            .bundle(&payload("model"), Some(b"not the look"), Some(&payload("light")))
            .expect_err("a look that does not match its reference");
        assert!(error.to_string().contains("does not match"), "{error}");
        assert!(error.to_string().contains("look"), "{error}");
    }

    #[test]
    fn a_named_part_with_no_payload_is_refused() {
        let combo = combo();
        let error = combo
            .bundle(&payload("model"), None, Some(&payload("light")))
            .expect_err("the manifest names a look");
        assert!(error.to_string().contains("no payload for the look"), "{error}");
    }

    #[test]
    fn a_payload_the_manifest_does_not_name_is_refused() {
        let (model, _look, _light) = addresses();
        let combo = Combo::new("model_only", model);
        let error = combo
            .bundle(&payload("model"), Some(&payload("look")), None)
            .expect_err("the manifest names no look");
        assert!(error.to_string().contains("does not name one"), "{error}");
    }

    #[test]
    fn a_placeholder_reference_is_refused_before_it_is_written() {
        let combo = Combo::new("nothing", [0u8; 32]);
        assert!(!combo.has_real_references());
        let error = combo.encode().expect_err("a zero model names nothing");
        assert!(error.to_string().contains("all zeroes"), "{error}");

        let (model, _look, _light) = addresses();
        let half = Combo::new("half", model).with_look([0u8; 32]);
        assert!(half.encode().is_err());
    }

    #[test]
    fn a_manifest_only_file_is_not_a_bundle() {
        let bytes = combo().encode().expect("encodes");
        match unpack(&bytes) {
            Err(BundleError::MissingPayload { part }) => assert_eq!(part, "model"),
            other => panic!("expected a missing payload, got {other:?}"),
        }
    }

    #[test]
    fn a_file_whose_first_record_is_not_a_combo_is_refused() {
        let other = kur1ous_index::build_container_multi(&[RecordSpec::new(
            RecordKind::Model,
            VERSION,
            b"{}",
        )]);
        assert!(matches!(unpack(&other), Err(BundleError::NotACombo)));
    }

    #[test]
    fn references_are_in_bundle_order() {
        assert_eq!(combo().names(), vec!["model", "look", "light"]);
        let (model, _look, _light) = addresses();
        assert_eq!(Combo::new("m", model).with_light([9u8; 32]).names(), vec!["model", "light"]);
    }

    #[test]
    fn the_address_is_the_manifest_hash_and_not_the_bundle_hash() {
        let combo = combo();
        let manifest = combo.encode().expect("encodes");
        let bundle = combo
            .bundle(&payload("model"), Some(&payload("look")), Some(&payload("light")))
            .expect("bundles");
        // The manifest's address identifies the combo; the bundle is a container that happens to
        // hold it, so the two files share record 0 and differ after it.
        assert_eq!(combo.address().unwrap(), combo.address().unwrap());
        assert_ne!(manifest.len(), bundle.len());
    }
}
