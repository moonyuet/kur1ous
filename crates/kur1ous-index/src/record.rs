//! The 64-byte index record shared by every `.krs*` container.

use bytemuck::{Pod, Zeroable};

/// Magic identifier shared by all kur1ous index records.
pub const MAGIC: [u8; 4] = *b"KRS1";

/// Size of a serialized record in bytes.
pub const RECORD_SIZE: usize = 64;

/// Flag bit indicating a zlib-compressed record payload (`KRSRecord::flags`).
pub const FLAG_COMPRESSED_ZLIB: u8 = 0x01;

/// Logical kind of the payload a record points at.
#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum RecordKind {
    /// `.krs` — plain JSON form (debug/diff).
    Json = 0x01,
    /// `.krsm` — geometry + material slots.
    Model = 0x02,
    /// `.krsz` — textures + material bindings.
    Look = 0x03,
    /// `.krsx` — lighting rig / HDRI / render context.
    Light = 0x04,
    /// `.krsc` — model + look + light bundle.
    Combo = 0x05,
    /// `.krsl` — collection of looks / lights / presets.
    Library = 0x06,
    /// `.krsly` — static model placement / scene layout.
    Layout = 0x07,
    /// `.krscam` — cameras for a shot / the camera layer.
    Camera = 0x08,
    /// `.krsr` — a skeleton: named joints with local transforms.
    Rig = 0x09,
    /// `.krsa` — an animation clip: keyed channels, on a joint or a shape key.
    Animation = 0x0A,
    /// `.krsf` — an FX cache: geometry sampled over time, named by content address.
    Cache = 0x0B,
    /// `.krspt` — a point cloud: positions without polygons.
    PointCloud = 0x0C,
    /// `.krsb` — blend shapes: a named set of per-vertex offsets.
    Blend = 0x0E,
    /// `.krsgeo` — the geometry bytes a model names, carried inside a bundle.
    Geometry = 0x0F,
    /// `.krsmt` — a material definition: the payload a `.krsz` binding points at.
    Material = 0x0D,
    /// `.krsvol` — volume references: a VDB stays on disk, the member carries path and hash.
    Volume = 0x11,
    /// `.krstx` — a KTX2 texture payload, addressed by the SHA-256 of its bytes.
    Texture = 0x12,
    /// `.krsref` — a reference layer: external `.krs*` files, optionally pinned or unloaded.
    Reference = 0x13,
    /// Anything else; kept for forward compatibility.
    ///
    /// The discriminant is explicit and high because it is never written: `as_byte` returns the
    /// payload this variant carries. Without one it would take the next code after `Material`,
    /// which is now taken by `.krsgeo` (Geometry, `0x0F`).
    Unknown(u8) = 0xFF,
}

impl RecordKind {
    pub const fn from_byte(b: u8) -> Self {
        match b {
            0x01 => Self::Json,
            0x02 => Self::Model,
            0x03 => Self::Look,
            0x04 => Self::Light,
            0x05 => Self::Combo,
            0x06 => Self::Library,
            0x07 => Self::Layout,
            0x08 => Self::Camera,
            0x09 => Self::Rig,
            0x0A => Self::Animation,
              0x0B => Self::Cache,
              0x0C => Self::PointCloud,
            0x0E => Self::Blend,
              0x0F => Self::Geometry,
            0x0D => Self::Material,
              0x11 => Self::Volume,
               0x12 => Self::Texture,
               0x13 => Self::Reference,
            other => Self::Unknown(other),
        }
    }

    pub const fn as_byte(self) -> u8 {
        match self {
            Self::Json => 0x01,
            Self::Model => 0x02,
            Self::Look => 0x03,
            Self::Light => 0x04,
            Self::Combo => 0x05,
            Self::Library => 0x06,
            Self::Layout => 0x07,
            Self::Camera => 0x08,
            Self::Rig => 0x09,
            Self::Animation => 0x0A,
              Self::Cache => 0x0B,
              Self::PointCloud => 0x0C,
            Self::Blend => 0x0E,
              Self::Geometry => 0x0F,
            Self::Material => 0x0D,
              Self::Volume => 0x11,
              Self::Texture => 0x12,
              Self::Reference => 0x13,
            Self::Unknown(b) => b,
        }
    }

    /// The canonical file extension this kind is stored under.
    ///
    /// Used to name the format in diagnostics. An unknown kind has no extension
    /// of its own, so it falls back to the plain `.krs` JSON form: that is what
    /// the record kind means to a reader that does not recognise the code.
    pub const fn extension(self) -> &'static str {
        match self {
            Self::Json => ".krs",
            Self::Model => ".krsm",
            Self::Look => ".krsz",
            Self::Light => ".krsx",
            Self::Combo => ".krsc",
            Self::Library => ".krsl",
            Self::Layout => ".krsly",
            Self::Camera => ".krscam",
            Self::Rig => ".krsr",
            Self::Animation => ".krsa",
            Self::Cache => ".krsf",
              Self::PointCloud => ".krspt",
            Self::Blend => ".krsb",
            Self::Geometry => ".krsgeo",
            Self::Material => ".krsmt",
              Self::Volume => ".krsvol",
              Self::Texture => ".krstx",
              Self::Reference => ".krsref",
            Self::Unknown(_) => ".krs",
        }
    }
}

/// A single 64-byte index record.
///
/// Layout (all little-endian):
/// - `magic`    [0..4]   `KRS1`
/// - `kind`     [4]      payload kind code
/// - `flags`    [5]      compression/encoding flags (`0` = uncompressed, `0x01` = zlib)
/// - `version`  [6..8]   member version
/// - `offset`   [8..16]  payload start within the container
/// - `size`     [16..24] payload byte length
/// - `hash`     [24..56] SHA-256 of the payload
/// - `reserved` [56..64] zero
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Pod, Zeroable)]
pub struct KRSRecord {
    pub magic: [u8; 4],
    pub kind: u8,
    pub flags: u8,
    pub version: u16,
    pub offset: u64,
    pub size: u64,
    pub hash: [u8; 32],
    pub reserved: [u8; 8],
}

impl KRSRecord {
    /// Build a record pointing at a payload.
    pub const fn new(kind: u8, version: u16, offset: u64, size: u64, hash: [u8; 32]) -> Self {
        Self {
            magic: MAGIC,
            kind,
            flags: 0,
            version,
            offset,
            size,
            hash,
            reserved: [0; 8],
        }
    }

    /// The record's kind as an enum.
    pub fn kind(&self) -> RecordKind {
        RecordKind::from_byte(self.kind)
    }

    /// True if the record payload is zlib-compressed (`FLAG_COMPRESSED_ZLIB`).
    pub fn is_compressed(&self) -> bool {
        self.flags & FLAG_COMPRESSED_ZLIB != 0
    }

    /// True if the record carries the expected magic.
    pub fn validate(&self) -> bool {
        self.magic == MAGIC
    }

    /// Serialize to a 64-byte array.
    pub fn to_bytes(&self) -> [u8; RECORD_SIZE] {
        let mut out = [0u8; RECORD_SIZE];
        out.copy_from_slice(bytemuck::bytes_of(self));
        out
    }

    /// Deserialize from a slice of at least 64 bytes.
    ///
    /// The copy is alignment-independent; safe to call on any slice.
    pub fn from_bytes(bytes: &[u8]) -> Option<Self> {
        let src = bytes.get(..RECORD_SIZE)?;
        let record: Self = bytemuck::pod_read_unaligned(src);
        record.validate().then_some(record)
    }
}
