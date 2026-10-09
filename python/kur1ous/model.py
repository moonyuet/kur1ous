"""Python API for ``.krsm`` — geometry + material slots, the look target."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List

from . import _ensure_native
from ._json import payload

_EMPTY_HASH = b"\x00" * 32


@dataclass
class Model:
    """A look target: geometry plus the ordered material slots a look fills."""

    name: str
    material_slots: List[str] = field(default_factory=list)
    geometry_hash: bytes = _EMPTY_HASH  # 32-byte SHA-256
    geometry_size: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "material_slots": list(self.material_slots),
            "geometry": {
                "hash": list(self.geometry_hash),
                "size": int(self.geometry_size),
            },
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Model":
        geometry = data.get("geometry") or {}
        return cls(
            name=data["name"],
            material_slots=list(data.get("material_slots", [])),
            geometry_hash=bytes(geometry.get("hash") or _EMPTY_HASH),
            geometry_size=int(geometry.get("size", 0)),
        )

    def encode(self) -> bytes:
        """Encode into a ``.krsm`` container (bytes)."""
        native = _ensure_native()
        return native.encode_model(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this model to a ``.krsm`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "Model":
        """Decode a ``.krsm`` container into a :class:`Model`."""
        native = _ensure_native()
        return cls.from_dict(json.loads(native.decode_model(data)))

    @classmethod
    def load(cls, path: str) -> "Model":
        """Read a ``.krsm`` file into a :class:`Model`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
