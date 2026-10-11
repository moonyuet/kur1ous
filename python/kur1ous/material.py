"""Python API for ``.krsmt`` — a material definition.

A look records *addresses* (``MaterialBinding.material_hash``), and until this member existed
nothing in the family could produce one: applying a look meant handing the importer a map of
invented hashes to definitions. A material's content address **is** the hash a look binds,
which is what makes :mod:`kur1ous.store` possible.

A :class:`Material` is deliberately shaped like the DCC layer's ``MaterialDef`` — the same
``shader``, ``values``, ``textures`` and ``name`` attributes — so one can be handed straight
to an integration with no adapter, and :meth:`Material.from_def` goes the other way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from . import _ensure_native
from ._json import payload


@dataclass
class Material:
    """A material: canonical channel values plus texture references."""

    name: str
    shader: str = ""
    values: Dict[str, Any] = field(default_factory=dict)
    textures: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "shader": self.shader,
            "textures": dict(self.textures),
            "values": dict(self.values),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Material":
        return cls(
            name=data.get("name", ""),
            shader=data.get("shader", "") or "",
            values=dict(data.get("values") or {}),
            textures=dict(data.get("textures") or {}),
        )

    @classmethod
    def from_def(cls, definition: Any, name: Optional[str] = None) -> "Material":
        """Adapt a DCC-layer ``MaterialDef`` — or anything shaped like one."""
        return cls(
            name=name if name is not None else (getattr(definition, "name", "") or ""),
            shader=getattr(definition, "shader", "") or "",
            values=dict(getattr(definition, "values", {}) or {}),
            textures=dict(getattr(definition, "textures", {}) or {}),
        )

    def encode(self) -> bytes:
        """Encode into a ``.krsmt`` container (bytes)."""
        return _ensure_native().encode_material(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this material to a ``.krsmt`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "Material":
        """Decode a ``.krsmt`` container into a :class:`Material`."""
        return cls.from_dict(json.loads(_ensure_native().decode_material(data)))

    @classmethod
    def load(cls, path: str) -> "Material":
        """Read a ``.krsmt`` file into a :class:`Material`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())

    @property
    def address(self) -> str:
        """The content address a look's ``material_hash`` carries, as hex.

        It is the SHA-256 of the member's canonical payload, so the same material always has
        the same address — including when it was built with its dictionaries in a different
        order, which is why the payload uses sorted maps.
        """
        return _ensure_native().container_hash(self.encode())
