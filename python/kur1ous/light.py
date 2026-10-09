"""Python API for ``.krsx`` — lighting rig / HDRI / render context.

Reserved for v0.2: the field list is provisional, but encode/decode round-trip
works today so tooling can be developed against the provisional schema.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import _ensure_native
from ._json import payload


@dataclass
class Light:
    """A provisional light source description."""

    name: str
    kind: str = "point"


@dataclass
class LightRig:
    """A provisional light rig."""

    name: str
    hdri: Optional[bytes] = None  # 32-byte SHA-256, if any
    lights: List[Light] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "hdri": list(self.hdri) if self.hdri is not None else None,
            "lights": [{"name": l.name, "kind": l.kind} for l in self.lights],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LightRig":
        hdri = data.get("hdri")
        return cls(
            name=data["name"],
            hdri=bytes(hdri) if hdri is not None else None,
            lights=[
                Light(name=l["name"], kind=l.get("kind", "point"))
                for l in data.get("lights", [])
            ],
        )

    def encode(self) -> bytes:
        """Encode into a ``.krsx`` container (bytes, provisional schema)."""
        native = _ensure_native()
        return native.encode_light(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this rig to a ``.krsx`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "LightRig":
        """Decode a ``.krsx`` container into a :class:`LightRig`."""
        native = _ensure_native()
        return cls.from_dict(json.loads(native.decode_light(data)))

    @classmethod
    def load(cls, path: str) -> "LightRig":
        """Read a ``.krsx`` file into a :class:`LightRig`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
