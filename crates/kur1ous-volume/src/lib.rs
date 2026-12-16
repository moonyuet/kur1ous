//! Volume references: a `.krsvol` names VDB files, it never embeds them.
//!
//! A volume is huge and OpenVDB and the host own its bytes, so it is **referenced, not embedded**:
//! an entry carries a name, the path the file had when the reference was written, and the SHA-256
//! and size of its bytes. The **hash is the identity** — a moved file still resolves by content,
//! while a file whose bytes changed no longer matches. The path is a hint, not a promise.
//!
//! A `VolumeSet` is validated before writing: names are unique and non-empty, and an all-zero
//! hash names nothing.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsvol` containers claim.
pub const VERSION: u16 = 1;

/// One referenced volume: what it is called, where it was, and what its bytes hash to.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct VolumeReference {
    pub name: String,
    /// The path the file had when the reference was written, relative to the scene. A hint for the
    /// reader; the hash is the identity, so a moved file still resolves.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub path: String,
    /// SHA-256 of the volume file's bytes.
    pub hash: [u8; 32],
    /// Size of the volume file in bytes.
    pub size: u64,
}

impl VolumeReference {
    pub fn new(name: impl Into<String>, path: impl Into<String>, hash: [u8; 32], size: u64) -> Self {
        Self {
            name: name.into(),
            path: path.into(),
            hash,
            size,
        }
    }
}

/// A set of volume references: a name and the volumes a scene points at.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct VolumeSet {
    pub name: String,
    pub volumes: Vec<VolumeReference>,
}

impl VolumeSet {
    pub fn new(name: impl Into<String>, volumes: Vec<VolumeReference>) -> Self {
        Self {
            name: name.into(),
            volumes,
        }
    }

    /// Every referenced volume's name, in order.
    pub fn names(&self) -> Vec<&str> {
        self.volumes
            .iter()
            .map(|volume| volume.name.as_str())
            .collect()
    }

    /// The reference called `name`, if there is one.
    pub fn volume(&self, name: &str) -> Option<&VolumeReference> {
        self.volumes.iter().find(|volume| volume.name == name)
    }

    /// Build a complete `.krsvol` container.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        let mut seen: Vec<&str> = Vec::new();
        for volume in &self.volumes {
            if volume.name.trim().is_empty() {
                return Err(EncodeError::EmptyName);
            }
            if seen.contains(&volume.name.as_str()) {
                return Err(EncodeError::DuplicateName {
                    name: volume.name.clone(),
                });
            }
            seen.push(volume.name.as_str());
            if volume.hash.iter().all(|byte| *byte == 0) {
                return Err(EncodeError::ZeroReference {
                    name: volume.name.clone(),
                });
            }
        }
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a volume set cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// A reference has no name.
    EmptyName,
    /// Two references claim the same name.
    DuplicateName { name: String },
    /// A hash of all zeroes names nothing.
    ZeroReference { name: String },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(formatter, "{error}"),
            Self::EmptyName => write!(formatter, "a volume reference needs a name"),
            Self::DuplicateName { name } => {
                write!(formatter, "two volumes are called {name:?}")
            }
            Self::ZeroReference { name } => {
                write!(formatter, "volume {name:?} has no content hash")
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

kur1ous_index::member_impl!(VolumeSet, RecordKind::Volume, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn hash(byte: u8) -> [u8; 32] {
        [byte; 32]
    }

    fn sample() -> VolumeSet {
        VolumeSet::new(
            "hero_volumes",
            vec![
                VolumeReference::new("smoke", "volumes/smoke.vdb", hash(1), 4096),
                VolumeReference::new("dust", "volumes/dust.vdb", hash(2), 1024),
            ],
        )
    }

    #[test]
    fn a_volume_set_round_trips() {
        let set = sample();
        let container = set.encode().expect("encodes");
        assert_eq!(VolumeSet::decode(&container).expect("decodes"), set);
        assert_eq!(set.names(), vec!["smoke", "dust"]);
        assert_eq!(set.volume("dust").expect("dust").size, 1024);
    }

    #[test]
    fn a_set_with_duplicate_names_is_refused() {
        let set = VolumeSet::new(
            "dup",
            vec![
                VolumeReference::new("smoke", "a.vdb", hash(1), 1),
                VolumeReference::new("smoke", "b.vdb", hash(2), 2),
            ],
        );
        assert!(matches!(
            set.encode().unwrap_err(),
            EncodeError::DuplicateName { name } if name == "smoke"
        ));
    }

    #[test]
    fn an_empty_name_and_a_zero_hash_are_refused() {
        assert!(matches!(
            VolumeSet::new("x", vec![VolumeReference::new("", "a.vdb", hash(1), 1)])
                .encode()
                .unwrap_err(),
            EncodeError::EmptyName
        ));
        assert!(matches!(
            VolumeSet::new("x", vec![VolumeReference::new("a", "a.vdb", hash(0), 1)])
                .encode()
                .unwrap_err(),
            EncodeError::ZeroReference { name } if name == "a"
        ));
    }

    #[test]
    fn the_path_is_optional_but_the_hash_is_not() {
        let set = VolumeSet::new(
            "paths",
            vec![VolumeReference::new("absolute", "D:/vols/a.vdb", hash(3), 10)],
        );
        let container = set.encode().expect("encodes");
        let decoded = VolumeSet::decode(&container).expect("decodes");
        assert_eq!(decoded.volumes[0].path, "D:/vols/a.vdb");
        assert_eq!(decoded.volumes[0].hash, hash(3));
    }
}
