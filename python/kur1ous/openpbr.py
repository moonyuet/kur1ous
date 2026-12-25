"""OpenPBR look profile — one mapping between OpenPBR surface inputs and canonical ``.krsmt``.

OpenPBR is the material model; ``.krsmt``/``.krsz`` stay the canonical wire format. This module is
the profile the DCC integrations share: it converts OpenPBR surface inputs and texture references
to canonical channels on capture, and canonical channels back to OpenPBR inputs on apply. It never
writes an OpenPBR-specific payload into a ``.krs*`` container.

The mapping carries what the canonical material model carries today:

======================  =====================
canonical channel       OpenPBR input
======================  =====================
``color``               ``base_color``
``roughness``           ``specular_roughness``
``metallic``            ``base_metalness``
``specular``            ``specular_weight``
``emission``            ``emission_color``
``opacity``             ``geometry_opacity``
``normal``              ``geometry_normal``
======================  =====================

``emission`` is a colour with no separate luminance in ``.krsmt``. On apply the profile writes
``emission_luminance = 1.0`` so the emission is visible; on capture a luminance of ``0`` means the
emission is off (nothing is captured), ``1.0`` is the neutral factor, and any other positive value
is reported as **unmapped** because the canonical channel cannot carry it.

Every other OpenPBR surface input (``coat_*``, ``fuzz_*``, ``transmission_*``, ``subsurface_*``,
``thin_film_*``, ``base_weight``, ``specular_color``/``specular_ior``, ...) is unmapped: it is
reported explicitly in :attr:`OpenPbrCapture.unmapped` and with a human-readable note, never
dropped silently. Inputs that are not part of the OpenPBR vocabulary are reported in
:attr:`OpenPbrCapture.unknown`.

The profile also has an explicit document form: :func:`to_openpbr` returns an
:class:`OpenPbrSurface` whose :meth:`~OpenPbrSurface.to_dict` is JSON-serialisable, and
:func:`from_document` reads it back into a material.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from .material import Material

__all__ = [
    "CANONICAL_CHANNELS",
    "CANONICAL_TO_OPENPBR",
    "OPENPBR_TO_CANONICAL",
    "OPENPBR_INPUTS",
    "UNMAPPED_OPENPBR_INPUTS",
    "CANONICAL_UNMAPPED",
    "DEFAULTS",
    "SHADER_HINT",
    "OpenPbrCapture",
    "OpenPbrSurface",
    "document",
    "from_document",
    "from_openpbr",
    "to_openpbr",
]

#: The shader hint a captured OpenPBR material carries into ``.krsmt``.
SHADER_HINT = "openpbr"

#: Canonical `.krsmt` channels (the same set `kur1ous.dcc._look` applies).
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

#: canonical channel -> OpenPBR surface input
CANONICAL_TO_OPENPBR: Dict[str, str] = {
    "color": "base_color",
    "roughness": "specular_roughness",
    "metallic": "base_metalness",
    "specular": "specular_weight",
    "emission": "emission_color",
    "opacity": "geometry_opacity",
    "normal": "geometry_normal",
}

#: OpenPBR surface input -> canonical channel
OPENPBR_TO_CANONICAL: Dict[str, str] = {
    input_name: channel for channel, input_name in CANONICAL_TO_OPENPBR.items()
}

#: Canonical channels the OpenPBR surface has no input for.
CANONICAL_UNMAPPED: Tuple[str, ...] = tuple(
    channel for channel in CANONICAL_CHANNELS if channel not in CANONICAL_TO_OPENPBR
)

#: The OpenPBR surface input vocabulary, in the spec's order. Anything outside it is *unknown*.
OPENPBR_INPUTS: Tuple[str, ...] = (
    "base_weight",
    "base_color",
    "base_metalness",
    "base_diffuse_roughness",
    "specular_weight",
    "specular_color",
    "specular_roughness",
    "specular_roughness_anisotropy",
    "specular_ior",
    "specular_ior_level",
    "transmission_weight",
    "transmission_color",
    "transmission_depth",
    "transmission_scatter",
    "transmission_scatter_anisotropy",
    "transmission_dispersion",
    "subsurface_weight",
    "subsurface_color",
    "subsurface_radius",
    "subsurface_radius_scale",
    "subsurface_scatter_anisotropy",
    "coat_weight",
    "coat_color",
    "coat_roughness",
    "coat_roughness_anisotropy",
    "coat_ior",
    "coat_darkening",
    "fuzz_weight",
    "fuzz_color",
    "fuzz_roughness",
    "thin_film_weight",
    "thin_film_thickness",
    "thin_film_ior",
    "emission_color",
    "emission_luminance",
    "geometry_opacity",
    "geometry_thin_walled",
    "geometry_normal",
    "geometry_tangent",
    "geometry_coat_normal",
    "geometry_coat_tangent",
)

#: OpenPBR inputs the canonical material model cannot carry yet.
UNMAPPED_OPENPBR_INPUTS: Tuple[str, ...] = tuple(
    name for name in OPENPBR_INPUTS if name not in OPENPBR_TO_CANONICAL
)

#: OpenPBR surface defaults, used to tell an untouched input from one an artist set.
DEFAULTS: Dict[str, Any] = {
    "base_weight": 1.0,
    "base_color": (0.8, 0.8, 0.8),
    "base_metalness": 0.0,
    "base_diffuse_roughness": 0.0,
    "specular_weight": 1.0,
    "specular_color": (1.0, 1.0, 1.0),
    "specular_roughness": 0.3,
    "specular_roughness_anisotropy": 0.0,
    "specular_ior": 1.5,
    "specular_ior_level": 1.0,
    "transmission_weight": 0.0,
    "transmission_color": (1.0, 1.0, 1.0),
    "transmission_depth": 0.0,
    "transmission_scatter": (0.0, 0.0, 0.0),
    "transmission_scatter_anisotropy": 0.0,
    "transmission_dispersion": 0.0,
    "subsurface_weight": 0.0,
    "subsurface_color": (0.8, 0.8, 0.8),
    "subsurface_radius": 1.0,
    "subsurface_radius_scale": (1.0, 0.5, 0.25),
    "subsurface_scatter_anisotropy": 0.0,
    "coat_weight": 0.0,
    "coat_color": (1.0, 1.0, 1.0),
    "coat_roughness": 0.0,
    "coat_roughness_anisotropy": 0.0,
    "coat_ior": 1.6,
    "coat_darkening": 1.0,
    "fuzz_weight": 0.0,
    "fuzz_color": (1.0, 1.0, 1.0),
    "fuzz_roughness": 0.5,
    "thin_film_weight": 0.0,
    "thin_film_thickness": 0.5,
    "thin_film_ior": 1.4,
    "emission_color": (1.0, 1.0, 1.0),
    "emission_luminance": 0.0,
    "geometry_opacity": 1.0,
    "geometry_thin_walled": False,
    "geometry_normal": (0.0, 0.0, 0.0),
    "geometry_tangent": (0.0, 0.0, 0.0),
    "geometry_coat_normal": (0.0, 0.0, 0.0),
    "geometry_coat_tangent": (0.0, 0.0, 0.0),
}

#: Canonical channels that carry a colour; their values are normalised to an RGB triple.
_COLOR_CHANNELS = ("color", "emission")


@dataclass
class OpenPbrCapture:
    """The result of reading OpenPBR inputs into a canonical material.

    ``unmapped`` lists the OpenPBR inputs that existed but the canonical model cannot carry
    (known inputs outside the mapping, plus any unknown names); ``unknown`` is the subset that is
    not in the OpenPBR vocabulary at all; ``notes`` carries one human-readable line per gap.
    """

    material: Material
    unmapped: List[str] = field(default_factory=list)
    unknown: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "material": self.material.to_dict(),
            "unmapped": list(self.unmapped),
            "unknown": list(self.unknown),
            "notes": list(self.notes),
        }


@dataclass
class OpenPbrSurface:
    """An OpenPBR surface: the explicit conversion form of a canonical material.

    ``inputs``/``textures`` use OpenPBR input names. ``unmapped`` lists canonical channels the
    OpenPBR surface cannot express (``bump``, ``displacement``) so a conversion is never silent.
    """

    name: str = ""
    inputs: Dict[str, Any] = field(default_factory=dict)
    textures: Dict[str, str] = field(default_factory=dict)
    colorspaces: Dict[str, str] = field(default_factory=dict)
    unmapped: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    shader: str = SHADER_HINT

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "shader": self.shader,
            "inputs": dict(self.inputs),
            "textures": dict(self.textures),
            "colorspaces": dict(self.colorspaces),
            "unmapped": list(self.unmapped),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "OpenPbrSurface":
        return cls(
            name=str(data.get("name", "")),
            shader=str(data.get("shader", "") or SHADER_HINT),
            inputs=dict(data.get("inputs") or {}),
            textures=dict(data.get("textures") or {}),
            colorspaces=dict(data.get("colorspaces") or {}),
            unmapped=list(data.get("unmapped") or []),
            notes=list(data.get("notes") or []),
        )

    def to_material(self) -> OpenPbrCapture:
        """Read this surface back into a canonical material, with the same unmapped reporting."""
        return from_openpbr(
            self.inputs,
            self.textures,
            name=self.name,
            shader=self.shader or SHADER_HINT,
            colorspaces=self.colorspaces,
        )


def _as_color(value: Any) -> Any:
    """A colour value as an ``[r, g, b]`` list (a scalar is grey; RGBA drops alpha)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return [float(value), float(value), float(value)]
    if isinstance(value, (tuple, list)):
        numbers = [float(component) for component in value]
        if len(numbers) == 4:
            numbers = numbers[:3]
        if len(numbers) == 3:
            return numbers
    return value


