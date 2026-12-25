"""Constants, handles, shader profiles and mapping tables for the Houdini integration."""

from __future__ import annotations

from typing import Any, Dict, NamedTuple, Tuple

from kur1ous.host import HostConfig, ShaderProfile

HOUDINI_CONFIG = HostConfig(
    name="houdini",
    up_axis="Y",
    units="meters",
    row_vector=True,
    default_metres_per_unit=1.0,
)

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = HOUDINI_CONFIG.up_axis
UNITS = HOUDINI_CONFIG.units

# Meters per unit name, plus the spellings `unitlength` actually prints.
LINEAR_UNITS: Dict[str, float] = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "km": 1000.0,
    "in": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
    "mi": 1609.344,
}

UNIT_ALIASES: Dict[str, str] = {
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "centimeter": "cm",
    "centimeters": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "millimeter": "mm",
    "millimeters": "mm",
    "millimetre": "mm",
    "millimetres": "mm",
    "kilometer": "km",
    "kilometers": "km",
    "kilometre": "km",
    "kilometres": "km",
    "inch": "in",
    "inches": "in",
    "foot": "ft",
    "feet": "ft",
    "yard": "yd",
    "yards": "yd",
    "mile": "mi",
    "miles": "mi",
}

#: Per-primitive material assignment attribute.
MATERIAL_ATTR = "shop_materialpath"

HDA_LIVE_TYPE = "kur1ous::krsgeo"
HDA_CACHE_TYPE = "kur1ous::krsgeo_cache"


class HoudiniMeshHandle(NamedTuple):
    """Opaque Houdini mesh descriptor preserving ``(sop, obj, geo)`` unpacking."""

    sop: Any
    obj: Any
    geo: Any


#: The default: one Principled Shader per slot, textures as parm paths.
PRINCIPLED = ShaderProfile(
    type_name="principledshader::2.0",
    channels={
        "color": ("basecolorr", "basecolorg", "basecolorb"),
        "roughness": ("rough",),
        "metallic": ("metallic",),
        "specular": ("reflect",),
        "emission": ("emitcolorr", "emitcolorg", "emitcolorb"),
        "opacity": ("opaccolorr", "opaccolorg", "opaccolorb"),
    },
    texture_parms={
        "color": "basecolor_texture",
        "roughness": "rough_texture",
        "metallic": "metallic_texture",
        "emission": "emitcolor_texture",
        "opacity": "opaccolor_texture",
        "normal": "baseNormal_texture",
        "bump": "baseBump_texture",
        "displacement": "dispTex_texture",
    },
    notes={
        "specular": "Principled has no specular scalar; applied to 'reflect' (reflection weight)",
    },
)

#: MaterialX, for Karma/Solaris: named inputs instead of texture parms.
MATERIALX = ShaderProfile(
    type_name="mtlxstandard_surface",
    channels={
        "color": ("base_colorr", "base_colorg", "base_colorb"),
        "roughness": ("specular_roughness",),
        "metallic": ("metalness",),
        "emission": ("emission_colorr", "emission_colorg", "emission_colorb"),
    },
    texture_inputs={"color": "base_color"},
    notes={
        "specular": "MaterialX standard surface exposes no specular weight parm here; left unset",
        "opacity": "MaterialX standard surface exposes no opacity parm here; left unset",
        "textures": (
            "only the base colour input is wired; other texture channels need their own "
            "mtlximage nodes"
        ),
    },
)

#: OpenPBR surface: ``mtlxopen_pbr_surface`` (Houdini 22 / Karma / Solaris).
OPENPBR = ShaderProfile(
    type_name="mtlxopen_pbr_surface",
    channels={
        "color": ("base_colorr", "base_colorg", "base_colorb"),
        "roughness": ("specular_roughness",),
        "metallic": ("base_metalness",),
        "specular": ("specular_weight",),
        "emission": ("emission_colorr", "emission_colorg", "emission_colorb"),
        "opacity": ("geometry_opacity",),
        "normal": ("geometry_normalx", "geometry_normaly", "geometry_normalz"),
    },
    texture_inputs={
        "color": "base_color",
        "roughness": "specular_roughness",
        "metallic": "base_metalness",
        "specular": "specular_weight",
        "emission": "emission_color",
        "opacity": "geometry_opacity",
        "normal": "geometry_normal",
    },
    factors={"emission": (("emission_luminance", 1.0),)},
    notes={
        "bump": "mtlxopen_pbr_surface (OpenPBR) has no bump input; not carried by the profile",
        "displacement": (
            "mtlxopen_pbr_surface (OpenPBR) has no displacement input; not carried by the profile"
        ),
    },
)

