//! `.krsz` — textures + material bindings (v0.1).

use serde::{Deserialize, Serialize};

use kur1ous_index::{decode_member, encode_member, Member, RecordKind};

/// Member version for `.krsz`.
pub const VERSION: u16 = 1;

/// A look: materials and textures bound into a model's material slots.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Look {
    pub name: String,
    /// One binding per filled material slot.
    pub bindings: Vec<MaterialBinding>,
}

/// A material bound to a named slot, with its texture channels.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct MaterialBinding {
    /// Material-slot name on the target model.
    pub slot: String,
    /// Content address of the material.
    pub material_hash: [u8; 32],
    /// Texture channels used by the material.
    pub textures: Vec<TextureRef>,
}

/// A texture bound to a named channel.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TextureRef {
    pub channel: String,
    pub texture_hash: [u8; 32],
}

impl Member for Look {
    const KIND: RecordKind = RecordKind::Look;
    const VERSION: u16 = VERSION;
}

impl Look {
    pub fn new(name: impl Into<String>, bindings: Vec<MaterialBinding>) -> Self {
        Self {
            name: name.into(),
            bindings,
        }
    }

    /// Build a complete `.krsz` container.
    pub fn encode(&self) -> Result<Vec<u8>, DecodeError> {
        encode_member(self)
    }

    /// Decode a `.krsz` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        decode_member(bytes)
    }
}

/// Kept as the crate's own name for the shared member error.
pub use kur1ous_index::MemberError as DecodeError;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips() {
        let look = Look::new(
            "hero_day",
            vec![MaterialBinding {
                slot: "skin".into(),
                material_hash: [4u8; 32],
                textures: vec![TextureRef {
                    channel: "albedo".into(),
                    texture_hash: [5u8; 32],
                }],
            }],
        );
        let bytes = look.encode().expect("encode");
        let back = Look::decode(&bytes).expect("decode");
        assert_eq!(back, look);
    }
}
