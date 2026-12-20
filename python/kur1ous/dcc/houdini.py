"""Houdini integration.

Importing this module does not require ``hou`` — the DCC package is only
imported inside the functions that need it. It mirrors the Blender and Maya
integrations: ``export_model`` writes a ``.krsm`` + ``.krsgeo`` pair from the
selected SOP geometry, and ``import_model`` rebuilds geometry from such a pair.

Export walks the selection recursively: picking a subnet or a geo object exports
every SOP inside it, one ``.krsm`` per SOP.

Houdini is (by default) Y-up and meter-based; canonical ``.krs*`` space is
right-handed, Y-up, meters, so only unit conversion is required.
"""

from __future__ import annotations

import os
import sys
from array import array

# Allow this file to be used as a standalone Houdini script: expose the
# sibling package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Forward-slash form for embedding in generated Python code (no escape issues).
_ROOT_FS = _ROOT.replace("\\", "/")
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous import _ensure_native
from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._look import (
    DEFAULT_POLICY,
    LookApplication,
    as_rgb,
    as_scalar,
)
from kur1ous.look import Look
from kur1ous.dcc._plugin import DccPlugin, register as register_plugin

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = "meters"

# Meters per unit name, plus the spellings `unitlength` actually prints
# ("Unit Length: 0.01 meters").
_LINEAR_UNITS = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "km": 1000.0,
    "in": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
    "mi": 1609.344,
}

_UNIT_ALIASES = {
    "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "centimeter": "cm", "centimeters": "cm",
    "centimetre": "cm", "centimetres": "cm",
    "millimeter": "mm", "millimeters": "mm",
    "millimetre": "mm", "millimetres": "mm",
    "kilometer": "km", "kilometers": "km", "kilometre": "km", "kilometres": "km",
    "inch": "in", "inches": "in", "foot": "ft", "feet": "ft",
    "yard": "yd", "yards": "yd", "mile": "mi", "miles": "mi",
}

_IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def _require_hou():
    try:
        import hou  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Houdini
        raise RuntimeError("hou is only available inside Houdini") from exc
    return hou


def _scene_unit_scale(hou) -> float:
    """Meters per Houdini unit length in the current hip file (1.0 for metres).

    Read from the ``unitlength`` hscript command, which replies
    ``Unit Length: 0.01 meters``. The previous ``units -q length`` query does not
    exist in Houdini 22 — it returns "Unknown command" instead of raising, so the
    old lookup silently fell through to 1.0 and a centimetre hip file exported
    100x too large (the same class of bug as Maya's display-unit mix-up).
    """
    try:
        out, _ = hou.hscript("unitlength")
    except Exception:
        return 1.0

    tokens = str(out).replace(":", " ").split()
    for position, token in enumerate(tokens):
        try:
            value = float(token)
        except ValueError:
            continue
        unit = tokens[position + 1].strip().lower() if position + 1 < len(tokens) else "m"
        factor = _LINEAR_UNITS.get(_UNIT_ALIASES.get(unit, unit), 1.0)
        scale = value * factor
        return scale if scale > 0.0 else 1.0
    return 1.0


def _parent_object(node):
    """Return the OBJ node carrying ``node``'s world transform, if any.

    A SOP nested inside subnets has SOP parents, which carry no transform; the
    enclosing OBJ is what :func:`_world_matrix` needs, so walk up until one is
    found (``hou.ObjNode`` is the type that defines ``worldTransform``).
    """
    current = node
    while current is not None:
        if hasattr(current, "worldTransform"):
            return current
        try:
            current = current.parent()
        except Exception:
            return None
    return None


def _node_geometry(hou, node):
    """Return ``node``'s geometry, or None when it has none / cannot cook.

    ``hou.ObjNode`` has no ``geometry()`` method (verified on Houdini 22), so
    only SOP nodes are geometry sources; object nodes contribute their SOP
    children instead.
    """
    if not isinstance(node, hou.SopNode):
        return None
    try:
        return node.geometry()
    except Exception:
        return None


def _has_content(geo) -> bool:
    """True when a geometry has at least one point or primitive."""
    try:
        return len(geo.points()) > 0 or len(geo.prims()) > 0
    except Exception:
        return False


def _is_container(node) -> bool:
    """True when a node only proxies the geometry of its children.

    A SOP subnet has no geometry of its own — ``geometry()`` hands back its
    display child's — and its children are geometry in their own right. The
    subnet is therefore skipped so the geometry is exported once, under the
    name of the node that actually holds it. Verified on Houdini 22:
    ``subnet.children()`` lists the network while ``SopNode.displayNode()``
    returns None.
    """
    try:
        return len(node.children()) > 0
    except Exception:
        return False


def _collect_geometries(hou, selection=None):
    """Return ``(sop_node, parent_obj, hou.Geometry)`` for each geometry found.

    Selection entries are walked recursively, so selecting a subnet, a geo
    object, or a manager network exports the geometry below it. Container nodes
    (subnets) are skipped in favour of their contents, and content-less SOPs
    inside a walked network are skipped so an empty null does not become an
    empty model.
    """
    if selection is None:
        selected = hou.selectedNodes()
        if not selected:
            raise ValueError("select a node with geometry first (or pass node=...)")
        selection = list(selected)
    elif isinstance(selection, (list, tuple, set)):
        selection = list(selection)
    else:
        selection = [selection]

    resolved = []
    for entry in selection:
        if entry is None:
            continue
        if isinstance(entry, str):
            node = hou.node(entry)
            if node is None:
                raise ValueError(f"node not found: {entry!r}")
            resolved.append(node)
        else:
            resolved.append(entry)
    if not resolved:
        raise ValueError("select a node with geometry first (or pass node=...)")

    ordered = []
    seen = set()

    def add(node, direct=False):
        if node is None:
            return
        try:
            key = node.path()
        except Exception:
            key = id(node)
        if key in seen or _is_container(node):
            return
        geo = _node_geometry(hou, node)
        if geo is None or (not direct and not _has_content(geo)):
            return
        seen.add(key)
        ordered.append((node, _parent_object(node), geo))

    for entry in resolved:
        add(entry, direct=True)
        try:
            children = entry.allSubChildren()
        except Exception:
            children = []
        for child in children:
            add(child)

    if not ordered:
        described = ", ".join(
            f"{node.path()!r} ({node.type().name()})" for node in resolved[:5]
        )
        raise ValueError(f"no geometry found under the selection: {described}")
    return ordered


def _world_matrix(obj):
    """Flat, row-major 4x4 world matrix of the SOP's parent OBJ, column-vector form.

    Houdini stores transforms in row-vector convention (translation in the
    bottom row); the Rust core expects column-vector convention (translation in
    the 4th column), so this returns the transpose.
    """
    if obj is None:
        return _IDENTITY
    try:
        matrix = obj.worldTransform()
    except Exception:
        return _IDENTITY
    return [matrix.at(j, i) for i in range(4) for j in range(4)]


