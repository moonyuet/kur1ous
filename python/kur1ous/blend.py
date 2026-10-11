"""Python API for ``.krsb`` — blend shapes.

A shape's offsets are three floats per vertex, in the mesh's vertex order, as canonical-space
offsets in metres — not absolute positions, so a shape survives the mesh being moved. The set
carries `vertex_count` so a loader can tell whether it belongs to the mesh in front of it before
deforming anything; `is_consistent` answers that, and the Rust side refuses to write a set whose
shapes disagree.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import _ensure_native
from ._json import payload

#: Three floats per vertex.
COMPONENTS_PER_VERTEX = 3


@dataclass
class Shape:
    """One shape: a name and its deltas."""

    name: str
    offsets: List[float] = field(default_factory=list)

    def vertex_count(self) -> int:
        """How many vertices these offsets describe."""
        return len(self.offsets) // COMPONENTS_PER_VERTEX

    def at(self, vertex: int) -> Optional[List[float]]:
        """The offset of one vertex, or None when the shape does not have it."""
        start = vertex * COMPONENTS_PER_VERTEX
        chunk = self.offsets[start : start + COMPONENTS_PER_VERTEX]
        return list(chunk) if len(chunk) == COMPONENTS_PER_VERTEX else None

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"name": self.name, "offsets": [float(value) for value in self.offsets]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Shape":
        return cls(name=data["name"], offsets=[float(v) for v in data.get("offsets", [])])


@dataclass
class BlendSet:
    """A blend shape set: the shapes one mesh can be driven by."""

    name: str
    vertex_count: int = 0
    shapes: List[Shape] = field(default_factory=list)

    def shape(self, name: str) -> Optional[Shape]:
        """The shape called ``name``, if there is one."""
        for shape in self.shapes:
            if shape.name == name:
                return shape
        return None

    def names(self) -> List[str]:
        """Every shape name, in order — what a host builds its channels from."""
        return [shape.name for shape in self.shapes]

    def is_consistent(self) -> bool:
        """Whether every shape covers exactly ``vertex_count`` vertices."""
        return all(
            shape.vertex_count() == self.vertex_count
            and len(shape.offsets) % COMPONENTS_PER_VERTEX == 0
            for shape in self.shapes
        )

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "vertex_count": int(self.vertex_count),
            "shapes": [shape.to_dict() for shape in self.shapes],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlendSet":
        return cls(
            name=data["name"],
            vertex_count=int(data.get("vertex_count", 0)),
            shapes=[Shape.from_dict(raw) for raw in data.get("shapes", [])],
        )

    def encode(self) -> bytes:
        """Encode into a ``.krsb`` container (bytes)."""
        return _ensure_native().encode_blend(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this set to a ``.krsb`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "BlendSet":
        """Decode a ``.krsb`` container into a :class:`BlendSet`."""
        return cls.from_dict(json.loads(_ensure_native().decode_blend(data)))

    @classmethod
    def load(cls, path: str) -> "BlendSet":
        """Read a ``.krsb`` file into a :class:`BlendSet`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
