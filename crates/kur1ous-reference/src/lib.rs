//! Reference layers: a `.krsref` names external kur1ous files instead of embedding them.
//!
//! A reference layer is the USD referencing idea in the kur1ous family: a scene or asset can
//! point at other `.krs*` files, paths resolve relative to the file that holds them, and a
//! reference to another `.krsref` nests. The layer carries no payloads, so editing a referenced
//! file is felt on the next resolve instead of requiring a re-export of the parent.
//!
//! Each entry has a unique name; nested names form a slash-separated namespace. A reference can
//! be **live** (just the path) or **pinned** to the SHA-256 and size of the target file. A pinned
//! reference still resolves by path but reports a change when the bytes no longer match. Setting
//! `load` to `false` marks an unloaded payload: resolution reports it without opening the file,
//! the equivalent of an unloaded USD payload.
//!
//! The layer validates before writing: reference names are non-empty, contain no `/`, and are
//! unique; paths are non-empty; a hash is optional but never all zeroes; and a size is only
//! meaningful with a hash.

use serde::{Deserialize, Serialize};

use kur1ous_index::{MemberError, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsref` containers claim.
pub const VERSION: u16 = 1;

fn default_load() -> bool {
    true
}

fn is_default_load(value: &bool) -> bool {
    *value
}

/// One external reference: a name, a path, an optional content pin, and its load state.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Reference {
    /// The name this reference is mounted under; unique within its layer.
    pub name: String,
    /// The referenced file's path, relative to the containing `.krsref` (or absolute).
    pub path: String,
    /// Optional SHA-256 pin of the referenced file's bytes. Absent means a live reference.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hash: Option<[u8; 32]>,
    /// Optional file size, recorded with a pin so a mismatch is cheap to detect.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub size: Option<u64>,
    /// Whether this reference is loaded. `false` is an unloaded payload.
    #[serde(default = "default_load", skip_serializing_if = "is_default_load")]
    pub load: bool,
}

impl Reference {
    /// A live reference: the path is the identity and nothing is pinned.
    pub fn new(name: impl Into<String>, path: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            path: path.into(),
            hash: None,
            size: None,
            load: true,
        }
    }

    /// Pin this reference to the bytes and size of the target file.
    pub fn with_pin(mut self, hash: [u8; 32], size: u64) -> Self {
        self.hash = Some(hash);
        self.size = Some(size);
        self
    }

    /// Mark this reference as a loaded or unloaded payload.
    pub fn with_load(mut self, load: bool) -> Self {
        self.load = load;
        self
    }

    /// Whether this reference pins the target's bytes.
    pub fn pinned(&self) -> bool {
        self.hash.is_some()
    }
}

/// A reference layer: a name and the external files it mounts, in authored order.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ReferenceSet {
    pub name: String,
    pub references: Vec<Reference>,
}

impl ReferenceSet {
    /// Build a reference layer from ordered references.
    pub fn new(name: impl Into<String>, references: Vec<Reference>) -> Self {
        Self {
            name: name.into(),
            references,
        }
    }

    /// Every mounted reference's name, in order.
    pub fn names(&self) -> Vec<&str> {
        self.references
            .iter()
            .map(|reference| reference.name.as_str())
            .collect()
    }

    /// The reference mounted as `name`, if there is one.
    pub fn reference(&self, name: &str) -> Option<&Reference> {
        self.references
            .iter()
            .find(|reference| reference.name == name)
    }

    /// Build a complete `.krsref` container.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        let mut seen: Vec<&str> = Vec::new();
        for reference in &self.references {
            if reference.name.trim().is_empty() {
                return Err(EncodeError::EmptyName);
            }
            if reference.name.contains('/') {
                return Err(EncodeError::InvalidName {
                    name: reference.name.clone(),
                });
            }
            if seen.contains(&reference.name.as_str()) {
                return Err(EncodeError::DuplicateName {
                    name: reference.name.clone(),
                });
            }
            seen.push(reference.name.as_str());
            if reference.path.trim().is_empty() {
                return Err(EncodeError::EmptyPath {
                    name: reference.name.clone(),
                });
            }
            if let Some(hash) = reference.hash {
                if hash.iter().all(|byte| *byte == 0) {
                    return Err(EncodeError::ZeroReference {
                        name: reference.name.clone(),
                    });
                }
            } else if reference.size.is_some() {
                return Err(EncodeError::SizeWithoutHash {
                    name: reference.name.clone(),
                });
            }
        }
        kur1ous_index::encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a reference layer cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(MemberError),
    /// A reference has no name.
    EmptyName,
    /// A reference name contains `/`, which would blur the namespace path.
    InvalidName { name: String },
    /// Two references claim the same name.
    DuplicateName { name: String },
    /// A reference has no path.
    EmptyPath { name: String },
    /// A hash of all zeroes names nothing.
    ZeroReference { name: String },
    /// A size was given without a hash to make it meaningful.
    SizeWithoutHash { name: String },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(formatter, "{error}"),
            Self::EmptyName => write!(formatter, "a reference needs a name"),
            Self::InvalidName { name } => {
                write!(formatter, "reference name {name:?} contains '/'")
            }
            Self::DuplicateName { name } => {
                write!(formatter, "two references are called {name:?}")
            }
            Self::EmptyPath { name } => {
                write!(formatter, "reference {name:?} has no path")
            }
            Self::ZeroReference { name } => {
                write!(formatter, "reference {name:?} has no content hash")
            }
            Self::SizeWithoutHash { name } => {
                write!(
                    formatter,
                    "reference {name:?} records a size without a content hash"
                )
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

kur1ous_index::member_impl!(ReferenceSet, RecordKind::Reference, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use super::*;

    fn hash(byte: u8) -> [u8; 32] {
        [byte; 32]
    }

    fn sample() -> ReferenceSet {
        ReferenceSet::new(
            "hero_scene",
            vec![
                Reference::new("model", "hero.krsm").with_pin(hash(1), 2048),
                Reference::new("look", "hero_day.krsz"),
                Reference::new("rig", "hero_rig.krsr").with_load(false),
            ],
        )
    }

    #[test]
    fn a_reference_set_round_trips() {
        let set = sample();
        let container = set.encode().expect("encodes");
        assert_eq!(ReferenceSet::decode(&container).expect("decodes"), set);
        assert_eq!(set.names(), vec!["model", "look", "rig"]);
        let model = set.reference("model").expect("model");
        assert_eq!(model.path, "hero.krsm");
        assert!(model.pinned());
        assert_eq!(model.hash, Some(hash(1)));
        assert_eq!(model.size, Some(2048));
        assert!(!set.reference("rig").expect("rig").load);
        assert!(set.reference("missing").is_none());
    }

    #[test]
    fn a_live_reference_is_not_pinned() {
        let set = ReferenceSet::new("scene", vec![Reference::new("a", "a.krsm")]);
        let decoded = ReferenceSet::decode(&set.encode().expect("encodes")).expect("decodes");
        let reference = decoded.reference("a").expect("a");
        assert_eq!(reference.hash, None);
        assert_eq!(reference.size, None);
        assert!(reference.load);
    }

    #[test]
    fn the_default_load_state_is_omitted_from_canonical_json() {
        let set = ReferenceSet::new(
            "scene",
            vec![
                Reference::new("live", "a.krsm"),
                Reference::new("payload", "b.krsm").with_load(false),
            ],
        );
        let payload = serde_json::to_vec(&set).expect("serializes");
        let text = String::from_utf8(payload).expect("utf8");
        assert!(text.contains(r#""name":"live""#));
        assert!(!text.contains(r#""load":true"#), "{text}");
        assert!(
            text.contains(r#""name":"payload","path":"b.krsm","load":false"#),
            "{text}"
        );
    }

    #[test]
    fn duplicate_names_are_refused() {
        let set = ReferenceSet::new(
            "dup",
            vec![
                Reference::new("hero", "a.krsm"),
                Reference::new("hero", "b.krsm"),
            ],
        );
        assert!(matches!(
            set.encode().unwrap_err(),
            EncodeError::DuplicateName { name } if name == "hero"
        ));
    }

    #[test]
    fn empty_names_paths_slashes_and_zero_hashes_are_refused() {
        assert!(matches!(
            ReferenceSet::new("x", vec![Reference::new("", "a.krsm")])
                .encode()
                .unwrap_err(),
            EncodeError::EmptyName
        ));
        assert!(matches!(
            ReferenceSet::new("x", vec![Reference::new("a", "")])
                .encode()
                .unwrap_err(),
            EncodeError::EmptyPath { name } if name == "a"
        ));
        assert!(matches!(
            ReferenceSet::new("x", vec![Reference::new("a/b", "a.krsm")])
                .encode()
                .unwrap_err(),
            EncodeError::InvalidName { name } if name == "a/b"
        ));
        assert!(matches!(
            ReferenceSet::new(
                "x",
                vec![Reference::new("a", "a.krsm").with_pin([0u8; 32], 1)]
            )
            .encode()
            .unwrap_err(),
            EncodeError::ZeroReference { name } if name == "a"
        ));
    }

    #[test]
    fn a_size_without_a_hash_is_refused() {
        let mut reference = Reference::new("a", "a.krsm");
        reference.size = Some(10);
        assert!(matches!(
            ReferenceSet::new("x", vec![reference]).encode().unwrap_err(),
            EncodeError::SizeWithoutHash { name } if name == "a"
        ));
    }
}
