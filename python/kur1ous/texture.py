"""Python API for ``.krstx`` — a KTX2 texture payload.

A ``.krsmt`` texture reference is the SHA-256 of a texture file's bytes; ``Texture`` wraps those
bytes in a container of kind ``Texture`` (``0x12``) whose address **is** that reference. It can be
saved as a ``.krstx`` file or embedded in a combo bundle beside the materials that name it, and
the bytes a host receives are the file's bytes — nothing is transcoded.

Both encoding and decoding validate that the payload is a KTX2 file: the 12-byte identifier and the
80-byte header must be present.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Union

from . import _ensure_native


class Texture:
    """A KTX2 texture payload: the file's bytes, addressed by their SHA-256."""

    def __init__(self, data: bytes):
        self.data = bytes(data)

    def __len__(self) -> int:
        return len(self.data)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Texture) and self.data == other.data

    def __repr__(self) -> str:
        return f"Texture({len(self.data)} bytes, {self.address.hex()[:12]}...)"

    @classmethod
    def from_file(cls, path: Union[str, Path]) -> "Texture":
        """A texture from a ``.ktx2`` file on disk."""
        return cls(Path(path).read_bytes())

    @property
    def address(self) -> bytes:
        """The content address a material's texture reference names: SHA-256 of the file bytes."""
        return hashlib.sha256(self.data).digest()

    def encode(self) -> bytes:
        """Build the ``.krstx`` container bytes."""
        return bytes(_ensure_native().encode_texture(self.data))

    @classmethod
    def decode(cls, data: bytes) -> "Texture":
        """Read a ``.krstx`` container back into KTX2 bytes."""
        return cls(bytes(_ensure_native().decode_texture(bytes(data))))

    def save(self, path: Union[str, Path]) -> None:
        """Write the ``.krstx`` container."""
        Path(path).write_bytes(self.encode())

    @classmethod
    def load(cls, path: Union[str, Path]) -> "Texture":
        """Read a ``.krstx`` container from disk."""
        return cls.decode(Path(path).read_bytes())
