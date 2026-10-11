//! Blend shape members: a named set of per-vertex offsets.
//!
//! A shape's offsets are **three floats per vertex, in the mesh's vertex order** — the same order
//! the mesh's own buffers use. That is the whole contract, and it is why this is a member of its
//! own rather than a section of `.krsgeo`: a blend shape set is authored once and referenced by
//! many meshes, while the vertices it offsets belong to one.
//!
//! `vertex_count` is carried so a loader can tell whether a set belongs to the mesh in front of
//! it *before* deform anything. Encoding refuses a set whose shapes disagree with it, for the
//! same reason `.krscam` validates its cameras: a file that cannot be used is worse than an
//! error, because it fails later and somewhere else.
//!
//! Deltas are canonical-space offsets in metres, not absolute positions, so a shape survives a
//! mesh being moved, and additive shapes compose the way every host's blend system expects.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsb` containers claim.
pub const VERSION: u16 = 1;

/// Three floats per vertex.
pub const COMPONENTS_PER_VERTEX: usize = 3;

/// One shape: a name and its deltas.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Shape {
    pub name: String,
    /// `x, y, z` per vertex, in vertex order.
    pub offsets: Vec<f32>,
}

impl Shape {
    /// A shape from its offsets — the caller is responsible for the count, which `BlendSet`
    /// checks before writing.
    pub fn new(name: impl Into<String>, offsets: Vec<f32>) -> Self {
        Self { name: name.into(), offsets }
    }

    /// How many vertices these offsets describe.
    pub fn vertex_count(&self) -> usize {
        self.offsets.len() / COMPONENTS_PER_VERTEX
    }

    /// The offset of one vertex, if the shape has it.
    pub fn at(&self, vertex: usize) -> Option<[f32; 3]> {
        let start = vertex * COMPONENTS_PER_VERTEX;
        let slice = self.offsets.get(start..start + COMPONENTS_PER_VERTEX)?;
        Some([slice[0], slice[1], slice[2]])
    }
}

/// A blend shape set: the shapes one mesh can be driven by.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BlendSet {
    pub name: String,
    /// How many vertices the offsets describe. The mesh's own count is the contract.
    pub vertex_count: u32,
    pub shapes: Vec<Shape>,
}

impl BlendSet {
    pub fn new(name: impl Into<String>, vertex_count: u32, shapes: Vec<Shape>) -> Self {
        Self { name: name.into(), vertex_count, shapes }
    }

    /// The shape called `name`, if there is one.
    pub fn shape(&self, name: &str) -> Option<&Shape> {
        self.shapes.iter().find(|shape| shape.name == name)
    }

    /// Every shape name, in order — what a host builds its channels from.
    pub fn names(&self) -> Vec<&str> {
        self.shapes.iter().map(|shape| shape.name.as_str()).collect()
    }

    /// Whether every shape's offsets match `vertex_count`.
    ///
    /// A set that fails this cannot be applied to anything: the offsets would be read against the
    /// wrong vertices. `encode` refuses it rather than writing it.
    pub fn is_consistent(&self) -> bool {
        self.shapes
            .iter()
            .all(|shape| shape.vertex_count() == self.vertex_count as usize)
            && self
                .shapes
                .iter()
                .all(|shape| shape.offsets.len() % COMPONENTS_PER_VERTEX == 0)
    }

    /// Build a complete `.krsb` container.
    ///
    /// The set is checked first, so one that cannot be applied is refused before any bytes are
    /// written.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        if !self.is_consistent() {
            let offender = self
                .shapes
                .iter()
                .find(|shape| shape.vertex_count() != self.vertex_count as usize)
                .map(|shape| (shape.name.clone(), shape.vertex_count()))
                .unwrap_or_else(|| ("<uneven offsets>".to_string(), 0));
            return Err(EncodeError::VertexCount {
                shape: offender.0,
                expected: self.vertex_count as usize,
                found: offender.1,
            });
        }
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a blend set cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// A shape's offsets do not describe `vertex_count` vertices.
    VertexCount {
        shape: String,
        expected: usize,
        found: usize,
    },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::VertexCount { shape, expected, found } => write!(
                f,
                "blend shape {shape:?} covers {found} vertices, but the set declares {expected}"
            ),
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<MemberError> for EncodeError {
    fn from(error: MemberError) -> Self {
        Self::Member(error)
    }
}

// `decode`, `address` and the `Member` impl from the shared macro; `encode` stays here because
// this member checks its shapes before writing, so it takes the `no_encode` form.
kur1ous_index::member_impl!(BlendSet, RecordKind::Blend, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    /// Three vertices: a flat quad's worth of offsets, two shapes.
    fn hero_blend() -> BlendSet {
        BlendSet::new(
            "hero_blend",
            3,
            vec![
                // `smile`: lift the corners.
                Shape::new("smile", vec![0.0, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.02, 0.0]),
                // `blink`: push the lids down.
                Shape::new("blink", vec![0.0, -0.01, 0.0, 0.0, -0.01, 0.0, 0.0, 0.0, 0.0]),
            ],
        )
    }

    #[test]
    fn a_blend_set_round_trips() {
        let set = hero_blend();
        let bytes = set.encode().expect("encodes");
        assert_eq!(BlendSet::decode(&bytes).expect("decodes"), set);
    }

    #[test]
    fn offsets_are_three_floats_per_vertex_in_order() {
        let set = hero_blend();
        assert!(set.is_consistent());
        assert_eq!(set.names(), vec!["smile", "blink"]);
        let smile = set.shape("smile").expect("smile");
        assert_eq!(smile.vertex_count(), 3);
        assert_eq!(smile.at(1), Some([0.0, 0.0, 0.0]));
        assert_eq!(smile.at(0), Some([0.0, 0.02, 0.0]));
        assert_eq!(smile.at(3), None, "a vertex the shape does not have");
        assert!(set.shape("frown").is_none());
    }

    #[test]
    fn a_set_whose_shapes_disagree_is_refused_before_it_is_written() {
        let wrong = BlendSet::new("bad", 4, vec![Shape::new("smile", vec![0.0; 9])]);
        assert!(!wrong.is_consistent());
        let error = wrong.encode().expect_err("a 3-vertex shape in a 4-vertex set");
        assert!(error.to_string().contains("3 vertices"), "{error}");
        assert!(error.to_string().contains("4"), "{error}");
    }

    #[test]
    fn uneven_offsets_are_refused_too() {
        let uneven = BlendSet::new("bad", 1, vec![Shape::new("smile", vec![0.0, 0.0])]);
        assert!(!uneven.is_consistent(), "two floats are not a vertex");
        assert!(uneven.encode().is_err());
    }

    #[test]
    fn the_address_is_the_payload_hash() {
        let set = hero_blend();
        assert_eq!(set.address().unwrap(), hero_blend().address().unwrap());
        let mut other = hero_blend();
        other.shapes[0].offsets[1] = 0.5;
        assert_ne!(set.address().unwrap(), other.address().unwrap());
    }

    #[test]
    fn a_rig_is_not_a_blend_set() {
        let bytes = hero_blend().encode().unwrap();
        let error = BlendSet::decode(&bytes[..4]).expect_err("a stub is not a container");
        assert!(error.to_string().contains("krsb"), "{error}");
    }
}
