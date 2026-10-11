"""Python API for ``.krsly`` — static model placement / scene layout.

A layout places :class:`~kur1ous.model.Model` assets into a scene by name,
each with a 4x4 transform and an optional parent node. It carries transforms
only: geometry stays in the ``.krsm`` / ``.krsgeo`` pair, so layouts stay small
and diffable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import _ensure_native
from ._json import payload

# 4x4 identity, row-major, column-vector convention (translation in 4th column).
IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


@dataclass
class LayoutNode:
    """A single placement: which model, where it sits, and under which parent."""

    name: str
    model: Optional[str] = None
    parent: Optional[str] = None
    camera: Optional[str] = None
    transform: List[float] = field(default_factory=lambda: list(IDENTITY))

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        out: Dict[str, Any] = {"name": self.name, "transform": list(self.transform)}
        if self.model is not None:
            out["model"] = self.model
        if self.parent is not None:
            out["parent"] = self.parent
        if self.camera is not None:
            out["camera"] = self.camera
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LayoutNode":
        transform = data.get("transform")
        return cls(
            name=data["name"],
            model=data.get("model"),
            parent=data.get("parent"),
            camera=data.get("camera"),
            transform=list(transform) if transform is not None else list(IDENTITY),
        )


@dataclass
class Layout:
    """A static scene layout: named placements of models in a parent hierarchy."""

    name: str
    nodes: List[LayoutNode] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "nodes": [node.to_dict() for node in self.nodes],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Layout":
        return cls(
            name=data["name"],
            nodes=[LayoutNode.from_dict(n) for n in data.get("nodes", [])],
        )

    def encode(self) -> bytes:
        """Encode into a ``.krsly`` container (bytes)."""
        native = _ensure_native()
        return native.encode_layout(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this layout to a ``.krsly`` file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "Layout":
        """Decode a ``.krsly`` container into a :class:`Layout`."""
        native = _ensure_native()
        return cls.from_dict(json.loads(native.decode_layout(data)))

    @classmethod
    def load(cls, path: str) -> "Layout":
        """Read a ``.krsly`` file into a :class:`Layout`."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
