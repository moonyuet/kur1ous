"""Shared look plumbing for the DCC integrations.

The rules that decide *what* a look assigns live in :mod:`kur1ous.assigner`. This
module adapts a DCC scene to them — ``(object name, material slot names)`` pairs in,
an :class:`~kur1ous.assigner.AssignmentReport` out — and holds the material contract
that lets an integration actually *apply* a look.

A ``.krsz`` binding carries content addresses (``material_hash`` and per-channel
``texture_hash``) and no shader or parameter values, so applying one needs the caller
to say what a material hash *means*. That is the resolver: a mapping or callable from
the hex material address to a :class:`MaterialDef`. Nothing about the format changes,
and the numbers stay in the caller's code — swap the resolver and the same look applies
to a different studio's materials.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from kur1ous.assigner import AssignmentReport, MatchPolicy, plan_assignments
from kur1ous.look import Look
from kur1ous.model import Model

__all__ = [
    "APPLY_BLOCKED",
    "CANONICAL_CHANNELS",
    "COLOR_CHANNELS",
    "DATA_CHANNELS",
    "DEFAULT_POLICY",
    "LookApplication",
    "MaterialDef",
    "Resolver",
    "cannot_apply",
    "default_colorspace",
    "look_report",
    "resolve_material",
]

#: The default matching policy used by every DCC's ``plan_look``.
DEFAULT_POLICY = MatchPolicy()

#: Why ``import_look`` cannot build anything without a resolver.
APPLY_BLOCKED = (
    "a .krsz binding carries content addresses (material_hash, texture_hash) but no "
    "material parameters, so there is nothing to build a shader from. plan_look() "
    "reports what would be assigned, and import_look(look, resolver) applies it once "
    "you say what each material hash means: pass a mapping or callable from the hex "
    "material address to a kur1ous.dcc._look.MaterialDef."
)

#: Canonical channel names every DCC integration understands.
CANONICAL_CHANNELS = (
    "color",
    "roughness",
    "metallic",
    "specular",
    "emission",
    "opacity",
    "normal",
    "bump",
    "displacement",
)

#: Channels that carry a colour rather than scalar/vector data.
COLOR_CHANNELS = ("color", "emission")

#: Channels that carry linear non-colour data (masks, roughness, normals, displacement).
DATA_CHANNELS = ("roughness", "metallic", "specular", "opacity", "normal", "bump", "displacement")


def default_colorspace(channel: str) -> str:
    """Default texture colour space for a canonical channel (`"srgb"` or `"raw"`)."""
    return "srgb" if channel in COLOR_CHANNELS else "raw"


@dataclass(frozen=True)
class MaterialDef:
    """What a resolver says one material hash looks like.

    Deliberately small and DCC-agnostic: a shader preset, canonical channel values,
    texture *paths* per channel, and optional per-channel colour spaces. Each integration
    maps these onto its own shader (Maya ``standardSurface``, Blender Principled BSDF,
    3ds Max PhysicalMaterial), so no file format and no per-DCC vocabulary is implied.
    """

    shader: str = ""
    values: Dict[str, Any] = field(default_factory=dict)
    textures: Dict[str, str] = field(default_factory=dict)
    name: str = ""
    colorspaces: Dict[str, str] = field(default_factory=dict)

    def value(self, channel: str, default: Any = None) -> Any:
        """Return the value for a canonical channel, or ``default``."""
        return self.values.get(channel, default)

    def texture(self, channel: str) -> Optional[str]:
        """Return the texture path for a canonical channel, or ``None``."""
        return self.textures.get(channel)

    def colorspace(self, channel: str) -> str:
        """Return the explicit colour space for ``channel``, or its canonical default."""
        return self.colorspaces.get(channel) or default_colorspace(channel)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "name": self.name,
            "shader": self.shader,
            "values": dict(self.values),
            "textures": dict(self.textures),
        }
        if self.colorspaces:
            data["colorspaces"] = dict(self.colorspaces)
        return data


#: A resolver is either a mapping of hex material address -> definition, or a callable.
Resolver = Union[Mapping[str, Any], Callable[[str], Any]]


def as_scalar(value: Any) -> Optional[float]:
    """Coerce a channel value to a float, or ``None`` when it cannot be one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (tuple, list)) and len(value) == 1:
        return float(value[0])
    return None


