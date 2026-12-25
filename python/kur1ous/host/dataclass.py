"""Shared immutable configuration and payload dataclasses for DCC hosts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Tuple


@dataclass(frozen=True)
class HostConfig:
    """Declarative host convention metadata shared by plugin controllers."""

    name: str
    up_axis: str = "Y"
    units: str = "meters"
    row_vector: bool = False
    default_metres_per_unit: float = 1.0


@dataclass(frozen=True)
class ShaderProfile:
    """How one host material type maps canonical channels onto native parms/inputs."""

    type_name: str
    channels: Dict[str, Tuple[str, ...]]
    texture_parms: Dict[str, str] = field(default_factory=dict)
    texture_inputs: Dict[str, str] = field(default_factory=dict)
    notes: Dict[str, str] = field(default_factory=dict)
    factors: Dict[str, Tuple[Tuple[str, float], ...]] = field(default_factory=dict)


@dataclass
class SkinWeights:
    """Rectangular joint-ordered skin weights exchanged between hosts and `.krsgeo`."""

    joints: List[str] = field(default_factory=list)
    indices: List[int] = field(default_factory=list)
    weights: List[float] = field(default_factory=list)
    influences: int = 0

    @classmethod
    def empty(cls, joints: Iterable[str] = ()) -> "SkinWeights":
        names = list(joints)
        return cls(joints=names, indices=[], weights=[], influences=len(names))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "joints": list(self.joints),
            "indices": list(self.indices),
            "weights": list(self.weights),
            "influences": int(self.influences),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SkinWeights":
        return cls(
            joints=list(data.get("joints") or []),
            indices=[int(i) for i in (data.get("indices") or [])],
            weights=[float(w) for w in (data.get("weights") or [])],
            influences=int(data.get("influences") or 0),
        )
