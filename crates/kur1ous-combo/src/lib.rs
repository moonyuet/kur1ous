//! Combo members: one file that holds a model, its geometry, the look, light, camera and layout
//! that finish it.
//!
//! A `.krsc` is a **bundle**: record 0 is the combo manifest and records 1..N are the payloads it
//! names, each under its own kind **in the manifest's order**. The manifest refers to each part by
//! content address, which does two jobs at once:
//!
//! - **A manifest-only file is valid.** The same bytes with only the first record describe a combo
//!   that lives in a store elsewhere, so a project index need not copy payloads to point at them.
//! - **A bundle can be checked.** `unpack` checks the records are the manifest's parts in order and
//!   hashes each payload, refusing one whose bytes are not what the reference named — so a bundle
//!   cannot silently hold a look that does not match its manifest.
//!
//! **Geometry and materials are payloads here too**, which is what makes a bundle self-contained
//! instead of a set of references with sidecars. A `.krsgeo` sits under its own kind (`0x0F`); the
//! `.krsmt` payloads a look binds are kept in the **look's binding order**, so a reader pairs them
//! with slots without guessing. Both are addressed by the hash of the **encoded payload in this
//! bundle**. For geometry that is deliberately *not* the model's `geometry_hash`: that one is the
//! hash of the canonical binary form, and equals the payload's hash only when the payload is binary.
//! The bundle says what its own bytes hash to; the model says what the canonical geometry is.
//!
//! Payloads are the **member payloads**, not nested containers. A `.krsm` container has an index
//! record and a header of its own; carrying that inside a bundle would repeat the framing and make
//! two places able to disagree about the same bytes.
//!
//! What a combo does *not* do is decide precedence or layering: a look assigned to a model is the
//! look-application flow's job, and this member only says which parts belong together.

use std::borrow::Cow;

use serde::{Deserialize, Serialize};

