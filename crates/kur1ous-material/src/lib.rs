//! `.krsmt` — a material definition: the payload a `.krsz` binding points at.
//!
//! A look records *addresses* (`MaterialBinding.material_hash`), but until this member
//! existed nothing in the family could produce one — applying a look meant handing the
//! importer a map of invented hashes to definitions, which is why the material layer could
//! bind a look across four DCCs and still not *carry* the materials it referred to. The
//! content address of a material definition **is** the hash a look binds, so a store of
//! `.krsmt` files resolves a look with no hand-written mapping.
//!
//! The payload is deterministic on purpose: field order is fixed and both maps are
//! `BTreeMap`, because the address has to come out the same for the same material however
//! the caller built it.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use kur1ous_index::{decode_member, encode_member, Member, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// Member version for `.krsmt`.
pub const VERSION: u16 = 1;

/// A material: kur1ous's canonical channels plus texture references.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Material {
    /// Display name. A store indexes by this too, because artists ask for `skin`, not hex.
    pub name: String,
    /// Free-form shader hint for the host — `"principled"`, `"materialx"`, … — with an
    /// empty string meaning "use whatever this integration defaults to".
    #[serde(default)]
    pub shader: String,
    /// Texture references by canonical channel: a texture's content address, or a path
    /// while texture payloads are still deferred.
    #[serde(default)]
    pub textures: BTreeMap<String, String>,
    /// Canonical channel values. A colour is three numbers, the rest are scalars — the
    /// shape every integration already reads through `as_rgb`/`as_scalar`.
    #[serde(default)]
    pub values: BTreeMap<String, Value>,
    /// Optional per-channel texture colour space overrides (`"srgb"`, `"raw"`, ...).
    /// Omitted when empty so existing payloads keep their exact bytes and addresses.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub colorspaces: BTreeMap<String, String>,
}

impl Material {
    /// A material with nothing set but its name.
    pub fn new(name: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            ..Default::default()
        }
    }

    /// Set a canonical channel value.
    ///
    /// Takes anything that converts into a JSON value, so a fixture can write `0.35` where a
    /// caller with an existing `Value` can pass that instead.
    pub fn with_value(mut self, channel: impl Into<String>, value: impl Into<Value>) -> Self {
        self.values.insert(channel.into(), value.into());
        self
    }

    /// Point a canonical channel at a texture.
    pub fn with_texture(mut self, channel: impl Into<String>, reference: impl Into<String>) -> Self {
        self.textures.insert(channel.into(), reference.into());
        self
    }

    /// Set the host shader hint.
    pub fn with_shader(mut self, shader: impl Into<String>) -> Self {
        self.shader = shader.into();
        self
    }

    /// Set a texture channel's colour space (`"srgb"`, `"raw"`, ...).
    pub fn with_colorspace(
        mut self,
        channel: impl Into<String>,
        colorspace: impl Into<String>,
    ) -> Self {
        self.colorspaces.insert(channel.into(), colorspace.into());
        self
    }

    /// Build a complete `.krsmt` container.
    pub fn encode(&self) -> Result<Vec<u8>, DecodeError> {
        encode_member(self)
    }

    /// Decode a `.krsmt` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        decode_member(bytes)
    }

    /// The material's content address — the value a `.krsz` binding carries for it.
    ///
    /// Available without building a container, because a look fixture or a capture path wants
    /// the address itself rather than a file.
    pub fn address(&self) -> Result<[u8; 32], DecodeError> {
        kur1ous_index::member_address(self)
    }
}

impl Member for Material {
    const KIND: RecordKind = RecordKind::Material;
    const VERSION: u16 = VERSION;
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn sample() -> Material {
        Material::new("skin")
            .with_value("color", json!([0.8, 0.2, 0.2]))
            .with_value("roughness", json!(0.35))
            .with_texture("color", "skin_albedo.png")
    }

    #[test]
    fn round_trips() {
        let material = sample();
        let bytes = material.encode().expect("encode");
        assert_eq!(Material::decode(&bytes).expect("decode"), material);
    }

    #[test]
    fn the_address_does_not_depend_on_insertion_order() {
        // A look binds the address, so the same material has to encode to the same bytes
        // however the caller happened to build it.
        let one = Material::new("skin")
            .with_value("roughness", json!(0.35))
            .with_value("color", json!([0.8, 0.2, 0.2]))
            .with_texture("color", "skin_albedo.png");
        assert_eq!(one.encode().unwrap(), sample().encode().unwrap());
    }

    #[test]
    fn a_different_material_is_a_different_address() {
        let other = sample().with_value("roughness", json!(0.4));
        assert_ne!(sample().encode().unwrap(), other.encode().unwrap());
    }

    #[test]
    fn it_is_not_a_look() {
        // Refusing another kind by name is what lets a store trust what it loads.
        let lookish =
            kur1ous_index::build_container(RecordKind::Look.as_byte(), 1, b"{}", [0u8; 32]);
        let error = Material::decode(&lookish).expect_err("a look is not a material");
        assert!(error.to_string().contains(".krsmt"), "{error}");
    }

    #[test]
    fn colorspaces_round_trip_and_omit_when_empty() {
        let plain = sample();
        let plain_json = serde_json::to_string(&plain).expect("json");
        assert!(!plain_json.contains("colorspaces"));

        let mat = sample()
            .with_texture("normal", "skin_nrm.exr")
            .with_colorspace("color", "srgb")
            .with_colorspace("normal", "raw");
        let back = Material::decode(&mat.encode().expect("encode")).expect("decode");
        assert_eq!(back, mat);
        assert_eq!(back.colorspaces.get("normal").map(String::as_str), Some("raw"));
    }
}