def _extract_geometry(hou, geo):
    """Pull point positions, polygons and vertex UVs via the ``hou`` API."""
    verts = array("f")
    for point in geo.points():
        pos = point.position()
        verts.extend((pos[0], pos[1], pos[2]))

    offsets = array("i", [0])
    indices = array("i")
    uv_attrib = geo.findVertexAttrib("uv")
    corner_uvs = array("f") if uv_attrib is not None else None
    total = 0
    for prim in geo.prims():
        if not isinstance(prim, hou.Polygon):
            continue
        poly_verts = prim.vertices()
        if not poly_verts:
            continue
        total += len(poly_verts)
        offsets.append(total)
        for vertex in poly_verts:
            indices.append(vertex.point().number())
            if corner_uvs is not None:
                uv = vertex.attribValue(uv_attrib)
                corner_uvs.extend((uv[0], uv[1]))
    return verts, offsets, indices, corner_uvs


#: The per-primitive material assignment attribute. SHOPs are gone as a network type
#: (Houdini 16+) but the attribute kept the name: the Material SOP writes it, and an OBJ
#: node has a parm of the same name for object-level assignment.
_MATERIAL_ATTR = "shop_materialpath"


class ShaderProfile:
    """How one Houdini material type carries kur1ous's canonical channels.

    Houdini has more than one honest answer to "what is a material". The Principled Shader
    is the Mantra-era über-shader and the default here; MaterialX
    (``mtlxstandard_surface``) is what Karma and Solaris are built around. They disagree on
    parameter names *and* on how textures attach — Principled takes a texture **parm path**,
    MaterialX **composes nodes** — so the mapping is a profile, not a rename.

    ``channels`` maps a canonical channel to the parms carrying it (a colour is three parms),
    ``texture_parms`` to a texture parm with a ``*_useTexture`` flag, ``texture_inputs`` to a
    named VOP input an ``mtlximage`` node is wired into, and ``notes`` records anything the
    profile cannot express exactly — so a caller sees what it lost instead of guessing.
    """

    def __init__(
        self, type_name, channels, texture_parms=None, texture_inputs=None, notes=None, factors=None
    ):
        self.type_name = type_name
        self.channels = dict(channels)
        self.texture_parms = dict(texture_parms or {})
        self.texture_inputs = dict(texture_inputs or {})
        self.notes = dict(notes or {})
        # canonical channel -> ((parm, value), ...) set when that channel is applied
        # (e.g. emission_luminance = 1.0 so an emission colour is actually visible).
        self.factors = dict(factors or {})


