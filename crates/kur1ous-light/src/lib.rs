//! `.krsx` — lighting rig / HDRI / render context.
//!
//! Reserved for v0.2: the field list is provisional. Encode/decode round-trip
//! works today so tooling can be developed against the provisional schema.

use serde::{Deserialize, Serialize};

use kur1ous_index::{decode_member, encode_member, Member, RecordKind};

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

impl Member for LightRig {
    const KIND: RecordKind = RecordKind::Light;
    const VERSION: u16 = VERSION;
}

impl LightRig {
    /// Build a complete `.krsx` container (provisional schema).
    pub fn encode(&self) -> Result<Vec<u8>, DecodeError> {
        encode_member(self)
    }

    /// Decode a `.krsx` container (provisional schema).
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
