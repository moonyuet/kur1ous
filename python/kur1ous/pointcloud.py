"""Python API for ``.krspt`` — point clouds.

A point cloud is positions without polygons: no faces, no corners, no material slots. It is its own
member (kind ``0x0C``) so a cache, whose frames name ``.krsgeo`` geometry, can never hold one and a
consumer of geometry never receives points by accident.

Positions are canonical: right-handed, Y-up, metres. A non-finite coordinate and an empty cloud are
both refused on encode.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from ._member import MemberFile


@dataclass
class PointCloud(MemberFile):
    """A point cloud: a name and positions, in canonical space."""

    @staticmethod
    def native_functions(native):
        """The `.pointcloud` pair from the compiled extension."""
        return native.encode_pointcloud, native.decode_pointcloud

    name: str
    points: List[List[float]] = field(default_factory=list)

    def __len__(self) -> int:
        """How many points the cloud holds."""
        return len(self.points)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "points": [[float(value) for value in point] for point in self.points],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PointCloud":
        return cls(
            name=data["name"],
            points=[[float(value) for value in point] for point in data.get("points", [])],
        )