#: The default: one Principled Shader per slot, textures as parm paths.
PRINCIPLED = ShaderProfile(
    type_name="principledshader::2.0",
    channels={
        "color": ("basecolorr", "basecolorg", "basecolorb"),
        "roughness": ("rough",),
        "metallic": ("metallic",),
        # Principled has no specular scalar at all (probed on 22.0.429). `reflect` is the
        # reflection weight, the closest honest analogue, so the channel is applied rather
        # than dropped — with a note, because it is a translation and not an identity.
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

#: OpenPBR surface: the MaterialX node Karma/Solaris provide and Houdini 22 ships as
#: ``mtlxopen_pbr_surface``. The canonical model carries base colour, roughness, metallic,
#: specular, normal, emission and opacity; everything else the node exposes is reported in a
#: note rather than dropped.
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

#: Profiles by name, and the default.
PROFILES = {"principled": PRINCIPLED, "materialx": MATERIALX, "openpbr": OPENPBR}
DEFAULT_PROFILE = PRINCIPLED

#: Kept for callers that referred to the type name directly.
_PRINCIPLED = PRINCIPLED.type_name


def shader_profile(shader=None):
    """Resolve a shader profile from ``None``, a name, or a :class:`ShaderProfile`."""
    if shader is None:
        return DEFAULT_PROFILE
    if isinstance(shader, ShaderProfile):
        return shader
    profile = PROFILES.get(str(shader).lower())
    if profile is None:
        raise ValueError(
            "unknown shader profile %r; try one of %s" % (shader, ", ".join(sorted(PROFILES)))
        )
    return profile


def profile_for_material(definition, override=None):
    """The profile a material should be built with, and a note when its hint was ignored.

    A payload carries a free-form `shader` hint. An explicit choice wins; otherwise a hint this
    host recognises selects that profile, and a hint it does not recognise falls back to the
    default *with a note* — quietly ignoring what an artist asked for is worse than saying so.
    """
    if override is not None:
        return shader_profile(override), None
    hint = getattr(definition, "shader", "") or ""
    if not hint:
        return DEFAULT_PROFILE, None
    profile = PROFILES.get(str(hint).lower())
    if profile is None:
        return DEFAULT_PROFILE, (
            f"material asks for shader {hint!r}, which this host has no profile for; "
            f"using {DEFAULT_PROFILE.type_name}"
        )
    return profile, None


def _material_paths(hou, geo, obj=None):
    """Return the material path assigned to each polygon, in polygon order.

    The Material SOP writes a per-primitive ``shop_materialpath`` string attribute.
    Dragging a material onto an object sets the OBJ's own parm of that name instead,
    which never reaches the geometry — so the attribute wins and the object parm is the
    fallback for primitives that carry nothing.
    """
    attrib = geo.findPrimAttrib(_MATERIAL_ATTR)
    fallback = ""
    if obj is not None:
        parm = obj.parm(_MATERIAL_ATTR)
        if parm is not None:
            fallback = parm.evalAsString() or ""

    paths = []
    for prim in geo.prims():
        if not isinstance(prim, hou.Polygon) or not prim.vertices():
            continue
        value = prim.attribValue(attrib) if attrib is not None else ""
        paths.append(value or fallback)
    return paths


def _material_slot_map(paths):
    """Map material paths to ``(slot names, per-polygon slot indices)``.

    A slot is the material node *name* — ``skin`` from ``/mat/skin`` — because that is
    what Maya, Blender and 3ds Max record, so one look binds across all four DCCs.
    """
    names = []
    for path in paths:
        name = path.rsplit("/", 1)[-1] if path else ""
        if name and name not in names:
            names.append(name)
    if not names:
        return [], None

    index_of = {name: index for index, name in enumerate(names)}
    slots = []
    for path in paths:
        name = path.rsplit("/", 1)[-1] if path else ""
        slots.append(index_of.get(name, 0))
    return names, slots


def _prim_group(prims):
    """Houdini primitive group syntax, e.g. ``0-2 5 7-8``."""
    out = []
    start = previous = None
    for prim in sorted(prims):
        if start is None:
            start = previous = prim
        elif prim == previous + 1:
            previous = prim
        else:
            out.append(f"{start}-{previous}" if start != previous else str(start))
            start = previous = prim
    if start is not None:
        out.append(f"{start}-{previous}" if start != previous else str(start))
    return " ".join(out)


def _material_network(hou):
    """Houdini's default material network (``/mat``), created if the scene has none."""
    network = hou.node("/mat")
    if network is None:
        network = hou.node("/").createNode("matnet", "mat")
    return network


def _ensure_material_node(hou, slot, profile=None, reuse=True):
    """Return the material named ``slot`` in ``/mat``, creating it when absent.

    Reusing a node of that name keeps a round trip name-stable, the same rule Maya's and
    Blender's importers follow — but it also means importing a look overwrites an artist's
    material that happens to share the slot's name. ``reuse=False`` makes that a choice: it
    creates a fresh material (``skin_2``) and leaves the original alone.
    """
    profile = profile or DEFAULT_PROFILE
    network = _material_network(hou)
    name = slot or "kur1ous_material"
    node = network.node(name)
    if node is not None and reuse:
        return node
    if node is not None:
        index = 2
        while network.node(f"{name}_{index}") is not None:
            index += 1
        name = f"{name}_{index}"
    return network.createNode(profile.type_name, name)


def _ensure_image_node(material, path):
    """An ``mtlximage`` node for ``path`` beside ``material``, reused per material.

    MaterialX composes textures as nodes rather than parm paths, so the image lives in the
    same network and is wired into a named input — probed on Houdini 22.0.429: an image
    created in ``/mat`` wires into ``base_color`` by name.
    """
    parent = material.parent()
    name = f"{material.name()}_image"
    image = parent.node(name)
    if image is None:
        image = parent.createNode("mtlximage", name)
    try:
        image.parm("file").set(path)
    except Exception:
        pass
    return image


#: OpenPBR surface input -> ``mtlxopen_pbr_surface`` parms. Probed on Houdini 22: colours are
#: three parms (``*r``/``*g``/``*b``), vectors ``*x``/``*y``/``*z``.
_HOUDINI_OPENPBR_PARMS = {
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
    "subsurface_radius_scale": ("subsurface_radius_scaler", "subsurface_radius_scaleg", "subsurface_radius_scaleb"),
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
    "geometry_coat_normal": ("geometry_coat_normalx", "geometry_coat_normaly", "geometry_coat_normalz"),
    "geometry_coat_tangent": ("geometry_coat_tangentx", "geometry_coat_tangenty", "geometry_coat_tangentz"),
}


def _read_openpbr_node(node, notes=None):
    """Read a Houdini ``mtlxopen_pbr_surface`` through the shared OpenPBR profile."""
    from kur1ous import openpbr as openpbr_profile

    inputs = {}
    for input_name, parm_names in _HOUDINI_OPENPBR_PARMS.items():
        parms = [node.parm(name) for name in parm_names]
        if any(parm is None for parm in parms):
            continue
        values = [parm.eval() for parm in parms]
        if input_name == "geometry_normal" and all(abs(float(value)) < 1e-6 for value in values):
            # The untouched default is not a normal value; only a real vector (or a wire) counts.
            continue
        inputs[input_name] = [float(value) for value in values] if len(values) == 3 else values[0]

    textures = {}
    for connection in node.inputConnections():
        input_node = connection.inputNode()
        filename = input_node.parm("file") or input_node.parm("filename")
        if filename is None:
            continue
        path = str(filename.eval())
        if path:
            # MaterialX connections report the source output as inputName() and the destination
            # input as outputName() (probed on Houdini 22); take whichever is a profile input.
            candidate = connection.inputName()
            if candidate not in _HOUDINI_OPENPBR_PARMS:
                candidate = connection.outputName()
            textures[candidate] = path

    name = node.name()
    capture = openpbr_profile.from_openpbr(inputs, textures, name=name, shader="openpbr")
    if notes is not None:
        notes.extend((name, note) for note in capture.notes)
    return capture.material


def _apply_material_def(hou, slot, definition, profile=None, reuse=True):
    """Point the material for ``slot`` at ``definition``; returns ``(node, notes)``."""
    profile = profile or DEFAULT_PROFILE
    node = _ensure_material_node(hou, slot, profile, reuse)
    notes = []
    for channel, value in definition.values.items():
        parms = profile.channels.get(channel)
        if parms is None:
            notes.append(
                profile.notes.get(channel)
                or f"{profile.type_name} has no channel for {channel!r}"
            )
            continue
        rgb, scalar = as_rgb(value), as_scalar(value)
        parms_found = [node.parm(name) for name in parms]
        if len(parms) == 3 and rgb is not None and all(parms_found):
            for parm, component in zip(parms_found, rgb):
                parm.set(component)
        elif len(parms) == 1 and scalar is not None and parms_found[0] is not None:
            parms_found[0].set(scalar)
        elif len(parms) == 3 and rgb is not None:
            # A node of another material type is answering to this slot's name — a
            # reused Principled where MaterialX was asked for, say. Say so instead of
            # raising on a missing parm.
            notes.append(f"{profile.type_name} is missing colour parms for {channel!r}")
        elif len(parms) == 1 and scalar is not None:
            notes.append(f"{profile.type_name} is missing {parms[0]!r} for {channel!r}")
        else:
            notes.append(f"cannot use {value!r} for {channel!r}")
        for parm_name, factor in profile.factors.get(channel, ()):
            parm = node.parm(parm_name)
            if parm is not None:
                parm.set(factor)
        if channel in profile.notes:
            notes.append(profile.notes[channel])

    for channel, path in definition.textures.items():
        parm_name = profile.texture_parms.get(channel)
        if parm_name is not None and node.parm(parm_name) is not None:
            node.parm(parm_name).set(path)
            flag = node.parm(parm_name.replace("_texture", "_useTexture"))
            if flag is not None:
                flag.set(1)
            if channel == "normal" and node.parm("baseBumpAndNormal_enable") is not None:
                node.parm("baseBumpAndNormal_enable").set(1)
                if node.parm("baseNormal_colorspace") is not None:
                    try:
                        node.parm("baseNormal_colorspace").set(definition.colorspace(channel))
                    except Exception:
                        pass
            elif channel == "displacement" and node.parm("dispTex_enable") is not None:
                node.parm("dispTex_enable").set(1)
            continue
        input_name = profile.texture_inputs.get(channel)
        if input_name is not None:
            try:
                node.setNamedInput(input_name, _ensure_image_node(node, path), "out")
            except Exception as exc:
                notes.append(
                    f"could not wire {channel!r} into {profile.type_name}: {exc}"
                )
            continue
        notes.append(
            profile.notes.get("textures")
            or f"{profile.type_name} has no texture channel for {channel!r}"
        )
    return node, notes


def _assign_materials(
    hou,
    geometry_node,
    material_slots,
    face_slots=None,
    profile=None,
    reuse=True,
    resolved_materials=None,
):
    """Add or refresh the Material SOP assigning ``material_slots`` per polygon.

    The Material SOP is Houdini's documented way to put several materials on one piece
    of geometry, and it stays visible in the network rather than hiding in an attribute.
    Without a recorded mapping every polygon takes slot 0.
    """
    if not material_slots:
        return None

    # Assigning *to* a Material SOP would feed it into itself, so step upstream to the
    # geometry it already reads.
    if geometry_node.type().name() == "material":
        upstream = geometry_node.input(0)
        if upstream is not None:
            geometry_node = upstream

    cooked = geometry_node.geometry()
    polygon_count = len(cooked.prims()) if cooked is not None else 0
    if polygon_count == 0:
        return None

    parent = geometry_node.parent()
    msop = parent.node("kur1ous_materials")
    if msop is None or msop.type().name() != "material":
        msop = parent.createNode("material", "kur1ous_materials")
    msop.setInput(0, geometry_node)

    slots = list(face_slots or [])
    if len(slots) != polygon_count:
        slots = [0] * polygon_count

    groups = {}
    for polygon, slot in enumerate(slots):
        if 0 <= slot < len(material_slots):
            groups.setdefault(slot, []).append(polygon)
    if not groups:
        groups = {0: list(range(polygon_count))}

    msop.parm("num_materials").set(len(groups))
    for index, (slot, polygons) in enumerate(sorted(groups.items()), start=1):
        slot_name = material_slots[slot]
        node = (resolved_materials or {}).get(slot_name)
        if node is None:
            node = _ensure_material_node(hou, slot_name, profile, reuse)
        msop.parm(f"group{index}").set(_prim_group(polygons))
        msop.parm(f"shop_materialpath{index}").set(node.path())
    msop.setDisplayFlag(True)
    msop.setRenderFlag(True)
    return msop


def _layout_parent_name(obj):
    """The OBJ that parents ``obj`` in layout terms, if any.

    Houdini parents OBJ nodes through their input — which is what
    :func:`import_layout` writes — with the node hierarchy as the fallback. ``/obj``
    itself is not a layout node, so it is reported as no parent.
    """
    if obj is None:
        return None
    try:
        above = obj.input(0)
    except Exception:
        above = None
    if above is None:
        above = obj.parent()
    if above is None or above.path() == "/obj":
        return None
    return above.name()


def export_model(path, encoding="ascii", node=None, layout=None, bake=None):
    """Export the selected SOP geometry — and everything under it — as ``.krsm``.

    The selection is walked recursively, so a subnet or a geo object exports the SOPs inside
    it. One node writes exactly ``path``; several write ``<stem>_<node>.krsm`` beside it.

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out, naming
    each node after its OBJ, and leaves the placement in the layout rather than baking it;
    ``bake="world"`` keeps the world placement, the default with no layout. The work itself is
    shared — see :class:`kur1ous.dcc._plugin.DccPlugin`.
    """
    return _PLUGIN.export_model(path, encoding, node, layout, bake)


_DECODE_CODE = (
    "import sys\n"
    f"sys.path.insert(0, {_ROOT_FS!r})\n"
    "import hou\n"
    "from kur1ous import _ensure_native\n"
    "\n"
    "_UNITS = {'mm': 0.001, 'cm': 0.01, 'm': 1.0, 'km': 1000.0, 'in': 0.0254, 'ft': 0.3048, 'yd': 0.9144, 'mi': 1609.344}\n"
    "\n"
    "node = hou.pwd()\n"
    "asset = node.parent()\n"
    "geo = node.geometry()\n"
    "geo.clear()\n"
    "\n"
    "path = asset.parm('file').eval()\n"
    "scene_up = asset.parm('sceneup').eval()\n"
    "from kur1ous.dcc.houdini import _scene_unit_scale as _krs_unit_scale\n"
    "scale = _krs_unit_scale(hou)\n"
    "\n"
    "with open(path, 'rb') as fh:\n"
    "    data = fh.read()\n"
    "\n"
    "verts, offsets, indices, corner_uvs = _ensure_native().decode_geometry_uv(data, scene_up, scale)\n"
    "\n"
    "# create points and set their positions\n"
    "points = [geo.createPoint() for _ in range(len(verts) // 3)]\n"
    "for i, point in enumerate(points):\n"
    "    point.setPosition(hou.Vector3(verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]))\n"
    "uv_attrib = geo.addAttrib(hou.attribType.Vertex, 'uv', (0.0, 0.0, 0.0)) if corner_uvs is not None else None\n"
    "\n"
    "# create one polygon per face, adding vertices one by one\n"
    "for i in range(len(offsets) - 1):\n"
    "    start, end = offsets[i], offsets[i + 1]\n"
    "    poly = geo.createPolygon()\n"
    "    for j in range(start, end):\n"
    "        vertex = poly.addVertex(points[indices[j]])\n"
    "        if uv_attrib is not None:\n"
    "            vertex.setAttribValue(uv_attrib, (corner_uvs[2 * j], corner_uvs[2 * j + 1], 0.0))\n"
)

_DECODE_CODE_CACHE = (
    "import sys\n"
    f"sys.path.insert(0, {_ROOT_FS!r})\n"
    "import hou\n"
    "from kur1ous import _ensure_native\n"
    "\n"
    "_UNITS = {'mm': 0.001, 'cm': 0.01, 'm': 1.0, 'km': 1000.0, 'in': 0.0254, 'ft': 0.3048, 'yd': 0.9144, 'mi': 1609.344}\n"
    "\n"
    "node = hou.pwd()\n"
    "asset = node.parent()\n"
    "geo = node.geometry()\n"
    "geo.clear()\n"
    "\n"
    "path = asset.parm('file').eval()\n"
    "scene_up = asset.parm('sceneup').eval()\n"
    "from kur1ous.dcc.houdini import _scene_unit_scale as _krs_unit_scale\n"
    "scale = _krs_unit_scale(hou)\n"
    "\n"
    "with open(path, 'rb') as fh:\n"
    "    data = fh.read()\n"
    "\n"
    "verts, offsets, indices, corner_uvs = _ensure_native().decode_geometry_uv(data, scene_up, scale)\n"
    "\n"
    "# create points and set their positions\n"
    "points = [geo.createPoint() for _ in range(len(verts) // 3)]\n"
    "for i, point in enumerate(points):\n"
    "    point.setPosition(hou.Vector3(verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]))\n"
    "uv_attrib = geo.addAttrib(hou.attribType.Vertex, 'uv', (0.0, 0.0, 0.0)) if corner_uvs is not None else None\n"
    "\n"
    "# create one polygon per face (bulk/cached form)\n"
    "for i in range(len(offsets) - 1):\n"
    "    start, end = offsets[i], offsets[i + 1]\n"
    "    poly = geo.createPolygon([points[idx] for idx in indices[start:end]])\n"
    "    if uv_attrib is not None:\n"
    "        for j, vertex in enumerate(poly.vertices(), start):\n"
    "            vertex.setAttribValue(uv_attrib, (corner_uvs[2 * j], corner_uvs[2 * j + 1], 0.0))\n"
)


_HDA_LIVE_TYPE = "kur1ous::krsgeo"
_HDA_CACHE_TYPE = "kur1ous::krsgeo_cache"
_HDA_DIR = os.path.dirname(os.path.abspath(__file__))


def _install_hda(hou, cache):
    """Return the locked kur1ous::krsgeo node type for the given variant.

    The digital asset is built once from a subnet containing the decode Python
    SOP; its interface parameters are defined on the definition, then its
    contents are hidden and the definition locked so the implementation cannot
    be read or edited. Returns ``None`` if the asset could not be created.
    """
    node_type_name = _HDA_CACHE_TYPE if cache else _HDA_LIVE_TYPE
    hda_file = os.path.join(
        _HDA_DIR, "kur1ous_krsgeo_cache.hda" if cache else "kur1ous_krsgeo.hda"
    )
    code = _DECODE_CODE_CACHE if cache else _DECODE_CODE

    category = hou.sopNodeTypeCategory()
    node_type = category.nodeType(node_type_name)
    if node_type is not None:
        return node_type

    container = hou.node("/obj").createNode("geo", "kur1ous_hda_build")
    try:
        subnet = container.createNode("subnet", "kur1ous_krsgeo")

        decode = subnet.createNode("python", "decode")
        decode.parm("python").set(code)
        # Hide the node from the network editor, hide the code parameter, and
        # lock the node so the implementation can't be read or edited.
        ptg = decode.parmTemplateGroup()

        # Find the parameter template by name and hide it
        p = ptg.find('python')
        if p:
            p.hide(True)
            ptg.replace('python', p)
            decode.setParmTemplateGroup(ptg)
        decode.setSoftLocked(True)
        decode.setDisplayFlag(False)
        decode.setRenderFlag(True)
        decode.hide(True)

        subnet.createDigitalAsset(
            name=node_type_name,
            hda_file_name=hda_file,
            description="Kur1ous .krsgeo geometry import",
        )
    except Exception:
        return None
    finally:
        container.destroy()

    definition = category.nodeType(node_type_name).definition()
    if definition is not None:
        # Define the asset's interface parameters on the definition itself
        # (spare/subnet parameters are not carried into the HDA interface),
        # then save it as a "black box" so the contents (including the decode
        # code) cannot be read or edited.
        try:
            parms = hou.ParmTemplateGroup()
            parms.addParmTemplate(hou.StringParmTemplate("file", "KRS Geometry", 1))
            parms.addParmTemplate(hou.StringParmTemplate("sceneup", "Up Axis", 1))
            definition.setParmTemplateGroup(parms)
            definition.save(hda_file, black_box=True)
        except Exception:
            pass

    return category.nodeType(node_type_name)


def import_model(path, node=None, cache=False):
    """Import a ``.krsm`` + ``.krsgeo`` pair; the orchestration is in :meth:`DccPlugin.import_model`."""
    return _PLUGIN.import_model(path, node=node, cache=cache)


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene, parents first.

    Each placement gets its own geometry object, named after the layout node, and a node with
    no model becomes an OBJ Null. Returns ``{node name: object}``. Shared with every other
    host.
    """
    return _PLUGIN.import_layout(path, models)


def plan_look_for_layout(
    look: Look, layout, models=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Plan one look across a whole ``.krsly``, without importing it first."""
    return _PLUGIN.plan_look_for_layout(look, layout, models, policy)


def plan_look(look: Look, node=None, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to the selection would assign."""
    return _PLUGIN.plan_look(look, policy, node)


def import_look(
    look: Look,
    resolver=None,
    node=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
    shader=None,
    reuse_existing: bool = True,
) -> LookApplication:
    """Apply ``look`` to ``node`` (or the selection); the orchestration is in :meth:`DccPlugin.import_look`."""
    # Refuse an unknown profile by name before anything is built: the base orchestrates, but only
    # this host knows which material families it can express.
    shader_profile(shader)
    return _PLUGIN.import_look(
        look,
        resolver,
        selection=node,
        policy=policy,
        strict=strict,
        shader=shader,
        reuse_existing=reuse_existing,
    )


@register_plugin
class HoudiniPlugin(DccPlugin):
    """Houdini: the hip's unit length, Y-up, row-vector transforms, one OBJ per placement.

    The mesh descriptor is the ``(sop, obj, geo)`` triple :func:`_collect_geometries` yields,
    so a placement is named after its OBJ while its model is named after the SOP inside it.
    """

    name = "houdini"
    up_axis = "Y"
    row_vector = True

    def metres_per_unit(self):
        return _scene_unit_scale(_require_hou())

    def selection(self):
        return _require_hou().selectedNodes()

    def iter_meshes(self, selection=None):
        return _collect_geometries(_require_hou(), selection)

    def mesh_name(self, mesh):
        return mesh[0].name()

    def node_name(self, mesh):
        return mesh[1].name() if mesh[1] is not None else mesh[0].name()

    def extract_geometry(self, mesh):
        sop = mesh[0]
        cooked = sop.geometry() if sop is not None else None
        return _extract_geometry(_require_hou(), cooked if cooked is not None else mesh[2])

    def world_matrix(self, mesh):
        return _world_matrix(mesh[1])

    def parent_name(self, mesh):
        return _layout_parent_name(mesh[1])

    def read_materials(self, selection=None, notes=None):
        """Read `/mat` back into payload form: `(slot, Material)` pairs.

        The reverse of `_apply_material_def`. A slot *is* a `/mat` node's name, so the scene's
        materials are the children of `/mat`; a profile maps its channels back to their parms, and
        a texture is either the texture parm (Principled) or the wired image node's `filename`
        (MaterialX). Any parm a profile names but the node lacks is skipped rather than guessed
        at, so a reused node of another type does not invent channels it never had.
        """
        hou = _require_hou()
        from kur1ous.material import Material

        folder = hou.node("/mat")
        if folder is None:
            return []

        captured = []
        for node in sorted(folder.children(), key=lambda child: child.name()):
            type_name = node.type().name()
            profile_name = next(
                (name for name, profile in PROFILES.items() if profile.type_name == type_name),
                None,
            )
            profile = PROFILES.get(profile_name) if profile_name else None
            if profile is None:
                continue
            if profile_name == "openpbr":
                captured.append((node.name(), _read_openpbr_node(node, notes)))
                continue

            values = {}
            for channel, parms in profile.channels.items():
                found = [node.parm(name) for name in parms]
                if any(parm is None for parm in found):
                    continue
                values[channel] = (
                    [parm.eval() for parm in found] if len(found) == 3 else found[0].eval()
                )

            textures = {}
            for channel, parm_name in profile.texture_parms.items():
                parm = node.parm(parm_name)
                flag = node.parm(parm_name.replace("_texture", "_useTexture"))
                if parm is None or (flag is not None and not flag.eval()):
                    continue
                if str(parm.eval()):
                    textures[channel] = str(parm.eval())
            for channel, input_name in profile.texture_inputs.items():
                for connection in node.inputConnections():
                    if connection.inputName() != input_name:
                        continue
                    input_node = connection.inputNode()
                    filename = input_node.parm("file") or input_node.parm("filename")
                    if filename is not None and str(filename.eval()):
                        textures[channel] = str(filename.eval())

            captured.append(
                (
                    node.name(),
                    Material(
                        name=node.name(),
                        shader=profile_name or "",
                        values=values,
                        textures=textures,
                    ),
                )
            )
        return captured


    def look_material(self, slot, definition, **options):
        """Build a material in /mat, choosing a profile that can express the definition."""
        hou = _require_hou()
        chosen, hint_note = profile_for_material(definition, options.get("shader"))
        node, notes = _apply_material_def(
            hou, slot, definition, chosen, options.get("reuse_existing", True)
        )
        return node, list(notes) + ([hint_note] if hint_note else [])

    def assign_look_materials(self, model, mesh, materials, **options):
        """Point the geometry at the materials by name, once, keeping the scene's slot order."""
        hou = _require_hou()
        sop, obj, geo = mesh
        names, slots = _material_slot_map(_material_paths(hou, geo, obj))
        _assign_materials(
            hou,
            sop,
            names,
            slots,
            shader_profile(options.get("shader")),
            options.get("reuse_existing", True),
            resolved_materials=materials,
        )
        return []

    def create_model_mesh(
        self, model, verts, offsets, indices, corner_uvs, face_slots, name=None, path=None, **options
    ):
        """Build the host mesh from decoded geometry; see :meth:`DccPlugin.create_model_mesh`."""
        hou = _require_hou()
        node = options.get("node")
        cache = options.get("cache", False)
        geometry_path = os.path.splitext(path)[0] + ".krsgeo"

        face_slots = None
        if model.material_slots:
            # The decoded geometry lives inside the created node, so the per-polygon
            # assignment is read from the sidecar here and written with a Material SOP
            # downstream of that node (see _assign_materials).
            with open(geometry_path, "rb") as fh:
                _verts, _offsets, _indices, _uvs, face_slots = _ensure_native().decode_geometry_full(
                    fh.read(), "Y", _scene_unit_scale(hou)
                )

        if node is None:
            container = hou.node("/obj").createNode("geo", model.name)
            container.setDisplayFlag(True)
            container.setCurrent(True, clear_all_selected=True)
        else:
            container = hou.node(node) if isinstance(node, str) else node

        node_type = _install_hda(hou, cache)
        if node_type is not None:
            sop = container.createNode(node_type.name(), model.name)
            if sop.parm("file") is not None:
                sop.parm("file").set(geometry_path)
                sop.parm("sceneup").set("Y")
                sop.setDisplayFlag(True)
                sop.setRenderFlag(True)
                sop.allowEditingOfContents(False)
                _assign_materials(hou, sop, model.material_slots, face_slots)
                return sop.path()
            sop.destroy()

        # Fallback (e.g. createDigitalAsset unavailable): a subnet with a
        # soft-locked decode node, so it still cooks but can't be edited.
        subnet = container.createNode("subnet", model.name)
        subnet.addSpareParmTuple(hou.StringParmTemplate("file", "KRS Geometry", 1))
        subnet.addSpareParmTuple(hou.StringParmTemplate("sceneup", "Up Axis", 1))
        subnet.parm("file").set(geometry_path)
        subnet.parm("sceneup").set("Y")

        decode = subnet.createNode("python", "decode")
        decode.parm("python").set(_DECODE_CODE_CACHE if cache else _DECODE_CODE)
        decode.hide(True)
        decode.setDisplayFlag(True)
        decode.setRenderFlag(True)
        decode.allowEditingOfContents(False)

        subnet.setDisplayFlag(True)
        subnet.setRenderFlag(True)
        subnet.allowEditingOfContents(False)
        _assign_materials(hou, subnet, model.material_slots, face_slots)

        return subnet.path()



    def material_slots(self, mesh):
        return _material_slot_map(_material_paths(_require_hou(), mesh[2], mesh[1]))

    def layout_node(self, node):
        return _obj_node(_require_hou(), node)

    def create_empty(self, name):
        # An OBJ Null is a transform with nothing in it.
        return _require_hou().node("/obj").createNode("null", name)

    def set_parent(self, child, parent):
        # Houdini parents OBJ nodes through their input, which is what import_layout writes.
        hou = _require_hou()
        child_obj = _obj_node(hou, child)
        parent_obj = _obj_node(hou, parent) if parent is not None else None
        child_obj.setInput(0, parent_obj)
        return child_obj

    def set_local_transform(self, node, matrix, parent=None):
        hou = _require_hou()
        _obj_node(hou, node).setParmTransform(hou.Matrix4(matrix))

    def iter_cameras(self, selection=None):
        hou = _require_hou()
        nodes = list(selection) if selection else (hou.selectedNodes() or [])
        cameras = []
        for node in nodes:
            if node.type().name() == "cam":
                cameras.append(node)
        return cameras

    def create_camera(self, camera, name=None):
        hou = _require_hou()
        node = hou.node("/obj").createNode("cam", name or camera.name or "kur1ous_camera")
        node.parm("focal").set(float(camera.focal_length))
        # Probed on 22.0.429: the aperture default is 41.4214 with a 50 mm focal, which is a
        # ~45 degree view. Inches would make that 169 degrees, so this parm is millimetres and
        # the film back goes in unconverted.
        node.parm("aperture").set(float(camera.sensor_width))
        node.parm("near").set(self.clip_to_scene(camera.near_clip))
        node.parm("far").set(self.clip_to_scene(camera.far_clip))
        projection = node.parm("projection")
        if projection is not None:
            # A `cam` has `projection`, not `ortho`: 0 perspective, 1 orthographic.
            projection.set(1 if str(camera.kind).lower().startswith("ortho") else 0)
        node.setParmTransform(hou.Matrix4(self.camera_scene_transform(camera)))
        return node

    def read_camera(self, node):
        from kur1ous.camera import Camera

        projection = node.parm("projection")
        camera = Camera(
            name=node.name(),
            kind=(
                "orthographic"
                if projection is not None and round(projection.eval()) == 1
                else "perspective"
            ),
            focal_length=float(node.parm("focal").eval()),
            sensor_width=float(node.parm("aperture").eval()),
            near_clip=self.clip_from_scene(node.parm("near").eval()),
            far_clip=self.clip_from_scene(node.parm("far").eval()),
        )
        # Asymmetric on purpose, and it was before this refactor too: `setParmTransform` above
        # writes a row-vector matrix, while `worldTransform` reads back the other convention.
        camera.transform = self.camera_canonical_transform(
            _world_matrix(node), row_vector=False
        )
        return camera

    _HOUDINI_LIGHT_TYPES = {
        "point": "point",
        "area": "grid",
        "directional": "distant",
        "spot": "point",
    }

    def iter_lights(self, selection=None):
        hou = _require_hou()
        nodes = list(selection) if selection else (hou.selectedNodes() or [])
        return [
            node for node in nodes
            if node.type().name() in {"hlight::2.0", "hlight", "envlight"}
        ]

    def create_light(self, light, name=None):
        hou = _require_hou()
        kind = str(light.kind).lower()
        label = name or light.name or "kur1ous_light"
        node_type = "envlight" if kind == "dome" else "hlight::2.0"
        node = hou.node("/obj").createNode(node_type, label)
        if node_type != "envlight":
            light_type = node.parm("light_type")
            if light_type is not None:
                light_type.set(self._HOUDINI_LIGHT_TYPES.get(kind, "point"))
            if kind == "spot" and node.parm("coneenable") is not None:
                node.parm("coneenable").set(1)
                if light.cone_angle is not None and node.parm("coneangle") is not None:
                    node.parm("coneangle").set(float(light.cone_angle))
                if light.penumbra_angle is not None and node.parm("conedelta") is not None:
                    node.parm("conedelta").set(float(light.penumbra_angle))
            if kind == "area":
                if light.width is not None and node.parm("areasize1") is not None:
                    node.parm("areasize1").set(self.clip_to_scene(light.width))
                if light.height is not None and node.parm("areasize2") is not None:
                    node.parm("areasize2").set(self.clip_to_scene(light.height))
        if node.parm("light_intensity") is not None:
            node.parm("light_intensity").set(float(light.intensity))
        if node.parm("light_exposure") is not None:
            node.parm("light_exposure").set(float(light.exposure))
        if node.parmTuple("light_color") is not None:
            node.parmTuple("light_color").set(tuple(float(c) for c in light.color[:3]))
        if light.color_map:
            map_parm = "env_map" if node_type == "envlight" else "light_texture"
            parm = node.parm(map_parm)
            if parm is not None:
                parm.set(light.color_map)
        node.setParmTransform(hou.Matrix4(self.light_scene_transform(light)))
        return node

    def read_light(self, node):
        from kur1ous.light import Light

        if node.type().name() == "envlight":
            kind = "dome"
        else:
            raw_type = node.parm("light_type").evalAsString() if node.parm("light_type") else "point"
            cone_on = bool(node.parm("coneenable").eval()) if node.parm("coneenable") else False
            if cone_on:
                kind = "spot"
            elif raw_type == "distant":
                kind = "directional"
            elif raw_type in {"grid", "disk", "sphere", "tube", "line"}:
                kind = "area"
            else:
                kind = "point"

        color_tuple = node.parmTuple("light_color").eval() if node.parmTuple("light_color") else (1.0, 1.0, 1.0)
        map_parm = "env_map" if node.type().name() == "envlight" else "light_texture"
        color_map = None
        map_parameter = node.parm(map_parm)
        if map_parameter is not None:
            raw_map = str(map_parameter.eval())
            if raw_map:
                color_map = raw_map
        kwargs = {}
        if kind == "area":
            if node.parm("areasize1") is not None:
                kwargs["width"] = self.clip_from_scene(node.parm("areasize1").eval())
            if node.parm("areasize2") is not None:
                kwargs["height"] = self.clip_from_scene(node.parm("areasize2").eval())
        elif kind == "spot":
            if node.parm("coneangle") is not None:
                kwargs["cone_angle"] = float(node.parm("coneangle").eval())
            if node.parm("conedelta") is not None:
                kwargs["penumbra_angle"] = float(node.parm("conedelta").eval())

        return Light(
            name=node.name(),
            kind=kind,
            intensity=float(node.parm("light_intensity").eval()) if node.parm("light_intensity") else 1.0,
            exposure=float(node.parm("light_exposure").eval()) if node.parm("light_exposure") else 0.0,
            color=(float(color_tuple[0]), float(color_tuple[1]), float(color_tuple[2])),
            color_map=color_map,
            transform=self.light_canonical_transform(_world_matrix(node), row_vector=False),
            **kwargs,
        )

    def iter_skeletons(self, selection=None):
        hou = _require_hou()
        nodes = list(selection) if selection else (hou.selectedNodes() or [])
        if not nodes:
            # A skeleton is the node carrying the joint attributes, wherever it lives.
            nodes = [child for obj in hou.node("/obj").children() for child in obj.children()]
        found = []
        for node in nodes:
            if node.type().name() != "python":
                continue
            names = {attribute.name() for attribute in node.geometry().pointAttribs()}
            if {"name", "transform"} <= names:
                found.append(node)
        return found

    def open_skeleton(self, name=None):
        """A geometry node holding the Python SOP that builds the joints.

        Probed: the SOP's geometry cannot be edited from outside, so the joints are its code and
        materialise when it cooks. The handle is an accumulator for that reason.
        """
        hou = _require_hou()
        container = hou.node("/obj").createNode("geo", name or "kur1ous_rig")
        builder = container.createNode("python", "joints")
        return {"node": builder, "joints": []}

    def create_joint(self, joint, parent=None, skeleton=None):
        container = skeleton if isinstance(skeleton, dict) else self.open_skeleton()
        container["joints"].append(
            {
                "name": joint.name,
                "parent": joint.parent or "",
                # Houdini is Y-up with the translation in the last row, which is the plugin's
                # own convention, so this is the matrix the attribute carries.
                "transform": list(self.rig_scene_transform(joint)),
            }
        )
        node = container["node"]
        node.parm("python").set(_joint_sop_code(container["joints"]))
        return node

    def read_skeleton(self, nodes, name=None):
        from kur1ous.rig import Joint, Rig

        joints = []
        for node in self.iter_skeletons(nodes) or list(nodes):
            for point in node.geometry().points():
                parent = str(point.attribValue("parent"))
                joints.append(
                    Joint(
                        name=str(point.attribValue("name")),
                        parent=parent or None,
                        # The write side converted to Houdini's convention and the attribute
                        # holds exactly that, so this is the inverse of the same conversion.
                        transform=self.rig_canonical_transform(
                            list(point.attribValue("transform"))
                        ),
                    )
                )
        return Rig(name or "rig", joints)

    def set_frame(self, time):
        """Move Houdini's playbar to a canonical time in seconds."""
        hou = _require_hou()
        hou.setFrame(int(round(float(time) * float(hou.fps()))))

    def read_animation(self, selection=None):
        """Read this scene's animation as canonical channels, by stepping the frames.

        Houdini's joints are a SOP's *cooked points* rather than nodes, so there is nothing to key
        and no per-joint handle to ask for channels. The only read is a bake: set the frame, let the
        SOP cook, and read the skeleton it produced.

        **That is the accepted form for this host**, not a fallback: a cache is what Houdini's
        animation naturally is, and a baked `UsdSkel.Animation` is the same shape. Capturing is
        therefore supported and applying is out of scope, which the contract states by raising for
        `animation_targets` rather than by pretending a per-joint handle exists.
        """
        from kur1ous.dcc._bake import channels_for

        hou = _require_hou()
        nodes = list(selection) if selection else self.iter_skeletons()
        first, last = hou.playbar.frameRange()
        fps = float(hou.fps())

        channels = {}
        for frame in range(int(round(first)), int(round(last)) + 1):
            hou.setFrame(frame)
            time = frame / fps
            for joint in self.read_skeleton(nodes).joints:
                for channel, value in channels_for(joint.name, joint.transform):
                    channels.setdefault((joint.name, channel), []).append((time, value))
        return fps, channels

    def read_weights(self, mesh, skeleton=None):
        """Read a mesh's `boneCapture` weights.

        Probed: KineFX keeps capture weights as a flat float array per point - (bone index, weight)
        pairs, two floats per influence - and the index refers to the skeleton's point order, which
        is where the names come from: the joints are the same points the rig code writes, carrying
        `name`. That is why a skeleton from `import_rig` drives a `kinefx::jointdeform` with no
        conversion.
        """
        source = skeleton
        if source is None:
            found = self.iter_skeletons()
            source = found[0] if found else None
        joints = []
        if source is not None:
            skeleton_geometry = source.geometry()
            if skeleton_geometry is not None:
                joints = [str(point.attribValue("name")) for point in skeleton_geometry.points()]

        geometry = mesh.geometry() if hasattr(mesh, "geometry") else None
        attribute = geometry.findPointAttrib("boneCapture") if geometry is not None else None
        if attribute is None:
            return {"joints": joints, "indices": [], "weights": [], "influences": 0}

        influences = attribute.size() // 2
        indices = []
        weights = []
        for point in geometry.points():
            raw = point.attribValue("boneCapture")
            for slot in range(influences):
                indices.append(int(round(raw[slot * 2])))
                weights.append(float(raw[slot * 2 + 1]))
        return {"joints": joints, "indices": indices, "weights": weights, "influences": influences}

    def write_weights(self, mesh, weights, skeleton=None):
        """Author `boneCapture` on a mesh, as a node of its own.

        Geometry is read-only from outside, so this cannot edit the mesh in place: it creates a
        Python SOP that merges its input and adds the attribute - the same reason the joints are a
        node's own code. It returns that node, which the caller feeds to `kinefx::jointdeform`.
        """
        _require_hou()
        influences = int(weights.get("influences") or 0)
        indices = list(weights.get("indices") or [])
        values = list(weights.get("weights") or [])
        if influences <= 0:
            raise ValueError("cannot write weights with no influences")

        # Interleaved (index, weight) again, point by point: the payload arrives grouped by
        # influence, and KineFX reads pairs.
        payload = []
        for point in range(len(indices) // influences):
            for slot in range(influences):
                offset = point * influences + slot
                payload.append(float(indices[offset]))
                payload.append(float(values[offset]))

        node = mesh.parent().createNode("python", "{}_weights".format(mesh.name()))
        node.setInput(0, mesh)
        node.parm("python").set(_capture_sop_code(influences, payload))
        return node

    def iter_targets(self, selection=None):
        hou = _require_hou()
        targets = []
        for sop, obj, geo in _collect_geometries(hou, selection):
            names, _slots = _material_slot_map(_material_paths(hou, geo, obj))
            targets.append((sop.name(), names))
        return targets


def import_camera(path):
    """Create every camera a `.krscam` describes — see `DccPlugin.import_camera`."""
    return _PLUGIN.import_camera(path)


def export_camera(path, selection=None, name=None):
    """Write the selected cameras as a `.krscam` — see `DccPlugin.export_camera`."""
    return _PLUGIN.export_camera(path, selection, name)


def import_light(path):
    """Create every light a `.krsx` describes — see `DccPlugin.import_light`."""
    return _PLUGIN.import_light(path)


def export_light(path, selection=None, name=None):
    """Write the selected lights as a `.krsx` — see `DccPlugin.export_light`."""
    return _PLUGIN.export_light(path, selection, name)


def import_mtlx(path, texture_directory=None, notes=None):
    """Build this host's materials from a MaterialX .mtlx — see `DccPlugin.import_mtlx`."""
    return _PLUGIN.import_mtlx(path, texture_directory, notes=notes)


def export_mtlx(
    directory, selection=None, texture_directory=None, notes=None, surface="open_pbr_surface"
):
    """Write the scene's materials as MaterialX .mtlx files — see `DccPlugin.export_mtlx`."""
    return _PLUGIN.export_mtlx(directory, selection, texture_directory, notes=notes, surface=surface)


def export_look(path, selection=None, name=None, texture_directory=None, notes=None):
    """Capture the scene's materials as a `.krsz` plus payloads — see `DccPlugin.export_look`."""
    return _PLUGIN.export_look(path, selection, name, texture_directory, notes=notes)


def _joint_sop_code(entries):
    """The Python SOP source that builds these joints as points.

    Probed: an SOP's geometry is read-only from the outside, so joints cannot be added one at a
    time - they are written as the node's own code and appear when it cooks. That is also why
    this takes the whole list rather than one joint.
    """
    lines = [
        "import hou",
        "g = hou.pwd().geometry()",
        'name = g.addAttrib(hou.attribType.Point, "name", "")',
        'parent = g.addAttrib(hou.attribType.Point, "parent", "")',
        'transform = g.addAttrib(hou.attribType.Point, "transform", (0.0,) * 16)',
    ]
    for entry in entries:
        values = ", ".join(repr(float(value)) for value in entry["transform"])
        lines.append("point = g.createPoint()")
        lines.append("point.setAttribValue(name, %r)" % entry["name"])
        lines.append("point.setAttribValue(parent, %r)" % entry["parent"])
        lines.append("point.setAttribValue(transform, (%s,))" % values)
    return "\n".join(lines) + "\n"


def _obj_node(hou, node):
    """Resolve a SOP path or node to its `/obj` container node for layout placement."""
    current = hou.node(node) if isinstance(node, str) else node
    if current is None:
        return None
    while current.parent() is not None and current.parent().path() != "/obj":
        current = current.parent()
    return current


def _capture_sop_code(influences, payload):
    """The Python SOP source that puts `boneCapture` on its input geometry.

    The values travel as one space-separated string rather than a line per value: a real mesh has
    thousands of points, and a script with a line for each would be enormous, while the string is
    compact and parsed once, when the node cooks.
    """
    width = influences * 2
    joined = " ".join(repr(value) for value in payload)
    return "\n".join(
        [
            "import hou",
            "out = hou.pwd().geometry()",
            "source = hou.pwd().inputGeometry(0)",
            "out.clear()",
            "out.merge(source)",
            'attribute = out.addAttrib(hou.attribType.Point, "boneCapture", (0.0,) * %d)' % width,
            "values = [float(value) for value in %r.split()]" % joined,
            "for index, point in enumerate(out.points()):",
            "    start = index * %d" % width,
            "    chunk = values[start:start + %d]" % width,
            "    if len(chunk) < %d:" % width,
            "        chunk = chunk + [0.0] * (%d - len(chunk))" % width,
            "    point.setAttribValue(attribute, tuple(chunk))",
        ]
    ) + "\n"


def import_rig(path):
    """Create every joint a `.krsr` describes — see `DccPlugin.import_rig`."""
    return _PLUGIN.import_rig(path)


def export_rig(path, selection=None, name=None):
    """Write the selected skeleton as a `.krsr` — see `DccPlugin.export_rig`."""
    return _PLUGIN.export_rig(path, selection, name)


#: The plugin the module-level functions delegate to.
_PLUGIN = HoudiniPlugin()


def export_combo(path, name=None, selection=None, model_path=None, look_path=None, light_path=None):
    """Bundle a model, a look and optionally a light as one `.krsc` - see `DccPlugin.export_combo`."""
    return _PLUGIN.export_combo(path, name, selection, model_path, look_path, light_path)


def export_cache(
    path,
    name=None,
    selection=None,
    start=0.0,
    end=None,
    rate=24.0,
    animate=None,
    encoding="binary",
):
    """Capture geometry over time as a `.krsf` cache - see `DccPlugin.export_cache`."""
    return _PLUGIN.export_cache(path, name, selection, start, end, rate, animate, encoding)
def export_library(path, name=None, selection=None):
    """Write a `.krsl` palette from this scene's materials; see `DccPlugin.export_library`."""
    return _PLUGIN.export_library(path, name, selection)


