//! `.krsly` — static model placement / scene layout (v0.1).
//!
//! A layout is the transform sidecar for static assets: it places [`Model`]s
//! into a scene by name, each with a 4x4 transform and an optional parent
//! node. It carries **transforms only** — geometry stays in the `.krsm` /
//! `.krsgeo` pair, so a layout can be re-authored and diffed without touching
//! the (potentially large, content-addressed) payloads.
//!
//! [`Model`]: https://docs.rs/kur1ous-model

use serde::{Deserialize, Serialize};

use kur1ous_index::{decode_member, encode_member, Member, RecordKind};

/// Member version for `.krsly`.
pub const VERSION: u16 = 1;

/// The 4x4 identity transform (row-major, column-vector convention).
pub fn identity() -> [f32; 16] {
    [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
}

/// A static scene layout: named placements of models in a parent hierarchy.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Layout {
    /// Display name, used for hand-off matching.
    pub name: String,
    /// Ordered placement nodes.
    #[serde(default)]
    pub nodes: Vec<LayoutNode>,
}

/// A single placement: which model, where it sits, and under which parent.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LayoutNode {
    /// Node name, unique within the layout.
    pub name: String,
    /// Display name of the [`Model`] this node instantiates, if any. Nodes
    /// without a model act as pure transform groups.
    ///
    /// [`Model`]: https://docs.rs/kur1ous-model
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    /// Parent node name, or `None` for a root node.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parent: Option<String>,
    /// Row-major 4x4 transform in column-vector convention (translation in
    /// the 4th column), relative to the parent — or to canonical space for a
    /// root node.
    #[serde(default = "identity")]
    pub transform: [f32; 16],
    /// Optional camera this placement refers to: a `.krscam` member's name, for a node that
    /// places a camera rather than a model. The layout carries the reference; placing it is
    /// the host's camera integration.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub camera: Option<String>,
}

impl Default for LayoutNode {
    fn default() -> Self {
        Self {
            name: String::new(),
            model: None,
            parent: None,
            transform: identity(),
            camera: None,
        }
    }
}

impl Member for Layout {
    const KIND: RecordKind = RecordKind::Layout;
    const VERSION: u16 = VERSION;
}

impl Layout {
    pub fn new(name: impl Into<String>, nodes: Vec<LayoutNode>) -> Self {
        Self {
            name: name.into(),
            nodes,
        }
    }

    /// Build a complete `.krsly` container.
    pub fn encode(&self) -> Result<Vec<u8>, DecodeError> {
        encode_member(self)
    }

    /// Decode a `.krsly` container.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        decode_member(bytes)
    }
}

/// Kept as the crate's own name for the shared member error.
pub use kur1ous_index::MemberError as DecodeError;

#[cfg(test)]
mod tests {
    use super::*;

    fn translated(x: f32, y: f32, z: f32) -> [f32; 16] {
        let mut m = identity();
        m[3] = x;
        m[7] = y;
        m[11] = z;
        m
    }

    #[test]
    fn round_trips() {
        let layout = Layout::new(
            "hero_set",
            vec![
                LayoutNode {
                    name: "hero".into(),
                    model: Some("hero".into()),
                    parent: None,
                    transform: translated(0.0, 0.0, 0.0),
                    camera: None,
                },
                LayoutNode {
                    name: "hero_prop".into(),
                    model: Some("crate".into()),
                    parent: Some("hero".into()),
                    transform: translated(1.0, 0.0, 0.5),
                    camera: None,
                },
            ],
        );
        let bytes = layout.encode().expect("encode");
        assert_eq!(Layout::decode(&bytes).expect("decode"), layout);
    }

    #[test]
    fn omits_default_transform_and_optionals() {
        let node = LayoutNode {
            name: "group".into(),
            model: None,
            parent: None,
            transform: identity(),
            camera: None,
        };
        let json = serde_json::to_string(&node).expect("json");
        assert!(!json.contains("model"));
        assert!(!json.contains("parent"));
        assert_eq!(serde_json::from_str::<LayoutNode>(&json).expect("back"), node);
    }

    #[test]
    fn defaults_transform_when_absent() {
        let node: LayoutNode =
            serde_json::from_str(r#"{"name":"root"}"#).expect("minimal node");
        assert_eq!(node.transform, identity());
        assert_eq!(node.model, None);
        assert_eq!(node.parent, None);
    }

    #[test]
    fn rejects_wrong_kind() {
        let payload = br#"{"name":"x","nodes":[]}"#;
        let hash = kur1ous_hash::sha256(payload);
        let bytes = kur1ous_index::build_container(RecordKind::Model.as_byte(), 1, payload, hash);
        assert!(matches!(
            Layout::decode(&bytes),
            Err(DecodeError::BadContainer(RecordKind::Layout))
        ));
    }
}
