"""Constants, add-on metadata and shader mapping tables for the Blender integration."""

from __future__ import annotations

from typing import Any, Dict, Tuple

from kur1ous.host import HostConfig

BLENDER_CONFIG = HostConfig(
    name="blender",
    up_axis="Z",
    units="meters",
    row_vector=False,
    default_metres_per_unit=1.0,
)

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = BLENDER_CONFIG.units

bl_info: Dict[str, Any] = {
    "name": "Kur1ous",
    "author": "Kayla Man",
    "version": (0, 1, 1),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar > Kur1ous",
    "category": "Import-Export",
    "description": "Import/export models, looks, lights, cameras, rigs, animation and MaterialX",
}

# Canonical channel -> Principled BSDF socket names. Blender renames these between
# releases, so a miss is reported as a note rather than failing the apply.
BLENDER_CHANNELS: Dict[str, Tuple[str, ...]] = {
    "color": ("Base Color",),
    "roughness": ("Roughness",),
    "metallic": ("Metallic",),
    "specular": ("Specular IOR Level", "Specular"),
    "emission": ("Emission Color", "Emission"),
    "opacity": ("Alpha",),
}

#: OpenPBR surface input -> Principled BSDF socket names. Blender 5.2 has no separate OpenPBR
#: node: the Principled BSDF is the adapter, so its OpenPBR-named sockets carry the profile.
BLENDER_OPENPBR_SOCKETS: Dict[str, Tuple[str, ...]] = {
    "base_color": ("Base Color",),
    "base_metalness": ("Metallic",),
    "base_diffuse_roughness": ("Diffuse Roughness",),
    "specular_weight": ("Specular IOR Level", "Specular"),
    "specular_color": ("Specular Tint",),
    "specular_roughness": ("Roughness",),
    "specular_roughness_anisotropy": ("Anisotropic",),
    "specular_ior": ("IOR",),
    "transmission_weight": ("Transmission Weight",),
    "coat_weight": ("Coat Weight",),
    "coat_roughness": ("Coat Roughness",),
    "coat_ior": ("Coat IOR",),
    "coat_color": ("Coat Tint",),
    "fuzz_weight": ("Sheen Weight",),
    "fuzz_roughness": ("Sheen Roughness",),
    "fuzz_color": ("Sheen Tint",),
    "thin_film_thickness": ("Thin Film Thickness",),
    "thin_film_ior": ("Thin Film IOR",),
    "emission_color": ("Emission Color", "Emission"),
    "emission_luminance": ("Emission Strength",),
    "geometry_opacity": ("Alpha",),
    "geometry_thin_walled": ("Thin Wall",),
    "geometry_tangent": ("Tangent",),
    "geometry_coat_normal": ("Coat Normal",),
    "subsurface_weight": ("Subsurface Weight",),
    "subsurface_radius": ("Subsurface Radius",),
}

#: Blender's Principled defaults where they differ from the OpenPBR spec defaults (Blender 5.2).
#: Used so an untouched socket is not reported as an unmapped OpenPBR input.
BLENDER_OPENPBR_DEFAULTS: Dict[str, Any] = {
    "coat_roughness": 0.03,
    "coat_ior": 1.5,
    "subsurface_radius": (1.0, 0.2, 0.1),
    "thin_film_thickness": 0.0,
    "thin_film_ior": 1.33,
}

BLENDER_LIGHT_TYPES: Dict[str, str] = {
    "area": "AREA",
    "directional": "SUN",
    "point": "POINT",
    "spot": "SPOT",
    "dome": "AREA",
}

BLENDER_LIGHT_KINDS: Dict[str, str] = {
    "AREA": "area",
    "SUN": "directional",
    "POINT": "point",
    "SPOT": "spot",
}