use kur1ous_index::{build_container_multi, MemberError, RecordKind, RecordSpec};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsc` containers claim.
pub const VERSION: u16 = 1;

/// One part a combo names, in the order a bundle stores it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Part {
    /// The part's name as the manifest calls it: `model`, `geometry`, `look`, `light`, `material`.
    pub name: &'static str,
    /// The record kind this part's payload carries.
    pub kind: RecordKind,
    /// The payload's content address.
    pub address: [u8; 32],
    /// Whether a combo needs it. A combo without a model is a look or a light, not a combo.
    pub required: bool,
}

/// A combo: a model, its geometry, and optionally the look, light and materials that complete it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Combo {
    pub name: String,
    /// Content address of the `.krsm` payload. Required.
    pub model: [u8; 32],
    /// Content address of the embedded `.krsgeo` payload, when the bundle carries geometry.
    ///
    /// The hash of the encoded payload, not the model's canonical geometry address — see the module
    /// docs: those are the same only for a binary payload.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub geometry: Option<[u8; 32]>,
    /// Content address of the `.krsz` payload, when the combo carries a look.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub look: Option<[u8; 32]>,
    /// Content address of the `.krsx` payload, when the combo carries a light rig.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub light: Option<[u8; 32]>,
    /// Content addresses of the embedded `.krsmt` payloads, in the look's binding order.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub materials: Vec<[u8; 32]>,
    /// Content addresses of the embedded KTX2 texture payloads — each the SHA-256 of the file's
    /// bytes, which is the same address a material's `textures` map names. After the materials.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub textures: Vec<[u8; 32]>,
    /// Content address of the embedded `.krsly` layout payload, when the combo carries transforms.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub layout: Option<[u8; 32]>,
    /// Content address of the embedded `.krscam` camera rig, when the combo carries cameras.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub camera: Option<[u8; 32]>,
}

impl Combo {
    /// A combo around `model` — the one part that is not optional.
    pub fn new(name: impl Into<String>, model: [u8; 32]) -> Self {
        Self {
            name: name.into(),
            model,
            geometry: None,
            look: None,
            light: None,
            materials: Vec::new(),
            textures: Vec::new(),
            layout: None,
            camera: None,
        }
    }

    pub fn with_geometry(mut self, geometry: [u8; 32]) -> Self {
        self.geometry = Some(geometry);
        self
    }

    pub fn with_look(mut self, look: [u8; 32]) -> Self {
        self.look = Some(look);
        self
    }

    pub fn with_light(mut self, light: [u8; 32]) -> Self {
        self.light = Some(light);
        self
    }

    /// Embed the look's materials, in its binding order.
    pub fn with_materials(mut self, materials: Vec<[u8; 32]>) -> Self {
        self.materials = materials;
        self
    }

    /// Embed KTX2 texture payloads, in the order they are stored after the materials.
    pub fn with_textures(mut self, textures: Vec<[u8; 32]>) -> Self {
        self.textures = textures;
        self
    }

    /// Embed a `.krsly` layout payload.
    pub fn with_layout(mut self, layout: [u8; 32]) -> Self {
        self.layout = Some(layout);
        self
    }

    /// Embed a `.krscam` camera-rig payload.
    pub fn with_camera(mut self, camera: [u8; 32]) -> Self {
        self.camera = Some(camera);
        self
    }

    /// The parts this combo names, required first, in bundle order.
    ///
    /// The order is the format's, not a map's: a reader and a writer that disagreed about it would
    /// produce different files for the same combo, and `unpack` checks the records against it.
    pub fn references(&self) -> Vec<Part> {
        let mut parts = vec![Part {
            name: "model",
            kind: RecordKind::Model,
            address: self.model,
            required: true,
        }];
        if let Some(address) = self.geometry {
            parts.push(Part {
                name: "geometry",
                kind: RecordKind::Geometry,
                address,
                required: false,
            });
        }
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
        for address in &self.materials {
            parts.push(Part {
                name: "material",
                kind: RecordKind::Material,
                address: *address,
                required: false,
            });
        }
        for address in &self.textures {
            parts.push(Part {
                name: "texture",
                kind: RecordKind::Texture,
                address: *address,
                required: false,
            });
        }
        if let Some(address) = self.layout {
            parts.push(Part {
                name: "layout",
                kind: RecordKind::Layout,
                address,
                required: false,
            });
        }
        if let Some(address) = self.camera {
            parts.push(Part {
                name: "camera",
                kind: RecordKind::Camera,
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
        real(self.model)
            && self.geometry.map_or(true, real)
            && self.look.map_or(true, real)
            && self.light.map_or(true, real)
            && self.materials.iter().all(|address| real(*address))
            && self.textures.iter().all(|address| real(*address))
            && self.layout.map_or(true, real)
            && self.camera.map_or(true, real)
    }

    /// Build this combo's manifest-only container: the first record and nothing else.
    ///
    /// This is what a store or a project index needs when the payloads live elsewhere.
    pub fn encode(&self) -> Result<Vec<u8>, BundleError> {
        self.check_references()?;
        kur1ous_index::encode_member(self).map_err(BundleError::Member)
    }

    /// Build a complete bundle: the manifest, then one record per part it names, in order.
    ///
    /// Each payload must be the bytes its reference names. A payload that does not match is refused
    /// rather than packed, because a bundle that disagrees with its own manifest is a file whose
    /// contents cannot be trusted by anything that reads it.
    pub fn bundle(&self, parts: &BundleParts<'_>) -> Result<Vec<u8>, BundleError> {
        self.check_references()?;
        let mut payloads: Vec<(&'static str, [u8; 32], &[u8])> =
            vec![("model", self.model, parts.model)];
        if let Some(part) =
            optional_part("geometry", self.geometry, parts.geometry)?
        {
            payloads.push(part);
        }
        if let Some(part) = optional_part("look", self.look, parts.look)? {
            payloads.push(part);
        }
        if let Some(part) = optional_part("light", self.light, parts.light)? {
            payloads.push(part);
        }
        if self.materials.len() != parts.materials.len() {
            return Err(match parts.materials.len() < self.materials.len() {
                true => BundleError::MissingPayload { part: "material" },
                false => BundleError::UnreferencedPayload { part: "material" },
            });
        }
        for (address, bytes) in self.materials.iter().zip(parts.materials) {
            payloads.push(("material", *address, bytes));
        }
        if self.textures.len() != parts.textures.len() {
            return Err(match parts.textures.len() < self.textures.len() {
                true => BundleError::MissingPayload { part: "texture" },
                false => BundleError::UnreferencedPayload { part: "texture" },
            });
        }
        for (address, bytes) in self.textures.iter().zip(parts.textures) {
            payloads.push(("texture", *address, bytes));
        }
        if let Some(part) = optional_part("layout", self.layout, parts.layout)? {
            payloads.push(part);
        }
        if let Some(part) = optional_part("camera", self.camera, parts.camera)? {
            payloads.push(part);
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
        let references = self.references();
        for (index, (_part, _address, bytes)) in payloads.iter().enumerate() {
            records.push(RecordSpec::new(references[index].kind, VERSION, bytes));
        }
        Ok(build_container_multi(&records))
    }

    fn check_references(&self) -> Result<(), BundleError> {
        if self.model.iter().all(|byte| *byte == 0) {
            return Err(BundleError::ZeroReference { part: "model" });
        }
        for (part, address) in [
            ("geometry", self.geometry),
            ("look", self.look),
            ("light", self.light),
            ("layout", self.layout),
            ("camera", self.camera),
        ] {
            if address.is_some_and(|address| address.iter().all(|byte| *byte == 0)) {
                return Err(BundleError::ZeroReference { part });
            }
        }
        if self
            .materials
            .iter()
            .any(|address| address.iter().all(|byte| *byte == 0))
        {
            return Err(BundleError::ZeroReference { part: "material" });
        }

if self
    .textures
    .iter()
    .any(|address| address.iter().all(|byte| *byte == 0))
{
    return Err(BundleError::ZeroReference { part: "texture" });
}
        Ok(())
    }
}

/// The payloads a bundle is built from: each the bytes its reference names.
///
/// Optional parts follow their manifest field: naming a geometry in the manifest and passing none is
/// a missing payload, and passing one the manifest does not name is an unreferenced payload. Either
/// way the bundle would disagree with its manifest, so both are refused.
#[derive(Clone, Copy, Debug, Default)]
pub struct BundleParts<'a> {
    /// The `.krsm` payload. Required, and must be present.
    pub model: &'a [u8],
    /// The `.krsgeo` payload, when the combo carries geometry.
    pub geometry: Option<&'a [u8]>,
    /// The `.krsz` payload, when the combo carries a look.
    pub look: Option<&'a [u8]>,
    /// The `.krsx` payload, when the combo carries a light rig.
    pub light: Option<&'a [u8]>,
    /// The `.krsmt` payloads, in the same order as the manifest's material addresses.
    pub materials: &'a [&'a [u8]],
    /// The KTX2 texture payloads, in the same order as the manifest's texture addresses.
    pub textures: &'a [&'a [u8]],
    /// The `.krsly` layout payload, when the combo carries one.
    pub layout: Option<&'a [u8]>,
    /// The `.krscam` camera-rig payload, when the combo carries one.
    pub camera: Option<&'a [u8]>,
}

/// Pair an optional manifest reference with the payload supplied for it.
fn optional_part<'a>(
    name: &'static str,
    address: Option<[u8; 32]>,
    payload: Option<&'a [u8]>,
) -> Result<Option<(&'static str, [u8; 32], &'a [u8])>, BundleError> {
    match (address, payload) {
        (Some(address), Some(bytes)) => Ok(Some((name, address, bytes))),
        (Some(_), None) => Err(BundleError::MissingPayload { part: name }),
        (None, Some(_)) => Err(BundleError::UnreferencedPayload { part: name }),
        (None, None) => Ok(None),
    }
}

/// The payloads a bundle holds, borrowed from its bytes (or owned when inflated).
#[derive(Clone, Debug, PartialEq)]
pub struct Unpacked<'a> {
    /// The manifest as record 0 described it.
    pub combo: Combo,
    /// The `.krsm` payload bytes.
    pub model: Cow<'a, [u8]>,
    /// The `.krsgeo` payload bytes, when the bundle carries geometry.
    pub geometry: Option<Cow<'a, [u8]>>,
    /// The `.krsz` payload bytes, when the combo carries a look.
    pub look: Option<Cow<'a, [u8]>>,
    /// The `.krsx` payload bytes, when the combo carries a light rig.
    pub light: Option<Cow<'a, [u8]>>,
    /// The `.krsmt` payload bytes, in the look's binding order.
    pub materials: Vec<Cow<'a, [u8]>>,
    /// The KTX2 texture payload bytes, in the manifest's texture order.
    pub textures: Vec<Cow<'a, [u8]>>,
    /// The `.krsly` layout payload bytes, when the bundle carries a layout.
    pub layout: Option<Cow<'a, [u8]>>,
    /// The `.krscam` camera-rig payload bytes, when the bundle carries cameras.
    pub camera: Option<Cow<'a, [u8]>>,
}

/// Read a bundle back, checking every record against the manifest.
///
/// The record kinds must be the manifest's parts **in order**; then each payload is hashed and
/// refused if it is not what the reference named. A manifest-only file is refused with
/// [`BundleError::MissingPayload`]: it is a valid `.krsc`, but this function promises a bundle's
/// contents and a manifest has none. That is deliberately different from [`Combo::decode`], which
/// reads the manifest alone.
pub fn unpack(bytes: &[u8]) -> Result<Unpacked<'_>, BundleError> {
    let index = kur1ous_index::Index::from_bytes(bytes);
    let header = index.header_copy().ok_or(BundleError::NotACombo)?;
    let count = header.record_count as usize;
    let first = index.record(0).ok_or(BundleError::NotACombo)?;
    if first.kind() != RecordKind::Combo {
        return Err(BundleError::NotACombo);
    }
    let manifest = index
        .payload_uncompressed(&first)
        .ok_or(BundleError::NotACombo)?;
    let manifest_hash = kur1ous_hash::sha256(&manifest);
    if manifest_hash != first.hash {
        return Err(BundleError::Member(MemberError::HashMismatch {
            kind: RecordKind::Combo,
            expected: first.hash,
            found: manifest_hash,
        }));
    }
    let combo: Combo = serde_json::from_slice(&manifest).map_err(BundleError::Json)?;

    let references = combo.references();
    // A manifest-only file is the common case, so report the first part that has no record rather
    // than a record-order mismatch: that is what the reader actually received.
    if count < 1 + references.len() {
        let next = references
            .get(count - 1)
            .map(|part| part.name)
            .unwrap_or("model");
        return Err(BundleError::MissingPayload { part: next });
    }
    if count > 1 + references.len() {
        return Err(BundleError::UnreferencedPayload { part: "record" });
    }

    let mut records = Vec::with_capacity(references.len());
    for i in 1..count {
        records.push(index.record(i).ok_or(BundleError::RecordOrder)?);
    }
    let expected: Vec<RecordKind> = references.iter().map(|part| part.kind).collect();
    let found: Vec<RecordKind> = records.iter().map(|record| record.kind()).collect();
    if expected != found {
        return Err(BundleError::RecordOrder);
    }

    let mut model = None;
    let mut geometry = None;
    let mut look = None;
    let mut light = None;
    let mut materials = Vec::new();
    let mut textures = Vec::new();
    let mut layout = None;
    let mut camera = None;
    for (part, record) in references.iter().zip(&records) {
        let payload = index
            .payload_uncompressed(record)
            .ok_or(BundleError::MissingPayload { part: part.name })?;
        let address = kur1ous_hash::sha256(&payload);
        if address != part.address {
            return Err(BundleError::AddressMismatch {
                part: part.name,
                expected: part.address,
                found: address,
            });
        }
        if address != record.hash {
            return Err(BundleError::Member(MemberError::HashMismatch {
                kind: record.kind(),
                expected: record.hash,
                found: address,
            }));
        }
        match part.name {
            "model" => model = Some(payload),
            "geometry" => geometry = Some(payload),
            "look" => look = Some(payload),
            "light" => light = Some(payload),
            "material" => materials.push(payload),
            "texture" => textures.push(payload),
            "layout" => layout = Some(payload),
            "camera" => camera = Some(payload),
            other => unreachable!("unknown part {other}"),
        }
    }
    Ok(Unpacked {
        combo,
        model: model.ok_or(BundleError::MissingPayload { part: "model" })?,
        geometry,
        look,
        light,
        materials,
        textures,
        layout,
        camera,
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
    /// The records are not the manifest's parts, in the manifest's order.
    RecordOrder,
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
            Self::RecordOrder => write!(
                f,
                "the bundle's records are not the manifest's parts: a combo's parts travel in the \
                 manifest's order"
            ),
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

    fn bytes(name: &str) -> Vec<u8> {
        format!("{{\"name\":\"{name}\"}}").into_bytes()
    }

    fn address(name: &str) -> [u8; 32] {
        kur1ous_hash::sha256(&bytes(name))
    }

    /// Model, geometry, look, light and two materials: every part a bundle can carry.
    fn full_combo() -> Combo {
        Combo::new("hero", address("model"))
            .with_geometry(address("geometry"))
            .with_look(address("look"))
            .with_light(address("light"))
            .with_materials(vec![address("skin"), address("cloth")])
    }

    /// The payloads `full_combo` names, in the same order.
    fn full_bundle() -> Vec<u8> {
        let model = bytes("model");
        let geometry = bytes("geometry");
        let look = bytes("look");
        let light = bytes("light");
        let skin = bytes("skin");
        let cloth = bytes("cloth");
        let materials: [&[u8]; 2] = [&skin, &cloth];
        full_combo()
            .bundle(&BundleParts {
                model: &model,
                geometry: Some(&geometry),
                look: Some(&look),
                light: Some(&light),
                materials: &materials,
                  textures: &[],
                  layout: None,
                  camera: None,
            })
            .expect("bundles")
    }

    #[test]
    fn a_manifest_round_trips_on_its_own() {
        let combo = full_combo();
        let written = combo.encode().expect("encodes");
        assert_eq!(Combo::decode(&written).expect("decodes"), combo);
        assert_eq!(
            kur1ous_index::record_kinds(&written),
            Some(vec![RecordKind::Combo]),
            "a manifest-only file is one record"
        );
    }

    #[test]
    fn a_bundle_carries_every_part_in_order() {
        let bundle = full_bundle();
        assert_eq!(
            kur1ous_index::record_kinds(&bundle),
            Some(vec![
                RecordKind::Combo,
                RecordKind::Model,
                RecordKind::Geometry,
                RecordKind::Look,
                RecordKind::Light,
                RecordKind::Material,
                RecordKind::Material,
            ])
        );
        let unpacked = unpack(&bundle).expect("unpacks");
        assert_eq!(unpacked.combo, full_combo());
        assert_eq!(unpacked.model.as_ref(), bytes("model").as_slice());
        assert_eq!(unpacked.geometry.as_deref(), Some(bytes("geometry").as_slice()));
        assert_eq!(unpacked.look.as_deref(), Some(bytes("look").as_slice()));
        assert_eq!(unpacked.light.as_deref(), Some(bytes("light").as_slice()));
        assert_eq!(
            unpacked.materials.iter().map(|m| m.as_ref()).collect::<Vec<_>>(),
            vec![bytes("skin").as_slice(), bytes("cloth").as_slice()]
        );
    }

    #[test]
    fn the_manifest_decodes_from_a_full_bundle_too() {
        assert_eq!(Combo::decode(&full_bundle()).expect("first record"), full_combo());
    }

    #[test]
    fn references_are_in_bundle_order() {
        assert_eq!(
            full_combo().names(),
            vec!["model", "geometry", "look", "light", "material", "material"]
        );
        let combo = Combo::new("m", address("model"));
        assert_eq!(combo.names(), vec!["model"]);
    }

    #[test]
    fn optional_parts_can_be_omitted() {
        let model = bytes("model");
        let combo = Combo::new("model_only", address("model"));
        let bundle = combo
            .bundle(&BundleParts { model: &model, ..Default::default() })
            .expect("bundles");
        let unpacked = unpack(&bundle).expect("unpacks");
        assert_eq!(unpacked.geometry, None);
        assert_eq!(unpacked.look, None);
        assert_eq!(unpacked.light, None);
        assert!(unpacked.materials.is_empty());
    }

    #[test]
    fn geometry_can_travel_without_a_look() {
        let model = bytes("model");
        let geometry = bytes("geometry");
        let combo = Combo::new("geo_only", address("model")).with_geometry(address("geometry"));
        let bundle = combo
            .bundle(&BundleParts {
                model: &model,
                geometry: Some(&geometry),
                ..Default::default()
            })
            .expect("bundles");
        let unpacked = unpack(&bundle).expect("unpacks");
        assert_eq!(unpacked.geometry.as_deref(), Some(geometry.as_slice()));
        assert_eq!(unpacked.look, None);
    }

    #[test]
    fn a_payload_that_is_not_the_referenced_bytes_is_refused() {
        let model = bytes("model");
        let combo = Combo::new("hero", address("model")).with_look(address("look"));
        let error = combo
            .bundle(&BundleParts {
                model: &model,
                look: Some(b"not the look"),
                ..Default::default()
            })
            .expect_err("a look that does not match its reference");
        assert!(error.to_string().contains("does not match"), "{error}");
        assert!(error.to_string().contains("look"), "{error}");
    }

    #[test]
    fn a_geometry_payload_that_does_not_match_is_refused() {
        let model = bytes("model");
        let combo = Combo::new("geo", address("model")).with_geometry(address("geometry"));
        let error = combo
            .bundle(&BundleParts {
                model: &model,
                geometry: Some(b"other geometry"),
                ..Default::default()
            })
            .expect_err("geometry that does not match its reference");
        assert!(error.to_string().contains("geometry"), "{error}");
    }

    #[test]
    fn named_parts_with_no_payload_are_refused() {
        let model = bytes("model");
        let error = full_combo()
            .bundle(&BundleParts { model: &model, ..Default::default() })
            .expect_err("the manifest names more than the model");
        assert!(error.to_string().contains("no payload"), "{error}");
    }

    #[test]
    fn a_geometry_the_manifest_does_not_name_is_refused() {
        let model = bytes("model");
        let combo = Combo::new("model_only", address("model"));
        let error = combo
            .bundle(&BundleParts {
                model: &model,
                geometry: Some(b"unreferenced"),
                ..Default::default()
            })
            .expect_err("a geometry the manifest does not name");
        assert!(error.to_string().contains("does not name one"), "{error}");
    }

    #[test]
    fn the_material_count_must_match_the_manifest() {
        let model = bytes("model");
        let combo = Combo::new("mat", address("model"))
            .with_materials(vec![address("skin"), address("cloth")]);
        let skin = bytes("skin");
        let fewer: [&[u8]; 1] = [&skin];
        let error = combo
            .bundle(&BundleParts { model: &model, materials: &fewer, ..Default::default() })
            .expect_err("one material where the manifest names two");
        assert!(error.to_string().contains("material"), "{error}");

        let more = full_combo();
        let skin = bytes("skin");
        let cloth = bytes("cloth");
        let extra = bytes("extra");
        let too_many: [&[u8]; 3] = [&skin, &cloth, &extra];
        let error = more
            .bundle(&BundleParts {
                model: &bytes("model"),
                geometry: Some(&bytes("geometry")),
                look: Some(&bytes("look")),
                light: Some(&bytes("light")),
                materials: &too_many,
                  textures: &[],
                  layout: None,
                  camera: None,
            })
            .expect_err("three materials where the manifest names two");
        assert!(error.to_string().contains("does not name one"), "{error}");
    }

    #[test]
    fn a_bundle_whose_records_are_out_of_order_is_refused() {
        let combo = Combo::new("hero", address("model")).with_look(address("look"));
        let manifest = serde_json::to_vec(&combo).expect("manifest");
        let model = bytes("model");
        let look = bytes("look");
        let swapped = build_container_multi(&[
            RecordSpec::new(RecordKind::Combo, VERSION, &manifest),
            RecordSpec::new(RecordKind::Look, VERSION, &look),
            RecordSpec::new(RecordKind::Model, VERSION, &model),
        ]);
        match unpack(&swapped) {
            Err(BundleError::RecordOrder) => {}
            other => panic!("expected a record-order refusal, got {other:?}"),
        }
    }

    #[test]
    fn a_placeholder_reference_is_refused_before_it_is_written() {
        let combo = Combo::new("nothing", [0u8; 32]);
        assert!(!combo.has_real_references());
        let error = combo.encode().expect_err("a zero model names nothing");
        assert!(error.to_string().contains("all zeroes"), "{error}");

        let with_geometry = Combo::new("half", address("model")).with_geometry([0u8; 32]);
        assert!(with_geometry.encode().is_err());

        let with_material = Combo::new("half", address("model")).with_materials(vec![[0u8; 32]]);
        assert!(!with_material.has_real_references());
        assert!(with_material.encode().is_err());
    }

    #[test]
    fn a_manifest_only_file_is_not_a_bundle() {
        let written = full_combo().encode().expect("encodes");
        match unpack(&written) {
            Err(BundleError::MissingPayload { part }) => assert_eq!(part, "model"),
            other => panic!("expected a missing payload, got {other:?}"),
        }
    }

    #[test]
    fn a_file_whose_first_record_is_not_a_combo_is_refused() {
        let other = build_container_multi(&[RecordSpec::new(RecordKind::Model, VERSION, b"{}")]);
        assert!(matches!(unpack(&other), Err(BundleError::NotACombo)));
    }

    #[test]
    fn the_address_is_the_manifest_hash_and_not_the_bundle_hash() {
        let combo = full_combo();
        let manifest = combo.encode().expect("encodes");
        let bundle = full_bundle();
        assert_eq!(combo.address().unwrap(), full_combo().address().unwrap());
        assert_ne!(manifest.len(), bundle.len());
    }

    #[test]
    fn compressed_and_unaligned_bundles_unpack_and_tampered_manifest_is_refused() {
        let model_bytes = b"repetitive_model_payload_".repeat(16);
        let look_bytes = b"repetitive_look_payload_".repeat(16);
        let combo = Combo::new("hero", kur1ous_hash::sha256(&model_bytes))
            .with_look(kur1ous_hash::sha256(&look_bytes));
        let bundle = combo
            .bundle(&BundleParts {
                model: &model_bytes,
                look: Some(&look_bytes),
                ..Default::default()
            })
            .expect("bundles");

        let compressed = kur1ous_index::compress_container(&bundle).expect("compresses");
        let unpacked = unpack(&compressed).expect("unpacks compressed");
        assert_eq!(unpacked.combo, combo);
        assert_eq!(unpacked.model.as_ref(), model_bytes.as_slice());
        assert_eq!(unpacked.look.as_deref(), Some(look_bytes.as_slice()));

        let mut unaligned = vec![0xAA];
        unaligned.extend_from_slice(&bundle);
        assert_eq!(unpack(&unaligned[1..]).expect("unaligned unpack").combo, combo);

        let mut tampered = bundle;
        let pos = tampered
            .windows(4)
            .position(|w| w == b"hero")
            .expect("name in manifest");
        tampered[pos] = b'H';
        assert!(matches!(
            unpack(&tampered),
            Err(BundleError::Member(MemberError::HashMismatch { kind: RecordKind::Combo, .. }))
        ));
    }


    #[test]
    fn textures_embed_after_the_materials() {
        let model = bytes("model");
        let material = bytes("material");
        let texture = b"KTX2 payload";
        let material_address = kur1ous_hash::sha256(&material);
        let texture_address = kur1ous_hash::sha256(texture);
        let combo = Combo::new("textured", kur1ous_hash::sha256(&model))
            .with_materials(vec![material_address])
            .with_textures(vec![texture_address]);
        assert_eq!(combo.names(), vec!["model", "material", "texture"]);
        let materials: [&[u8]; 1] = [&material];
        let textures: [&[u8]; 1] = [texture];
        let bundled = combo
            .bundle(&BundleParts {
                model: &model,
                materials: &materials,
                textures: &textures,
                ..Default::default()
            })
            .expect("bundles");
        assert_eq!(
            kur1ous_index::record_kinds(&bundled).expect("kinds"),
            vec![RecordKind::Combo, RecordKind::Model, RecordKind::Material, RecordKind::Texture]
        );
        let unpacked = unpack(&bundled).expect("unpacks");
        assert_eq!(unpacked.textures.len(), 1);
        assert_eq!(unpacked.textures[0].as_ref(), texture);
        assert!(matches!(
            combo.bundle(&BundleParts {
                model: &model,
                materials: &materials,
                ..Default::default()
            })
            .unwrap_err(),
            BundleError::MissingPayload { part: "texture" }
        ));
    }
}