PROFILES: Dict[str, ShaderProfile] = {
    "principled": PRINCIPLED,
    "materialx": MATERIALX,
    "openpbr": OPENPBR,
}

PROFILES_BY_TYPE: Dict[str, Tuple[str, ShaderProfile]] = {
    profile.type_name: (name, profile) for name, profile in PROFILES.items()
}

DEFAULT_PROFILE = PRINCIPLED

#: OpenPBR surface input -> ``mtlxopen_pbr_surface`` parms.
HOUDINI_OPENPBR_PARMS: Dict[str, Tuple[str, ...]] = {
    "base_weight": ("base_weight",),
    "base_color": ("base_colorr", "base_colorg", "base_colorb"),
    "base_metalness": ("base_metalness",),
    "base_diffuse_roughness": ("base_diffuse_roughness",),
    "specular_weight": ("specular_weight",),
    "specular_color": ("specular_colorr", "specular_colorg", "specular_colorb"),
    "specular_roughness": ("specular_roughness",),
    "specular_roughness_anisotropy": ("specular_roughness_anisotropy",),
    "specular_ior": ("specular_ior",),
    "transmission_weight": ("transmission_weight",),
    "transmission_color": ("transmission_colorr", "transmission_colorg", "transmission_colorb"),
    "transmission_depth": ("transmission_depth",),
    "transmission_scatter": ("transmission_scatterr", "transmission_scatterg", "transmission_scatterb"),
    "transmission_scatter_anisotropy": ("transmission_scatter_anisotropy",),
    "transmission_dispersion": ("transmission_dispersion_scale",),
    "subsurface_weight": ("subsurface_weight",),
    "subsurface_color": ("subsurface_colorr", "subsurface_colorg", "subsurface_colorb"),
    "subsurface_radius": ("subsurface_radius",),
    "subsurface_radius_scale": (
        "subsurface_radius_scaler",
        "subsurface_radius_scaleg",
        "subsurface_radius_scaleb",
    ),
    "subsurface_scatter_anisotropy": ("subsurface_scatter_anisotropy",),
    "coat_weight": ("coat_weight",),
    "coat_color": ("coat_colorr", "coat_colorg", "coat_colorb"),
    "coat_roughness": ("coat_roughness",),
    "coat_roughness_anisotropy": ("coat_roughness_anisotropy",),
    "coat_ior": ("coat_ior",),
    "coat_darkening": ("coat_darkening",),
    "fuzz_weight": ("fuzz_weight",),
    "fuzz_color": ("fuzz_colorr", "fuzz_colorg", "fuzz_colorb"),
    "fuzz_roughness": ("fuzz_roughness",),
    "thin_film_weight": ("thin_film_weight",),
    "thin_film_thickness": ("thin_film_thickness",),
    "thin_film_ior": ("thin_film_ior",),
    "emission_color": ("emission_colorr", "emission_colorg", "emission_colorb"),
    "emission_luminance": ("emission_luminance",),
    "geometry_opacity": ("geometry_opacity",),
    "geometry_thin_walled": ("geometry_thin_walled",),
    "geometry_normal": ("geometry_normalx", "geometry_normaly", "geometry_normalz"),
    "geometry_tangent": ("geometry_tangentx", "geometry_tangenty", "geometry_tangentz"),
    "geometry_coat_normal": (
        "geometry_coat_normalx",
        "geometry_coat_normaly",
        "geometry_coat_normalz",
    ),
    "geometry_coat_tangent": (
        "geometry_coat_tangentx",
        "geometry_coat_tangenty",
        "geometry_coat_tangentz",
    ),
}

HOUDINI_LIGHT_TYPES: Dict[str, str] = {
    "point": "point",
    "area": "grid",
    "directional": "distant",
    "spot": "point",
}
