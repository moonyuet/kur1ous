//! Point cloud members: a named set of positions, with no polygons.
//!
//! A point cloud is a different payload, not polygons: there are no faces, corners or material
//! slots. It is its own member, `.krspt`, kind `0x0C`, so a cache — whose frames name `.krsgeo`
//! geometry — cannot hold one and a consumer of geometry never receives points by accident.
//!
//! Positions are canonical: right-handed, Y-up, metres. A coordinate that is not finite is
//! refused with its index, and a cloud with no points is refused because it names nothing.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krspt` containers claim.
pub const VERSION: u16 = 1;

/// A point cloud: a name and positions, in canonical space.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct PointCloud {
    pub name: String,
    /// `x, y, z` per point, in canonical Y-up metres.
    pub points: Vec<[f32; 3]>,
}

impl PointCloud {
    pub fn new(name: impl Into<String>, points: Vec<[f32; 3]>) -> Self {
        Self {
            name: name.into(),
            points,
        }
    }

    /// How many points the cloud holds.
    pub fn len(&self) -> usize {
        self.points.len()
    }

    /// Whether it holds no points. `encode` refuses this: a cloud that names nothing is not a
    /// cloud, and an empty payload would make every such file the same address.
    pub fn is_empty(&self) -> bool {
        self.points.is_empty()
    }

    /// Build a complete `.krspt` container.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        if self.points.is_empty() {
            return Err(EncodeError::Empty);
        }
        for (index, point) in self.points.iter().enumerate() {
            if !point.iter().all(|value| value.is_finite()) {
                return Err(EncodeError::NonFinite { index });
            }
        }
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a point cloud cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// No points: a cloud that names nothing.
    Empty,
    /// A coordinate JSON cannot represent.
    NonFinite { index: usize },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(formatter, "{error}"),
            Self::Empty => write!(formatter, "a point cloud needs at least one point"),
            Self::NonFinite { index } => {
                write!(formatter, "point {index} has a coordinate that is not finite")
            }
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<MemberError> for EncodeError {
    fn from(error: MemberError) -> Self {
        Self::Member(error)
    }
}

kur1ous_index::member_impl!(PointCloud, RecordKind::PointCloud, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> PointCloud {
        PointCloud::new(
            "hero_points",
            vec![[0.0, 0.0, 0.0], [1.0, 2.0, 3.0], [-0.5, 0.25, 4.0]],
        )
    }

    #[test]
    fn a_point_cloud_round_trips() {
        let cloud = sample();
        let container = cloud.encode().expect("encodes");
        let decoded = PointCloud::decode(&container).expect("decodes");
        assert_eq!(decoded, cloud);
        assert_eq!(decoded.address().expect("address"), cloud.address().expect("address"));
        assert_eq!(cloud.len(), 3);
    }

    #[test]
    fn an_empty_point_cloud_is_refused() {
        assert!(matches!(
            PointCloud::new("none", Vec::new()).encode().unwrap_err(),
            EncodeError::Empty
        ));
    }

    #[test]
    fn a_non_finite_coordinate_is_refused_with_its_index() {
        let cloud = PointCloud::new(
            "bad",
            vec![[0.0, 0.0, 0.0], [1.0, f32::NAN, 3.0]],
        );
        assert!(matches!(
            cloud.encode().unwrap_err(),
            EncodeError::NonFinite { index: 1 }
        ));
    }

    #[test]
    fn the_payload_is_json_with_name_and_points() {
        let container = sample().encode().expect("encodes");
        let payload = kur1ous_index::first_payload(&container, RecordKind::PointCloud)
            .expect("a payload");
        let text = std::str::from_utf8(payload).expect("utf-8");
        assert!(text.contains("\"name\":\"hero_points\""), "{text}");
        assert!(text.contains("\"points\":"), "{text}");
    }
}
