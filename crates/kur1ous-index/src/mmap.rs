//! Memory-mapped, zero-copy file access.

use std::fs::File;
use std::io;
use std::path::Path;

use memmap2::Mmap;

/// A read-only, zero-copy view of a `.krs*` file.
pub struct MappedFile {
    mmap: Mmap,
}

impl MappedFile {
    /// Memory-map the file at `path` read-only.
    pub fn open(path: impl AsRef<Path>) -> io::Result<Self> {
        let file = File::open(path)?;
        if file.metadata()?.len() == 0 {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "cannot map an empty file",
            ));
        }
        // SAFETY: the mapping is read-only and the file is not modified while mapped.
        let mmap = unsafe { Mmap::map(&file)? };
        Ok(Self { mmap })
    }

    /// Borrow the whole file as bytes without copying.
    pub fn as_bytes(&self) -> &[u8] {
        &self.mmap
    }

    /// Length of the mapped region in bytes.
    pub fn len(&self) -> usize {
        self.mmap.len()
    }

    /// True if the mapped region is empty.
    pub fn is_empty(&self) -> bool {
        self.mmap.is_empty()
    }

    /// Zero-copy slice for a byte range, if in bounds.
    pub fn get(&self, range: std::ops::Range<usize>) -> Option<&[u8]> {
        self.mmap.get(range)
    }
}
