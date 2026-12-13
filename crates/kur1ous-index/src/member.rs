//! The payload plumbing every JSON member of the family shares.
//!
//! `.krsm`, `.krsz`, `.krsx`, `.krsly` and `.krscam` carry a JSON payload that
//! happens to travel inside the same container. Each one used to spell out its
//! own `to_payload`/`encode`/`decode` trio and its own error enum, so a change to
//! any of those three — or to the wording of an error — had to be repeated for
//! every member and could silently drift between them.
//!
//! [`Member`] states only what actually differs between them: which record kind
//! the payload belongs to, and which member version it was written at.

use crate::{build_container, build_container_compressed, Index, RecordKind};

/// A JSON payload that occupies one kind of `.krs*` container.
pub trait Member: serde::Serialize + serde::de::DeserializeOwned {
    /// The record kind this member's payload is stored under.
    const KIND: RecordKind;
    /// The member version written into the index record.
    ///
    /// Old containers are never rewritten: a reader accepts the versions it
    /// knows and the constant here is what new containers claim.
    const VERSION: u16;
}

/// The one error type for reading and writing a member payload.
#[derive(Debug)]
pub enum MemberError {
    /// The bytes are not a container of the expected kind.
    BadContainer(RecordKind),
    /// The payload's SHA-256 does not match its index record.
    HashMismatch {
        kind: RecordKind,
        expected: [u8; 32],
        found: [u8; 32],
    },
    /// The payload was not JSON, or did not match the member's schema.
    Json(serde_json::Error),
}

impl std::fmt::Display for MemberError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::BadContainer(kind) => {
                write!(f, "not a valid {} container", kind.extension())
            }
            Self::HashMismatch {
                kind,
                expected,
                found,
            } => write!(
                f,
                "corrupted {} payload (hash mismatch: expected {}, found {})",
                kind.extension(),
                kur1ous_hash::hex(expected),
                kur1ous_hash::hex(found),
            ),
            Self::Json(e) => match self.kind() {
                Some(kind) => write!(f, "invalid {} payload: {e}", kind.extension()),
                // Only reachable through the `From` conversion, which has no kind
                // to name; encoding a member always reports the kind above.
                None => write!(f, "invalid member payload: {e}"),
            },
        }
    }
}

impl std::error::Error for MemberError {}

impl From<serde_json::Error> for MemberError {
    fn from(e: serde_json::Error) -> Self {
        Self::Json(e)
    }
}

impl MemberError {
    /// The record kind the error is about, when it is known.
    pub fn kind(&self) -> Option<RecordKind> {
        match self {
            Self::BadContainer(kind) => Some(*kind),
            Self::HashMismatch { kind, .. } => Some(*kind),
            Self::Json(_) => None,
        }
    }
}

/// Serialize a member into a complete container, hash and index record included.
pub fn encode_member<T: Member>(value: &T) -> Result<Vec<u8>, MemberError> {
    let kind = T::KIND;
    let version = T::VERSION;
    let payload = serde_json::to_vec(value)?;
    let hash = kur1ous_hash::sha256(&payload);
    Ok(build_container(kind.as_byte(), version, &payload, hash))
}

/// Serialize a member into a container with zlib payload compression when smaller, while
/// keeping `record.hash` equal to the uncompressed payload's SHA-256.
pub fn encode_member_compressed<T: Member>(value: &T) -> Result<Vec<u8>, MemberError> {
    let payload = serde_json::to_vec(value)?;
    let hash = kur1ous_hash::sha256(&payload);
    Ok(build_container_compressed(
        T::KIND.as_byte(),
        T::VERSION,
        &payload,
        hash,
    ))
}

