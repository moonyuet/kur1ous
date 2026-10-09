//! `.krsm` — geometry + material slots, the look target (v0.1).

use serde::{Deserialize, Serialize};

use kur1ous_index::{build_container, first_payload, RecordKind};

/// Member version for `.krsm`.
pub const VERSION: u16 = 1;

/// A look target: geometry plus the ordered material slots a look fills.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Model {
    /// Display name, used for hand-off matching.
    pub name: String,
    /// Content address of the geometry blob (never embedded).
    pub geometry: PayloadRef,
    /// Ordered material slot names.
    pub material_slots: Vec<String>,
}

/// A content-addressed reference to an external payload.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct PayloadRef {
    /// SHA-256 of the referenced payload.
    pub hash: [u8; 32],
    /// Byte length of the referenced payload.
    pub size: u64,
}

impl Model {
    pub fn new(name: impl Into<String>, geometry: PayloadRef, material_slots: Vec<String>) -> Self {
        Self {
            name: name.into(),
            geometry,
            material_slots,
        }
    }

    /// Serialize the model payload (JSON in v0.1).
    pub fn to_payload(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec(self)
    }

    /// Build a complete `.krsm` container.
    pub fn encode(&self) -> Result<Vec<u8>, serde_json::Error> {
        let payload = self.to_payload()?;
        let hash = kur1ous_hash::sha256(&payload);
        Ok(build_container(RecordKind::Model.as_byte(), VERSION, &payload, hash))
    }

    /// Decode a `.krsm` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        let payload = first_payload(bytes, RecordKind::Model).ok_or(DecodeError::BadContainer)?;
        Ok(serde_json::from_slice(payload)?)
    }
}

#[derive(Debug)]
pub enum DecodeError {
    /// Not a valid model container (bad magic, wrong kind, or no record).
    BadContainer,
    /// Payload did not deserialize.
    Json(serde_json::Error),
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::BadContainer => write!(f, "not a valid .krsm container"),
            Self::Json(e) => write!(f, "invalid .krsm payload: {e}"),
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
        let model = Model::new(
            "hero",
            PayloadRef { hash: [3u8; 32], size: 123456 },
            vec!["skin".into(), "cloth".into()],
        );
        let bytes = model.encode().expect("encode");
        let back = Model::decode(&bytes).expect("decode");
        assert_eq!(back, model);
    }

    #[test]
    fn rejects_wrong_kind() {
        let payload = br#"{"name":"x","geometry":{"hash":[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0],"size":1},"material_slots":[]}"#;
        let hash = kur1ous_hash::sha256(payload);
        let bytes = build_container(RecordKind::Look.as_byte(), 1, payload, hash);
        assert!(matches!(Model::decode(&bytes), Err(DecodeError::BadContainer)));
    }
}