def _as_scalar(value: Any) -> Any:
    """A scalar channel value (a one-element list is a scalar)."""
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    return value


def _defaults_equal(value: Any, default: Any) -> bool:
    """Whether a value is the OpenPBR default (type-aware, float-tolerant)."""
    if isinstance(value, bool) or isinstance(default, bool):
        return bool(value) == bool(default)
    if isinstance(value, (tuple, list)) and isinstance(default, (tuple, list)):
        if len(value) != len(default):
            return False
        return all(_defaults_equal(a, b) for a, b in zip(value, default))
    try:
        return abs(float(value) - float(default)) <= 1e-6
    except (TypeError, ValueError):
        return value == default


def from_openpbr(
    inputs: Optional[Mapping[str, Any]] = None,
    textures: Optional[Mapping[str, str]] = None,
    name: str = "",
    shader: str = SHADER_HINT,
    colorspaces: Optional[Mapping[str, str]] = None,
    defaults: Optional[Mapping[str, Any]] = DEFAULTS,
) -> OpenPbrCapture:
    """Read OpenPBR surface inputs into a canonical ``Material``, reporting what cannot carry.

    ``inputs`` and ``textures`` are keyed by OpenPBR input names. A texture wins over a value for
    the same input, as it does in every DCC. ``defaults`` is the value set considered "untouched"
    for *unmapped* inputs: a present unmapped input equal to its default (and with no texture) is
    not reported, so a host that reads every attribute does not drown the notes in defaults. Pass
    ``defaults=None`` to report every unmapped input that is present.
    """
    inputs = {str(key): value for key, value in dict(inputs or {}).items()}
    textures = {str(key): value for key, value in dict(textures or {}).items()}
    colorspaces = dict(colorspaces or {})

    emission_luminance = inputs.get("emission_luminance")
    emission_luminance_tex = textures.get("emission_luminance")
    emission_on = True
    if emission_luminance_tex:
        emission_on = True
    elif emission_luminance is not None:
        try:
            emission_on = float(emission_luminance) > 0.0
        except (TypeError, ValueError):
            emission_on = True

    values: Dict[str, Any] = {}
    material_textures: Dict[str, str] = {}
    material_colorspaces: Dict[str, str] = {}

    for channel, input_name in CANONICAL_TO_OPENPBR.items():
        if channel == "emission" and not emission_on:
            continue
        reference = textures.get(input_name)
        if reference:
            material_textures[channel] = str(reference)
        elif input_name in inputs and inputs[input_name] is not None:
            value = inputs[input_name]
            values[channel] = _as_color(value) if channel in _COLOR_CHANNELS else _as_scalar(value)

    for key, space in colorspaces.items():
        channel = OPENPBR_TO_CANONICAL.get(key, key if key in CANONICAL_CHANNELS else None)
        if channel is not None:
            material_colorspaces[channel] = str(space)

    unmapped: List[str] = []
    notes: List[str] = []
    unknown: List[str] = []

    emitted_luminance = None
    if emission_luminance is not None and emission_on:
        try:
            emitted_luminance = float(emission_luminance)
        except (TypeError, ValueError):
            emitted_luminance = None

    for input_name in OPENPBR_INPUTS:
        if input_name in OPENPBR_TO_CANONICAL:
            continue
        if input_name == "emission_luminance":
            if input_name in textures and textures[input_name]:
                unmapped.append(input_name)
                notes.append(
                    f"OpenPBR texture input '{input_name}' is not carried by .krsmt canonical channels"
                )
                continue
            if emitted_luminance is not None and abs(emitted_luminance - 1.0) > 1e-6 and emitted_luminance > 0.0:
                unmapped.append(input_name)
                notes.append(
                    f"OpenPBR 'emission_luminance' factor {emitted_luminance:g} is not carried by "
                    ".krsmt (emission is colour only)"
                )
            continue
        if input_name in textures and textures[input_name]:
            unmapped.append(input_name)
            notes.append(
                f"OpenPBR texture input '{input_name}' is not carried by .krsmt canonical channels"
            )
            continue
        if input_name not in inputs:
            continue
        value = inputs[input_name]
        if defaults is not None and input_name in defaults and _defaults_equal(value, defaults[input_name]):
            continue
        unmapped.append(input_name)
        notes.append(
            f"OpenPBR input '{input_name}' is not carried by .krsmt canonical channels"
        )

    for key in sorted(set(inputs) | set(textures)):
        if key in OPENPBR_INPUTS or key in OPENPBR_TO_CANONICAL:
            continue
        unknown.append(key)
        unmapped.append(key)
        notes.append(f"OpenPBR input '{key}' is not part of the OpenPBR surface profile")

    material = Material(
        name=name,
        shader=shader,
        values=values,
        textures=material_textures,
        colorspaces=material_colorspaces,
    )
    return OpenPbrCapture(material=material, unmapped=unmapped, unknown=unknown, notes=notes)


