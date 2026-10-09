//! `.krsx` — lighting rig / HDRI / render context.
//!
//! Reserved for v0.2: the field list is provisional. Encode/decode round-trip
//! works today so tooling can be developed against the provisional schema.

use serde::{Deserialize, Serialize};

use kur1ous_index::{build_container, first_payload, RecordKind};

/// Member version for `.krsx`.
///
/// `0` marks the format as reserved; v0.2 will set this to 1.
pub const VERSION: u16 = 0;

/// A provisional light rig.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct LightRig {
    pub name: String,
    /// Content address of the environment / HDRI, if any.
    pub hdri: Option<[u8; 32]>,
    /// Reserved: the light list lands here in v0.2.
    pub lights: Vec<Light>,
}

/// A provisional light source description.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Light {
    pub name: String,
    pub kind: String,
}

impl LightRig {
    /// Serialize the rig payload (JSON, provisional).
    pub fn to_payload(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec(self)
    }

    /// Build a complete `.krsx` container (provisional schema).
    pub fn encode(&self) -> Result<Vec<u8>, serde_json::Error> {
        let payload = self.to_payload()?;
        let hash = kur1ous_hash::sha256(&payload);
        Ok(build_container(RecordKind::Light.as_byte(), VERSION, &payload, hash))
    }

    /// Decode a `.krsx` container (provisional schema).
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        let payload = first_payload(bytes, RecordKind::Light).ok_or(DecodeError::BadContainer)?;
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
            Self::BadContainer => write!(f, "not a valid .krsx container"),
            Self::Json(e) => write!(f, "invalid .krsx payload: {e}"),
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
        let rig = LightRig {
            name: "studio_soft".into(),
            hdri: Some([7u8; 32]),
            lights: vec![Light {
                name: "key".into(),
                kind: "area".into(),
            }],
        };
        let bytes = rig.encode().expect("encode");
        assert_eq!(LightRig::decode(&bytes).expect("decode"), rig);
    }
}