/// Read a member out of a container of its own kind, verifying its payload hash.
///
/// Transparently inflates zlib-compressed payloads when `record.flags` sets
/// [`crate::FLAG_COMPRESSED_ZLIB`]. A container of another kind is rejected rather than
/// reinterpreted: the record kind is the only thing that says whether these bytes are a model or
/// a look.
pub fn decode_member<T: Member>(bytes: &[u8]) -> Result<T, MemberError> {
    let index = Index::from_bytes(bytes);
    let record = index.record(0).ok_or(MemberError::BadContainer(T::KIND))?;
    if record.kind() != T::KIND {
        return Err(MemberError::BadContainer(T::KIND));
    }
    let payload = index
        .payload_uncompressed(&record)
        .ok_or(MemberError::BadContainer(T::KIND))?;
    let found = kur1ous_hash::sha256(&payload);
    if found != record.hash {
        return Err(MemberError::HashMismatch {
            kind: T::KIND,
            expected: record.hash,
            found,
        });
    }
    Ok(serde_json::from_slice(&payload)?)
}

/// Generate the boilerplate every member repeats by hand.
///
/// The three delegations — `encode`, `decode`, `address` — and the `Member` impl naming the kind
/// and the version are the same in every crate, so generating them leaves a member's crate
/// holding only its domain: the fields, what they mean, and the rules between them.
///
/// `no_encode` is for a member with a precondition on *writing*: `.krscam` validates every camera
/// before it emits a byte and returns its own error, so it keeps its `encode` and takes the rest.
/// Naming that at the call site is the point — a plain macro call would have quietly dropped the
/// validation, which is exactly the loss a "pure deduplication" invites.
#[macro_export]
macro_rules! member_impl {
    ($type:ty, $kind:expr, $version:expr) => {
        $crate::member_impl!(@shared $type, $kind, $version);

        impl $type {
            /// Build a complete container of this member's kind.
            pub fn encode(&self) -> Result<Vec<u8>, $crate::MemberError> {
                $crate::encode_member(self)
            }
        }
    };
    ($type:ty, $kind:expr, $version:expr, no_encode) => {
        $crate::member_impl!(@shared $type, $kind, $version);
    };
    (@shared $type:ty, $kind:expr, $version:expr) => {
        impl $crate::Member for $type {
            const KIND: $crate::RecordKind = $kind;
            const VERSION: u16 = $version;
        }

        impl $type {
            /// Decode a container of this member's kind.
            pub fn decode(bytes: &[u8]) -> Result<Self, $crate::MemberError> {
                $crate::decode_member(bytes)
            }

            /// The member's content address: the SHA-256 of its canonical payload.
            pub fn address(&self) -> Result<[u8; 32], $crate::MemberError> {
                $crate::member_address(self)
            }
        }
    };
}