def as_rgb(value: Any) -> Optional[Tuple[float, float, float]]:
    """Coerce a channel value to an ``(r, g, b)`` float triple."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (float(value),) * 3
    if isinstance(value, (tuple, list)):
        numbers = [float(item) for item in value]
        if len(numbers) == 3:
            return (numbers[0], numbers[1], numbers[2])
        if len(numbers) == 4:  # tolerate RGBA
            return (numbers[0], numbers[1], numbers[2])
    return None


@dataclass(frozen=True)
class LookApplication:
    """What an ``import_look`` call did: the plan, plus what it could not build."""

    report: AssignmentReport
    applied: List[Tuple[str, str, str]] = field(default_factory=list)  # target, slot, hex
    skipped: List[Tuple[str, str, str]] = field(default_factory=list)  # blocked
    notes: List[Tuple[str, str, str]] = field(default_factory=list)  # fidelity gaps

    @property
    def complete(self) -> bool:
        """True when every planned slot was built and nothing blocked it."""
        return not self.skipped and self.report.complete

    def format(self) -> str:
        lines = [self.report.format()]
        for target, slot, material in self.applied:
            lines.append(f"  applied {slot} on {target} <- material {material}")
        for target, slot, reason in self.skipped:
            lines.append(f"  ! skipped {slot} on {target}: {reason}")
        for target, slot, note in self.notes:
            lines.append(f"  · {slot} on {target}: {note}")
        return "\n".join(lines)

    def __str__(self) -> str:
        return self.format()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "complete": self.complete,
            "plan": self.report.to_dict(),
            "applied": [
                {"target": target, "slot": slot, "material_hash": material}
                for target, slot, material in self.applied
            ],
            "skipped": [
                {"target": target, "slot": slot, "reason": reason}
                for target, slot, reason in self.skipped
            ],
            "notes": [
                {"target": target, "slot": slot, "note": note}
                for target, slot, note in self.notes
            ],
        }


def look_report(
    look: Look,
    targets: Iterable[Tuple[str, Sequence[str]]],
    policy: MatchPolicy = DEFAULT_POLICY,
) -> AssignmentReport:
    """Plan ``look`` against ``(object name, material slot names)`` pairs.

    The caller passes what its scene actually has; the report says which slots would
    be filled with which material and texture addresses, and what is missing,
    ambiguous or unused.
    """
    models = [Model(name=name, material_slots=list(slots)) for name, slots in targets]
    return plan_assignments(look, models, policy)


def resolve_material(
    resolver: Optional[Resolver], material_hex: str, slot: str = ""
) -> Optional[MaterialDef]:
    """Ask ``resolver`` for one material; ``None`` when it has nothing for the hash.

    A definition may be a :class:`MaterialDef`, a mapping carrying ``shader`` / ``values`` /
    ``textures`` (or canonical channel names at the top level, which are read as values), or
    any object shaped like one — which is what makes a :class:`kur1ous.store.MaterialStore`
    usable as a resolver with no adapter, since it answers with a ``.krsmt`` payload.
    """
    if resolver is None:
        return None

    if isinstance(resolver, Mapping):
        found = resolver.get(material_hex)
    else:
        found = resolver(material_hex)

    if found is None:
        return None
    if isinstance(found, MaterialDef):
        return found
    if isinstance(found, Mapping):
        raw_values = found.get("values")
        if raw_values is None:
            raw_values = {
                key: value for key, value in found.items() if key in CANONICAL_CHANNELS
            }
        return MaterialDef(
            shader=str(found.get("shader") or ""),
            values=dict(raw_values),
            textures=dict(found.get("textures") or {}),
            name=str(found.get("name") or ""),
            colorspaces=dict(found.get("colorspaces") or {}),
        )
    if hasattr(found, "values") and hasattr(found, "textures"):
        # A payload-shaped definition: same attributes as `MaterialDef`, so normalise
        # it instead of making every caller convert.
        return MaterialDef(
            shader=str(getattr(found, "shader", "") or ""),
            values=dict(getattr(found, "values") or {}),
            textures=dict(getattr(found, "textures") or {}),
            name=str(getattr(found, "name", "") or ""),
            colorspaces=dict(getattr(found, "colorspaces", {}) or {}),
        )
    raise TypeError(
        f"resolver returned {type(found).__name__} for material {material_hex}"
        f"{f' (slot {slot!r})' if slot else ''}; expected MaterialDef, a payload with "
        f"values/textures, a mapping or None"
    )


def cannot_apply(dcc: str, extra: Optional[str] = None) -> NotImplementedError:
    """Build the error a DCC raises when it cannot apply a look at all."""
    message = f"{dcc} look application is not possible yet: {APPLY_BLOCKED}"
    if extra:
        message = f"{message} {extra}"
    return NotImplementedError(message)
