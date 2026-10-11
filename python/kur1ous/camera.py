"""Python API for ``.krscam`` — the camera layer.

One container holds a *rig* of cameras, mirroring ``.krsx``'s light rig. Each camera carries its
shot parameters and a canonical placement — row-major 4x4 with translation in the fourth column, in
Y-up metres — which is exactly the convention ``.krsly`` uses, so a layout can place a camera
without any further conversion.

The file plumbing is `MemberFile`'s; this module declares the dict shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from ._member import MemberFile
from .layout import IDENTITY


@dataclass
class Camera:
    """One camera: its shot parameters and where it sits in canonical space."""

    name: str
    kind: str = "perspective"
    focal_length: float = 50.0  # millimetres
    sensor_width: float = 36.0  # film back, millimetres
    near_clip: float = 0.1  # canonical metres
    far_clip: float = 1000.0
    transform: List[float] = field(default_factory=lambda: list(IDENTITY))

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "kind": self.kind,
            "focal_length": float(self.focal_length),
            "sensor_width": float(self.sensor_width),
            "near_clip": float(self.near_clip),
            "far_clip": float(self.far_clip),
            "transform": list(self.transform),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Camera":
        transform = data.get("transform")
        return cls(
            name=data["name"],
            kind=data.get("kind", "perspective"),
            focal_length=float(data.get("focal_length", 50.0)),
            sensor_width=float(data.get("sensor_width", 36.0)),
            near_clip=float(data.get("near_clip", 0.1)),
            far_clip=float(data.get("far_clip", 1000.0)),
            transform=list(transform) if transform is not None else list(IDENTITY),
        )


@dataclass
class CameraRig(MemberFile):
    """The camera layer: the named cameras a shot uses."""

    name: str
    cameras: List[Camera] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "cameras": [camera.to_dict() for camera in self.cameras],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CameraRig":
        return cls(
            name=data["name"],
            cameras=[Camera.from_dict(raw) for raw in data.get("cameras", [])],
        )

    @staticmethod
    def native_functions(native):
        """The `.krscam` pair from the compiled extension."""
        return native.encode_camera, native.decode_camera