/// The content address of a member: the SHA-256 of its canonical payload.
///
/// This is the value a `.krsz` binding stores and a store indexes by, so the rule lives here
/// beside the encoder that already computes it, rather than being repeated by every caller
/// that needs an address without the container around it.
pub fn member_address<T: Member>(value: &T) -> Result<[u8; 32], MemberError> {
    Ok(kur1ous_hash::sha256(&serde_json::to_vec(value)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
    struct Demo {
        name: String,
    }

    impl Member for Demo {
        const KIND: RecordKind = RecordKind::Json;
        const VERSION: u16 = 3;
    }

    #[test]
    fn round_trips_through_the_generic_path() {
        let demo = Demo {
            name: "widget".into(),
        };
        let bytes = encode_member(&demo).expect("encode");
        assert_eq!(decode_member::<Demo>(&bytes).expect("decode"), demo);
    }

    #[test]
    fn a_wrong_kind_container_is_rejected() {
        let other = build_container(RecordKind::Model.as_byte(), 1, b"{}", [0u8; 32]);
        match decode_member::<Demo>(&other) {
            Err(MemberError::BadContainer(RecordKind::Json)) => {}
            other => panic!("expected a container error for the json kind, got {other:?}"),
        }
    }

    #[test]
    fn a_non_payload_is_reported_as_json() {
        match decode_member::<Demo>(b"not a container") {
            Err(MemberError::BadContainer(RecordKind::Json)) => {}
            other => panic!("expected a container error, got {other:?}"),
        }
        let container = build_container(
            RecordKind::Json.as_byte(),
            3,
            b"{",
            kur1ous_hash::sha256(b"{"),
        );
        assert!(matches!(
            decode_member::<Demo>(&container),
            Err(MemberError::Json(_))
        ));
    }

    #[test]
    fn a_corrupted_payload_is_refused_with_hash_mismatch() {
        let demo = Demo {
            name: "widget".into(),
        };
        let mut bytes = encode_member(&demo).expect("encode");
        // Mutate a byte inside the string value so the JSON itself stays syntactically valid.
        let pos = bytes
            .windows(6)
            .position(|window| window == b"widget")
            .expect("payload present");
        bytes[pos] = b'W';
        match decode_member::<Demo>(&bytes) {
            Err(MemberError::HashMismatch {
                kind: RecordKind::Json,
                ..
            }) => {}
            other => panic!("expected HashMismatch, got {other:?}"),
        }
    }

    #[test]
    fn unaligned_slice_still_decodes() {
        let demo = Demo {
            name: "aligned".into(),
        };
        let bytes = encode_member(&demo).expect("encode");
        let mut padded = Vec::with_capacity(bytes.len() + 1);
        padded.push(0xFF);
        padded.extend_from_slice(&bytes);
        assert_eq!(decode_member::<Demo>(&padded[1..]).expect("decode"), demo);
    }

    #[test]
    fn errors_name_their_extension_and_stay_errors() {
        let err = MemberError::BadContainer(RecordKind::Light);
        assert_eq!(err.to_string(), "not a valid .krsx container");
        let boxed: Box<dyn std::error::Error> = Box::new(err);
        assert!(boxed.to_string().contains(".krsx"));
        let bad_json =
            MemberError::from(serde_json::from_str::<Demo>("{").expect_err("invalid json"));
        assert!(bad_json.to_string().starts_with("invalid member payload"));
    }

    #[test]
    fn the_written_record_carries_the_member_version() {
        let demo = Demo { name: "v3".into() };
        let bytes = encode_member(&demo).expect("encode");
        let index = crate::Index::from_bytes(&bytes);
        let record = &index.records().expect("records")[0];
        assert_eq!(record.kind, RecordKind::Json.as_byte());
        assert_eq!(record.version, Demo::VERSION);
    }

    #[test]
    fn compressed_member_round_trips_shrinks_and_keeps_uncompressed_hash() {
        let demo = Demo {
            name: "repetitive_material_channel_".repeat(24),
        };
        let plain = encode_member(&demo).expect("encode plain");
        let compressed = encode_member_compressed(&demo).expect("encode compressed");
        assert!(compressed.len() < plain.len());

        let plain_rec = crate::Index::from_bytes(&plain).record(0).unwrap();
        let comp_rec = crate::Index::from_bytes(&compressed).record(0).unwrap();
        assert_eq!(plain_rec.flags, 0);
        assert!(comp_rec.is_compressed());
        assert_eq!(plain_rec.hash, comp_rec.hash);
        assert_eq!(decode_member::<Demo>(&compressed).expect("decode compressed"), demo);
    }

    #[test]
    fn compressed_container_tamper_and_unknown_flags_are_refused() {
        let demo = Demo {
            name: "repetitive_tamper_test_".repeat(20),
        };
        let mut compressed = encode_member_compressed(&demo).expect("encode compressed");
        let last = compressed.len() - 1;
        compressed[last] ^= 0xFF;
        assert!(matches!(
            decode_member::<Demo>(&compressed),
            Err(MemberError::BadContainer(RecordKind::Json))
                | Err(MemberError::HashMismatch { .. })
        ));

        let mut bad_flags = encode_member(&demo).expect("encode plain");
        // Byte 64 + 5 is the `flags` byte of record 0.
        bad_flags[crate::HEADER_SIZE + 5] = 0x02;
        assert!(matches!(
            decode_member::<Demo>(&bad_flags),
            Err(MemberError::BadContainer(RecordKind::Json))
        ));
    }
}
