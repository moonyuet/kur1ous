//! Rig members: a skeleton as named joints with local transforms.
//!
//! A rig is structure rather than payload: a joint is a name, an optional parent and a **local**
//! transform in canonical space — `.krsly`'s `LayoutNode` one level down. Parents are by name,
//! and a joint whose parent is not in the rig belongs to that name rather than becoming a root,
//! so the same rule layouts use reaches every joint exactly once and a partial skeleton is still
//! a rig.
//!
//! The transform convention is the family's: row-major 4x4, translation in the fourth column,
//! right-handed Y-up metres. A bind pose is a transform like any other, so nothing assumes a rest
//! pose away.

use kur1ous_index::{decode_member, encode_member, member_address, Member, RecordKind};
use serde::{Deserialize, Serialize};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsr` containers claim.
pub const VERSION: u16 = 1;

/// The identity transform, in the family's canonical (row-vector) convention.
pub const IDENTITY: [f32; 16] = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
];

/// One joint: a name, the joint it hangs from, and its **local** transform.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Joint {
    pub name: String,
    /// The joint this one is parented to. A name the rig does not contain is still its parent.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parent: Option<String>,
    /// Local to the parent, canonical space, translation in the fourth column.
    pub transform: [f32; 16],
}

impl Joint {
    /// A root joint at the origin.
    pub fn new(name: impl Into<String>) -> Self {
        Self { name: name.into(), parent: None, transform: IDENTITY }
    }

    /// Hang this joint from `parent`.
    pub fn under(mut self, parent: impl Into<String>) -> Self {
        self.parent = Some(parent.into());
        self
    }

    /// Place this joint, local to its parent.
    pub fn at(mut self, transform: [f32; 16]) -> Self {
        self.transform = transform;
        self
    }
}

/// A skeleton: an ordered list of joints.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Rig {
    pub name: String,
    pub joints: Vec<Joint>,
}

impl Rig {
    pub fn new(name: impl Into<String>, joints: Vec<Joint>) -> Self {
        Self { name: name.into(), joints }
    }

    /// The joint called `name`, if there is one.
    pub fn joint(&self, name: &str) -> Option<&Joint> {
        self.joints.iter().find(|joint| joint.name == name)
    }

    /// The joints whose parent is `name`, or the roots when it is `None`.
    pub fn children_of(&self, name: Option<&str>) -> Vec<&Joint> {
        self.joints
            .iter()
            .filter(|joint| match (joint.parent.as_deref(), name) {
                (None, None) => true,
                (Some(parent), Some(name)) => parent == name,
                _ => false,
            })
            .collect()
    }

    /// Every joint name that something hangs from, in first-seen order — what parents-first
    /// iteration needs.
    pub fn parents(&self) -> Vec<String> {
        let mut seen: Vec<String> = Vec::new();
        for joint in &self.joints {
            if let Some(parent) = &joint.parent {
                if !seen.contains(parent) {
                    seen.push(parent.clone());
                }
            }
        }
        seen
    }

    /// Build a complete `.krsr` container, refusing non-finite joint transforms first.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        for joint in &self.joints {
            if let Some(index) = joint.transform.iter().position(|value| !value.is_finite()) {
                return Err(EncodeError::NonFinite {
                    joint: joint.name.clone(),
                    index,
                });
            }
        }
        encode_member(self).map_err(EncodeError::Member)
    }

    /// Decode a `.krsr` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        decode_member(bytes)
    }

    /// The rig's content address — the value a binding would carry for it.
    pub fn address(&self) -> Result<[u8; 32], DecodeError> {
        member_address(self)
    }
}

impl Member for Rig {
    const KIND: RecordKind = RecordKind::Rig;
    const VERSION: u16 = VERSION;
}

/// Why a rig cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(DecodeError),
    /// A joint transform carries a NaN or infinite value.
    NonFinite { joint: String, index: usize },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::NonFinite { joint, index } => write!(
                f,
                "rig joint {joint:?} transform element {index} is not finite"
            ),
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<DecodeError> for EncodeError {
    fn from(error: DecodeError) -> Self {
        Self::Member(error)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hero_rig() -> Rig {
        let mut hip = IDENTITY;
        hip[7] = 0.95;
        let mut spine = IDENTITY;
        spine[3] = 0.18;
        Rig::new(
            "hero_rig",
            vec![
                Joint::new("hip").at(hip),
                Joint::new("spine").under("hip").at(spine),
                Joint::new("arm_l").under("spine"),
            ],
        )
    }

    #[test]
    fn a_non_finite_joint_transform_is_refused() {
        let mut transform = IDENTITY;
        transform[12] = f32::NAN;
        let rig = Rig::new("bad", vec![Joint::new("root").at(transform)]);
        let error = rig.encode().expect_err("NaN cannot be written");
        assert!(
            matches!(error, EncodeError::NonFinite { ref joint, index: 12 } if joint == "root"),
            "{error}"
        );
    }

    #[test]
    fn a_rig_round_trips() {
        let rig = hero_rig();
        let bytes = rig.encode().expect("encodes");
        assert_eq!(Rig::decode(&bytes).expect("decodes"), rig);
    }

    #[test]
    fn the_address_is_the_payload_hash_however_the_rig_was_built() {
        let built = hero_rig();
        let mut again = Rig::new("hero_rig", Vec::new());
        for joint in &built.joints {
            again.joints.push(joint.clone());
        }
        assert_eq!(built.address().unwrap(), again.address().unwrap());
        assert_eq!(again.encode().unwrap(), built.encode().unwrap());
    }

    #[test]
    fn a_different_rig_is_a_different_address() {
        let mut other = hero_rig();
        other.joints[0].transform[7] = 1.2;
        assert_ne!(hero_rig().address().unwrap(), other.address().unwrap());
    }

    #[test]
    fn roots_and_children_follow_the_rule_layouts_use() {
        let rig = hero_rig();
        assert_eq!(rig.children_of(None).len(), 1);
        assert_eq!(rig.children_of(None)[0].name, "hip");
        assert_eq!(rig.children_of(Some("hip"))[0].name, "spine");
        assert_eq!(rig.children_of(Some("spine"))[0].name, "arm_l");
        assert!(rig.children_of(Some("arm_l")).is_empty());
        assert_eq!(rig.parents(), vec!["hip".to_string(), "spine".to_string()]);
        assert!(rig.joint("tail").is_none());
    }

    #[test]
    fn a_joint_whose_parent_is_absent_is_the_child_of_that_name() {
        let rig = Rig::new("partial", vec![Joint::new("hand").under("missing_arm")]);
        assert!(rig.children_of(None).is_empty(), "it names a parent, so it is not a root");
        assert_eq!(rig.children_of(Some("missing_arm"))[0].name, "hand");
    }

    #[test]
    fn a_look_is_not_a_rig() {
        let bytes = hero_rig().encode().unwrap();
        let error = Rig::decode(&bytes[..4]).expect_err("a stub is not a container");
        assert!(error.to_string().contains("krsr"), "{error}");
    }
}
