//! `.krsz` — textures + material bindings (v0.1).

use serde::{Deserialize, Serialize};

use kur1ous_index::{build_container, first_payload, RecordKind};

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

impl Look {
    pub fn new(name: impl Into<String>, bindings: Vec<MaterialBinding>) -> Self {
        Self {
            name: name.into(),
            bindings,
        }
    }

    /// Serialize the look payload (JSON in v0.1).
    pub fn to_payload(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec(self)
    }

    /// Build a complete `.krsz` container.
    pub fn encode(&self) -> Result<Vec<u8>, serde_json::Error> {
        let payload = self.to_payload()?;
        let hash = kur1ous_hash::sha256(&payload);
        Ok(build_container(RecordKind::Look.as_byte(), VERSION, &payload, hash))
    }

    /// Decode a `.krsz` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        let payload = first_payload(bytes, RecordKind::Look).ok_or(DecodeError::BadContainer)?;
        Ok(serde_json::from_slice(payload)?)
    }
}

#[derive(Debug)]
pub enum DecodeError {
    BadContainer,
    Json(serde_json::Error),
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::BadContainer => write!(f, "not a valid .krsz container"),
            Self::Json(e) => write!(f, "invalid .krsz payload: {e}"),
        }
    }
}

impl std::error::Error for DecodeError {}

impl From<serde_json::Error> for DecodeError {
    fn from(e: serde_json::Error) -> Self {
        Self::Json(e)
    }
}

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
