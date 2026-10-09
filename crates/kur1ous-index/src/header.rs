//! Container header (16 bytes), shared by every `.krs*` file.

use bytemuck::{Pod, Zeroable};

/// Container magic for all binary members of the family.
pub const CONTAINER_MAGIC: [u8; 4] = *b"KRSC";

/// Size of the container header in bytes.
pub const HEADER_SIZE: usize = 16;

/// Fixed-size container header.
///
/// Layout (all little-endian):
/// - `magic`        [0..4]    `KRSC`
/// - `version`      [4..6]    container version
/// - `header_size`  [6..8]    always 16
/// - `record_count` [8..12]   number of index records
/// - `reserved`     [12..16]  zero
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq, Pod, Zeroable)]
pub struct Header {
    pub magic: [u8; 4],
    pub version: u16,
    pub header_size: u16,
    pub record_count: u32,
    pub reserved: u32,
}

impl Header {
    /// Build a header for `record_count` records.
    pub const fn new(version: u16, record_count: u32) -> Self {
        Self {
            magic: CONTAINER_MAGIC,
            version,
            record_count,
            header_size: HEADER_SIZE as u16,
            reserved: 0,
        }
    }

    /// True if the header carries the expected magic.
    pub fn validate(&self) -> bool {
        self.magic == CONTAINER_MAGIC
    }
}
