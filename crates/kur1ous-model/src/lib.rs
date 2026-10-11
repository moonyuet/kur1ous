//! `.krsm` — geometry + material slots, the look target (v0.1).

use serde::{Deserialize, Serialize};

use kur1ous_index::{decode_member, encode_member, Member, RecordKind};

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

impl Member for Model {
    const KIND: RecordKind = RecordKind::Model;
    const VERSION: u16 = VERSION;
}

impl Model {
    pub fn new(name: impl Into<String>, geometry: PayloadRef, material_slots: Vec<String>) -> Self {
        Self {
            name: name.into(),
            geometry,
            material_slots,
        }
    }

    /// Build a complete `.krsm` container.
    pub fn encode(&self) -> Result<Vec<u8>, DecodeError> {
        encode_member(self)
    }

    /// Decode a `.krsm` container.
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
        let bytes = kur1ous_index::build_container(RecordKind::Look.as_byte(), 1, payload, hash);
        assert!(matches!(
            Model::decode(&bytes),
            Err(DecodeError::BadContainer(RecordKind::Model))
        ));
    }
}