def to_openpbr(material: Any) -> OpenPbrSurface:
    """Convert a canonical material (or ``MaterialDef``-like) into an OpenPBR surface.

    Canonical channels with no OpenPBR input (``bump``, ``displacement``) are listed in
    :attr:`OpenPbrSurface.unmapped` with a note instead of being dropped silently. Applying an
    ``emission`` writes ``emission_luminance = 1.0`` so the colour is visible on an OpenPBR host.
    """
    values = dict(getattr(material, "values", {}) or {})
    textures = dict(getattr(material, "textures", {}) or {})
    colorspaces = dict(getattr(material, "colorspaces", {}) or {})
    name = str(getattr(material, "name", "") or "")

    inputs: Dict[str, Any] = {}
    surface_textures: Dict[str, str] = {}
    surface_colorspaces: Dict[str, str] = {}
    unmapped: List[str] = []
    notes: List[str] = []

    for channel in CANONICAL_CHANNELS:
        input_name = CANONICAL_TO_OPENPBR.get(channel)
        if input_name is None:
            continue
        if channel in values:
            value = values[channel]
            inputs[input_name] = _as_color(value) if channel in _COLOR_CHANNELS else _as_scalar(value)
        if channel in textures:
            surface_textures[input_name] = str(textures[channel])
        if channel in colorspaces:
            surface_colorspaces[input_name] = str(colorspaces[channel])
        if channel == "emission" and (channel in values or channel in textures):
            inputs["emission_luminance"] = 1.0

    for channel in CANONICAL_CHANNELS:
        if channel in CANONICAL_TO_OPENPBR:
            continue
        if channel in values or channel in textures:
            unmapped.append(channel)
            notes.append(
                f"canonical channel '{channel}' has no OpenPBR input; not emitted"
            )

    for channel in sorted(set(values) | set(textures) | set(colorspaces)):
        if channel in CANONICAL_CHANNELS:
            continue
        unmapped.append(channel)
        notes.append(f"unknown canonical channel '{channel}'; not emitted")

    return OpenPbrSurface(
        name=name,
        shader=SHADER_HINT,
        inputs=inputs,
        textures=surface_textures,
        colorspaces=surface_colorspaces,
        unmapped=unmapped,
        notes=notes,
    )


def document(material: Any) -> Dict[str, Any]:
    """The explicit OpenPBR document form of a canonical material (JSON-serialisable)."""
    return to_openpbr(material).to_dict()


def from_document(data: Union[Mapping[str, Any], str]) -> OpenPbrCapture:
    """Read a document from :func:`document` (a mapping or its JSON text) back into a material."""
    if isinstance(data, str):
        data = json.loads(data)
    surface = OpenPbrSurface.from_dict(data)
    return surface.to_material()
