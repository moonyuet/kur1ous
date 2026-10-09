"""Python API for ``.krsz`` — textures + material bindings."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List

from . import _ensure_native
from ._json import payload

_EMPTY_HASH = b"\x00" * 32


@dataclass
class TextureRef:
    """A texture bound to a named channel."""

    channel: str
    texture_hash: bytes = _EMPTY_HASH  # 32-byte SHA-256


@dataclass
class MaterialBinding:
    """A material bound to a model slot, with its texture channels."""

    slot: str
    material_hash: bytes = _EMPTY_HASH  # 32-byte SHA-256
    textures: List[TextureRef] = field(default_factory=list)


@dataclass
class Look:
    """Materials and textures bound into a model's material slots."""

    name: str
    bindings: List[MaterialBinding] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "bindings": [
                {
                    "slot": binding.slot,
                    "material_hash": list(binding.material_hash),
                    "textures": [
                        {"channel": t.channel, "texture_hash": list(t.texture_hash)}
                        for t in binding.textures
                    ],
                }
                for binding in self.bindings
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Look":
        bindings = []
        for raw in data.get("bindings", []):
            bindings.append(
                MaterialBinding(
                    slot=raw["slot"],
                    material_hash=bytes(raw.get("material_hash") or _EMPTY_HASH),
                    textures=[
                        TextureRef(
                            channel=t["channel"],
                            texture_hash=bytes(t.get("texture_hash") or _EMPTY_HASH),
                        )
                        for t in raw.get("textures", [])
                    ],
                )
            )
        return cls(name=data["name"], bindings=bindings)

    def encode(self) -> bytes:
        """Encode into a ``.krsz`` container (bytes)."""
        native = _ensure_native()
        return native.encode_look(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this look to a ``.krsz`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "Look":
        """Decode a ``.krsz`` container into a :class:`Look`."""
        native = _ensure_native()
        return cls.from_dict(json.loads(native.decode_look(data)))

    @classmethod
    def load(cls, path: str) -> "Look":
        """Read a ``.krsz`` file into a :class:`Look`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
