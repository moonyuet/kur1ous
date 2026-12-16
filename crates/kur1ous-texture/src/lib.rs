//! KTX2 texture payloads: a `.krstx` carries a texture's file bytes, addressed by their SHA-256.
//!
//! A `.krsmt`'s texture references are content addresses — the SHA-256 of the texture file's
//! bytes, which is what `TextureStore` already computes for a file on disk. This member carries
//! those bytes in a record of kind `Texture`, so the payload's address **is** the reference a
//! material already holds, and it can travel inside a bundle beside the `.krsmt` payloads that
//! name it.
//!
//! Only KTX2 is accepted here: the 12-byte KTX2 identifier and the 80-byte header must be present.
//! The bytes are the payload — nothing is re-encoded or transcoded — so a texture a look already
//! points at by address is byte-for-byte what the host reads.

use kur1ous_index::{Index, MemberError, RecordKind};

/// The version new `.krstx` containers claim.
pub const VERSION: u16 = 1;

/// The KTX2 file identifier (12 bytes) every KTX2 file starts with.
pub const KTX2_MAGIC: [u8; 12] = [
    0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A,
];

/// A KTX2 file's fixed header: identifier (12) + 9 `u32` fields + 4 `u32` offsets + 2 `u64` lengths.
pub const KTX2_HEADER_SIZE: usize = 80;

/// Why a texture payload cannot be written or read.
#[derive(Debug)]
pub enum TextureError {
    /// The shared container error.
    Member(MemberError),
    /// The bytes do not begin with the KTX2 identifier.
    NotKtx2,
    /// Fewer bytes than the fixed KTX2 header needs.
    Truncated { found: usize },
    /// The container's record is not a texture payload.
    NotATexture,
    /// The record's hash does not match the payload it points at.
    HashMismatch {
        expected: [u8; 32],
        found: [u8; 32],
    },
}

impl std::fmt::Display for TextureError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(formatter, "{error}"),
            Self::NotKtx2 => write!(formatter, "not a KTX2 file: the KTX2 identifier is missing"),
            Self::Truncated { found } => write!(
                formatter,
                "a KTX2 header needs {KTX2_HEADER_SIZE} bytes, found {found}"
            ),
            Self::NotATexture => write!(formatter, "the first record is not a texture payload"),
            Self::HashMismatch { expected, found } => write!(
                formatter,
                "payload hashes to {} but the record names {}",
                hex(found),
                hex(expected)
            ),
        }
    }
}

impl std::error::Error for TextureError {}

impl From<MemberError> for TextureError {
    fn from(error: MemberError) -> Self {
        Self::Member(error)
    }
}

fn hex(address: &[u8; 32]) -> String {
    address.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Whether the bytes start with the KTX2 identifier.
pub fn is_ktx2(bytes: &[u8]) -> bool {
    bytes.starts_with(&KTX2_MAGIC)
}

/// Check that the bytes are a KTX2 file: the identifier and a complete 80-byte header.
pub fn validate(ktx2: &[u8]) -> Result<(), TextureError> {
    if !is_ktx2(ktx2) {
        return Err(TextureError::NotKtx2);
    }
    if ktx2.len() < KTX2_HEADER_SIZE {
        return Err(TextureError::Truncated {
            found: ktx2.len(),
        });
    }
    Ok(())
}

/// The content address a material's texture reference holds: the SHA-256 of the file bytes.
pub fn address(ktx2: &[u8]) -> [u8; 32] {
    kur1ous_hash::sha256(ktx2)
}

/// Build a `.krstx` container holding the KTX2 bytes.
pub fn encode(ktx2: &[u8]) -> Result<Vec<u8>, TextureError> {
    validate(ktx2)?;
    Ok(kur1ous_index::build_container(
        RecordKind::Texture.as_byte(),
        VERSION,
        ktx2,
        kur1ous_hash::sha256(ktx2),
    ))
}

/// Read the KTX2 bytes back out of a `.krstx` container (or any container whose first record is a
/// texture payload). The record's hash is checked against the payload before its bytes are handed
/// back, and the KTX2 header is validated again: a container written by something other than this
/// encoder is still not trusted.
pub fn decode(container: &[u8]) -> Result<Vec<u8>, TextureError> {
    let index = Index::from_bytes(container);
    let record = index.record(0).ok_or(TextureError::NotATexture)?;
    if record.kind() != RecordKind::Texture {
        return Err(TextureError::NotATexture);
    }
    let payload = index
        .payload_uncompressed(&record)
        .ok_or(TextureError::Truncated {
            found: container.len(),
        })?;
    let found = kur1ous_hash::sha256(&payload);
    if found != record.hash {
        return Err(TextureError::HashMismatch {
            expected: record.hash,
            found,
        });
    }
    let bytes = payload.into_owned();
    validate(&bytes)?;
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A minimal KTX2 header: identifier + 80 bytes; width and height in the `u32` fields.
    fn ktx2(width: u32, height: u32) -> Vec<u8> {
        let mut bytes = vec![0u8; KTX2_HEADER_SIZE];
        bytes[..12].copy_from_slice(&KTX2_MAGIC);
        bytes[20..24].copy_from_slice(&width.to_le_bytes());
        bytes[24..28].copy_from_slice(&height.to_le_bytes());
        bytes
    }

    #[test]
    fn a_ktx2_payload_round_trips_and_is_addressed_by_its_bytes() {
        let source = ktx2(64, 32);
        let container = encode(&source).expect("encodes");
        assert_eq!(decode(&container).expect("decodes"), source);
        assert_eq!(address(&source), kur1ous_hash::sha256(&source));
        assert_eq!(
            kur1ous_index::first_payload(&container, RecordKind::Texture).expect("a payload"),
            source.as_slice()
        );
    }

    #[test]
    fn non_ktx2_bytes_and_a_short_header_are_refused() {
        assert!(matches!(encode(b"not a texture").unwrap_err(), TextureError::NotKtx2));
        let mut short = ktx2(1, 1);
        short.truncate(40);
        assert!(matches!(
            encode(&short).unwrap_err(),
            TextureError::Truncated { found: 40 }
        ));
    }

    #[test]
    fn a_container_of_another_kind_is_not_a_texture() {
        let other = kur1ous_index::build_container(
            RecordKind::Look.as_byte(),
            1,
            &ktx2(1, 1),
            kur1ous_hash::sha256(&ktx2(1, 1)),
        );
        assert!(matches!(decode(&other).unwrap_err(), TextureError::NotATexture));
    }

    #[test]
    fn a_tampered_payload_is_refused_by_its_hash() {
        let source = ktx2(4, 4);
        let mut container = encode(&source).expect("encodes");
        // Flip a byte in the header: the record still hashes the original payload.
        let last = container.len() - 1;
        container[last] ^= 0xFF;
        assert!(matches!(
            decode(&container).unwrap_err(),
            TextureError::HashMismatch { .. }
        ));
    }
}
