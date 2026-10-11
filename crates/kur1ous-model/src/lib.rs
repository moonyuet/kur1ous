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
    /// Optional reference to the rig this mesh is bound to, by name — the `.krsr` that drives its
    /// skin weights.
    ///
    /// A **name**, not a content address: a mesh whose rig is absent still decodes, so a bound
    /// mesh is not unreadable without its skeleton. The weights themselves live in `.krsgeo`,
    /// beside the vertices they offset, and this is what says which skeleton they mean.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rig: Option<String>,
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
            rig: None,
        }
    }

    /// Bind this model to a rig, by the `.krsr`'s name.
    pub fn with_rig(mut self, rig: impl Into<String>) -> Self {
        self.rig = Some(rig.into());
        self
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
    fn a_rig_reference_round_trips_and_is_optional() {
        let bound = Model::new(
            "hero",
            PayloadRef { hash: [3u8; 32], size: 123456 },
            vec!["skin".into()],
        )
        .with_rig("hero_rig");
        assert_eq!(bound.rig.as_deref(), Some("hero_rig"));
        let back = Model::decode(&bound.encode().expect("encode")).expect("decode");
        assert_eq!(back.rig.as_deref(), Some("hero_rig"));

        // Unbound is the default, and stays out of the payload rather than being written as null.
        let loose = Model::new("hero", PayloadRef { hash: [3u8; 32], size: 1 }, vec![]);
        assert_eq!(loose.rig, None);
        // The container has a binary header, so the bytes are read lossily - the point is only
        // whether the field appears, not whether the whole container is text.
        let bytes = loose.encode().expect("encode");
        let shown = String::from_utf8_lossy(&bytes);
        assert!(!shown.contains("\"rig\""), "an absent rig is not written: {shown}");
    }

    #[test]
    fn a_payload_from_before_rigs_still_decodes() {
        // The same shape the wrong-kind test uses: no `rig` field at all, which is what every
        // `.krsm` written before this one looks like.
        let payload = br#"{"name":"x","geometry":{"hash":[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0],"size":1},"material_slots":["skin"]}"#;
        let hash = kur1ous_hash::sha256(payload);
        let bytes = kur1ous_index::build_container(RecordKind::Model.as_byte(), 1, payload, hash);
        let model = Model::decode(&bytes).expect("an older payload decodes");
        assert_eq!(model.rig, None);
        assert_eq!(model.material_slots, vec!["skin".to_string()]);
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
