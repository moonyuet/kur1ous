"""Python API for ``.krsx`` — lighting rig / HDRI / render context.

One container holds a named lighting rig plus its optional HDRI environment
address and canonical light sources. Placement uses the same canonical space as
``.krsly`` and ``.krscam`` (right-handed, Y-up metres, row-major 4x4 with
translation in the fourth column).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ._member import MemberFile
from .layout import IDENTITY

_OPTIONAL_FLOATS = (
    "color_temperature",
    "width",
    "height",
    "cone_angle",
    "penumbra_angle",
    "spread",
)


@dataclass
class Light:
    """A canonical light source description."""

    name: str
    kind: str = "point"
    intensity: float = 1.0
    exposure: float = 0.0
    color: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    color_temperature: Optional[float] = None
    color_map: Optional[str] = None
    width: Optional[float] = None
    height: Optional[float] = None
    cone_angle: Optional[float] = None
    penumbra_angle: Optional[float] = None
    spread: Optional[float] = None
    transform: List[float] = field(default_factory=lambda: list(IDENTITY))

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        data: Dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "intensity": float(self.intensity),
            "exposure": float(self.exposure),
            "color": [float(c) for c in self.color],
            "transform": list(self.transform),
        }
        for key in _OPTIONAL_FLOATS:
            value = getattr(self, key)
            if value is not None:
                data[key] = float(value)
        if self.color_map is not None:
            data["color_map"] = str(self.color_map)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Light":
        transform = data.get("transform")
        raw_color = data.get("color") or (1.0, 1.0, 1.0)
        kwargs: Dict[str, Any] = {
            key: float(data[key]) for key in _OPTIONAL_FLOATS if data.get(key) is not None
        }
        return cls(
            name=data["name"],
            kind=data.get("kind", "point"),
            intensity=float(data.get("intensity", 1.0)),
            exposure=float(data.get("exposure", 0.0)),
            color=(float(raw_color[0]), float(raw_color[1]), float(raw_color[2])),
            color_map=(str(data["color_map"]) if data.get("color_map") is not None else None),
            transform=list(transform) if transform is not None else list(IDENTITY),
            **kwargs,
        )


@dataclass
class LightRig(MemberFile):
    """A canonical lighting rig."""

    @staticmethod
    def native_functions(native):
        """The `.krsx` pair from the compiled extension."""
        return native.encode_light, native.decode_light

    name: str
    hdri: Optional[bytes] = None  # 32-byte SHA-256, if any
    lights: List[Light] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "hdri": list(self.hdri) if self.hdri is not None else None,
            "lights": [light.to_dict() for light in self.lights],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LightRig":
        hdri = data.get("hdri")
        return cls(
            name=data["name"],
            hdri=bytes(hdri) if hdri is not None else None,
            lights=[Light.from_dict(raw) for raw in data.get("lights", [])],
        )




