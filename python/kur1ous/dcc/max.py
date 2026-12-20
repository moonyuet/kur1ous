"""3ds Max integration.

Importing this module does not require ``pymxs`` — the DCC package is only
imported inside the functions that need it. It mirrors the Blender and Maya
integrations: ``export_model`` writes a ``.krsm`` + ``.krsgeo`` pair from the
selected object, and ``import_model`` rebuilds an Editable Mesh from such a
pair.

Export walks the selection recursively: picking a group head or a container
exports every mesh inside it, one ``.krsm`` per mesh.

3ds Max is Z-up, right-handed, and (by default) inch-based; canonical
``.krs*`` space is right-handed, Y-up, meters, so positions are converted on
both paths.
"""

from __future__ import annotations

import os
import sys
from array import array

# Allow this file to be used as a standalone 3ds Max script: expose the
# sibling package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._look import DEFAULT_POLICY, LookApplication, as_rgb, as_scalar
from kur1ous.look import Look
from kur1ous.dcc._plugin import DccPlugin, register as register_plugin

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Z"
UNITS = "inches"

_IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def _require_pymxs():
    try:
        from pymxs import runtime as rt  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside 3ds Max
        raise RuntimeError("pymxs is only available inside 3ds Max") from exc
    return rt


def _scene_unit_scale(rt) -> float:
    """Meters per 3ds Max system unit (0.0254 for the default inches)."""
    try:
        return float(rt.units.SystemScale)
    except Exception:
        return 0.0254


def _transform_matrix(scene_up: str, scale: float, world):
    """Row-major 4x4 mapping object-local space to canonical Y-up meters."""
    scaled = [scale * value for value in world]
    if scene_up == "Y":
        return scaled
    # Z-up source: (x, y, z) -> (x, z, -y), i.e. swap and negate rows 1 and 2.
    return [
        scaled[0], scaled[1], scaled[2], scaled[3],
        scaled[8], scaled[9], scaled[10], scaled[11],
        -scaled[4], -scaled[5], -scaled[6], -scaled[7],
        scaled[12], scaled[13], scaled[14], scaled[15],
    ]


def _vec3(v):
    """Return ``(x, y, z)`` from a MaxScript Point3 (attribute or index form)."""
    try:
        return float(v.x), float(v.y), float(v.z)
    except AttributeError:
        return float(v[0]), float(v[1]), float(v[2])


def _is_geometry_node(rt, node) -> bool:
    """True when ``node`` carries geometry that ``snapshotAsMesh`` can read.

    This is Autodesk's own test (MassFX ``px_mesh.ms``): the Geometry superclass
    minus camera/light target objects. Splines are a *different* superclass
    (Shape) and are deliberately excluded, because ``snapshotAsMesh`` does not
    reliably turn a spline into a mesh.
    """
    try:
        if rt.superClassOf(node) != rt.GeometryClass:
            return False
        return rt.classOf(node) != rt.Targetobject
    except Exception:
        return False


def _node_name(node) -> str:
    """Return ``node``'s scene name, falling back to its repr."""
    try:
        return str(node.name)
    except Exception:
        return str(node)


def _selected_nodes(rt, node=None):
    """Return the selected object(s), or the one(s) named by ``node``."""
    if node is None:
        selection = [
            item for item in (rt.getCurrentSelection() or []) if item is not None
        ]
        if not selection:
            raise ValueError("select an object, group or container first (or pass node=...)")
        return selection

    entries = list(node) if isinstance(node, (list, tuple, set)) else [node]

    resolved = []
    for entry in entries:
        if entry is None:
            continue
        if isinstance(entry, str):
            obj = rt.getNodeByName(entry)
            if obj is None:
                raise ValueError(f"object not found: {entry!r}")
            resolved.append(obj)
        else:
            resolved.append(entry)
    if not resolved:
        raise ValueError("select an object, group or container first (or pass node=...)")
    return resolved


def _collect_geometry_nodes(rt, node=None):
    """Return the geometry nodes reachable from the selection, recursively.

    ``node.children`` is the one idiom that covers every container shape in
    3ds Max, so no special cases are needed:

    * an ordinary parent or Dummy — linked children;
    * a group head — its members are its children;
    * a container — "content nodes of containers are all children of the
      container" (Autodesk.Max SDK, ``IContainerObject``), and a nested
      container is itself a child in turn.

    Anything that is not geometry — helpers, group heads, the container itself —
    is recursed *through* rather than exported, so selecting a container exports
    the meshes inside it instead of failing with "Mesh has no TVFaces" or an
    empty snapshot.
    """
    selected = _selected_nodes(rt, node)

    ordered = []
    seen = set()

    def walk(current):
        if current is None:
            return
        key = _node_name(current)
        if key in seen:
            return
        seen.add(key)
        if _is_geometry_node(rt, current):
            ordered.append(current)
            # A mesh can still parent other objects, and every selection entry
            # contributes its whole subtree, so keep walking.
        try:
            children = current.children
        except Exception:
            children = ()
        for child in (children if children is not None else ()):
            walk(child)

    for entry in selected:
        walk(entry)

    if not ordered:
        described = ", ".join(f"{_node_name(item)!r}" for item in selected[:5])
        raise ValueError(f"no meshes found under the selection: {described}")
    return ordered


def _world_matrix(node):
    """Flat, row-major 4x4 world matrix of the object, column-vector form.

    3ds Max stores transforms in row-vector convention (translation in the
    bottom row); the Rust core expects column-vector convention (translation
    in the 4th column), so this returns the transpose.

    Deliberately **not** used by :func:`export_model`: ``snapshotAsMesh``
    already returns world-space geometry, so applying this on top would
    transform the mesh twice. Kept for callers that want a node's transform on
    its own.
    """
    matrix = node.transform
    rows = []
    for name in ("row1", "row2", "row3", "row4"):
        row = getattr(matrix, name, None)
        if row is None:
            return _IDENTITY
        rows.append(_vec3(row))

    flat = [
        rows[0][0], rows[0][1], rows[0][2], 0.0,
        rows[1][0], rows[1][1], rows[1][2], 0.0,
        rows[2][0], rows[2][1], rows[2][2], 0.0,
        rows[3][0], rows[3][1], rows[3][2], 1.0,
    ]
    # Transpose to column-vector convention (translation in the 4th column).
    return [
        flat[0], flat[4], flat[8], flat[12],
        flat[1], flat[5], flat[9], flat[13],
        flat[2], flat[6], flat[10], flat[14],
        flat[3], flat[7], flat[11], flat[15],
    ]


def _mesh_vert(rt, mesh, index):
    try:
        return mesh.getVert(index)
    except Exception:
        return rt.getVert(mesh, index)


def _mesh_face(rt, mesh, index):
    try:
        return mesh.getFace(index)
    except Exception:
        return rt.getFace(mesh, index)


def _extract_geometry(rt, mesh):
    """Pull positions, triangles and texture vertices from a TriMesh."""
    verts = array("f")
    for i in range(1, int(mesh.numverts) + 1):
        x, y, z = _vec3(_mesh_vert(rt, mesh, i))
        verts.extend((x, y, z))

    offsets = array("i", [0])
    indices = array("i")
    corner_uvs = array("f") if int(rt.getNumTVerts(mesh)) > 0 else None
    total = 0
    for i in range(1, int(mesh.numfaces) + 1):
        a, b, c = _vec3(_mesh_face(rt, mesh, i))
        indices.extend((int(a) - 1, int(b) - 1, int(c) - 1))
        if corner_uvs is not None:
            for uv_index in _vec3(rt.getTVFace(mesh, i)):
                u, v, _ = _vec3(rt.getTVert(mesh, int(uv_index)))
                corner_uvs.extend((u, v))
        total += 3
        offsets.append(total)
    return verts, offsets, indices, corner_uvs


def _material_slots(rt, obj):
    """Return the ordered material names attached to an object.

    Never raises: a node with no material, or one this build cannot read, reports
    no slots rather than failing an export.
    """
    try:
        material = obj.material
    except Exception:
        return []
    if material is None:
        return []

    try:
        is_multi = rt.classOf(material) == rt.MultiMaterial
    except Exception:
        is_multi = False

    if is_multi:
        slots = []
        # `numsubs` can be one larger than the number of usable entries, and
        # `materialList` is indexed from 1, so stop where the list actually ends.
        # Reading past it used to raise, and the surrounding `except: return []`
        # swallowed that — every multi-material object exported with no slots.
        for i in range(1, int(material.numsubs) + 1):
            try:
                sub = material.materialList[i]
            except Exception:
                break
            slots.append(str(sub.name) if sub is not None else f"slot{i}")
        return slots

    try:
        return [str(material.name)]
    except Exception:
        return []


def _assign_materials(rt, obj, model):
    """Assign a placeholder material (or multi-material) per model slot."""
    slots = model.material_slots
    if not slots:
        return
    try:
        if len(slots) == 1:
            material = rt.standardMaterial()
            material.name = slots[0] or f"{model.name}.slot"
            obj.material = material
            return
        material = rt.multiMaterial(numsubs=len(slots))
        for i, slot in enumerate(slots):
            sub = rt.standardMaterial()
            sub.name = slot or f"{model.name}.slot{i + 1}"
            material.materialList[i + 1] = sub
        obj.material = material
    except Exception:
        pass


def _apply_corner_uvs(rt, obj, tris, tri_uvs, corner_uvs, tolerance=1e-6):
    """Write per-corner UVs to map channel 1 of an Editable_Mesh node.

    The TriMesh *value* API cannot size the TVFace array (MAXScript has no
    ``setNumTVFaces``), so ``setTVFace`` always fails with "Mesh has no
    TVFaces". The map channel is therefore built on the scene node through the
    ``meshop`` map-channel API.

    Corners that share a mesh vertex *and* an identical UV value share one map
    vertex. Writing one map vertex per corner would leave every triangle as its
    own UV island — the same unsewn-shells symptom Maya had — while genuine seams
    (same vertex, different UV) still get their own map vertices.
    """
    meshop = rt.meshop
    scale = 1.0 / tolerance

    unique = {}
    map_uvs = []
    face_map = []
    cursor = 0
    for tri in tris:
        ids = []
        for mesh_vertex in tri:
            corner = tri_uvs[cursor]
            cursor += 1
            u = corner_uvs[2 * corner]
            v = corner_uvs[2 * corner + 1]
            key = (int(mesh_vertex), round(u * scale), round(v * scale))
            index = unique.get(key)
            if index is None:
                index = len(map_uvs) + 1
                unique[key] = index
                map_uvs.append((u, v))
            ids.append(index)
        face_map.append(ids)

    meshop.setMapSupport(obj, 1, True)
    meshop.setNumMapFaces(obj, 1, len(face_map))
    meshop.setNumMapVerts(obj, 1, len(map_uvs))
    for i, (u, v) in enumerate(map_uvs):
        meshop.setMapVert(obj, 1, i + 1, rt.point3(u, v, 0.0))
    for face, ids in enumerate(face_map):
        meshop.setMapFace(obj, 1, face + 1, rt.point3(*ids))


def export_model(path, encoding="ascii", node=None, layout=None, bake=None):
    """Export the selected object(s) as ``.krsm`` model(s).

    The selection is walked recursively, so a group head, a container or any ordinary parent
    object exports every mesh inside it. One mesh writes exactly ``path``; several write
    ``<stem>_<mesh>.krsm`` beside it.

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out and leaves
    the placement in the layout instead of baking it into the geometry; ``bake="world"`` keeps
    the world placement, the default with no layout. The work itself is shared — see
    :class:`kur1ous.dcc._plugin.DccPlugin`.
    """
    return _PLUGIN.export_model(path, encoding, node, layout, bake)


def _add_uv_modifier(rt, obj, kind):
    """Add ``kind`` as a UV modifier on top of a freshly imported node.

    ``"unwrap"`` is the faithful choice: an Unwrap UVW modifier reads and
    edits map channel 1 in place, so the UVs written by ``_apply_corner_uvs``
    stay exactly as decoded and become visible in the Edit UVWs window.
    ``"uvwmap"`` adds a UVW Map modifier instead, which *replaces* channel 1
    with a procedural projection (box here) — it cannot carry imported
    per-corner UVs, so it is only useful to re-project an asset.
    """
    kind = kind.lower()
    if kind in ("unwrap", "unwrap_uvw"):
        try:
            modifier = rt.Unwrap_UVW()
        except Exception:  # older releases expose it under another name
            modifier = rt.UVWunwrap()
    elif kind in ("uvwmap", "uvw_map"):
        modifier = rt.UVWmap()
        try:
            modifier.maptype = 4  # 4 = Box projection (6 is XYZ to UVW)
        except Exception:
            pass
    else:
        raise ValueError(f"unknown uv modifier: {kind!r}")

    try:
        modifier.mapChannel = 1  # the channel decode_geometry_uv writes
    except Exception:
        pass  # the default channel is already 1

    rt.addModifier(obj, modifier)
    return modifier


def import_model(path, uv_modifier=None):
    """Import a ``.krsm`` + ``.krsgeo`` pair; the orchestration is in :meth:`DccPlugin.import_model`."""
    return _PLUGIN.import_model(path, uv_modifier=uv_modifier)


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene, parents first.

    A node with no model becomes a Dummy for its children. Returns ``{node name: node}``.
    Shared with every other host.
    """
    return _PLUGIN.import_layout(path, models)


def plan_look_for_layout(
    look: Look, layout, models=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Plan one look across a whole ``.krsly``, without importing it first."""
    return _PLUGIN.plan_look_for_layout(look, layout, models, policy)


def plan_look(
    look: Look, node=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Report what applying ``look`` to the selection would assign."""
    return _PLUGIN.plan_look(look, policy, node)


# Canonical channel -> 3ds Max material property candidates. Names differ between
# PhysicalMaterial and StandardMaterial and across releases, so the first property
# that exists and accepts the value wins, and a miss becomes a note.
_MAX_CHANNELS = {
    "color": ("base_color", "baseColor", "diffuse", "diffuseColor"),
    "roughness": ("roughness", "glossiness"),
    "metallic": ("metalness", "metallic"),
    "specular": ("specular", "specular_weight", "specularLevel"),
    "emission": ("emission_color", "emissionColor", "emission"),
    "opacity": ("opacity", "transparency"),
}

_MAX_TEXTURE_PROPS = {
    "color": ("base_color_map", "baseColor_map", "diffuseMap", "diffuse_map"),
    "roughness": ("roughness_map", "glossiness_map"),
    "metallic": ("metalness_map", "metalnessMap"),
    "specular": ("specular_map",),
    "emission": ("emission_map", "emissionMap"),
    "opacity": ("opacity_map", "transparency_map"),
    "normal": ("bump_map", "bumpMap"),
    "bump": ("bump_map", "bumpMap"),
    "displacement": ("displacement_map", "displacementMap"),
}


def _new_material(rt, name):
    """A PhysicalMaterial when this build exposes one, else a StandardMaterial."""
    for factory in ("PhysicalMaterial", "StandardMaterial"):
        maker = getattr(rt, factory, None)
        if maker is None:
            continue
        try:
            material = maker()
            material.name = name
            return material
        except Exception:
            continue
    return None


def _max_color(rt, rgb):
    """An ``(r, g, b)`` triple in 0..1 as a 3ds Max colour value."""
    return rt.color(int(round(rgb[0] * 255)), int(round(rgb[1] * 255)), int(round(rgb[2] * 255)))


def _max_channel_matches(stored, rgb, scalar):
    """Did the property keep what we set? Max stores colours on a 0..255 scale."""
    values = None
    for attrs in (("r", "g", "b"), ("x", "y", "z")):
        if all(hasattr(stored, name) for name in attrs):
            values = [float(getattr(stored, name)) for name in attrs]
            break
    if values is not None and rgb is not None:
        if max(values) > 1.0:
            values = [value / 255.0 for value in values]
        return all(abs(a - b) < 0.02 for a, b in zip(values, rgb))
    if scalar is not None and isinstance(stored, (int, float)) and not isinstance(stored, bool):
        return abs(float(stored) - scalar) < 1e-4
    return False


def _set_max_channel(rt, material, channel, value):
    """Set one canonical channel; True when a property accepted *and kept* the value.

    A property can exist, accept the assignment without complaint and ignore it —
    assigning a Point3 to a colour property does exactly that — so each attempt is
    read back before it counts.
    """
    rgb = as_rgb(value)
    scalar = as_scalar(value)
    for candidate in _MAX_CHANNELS.get(channel, ()):
        try:
            current = getattr(material, candidate)
        except Exception:
            continue
        attempts = []
        if rgb is not None and (hasattr(current, "x") or hasattr(current, "r")):
            attempts = [_max_color(rt, rgb), rt.Point3(rgb[0], rgb[1], rgb[2])]
        elif scalar is not None:
            attempts = [scalar]
        for attempt in attempts:
            try:
                setattr(material, candidate, attempt)
            except Exception:
                continue
            try:
                stored = getattr(material, candidate)
            except Exception:
                continue
            if _max_channel_matches(stored, rgb, scalar):
                return True
    return False


#: OpenPBR material (3ds Max 2027 ``OpenPBR``): canonical channel -> property with a value.
#: Opacity exists only as a map on Max's OpenPBR material, so its scalar has no property here.
_MAX_OPENPBR_CHANNELS = {
    "color": "base_color",
    "roughness": "specular_roughness",
    "metallic": "base_metalness",
    "specular": "specular_weight",
    "emission": "emission_color",
}

#: Canonical channel -> (map property, on property) on the OpenPBR material.
_MAX_OPENPBR_MAPS = {
    "color": ("base_color_map", "base_color_map_on"),
    "roughness": ("specular_roughness_map", "specular_roughness_map_on"),
    "metallic": ("base_metalness_map", "base_metalness_map_on"),
    "specular": ("specular_weight_map", "specular_weight_map_on"),
    "emission": ("emission_color_map", "emission_color_map_on"),
    "opacity": ("geometry_opacity_map", "geometry_opacity_map_on"),
    "normal": ("geometry_normal_map", "geometry_normal_map_on"),
}

#: OpenPBR surface input -> property on the OpenPBR material (capture and unmapped reporting).
_MAX_OPENPBR_PROPS = {
    "base_weight": "base_weight",
    "base_color": "base_color",
    "base_metalness": "base_metalness",
    "base_diffuse_roughness": "base_diffuse_roughness",
    "specular_weight": "specular_weight",
    "specular_color": "specular_color",
    "specular_roughness": "specular_roughness",
    "specular_roughness_anisotropy": "specular_roughness_anisotropy",
    "specular_ior": "specular_ior",
    "transmission_weight": "transmission_weight",
    "transmission_color": "transmission_color",
    "transmission_depth": "transmission_depth",
    "transmission_scatter": "transmission_scatter",
    "transmission_scatter_anisotropy": "transmission_scatter_anisotropy",
    "transmission_dispersion": "transmission_dispersion_scale",
    "subsurface_weight": "subsurface_weight",
    "subsurface_color": "subsurface_color",
    "subsurface_radius": "subsurface_radius",
    "subsurface_radius_scale": "subsurface_radius_scale",
    "subsurface_scatter_anisotropy": "subsurface_scatter_anisotropy",
    "coat_weight": "coat_weight",
    "coat_color": "coat_color",
    "coat_roughness": "coat_roughness",
    "coat_roughness_anisotropy": "coat_roughness_anisotropy",
    "coat_ior": "coat_ior",
    "coat_darkening": "coat_darkening",
    "fuzz_weight": "fuzz_weight",
    "fuzz_color": "fuzz_color",
    "fuzz_roughness": "fuzz_roughness",
    "thin_film_weight": "thin_film_weight",
    "thin_film_thickness": "thin_film_thickness",
    "thin_film_ior": "thin_film_ior",
    "emission_color": "emission_color",
    "emission_luminance": "emission_luminance",
    "geometry_thin_walled": "geometry_thin_walled",
}

#: Where Max's own OpenPBR defaults differ from the OpenPBR spec (probed on 3ds Max 2027).
_MAX_OPENPBR_DEFAULTS = {
    "emission_luminance": 1000.0,
    "subsurface_radius_scale": (0.7947038239123775, 0.5317337335324754, 0.2928541295668658),
}


def _is_light_class(rt, node, class_names):
    """Whether ``node`` is any of the named 3ds Max light classes (missing ones are skipped)."""
    for class_name in class_names:
        candidate = getattr(rt, class_name, None)
        if candidate is None:
            continue
        try:
            if rt.isKindOf(node, candidate):
                return True
        except Exception:
            continue
    return False


def _max_bitmap(rt, path, colorspace):
    """A Bitmaptexture for ``path`` with the channel's gamma, or None when it cannot load."""
    try:
        gamma = 1.0 if colorspace == "raw" else 2.2
        try:
            return rt.Bitmaptexture(filename=path, gamma=gamma)
        except Exception:
            return rt.Bitmaptexture(filename=path)
    except Exception:
        return None


def _set_max_property(rt, material, property_name, value):
    """Set ``material.<property_name>`` and confirm the property kept the value."""
    rgb = as_rgb(value)
    scalar = as_scalar(value)
    try:
        current = getattr(material, property_name)
    except Exception:
        return False
    attempts = []
    if rgb is not None and (hasattr(current, "x") or hasattr(current, "r")):
        attempts = [_max_color(rt, rgb), rt.Point3(rgb[0], rgb[1], rgb[2])]
    elif scalar is not None:
        attempts = [scalar]
    for attempt in attempts:
        try:
            setattr(material, property_name, attempt)
        except Exception:
            continue
        try:
            stored = getattr(material, property_name)
        except Exception:
            continue
        if _max_channel_matches(stored, rgb, scalar):
            return True
    return False


def _is_openpbr_material(rt, material):
    """Whether a 3ds Max material is the OpenPBR material (class ``OpenPBR_Material``)."""
    try:
        return rt.classOf(material) == rt.OpenPBR_Material
    except Exception:
        return "openpbr" in str(rt.classOf(material)).lower()


def _read_openpbr_material(rt, material, notes=None):
    """Read a 3ds Max OpenPBR material through the shared OpenPBR profile."""
    from kur1ous import openpbr as openpbr_profile

    name = str(material.name)
    inputs = {}
    for input_name, property_name in _MAX_OPENPBR_PROPS.items():
        try:
            stored = getattr(material, property_name)
        except Exception:
            continue
        if isinstance(stored, bool):
            inputs[input_name] = stored
            continue
        value = _property_value(stored)
        if value is not None:
            inputs[input_name] = value

    # Max's OpenPBR material enables emission with emission_weight; when it is off the colour is
    # a default and must not become a canonical emission channel.
    try:
        emission_weight = float(getattr(material, "emission_weight"))
    except Exception:
        emission_weight = None
    emission_luminance = inputs.get("emission_luminance")
    emission_on = (
        (emission_weight is None or emission_weight > 0.0)
        and (emission_luminance is None or float(emission_luminance) > 0.0)
    )
    if not emission_on:
        inputs.pop("emission_color", None)
        inputs.pop("emission_luminance", None)
    elif emission_weight is not None and abs(emission_weight - 1.0) > 1e-6:
        # Max's own factor, not an OpenPBR input: report it as unknown rather than lose it.
        inputs["emission_weight"] = emission_weight

    textures = {}
    colorspaces = {}
    for input_name in openpbr_profile.OPENPBR_INPUTS:
        try:
            mapping = getattr(material, f"{input_name}_map")
        except Exception:
            continue
        if not mapping:
            continue
        try:
            enabled = bool(getattr(material, f"{input_name}_map_on"))
        except Exception:
            enabled = True
        if not enabled:
            continue
        path = _map_filename(mapping)
        if path:
            textures[input_name] = path
            if input_name in (
                "geometry_normal",
                "geometry_tangent",
                "geometry_coat_normal",
                "geometry_coat_tangent",
            ):
                colorspaces[input_name] = "raw"

    defaults = dict(openpbr_profile.DEFAULTS)
    defaults.update(_MAX_OPENPBR_DEFAULTS)
    capture = openpbr_profile.from_openpbr(
        inputs,
        textures,
        name=name,
        shader="openpbr",
        colorspaces=colorspaces,
        defaults=defaults,
    )
    if notes is not None:
        notes.extend((name, note) for note in capture.notes)
    return capture.material


def _apply_material_def(rt, slot, definition):
    """Build ``definition`` as a 3ds Max material; returns ``(material, notes)``.

    A ``shader`` hint of ``openpbr`` (or a captured ``OpenPBR_Material`` class name) builds the
    native 3ds Max OpenPBR material when the build exposes one; anything else builds a
    PhysicalMaterial/StandardMaterial as before. The OpenPBR path only writes the canonical
    channels the profile maps and reports every other channel as a note.
    """
    notes = []
    name = definition.name or slot or "kur1ous_material"
    requested = str(getattr(definition, "shader", "") or "").strip()
    openpbr = requested.lower() in {"openpbr", "openpbr_material"}
    material = None
    if openpbr:
        maker = getattr(rt, "OpenPBR", None)
        if maker is None:
            notes.append(
                "OpenPBR shader requested, but this 3ds Max build exposes no OpenPBR material; "
                "using PhysicalMaterial"
            )
            openpbr = False
        else:
            try:
                material = maker()
                material.name = name
            except Exception:
                notes.append(
                    "could not create the 3ds Max OpenPBR material; using PhysicalMaterial"
                )
                material = None
                openpbr = False
    if material is None:
        material = _new_material(rt, name)
    if material is None:
        return None, ["this 3ds Max build exposes no material class"]

    if openpbr:
        for channel, value in definition.values.items():
            property_name = _MAX_OPENPBR_CHANNELS.get(channel)
            if property_name is None:
                if channel == "opacity":
                    notes.append(
                        "OpenPBR material has no geometry_opacity scalar; opacity value not applied"
                    )
                else:
                    notes.append(f"OpenPBR material has no channel for {channel!r}")
                continue
            if not _set_max_property(rt, material, property_name, value):
                notes.append(f"OpenPBR material has no channel for {channel!r}")
                continue
            if channel == "emission":
                _set_max_property(rt, material, "emission_weight", 1.0)
                _set_max_property(rt, material, "emission_luminance", 1.0)
        for channel, path in definition.textures.items():
            entry = _MAX_OPENPBR_MAPS.get(channel)
            if entry is None:
                notes.append(f"OpenPBR material has no channel for {channel!r}")
                continue
            map_property, on_property = entry
            texture = _max_bitmap(rt, path, definition.colorspace(channel))
            if texture is None:
                notes.append(f"could not load a bitmap for {channel!r} from {path!r}")
                continue
            try:
                setattr(material, map_property, texture)
            except Exception:
                notes.append(f"OpenPBR material has no map slot for {channel!r}")
                continue
            try:
                setattr(material, on_property, True)
            except Exception:
                pass
        return material, notes

    for channel, value in definition.values.items():
        if not _set_max_channel(rt, material, channel, value):
            notes.append(f"material has no channel for {channel!r}")

    for channel, path in definition.textures.items():
        texture = _max_bitmap(rt, path, definition.colorspace(channel))
        if texture is None:
            notes.append(f"could not load a bitmap for {channel!r} from {path!r}")
            continue
        if channel == "normal" and getattr(rt, "Normal_Bump", None) is not None:
            try:
                normal_map = rt.Normal_Bump()
                normal_map.normal_map = texture
                texture = normal_map
            except Exception:
                pass
        for candidate in _MAX_TEXTURE_PROPS.get(channel, ()):
            try:
                setattr(material, candidate, texture)
                break
            except Exception:
                continue
        else:
            notes.append(f"material has no map slot for {channel!r}")

    return material, notes


def _assign_material_to_slot(rt, obj, slot, material):
    """Put ``material`` in ``obj``'s ``slot``, replacing that sub-material in place."""
    current = obj.material
    if current is not None:
        try:
            if rt.classOf(current) == rt.MultiMaterial:
                for i in range(1, int(current.numsubs) + 1):
                    try:
                        sub = current.materialList[i]
                    except Exception:
                        break
                    if sub is not None and str(sub.name) == slot:
                        current.materialList[i] = material
                        return True
        except Exception:
            pass
    obj.material = material
    return True


def import_look(
    look: Look,
    resolver=None,
    node=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
) -> LookApplication:
    """Apply ``look`` to ``node`` (or the selection); the orchestration is in :meth:`DccPlugin.import_look`."""
    return _PLUGIN.import_look(look, resolver, selection=node, policy=policy, strict=strict)


def _transpose(matrix):
    """A row-major 4x4 between row-vector and column-vector conventions."""
    return [matrix[column * 4 + row] for row in range(4) for column in range(4)]


@register_plugin
class MaxPlugin(DccPlugin):
    """3ds Max: system units, Z-up, row-vector transforms, world-space snapshots."""

    name = "max"
    up_axis = "Z"
    row_vector = True

    def metres_per_unit(self):
        return _scene_unit_scale(_require_pymxs())

    def selection(self):
        return list(_require_pymxs().selection)

    def iter_meshes(self, selection=None):
        rt = _require_pymxs()
        # A spline or a bone refuses to snapshot. Drop it here rather than failing the whole
        # export, which is what collecting the selection already promises.
        usable = []
        for node in _collect_geometry_nodes(rt, selection):
            try:
                snapshot = rt.snapshotAsMesh(node)
            except Exception:
                continue
            try:
                rt.delete(snapshot)
            except Exception:
                pass
            usable.append(node)
        return usable

    def mesh_name(self, mesh):
        return _node_name(mesh)

    def mesh_geometry(self, mesh):
        """One snapshot answers both questions — the snapshot is the expensive part."""
        rt = _require_pymxs()
        snapshot = rt.snapshotAsMesh(mesh)
        try:
            verts, offsets, indices, corner_uvs = _extract_geometry(rt, snapshot)
            slot_names = _material_slots(rt, mesh)
            face_slots = None
            if slot_names:
                # Max material ids are 1-based and follow the sub-material order, so a face's
                # slot index is its id minus one. A mesh with no material records no mapping
                # at all rather than a meaningless one that would change its content address.
                face_slots = array("i", [
                    max(0, int(rt.getFaceMatID(snapshot, face + 1)) - 1)
                    for face in range(int(rt.getNumFaces(snapshot)))
                ])
            return verts, offsets, indices, corner_uvs, slot_names, face_slots
        finally:
            try:
                rt.delete(snapshot)
            except Exception:
                pass

    def extract_geometry(self, mesh):
        rt = _require_pymxs()
        snapshot = rt.snapshotAsMesh(mesh)
        try:
            return _extract_geometry(rt, snapshot)
        finally:
            try:
                rt.delete(snapshot)
            except Exception:
                pass

    def world_matrix(self, mesh):
        return _world_matrix(mesh)

    def parent_name(self, mesh):
        parent = mesh.parent
        return _node_name(parent) if parent is not None else None


    def look_material(self, slot, definition, **options):
        """Build a 3ds Max material from one definition."""
        rt = _require_pymxs()
        return _apply_material_def(rt, slot, definition)

    def assign_look_materials(self, model, mesh, materials, **options):
        """Replace each named sub-material, then refresh the object."""
        rt = _require_pymxs()
        for slot, material in materials.items():
            _assign_material_to_slot(rt, mesh, slot, material)
        rt.update(mesh)
        return []

    def create_model_mesh(
        self, model, verts_flat, offsets, indices, corner_uvs, face_slots, name=None, **options
    ):
        """Build the host mesh from decoded geometry; see :meth:`DccPlugin.create_model_mesh`."""
        rt = _require_pymxs()
        uv_modifier = options.get("uv_modifier")
        verts = [
            (verts_flat[i], verts_flat[i + 1], verts_flat[i + 2])
            for i in range(0, len(verts_flat), 3)
        ]

        # 3ds Max mesh faces are triangles, so fan-triangulate decoded polygons. The
        # per-face material index is carried along per polygon and repeated across the
        # triangles it fans out into.
        tris = []
        tri_uvs = []
        tri_slots = []
        for p in range(len(offsets) - 1):
            start, end = offsets[p], offsets[p + 1]
            face = indices[start:end]
            for j in range(1, len(face) - 1):
                tris.append((face[0], face[j], face[j + 1]))
                if corner_uvs is not None:
                    tri_uvs.extend((start, start + j, start + j + 1))
                if face_slots is not None:
                    tri_slots.append(int(face_slots[p]))

        # Build a TriMesh value, then convert it into an Editable_Mesh scene node.
        # Size the mesh via its properties rather than constructor keywords, which
        # not every 3ds Max release applies reliably. Assigning the value to a
        # node's `.mesh` property does not stick in 3ds Max 2027, so use convertTo.
        mesh = rt.mesh()
        mesh.numverts = len(verts)
        mesh.numfaces = len(tris)
        for i, (x, y, z) in enumerate(verts):
            rt.setVert(mesh, i + 1, rt.point3(x, y, z))
        for i, (a, b, c) in enumerate(tris):
            rt.setFace(mesh, i + 1, rt.point3(a + 1, b + 1, c + 1))
        # UVs are written after convertTo: a TriMesh *value* cannot be given
        # TVFaces, so the map channel is built on the scene node instead
        # (see _apply_corner_uvs).
        rt.update(mesh)
        obj = rt.convertTo(mesh, rt.Editable_mesh)
        obj.name = name or model.name
        rt.resetTransform(obj)
        rt.resetScale(obj)
        rt.update(obj)

        if corner_uvs is not None:
            _apply_corner_uvs(rt, obj, tris, tri_uvs, corner_uvs)
            rt.update(obj)

        rt.select(obj)

        if verts and int(rt.getNumVerts(obj)) == 0:
            raise RuntimeError("failed to assign decoded mesh to the Editable_Mesh node")

        _assign_materials(rt, obj, model)

        # Per-face materials: Max reads a face's material id as an index into the
        # multi-material's sub-materials, so id = slot + 1. Faces with no recorded
        # mapping keep Max's default id, which addresses the first sub-material.
        if tri_slots and model.material_slots:
            for face, slot in enumerate(tri_slots):
                if 0 <= slot < len(model.material_slots):
                    rt.setFaceMatID(obj, face + 1, slot + 1)
            rt.update(obj)

        if uv_modifier is not None:
            _add_uv_modifier(rt, obj, uv_modifier)

        return obj



    def material_slots(self, mesh):
        # Face slots need the snapshot, so they come from mesh_geometry instead.
        return _material_slots(_require_pymxs(), mesh), None

    def bake_matrix(self, mesh, world, bake_world):
        from kur1ous.dcc._layout import _invert_4x4

        unit = self.metres_per_unit()
        if bake_world:
            # The snapshot is already in world space, so there is nothing to apply.
            return _transform_matrix("Z", unit, _IDENTITY)
        return _transform_matrix("Z", unit, _invert_4x4(world))

    def create_empty(self, name):
        rt = _require_pymxs()
        dummy = rt.Dummy()
        dummy.name = name
        return dummy

    def set_parent(self, child, parent):
        child.parent = parent
        return child

    keys_transform = True

    def _scene_matrix(self, matrix, parent=None):
        """A canonical scene matrix as Max's world Matrix3, composed with the parent's world."""
        from kur1ous.dcc._layout import _matmul_4x4

        rt = _require_pymxs()
        local = _transpose(matrix)
        world = _matmul_4x4(_world_matrix(parent), local) if parent is not None else local
        rows = _transpose(world)
        return rt.Matrix3(
            rt.Point3(rows[0], rows[1], rows[2]),
            rt.Point3(rows[4], rows[5], rows[6]),
            rt.Point3(rows[8], rows[9], rows[10]),
            rt.Point3(rows[12], rows[13], rows[14]),
        )

    def set_local_transform(self, node, matrix, parent=None):
        rt = _require_pymxs()
        # A node's `.transform` in Max is its *world* matrix, so an incoming local transform
        # has to be composed with the parent's world to become one.
        node.transform = self._scene_matrix(matrix, parent)
        if rt.classOf(node) == rt.Editable_mesh:
            # `update` is a geometry refresh, so it only means anything for a mesh — a
            # model-less placement is a Dummy and errors there.
            rt.update(node)

    def iter_cameras(self, selection=None):
        rt = _require_pymxs()
        nodes = list(selection) if selection else self.selection()
        return [node for node in nodes if rt.isKindOf(node, rt.camera)]

    def create_camera(self, camera, name=None):
        from kur1ous.dcc.camera import camera_fov

        rt = _require_pymxs()
        node = rt.Freecamera()
        node.name = name or camera.name or "kur1ous_camera"
        # Max drives field of view rather than focal length — honour the camera's own sensor width.
        node.fov = camera_fov(camera)
        node.nearrange = self.clip_to_scene(camera.near_clip)
        node.farrange = self.clip_to_scene(camera.far_clip)
        if str(camera.kind).lower().startswith("ortho") and rt.isProperty(node, "orthoProjection"):
            node.orthoProjection = True
        flat = self.camera_scene_transform(camera)
        # Max is Z-up, and its transform is a world matrix of four rows with the translation
        # in the last one.
        node.transform = rt.Matrix3(
            rt.Point3(flat[0], flat[1], flat[2]),
            rt.Point3(flat[4], flat[5], flat[6]),
            rt.Point3(flat[8], flat[9], flat[10]),
            rt.Point3(flat[12], flat[13], flat[14]),
        )
        return node

    def read_camera(self, node):
        from kur1ous.camera import Camera
        from kur1ous.dcc.camera import focal_from_fov

        rt = _require_pymxs()
        aperture = _render_aperture_mm(rt)
        ortho = bool(rt.getProperty(node, "orthoProjection")) if rt.isProperty(
            node, "orthoProjection"
        ) else False
        camera = Camera(
            name=str(node.name),
            kind="orthographic" if ortho else "perspective",
            focal_length=focal_from_fov(float(node.fov), aperture),
            sensor_width=aperture,
            near_clip=self.clip_from_scene(node.nearrange),
            far_clip=self.clip_from_scene(node.farrange),
        )
        matrix = node.transform
        camera.transform = self.camera_canonical_transform(
            [
                matrix.row1.x, matrix.row1.y, matrix.row1.z, 0.0,
                matrix.row2.x, matrix.row2.y, matrix.row2.z, 0.0,
                matrix.row3.x, matrix.row3.y, matrix.row3.z, 0.0,
                matrix.row4.x, matrix.row4.y, matrix.row4.z, 1.0,
            ]
        )
        return camera

    def iter_lights(self, selection=None):
        rt = _require_pymxs()
        nodes = list(selection) if selection else self.selection()
        return [node for node in nodes if rt.isKindOf(node, rt.light)]

    def create_light(self, light, name=None):
        rt = _require_pymxs()
        kind = str(light.kind).lower()
        if kind == "spot":
            node = rt.FreeSpot()
        elif kind == "directional":
            node = rt.DirectionalLight()
        elif kind == "area":
            maker = getattr(rt, "Free_Area", None)
            node = maker() if maker is not None else rt.OmniLight()
        elif kind == "dome":
            # Max's own ambient/sky light: 3ds Max calls it Skylight; canonical calls it dome.
            maker = getattr(rt, "Skylight", None)
            node = maker() if maker is not None else rt.OmniLight()
        else:
            node = rt.OmniLight()
        node.name = name or light.name or "kur1ous_light"
        if rt.isProperty(node, "multiplier"):
            node.multiplier = float(light.intensity)
        if rt.isProperty(node, "rgb"):
            node.rgb = rt.color(
                float(light.color[0]) * 255.0,
                float(light.color[1]) * 255.0,
                float(light.color[2]) * 255.0,
            )
        if light.color_map:
            texture = _max_bitmap(rt, light.color_map, "srgb")
            if texture is not None:
                if kind == "dome" and rt.isProperty(node, "sky_color_map"):
                    try:
                        node.sky_color_map = texture
                        if rt.isProperty(node, "sky_color_map_on"):
                            node.sky_color_map_on = True
                    except Exception:
                        pass
                elif rt.isProperty(node, "projectorMap"):
                    try:
                        node.projectorMap = texture
                    except Exception:
                        pass
        if light.color_temperature is not None and rt.isProperty(node, "kelvin"):
            try:
                node.kelvin = float(light.color_temperature)
                if rt.isProperty(node, "useKelvin"):
                    node.useKelvin = True
            except Exception:
                pass
        if kind == "spot" and light.cone_angle is not None:
            hotspot = max(0.0, float(light.cone_angle) - float(light.penumbra_angle or 0.0))
            if rt.isProperty(node, "hotspot"):
                node.hotspot = hotspot
            if rt.isProperty(node, "falloff"):
                node.falloff = float(light.cone_angle)
        if kind == "area":
            # 3ds Max Free_Area/Target_Area call the emitter dimensions width and length.
            for property_name, value in (("width", light.width), ("length", light.height)):
                if value is not None and rt.isProperty(node, property_name):
                    try:
                        setattr(node, property_name, self.clip_to_scene(value))
                    except Exception:
                        pass
        flat = self.light_scene_transform(light)
        node.transform = rt.Matrix3(
            rt.Point3(flat[0], flat[1], flat[2]),
            rt.Point3(flat[4], flat[5], flat[6]),
            rt.Point3(flat[8], flat[9], flat[10]),
            rt.Point3(flat[12], flat[13], flat[14]),
        )
        return node

    def read_light(self, node):
        from kur1ous.light import Light

        rt = _require_pymxs()
        if rt.isKindOf(node, rt.FreeSpot) or rt.isKindOf(node, rt.targetSpot):
            kind = "spot"
        elif rt.isKindOf(node, rt.DirectionalLight) or rt.isKindOf(node, rt.TargetDirectionalLight):
            kind = "directional"
        elif _is_light_class(rt, node, ("Free_Area", "Target_Area")):
            kind = "area"
        elif _is_light_class(rt, node, ("Skylight",)):
            # Max's ambient/sky light is the canonical dome.
            kind = "dome"
        else:
            kind = "point"

        color = (1.0, 1.0, 1.0)
        if rt.isProperty(node, "rgb"):
            rgb = node.rgb
            color = (float(rgb.r) / 255.0, float(rgb.g) / 255.0, float(rgb.b) / 255.0)
        color_map = None
        if kind == "dome":
            if rt.isProperty(node, "sky_color_map"):
                mapping = node.sky_color_map
                enabled = True
                if rt.isProperty(node, "sky_color_map_on"):
                    enabled = bool(node.sky_color_map_on)
                if mapping and enabled:
                    path = _map_filename(mapping)
                    if path:
                        color_map = path
        elif rt.isProperty(node, "projectorMap"):
            mapping = node.projectorMap
            if mapping:
                path = _map_filename(mapping)
                if path:
                    color_map = path
        color_temperature = None
        if rt.isProperty(node, "useKelvin") and rt.isProperty(node, "kelvin"):
            try:
                if bool(node.useKelvin):
                    color_temperature = float(node.kelvin)
            except Exception:
                color_temperature = None
        kwargs = {}
        if kind == "spot" and rt.isProperty(node, "falloff") and rt.isProperty(node, "hotspot"):
            falloff = float(node.falloff)
            hotspot = float(node.hotspot)
            kwargs["cone_angle"] = falloff
            kwargs["penumbra_angle"] = max(0.0, falloff - hotspot)
        elif kind == "area":
            # 3ds Max Free_Area/Target_Area carry the emitter size as width and length.
            if rt.isProperty(node, "width"):
                width = float(node.width)
                if width > 0.0:
                    kwargs["width"] = self.clip_from_scene(width)
            if rt.isProperty(node, "length"):
                height = float(node.length)
                if height > 0.0:
                    kwargs["height"] = self.clip_from_scene(height)

        matrix = node.transform
        return Light(
            name=str(node.name),
            kind=kind,
            intensity=float(node.multiplier) if rt.isProperty(node, "multiplier") else 1.0,
            color=color,
            color_map=color_map,
            color_temperature=color_temperature,
            transform=self.light_canonical_transform(_flat_matrix(matrix)),
            **kwargs,
        )

    def read_materials(self, selection=None, notes=None):
        """Read the scene's materials back out: `(slot, Material)` pairs.

        The reverse of `_apply_material_def`. A 3ds Max material is a flat property set rather
        than a node graph, so a channel is whichever property `_MAX_CHANNELS` finds on this
        material and a texture is whichever `_MAX_TEXTURE_PROPS` name holds a map. `sceneMaterials`
        is the scene's own library, so a material nothing in the scene uses is out of scope by
        definition — unlike Houdini's `/mat` or Blender's data blocks, Max has no separate place
        an unused material would live.
        """
        rt = _require_pymxs()
        from kur1ous.material import Material

        library = getattr(rt, "sceneMaterials", None)
        if library is None:
            library = getattr(rt, "meditMaterials", None)
        if library is None:
            return []

        captured = []
        for material in _readable_materials(rt, library):
            name = str(material.name)
            if _is_openpbr_material(rt, material):
                captured.append((name, _read_openpbr_material(rt, material, notes)))
                continue
            values = {}
            textures = {}
            channels = list(_MAX_CHANNELS) + [
                channel for channel in _MAX_TEXTURE_PROPS if channel not in _MAX_CHANNELS
            ]
            for channel in channels:
                # A map wins, as it does on the other hosts: the map property is the stronger
                # statement about what drives the channel. Normal, bump and displacement are
                # map-only channels, so they are read here alongside the valued ones.
                for prop in _MAX_TEXTURE_PROPS.get(channel, ()):
                    try:
                        mapping = getattr(material, prop)
                    except Exception:
                        continue
                    if not mapping:
                        continue
                    path = _map_filename(mapping)
                    if path:
                        textures[channel] = path
                        break
                if channel in textures:
                    continue
                for prop in _MAX_CHANNELS.get(channel, ()):
                    try:
                        stored = getattr(material, prop)
                    except Exception:
                        continue
                    value = _property_value(stored)
                    if value is not None:
                        values[channel] = value
                        break

            name = str(material.name)
            captured.append(
                (
                    name,
                    Material(
                        name=name,
                        # Max has no named profile to select, so this is informational — and the
                        # hint rule says a host without a matching profile notes it and carries on.
                        shader=str(rt.classOf(material)),
                        values=values,
                        textures=textures,
                    ),
                )
            )
        return captured

    def key_transform(self, node, time, matrix=None, parent=None):
        """Key this bone's transform at a canonical time, by assigning it inside the keying block.

        Probed, after every other form collapsed to the final pose: Max writes a key when a
        property is **assigned** inside `animate on`, and an assignment of the value the node already
        holds is a no-op - so posing first (which `set_local_transform` does) makes the keying block
        do nothing and all keys end up holding the last pose. Assigning a matrix literal in the block
        with nothing set beforehand produced the correct varying curve, which is why `keys_transform`
        exists and the flow hands the matrix here instead of posing first.
        """
        if matrix is None:
            raise ValueError("3ds Max keys the transform itself; the flow must pass the scene matrix")
        rt = _require_pymxs()
        literal = str(self._scene_matrix(matrix, parent))
        previous = rt.selection
        rt.select(node)
        try:
            rt.execute(
                "animate on (at time {} ($.transform = {}))".format(
                    int(round(time * float(rt.frameRate))), literal
                )
            )
        finally:
            if previous is not None:
                rt.select(previous)

    def set_frame_rate(self, fps):
        """Put Max's timeline on the clip's rate.

        `frameRate` is a MAXScript global rather than a property of a node, and on this host the
        global goes through `execute` - the same route the keys take, for the same reason.
        """
        _require_pymxs().execute("frameRate = {}".format(int(round(fps))))

    def set_frame(self, time):
        """Move Max's timeline to a canonical time, at the rate set from the clip."""
        rt = _require_pymxs()
        rt.sliderTime = int(round(time * float(rt.frameRate)))

    def animation_targets(self, selection=None):
        """`{joint name: node}` - in Max a bone is a node, so it animates itself."""
        targets = {}
        for node in self.iter_skeletons(selection):
            read = self.read_skeleton([node], name="probe")
            if read.joints:
                targets[read.joints[0].name] = node
        return targets

    def read_animation(self, selection=None):
        """Read this scene's animation as canonical channels, by stepping the frames.

        `read_skeleton` already reads a bone's canonical transform - converting scene units and
        composing the parent - so a bake is set the time, read the skeleton, and emit its joints.
        That avoids Max's keyframe API entirely, which is where every other integration on this host
        cost the most: the class-name comparisons, the Skin binding and the vertex weight lists were
        each found by probe rather than read off a signature.
        """
        from ._bake import channels_for

        rt = _require_pymxs()
        nodes = list(selection) if selection else self.iter_skeletons()
        fps = float(rt.frameRate)

        # The **keyed extent**, not the scene's range. Max's animation range is 0..100 whatever was
        # keyed, so baking the whole timeline reported a span of 3.33 s for a half-second clip - and
        # the sampled values were read at times that never held the authored keys.
        # `keys` comes back as an MXSWrapper whose items will not convert to a float, and asking it
        # for `.time` raises - so the times are asked for as MAXScript text, the one route the probe
        # confirmed ("0f,5f,10f,"). Empty controllers are skipped: every joint's scale starts empty.
        def key_times(node):
            rt.select(node)
            times = []
            for sub in ("pos", "rotation", "scale"):
                if int(rt.execute("$.{}.controller.keys.count".format(sub))) == 0:
                    continue
                text = rt.execute(
                    '(local s = ""; for i = 1 to $.%s.controller.keys.count do '
                    's += ((getKeyTime $.%s.controller i) as string) + ","; s)' % (sub, sub)
                )
                times.extend(float(piece.rstrip("f")) for piece in text.split(",") if piece)
            return times

        keyed = [time for node in nodes for time in key_times(node)]
        if not keyed:
            return fps, {}
        first, last = int(round(min(keyed))), int(round(max(keyed)))

        channels = {}
        for frame in range(first, last + 1):
            self.set_frame(frame / fps)
            time = frame / fps
            for joint in self.read_skeleton(nodes).joints:
                for channel, value in channels_for(joint.name, list(joint.transform)):
                    channels.setdefault((joint.name, channel), []).append((time, float(value)))
        return fps, channels

    def iter_skeletons(self, selection=None):
        rt = _require_pymxs()
        nodes = list(selection) if selection else self.selection()
        # `rt.classOf` prints as "Bone" but is a `<helper<Bone>>` wrapper, so comparing it to a
        # string is never true - which is how a correct selection matched nothing.
        # Both: create_joint makes a BoneGeometry now, because rt.Bone() binds nothing and a
        # skeleton from here has to be one a Skin accepts. A BoneGeometry is not an rt.Bone, so
        # matching only the latter found nothing after that change.
        return [
            node
            for node in nodes
            if rt.isKindOf(node, rt.Bone) or rt.isKindOf(node, rt.BoneGeometry)
        ]

    def create_joint(self, joint, parent=None, skeleton=None):
        rt = _require_pymxs()
        # Probed: rt.Bone() produces an object that addBone reports success for and binds nothing -
        # getNumberBones stays 0 - so a skeleton created here could never be bound by
        # write_weights. BoneSys.createBone returns a BoneGeometry, which binds first try. The
        # start and end are placeholders: the transform below is what positions the bone.
        node = rt.BoneSys.createBone(rt.Point3(0, 0, 0), rt.Point3(0, 0, 1), rt.Point3(1, 0, 0))
        node.name = joint.name
        if parent is not None:
            node.parent = parent
        # Probed: a bone's `.pos` does not inherit its parent's offset, while setting the world
        # `transform` is honoured both ways. `set_local_transform` already composes a parent for
        # exactly that reason - the path layouts take.
        self.set_local_transform(node, self.rig_scene_transform(joint), parent)
        return node

    def read_skeleton(self, nodes, name=None):
        from kur1ous.dcc._layout import _invert_4x4, _matmul_4x4
        from kur1ous.rig import Joint, Rig

        rt = _require_pymxs()
        joints = []
        for node in self.iter_skeletons(nodes) or list(nodes):
            parent = node.parent
            if parent is not None and not (rt.isKindOf(parent, rt.Bone) or rt.isKindOf(parent, rt.BoneGeometry)):
                parent = None
            world = _flat_matrix(node.transform)
            # Max transforms are row-vector world matrices (W = L * P), so L = W * P^-1.
            local = (
                world
                if parent is None
                else _matmul_4x4(world, _invert_4x4(_flat_matrix(parent.transform)))
            )
            joints.append(
                Joint(
                    name=str(node.name),
                    parent=str(parent.name) if parent is not None else None,
                    transform=self.rig_canonical_transform(local),
                )
            )
        return Rig(name or "rig", joints)

    def _skin_modifier(self, mesh):
        """The Skin modifier bound to this mesh, if there is one.

        `isKindOf` rather than a class-name comparison: `rt.classOf` prints as `Skin` while being a
        wrapper, which is the same trap that made bone selection match nothing.
        """
        rt = _require_pymxs()
        for modifier in mesh.modifiers or []:
            if rt.isKindOf(modifier, rt.Skin):
                return modifier
        return None

    def read_weights(self, mesh, skeleton=None):
        """Read a mesh's skin weights.

        Probed: Max binds through a Skin modifier that lists bones per vertex, so this reads
        `getVertexWeight` for each vertex and bone in turn. The joint names travel, as in every
        other host, and `getBoneName` takes three arguments - the skin, the 1-based bone index, and
        a flag. The vertex and bone arguments are 1-based; the payload is 0-based, so the indices
        are shifted here rather than in the format.
        """
        rt = _require_pymxs()
        modifier = self._skin_modifier(mesh)
        if modifier is None:
            return {"joints": [], "indices": [], "weights": [], "influences": 0}

        influences = int(rt.skinOps.getNumberBones(modifier))
        joints = [
            str(rt.skinOps.getBoneName(modifier, index, True))
            for index in range(1, influences + 1)
        ]
        indices = []
        weights = []
        for vertex in range(1, int(rt.getNumVerts(mesh)) + 1):
            # The vertex's own count, not the modifier's bone count: a vertex can carry fewer
            # entries, and asking for a bone past that raises "Exceeded the vertex weight list
            # count". The payload is rectangular, so the gaps are a zero-weight entry at index 0.
            used = int(rt.skinOps.getVertexWeightCount(modifier, vertex))
            for bone in range(1, influences + 1):
                if bone <= used:
                    bone_id = int(rt.skinOps.getVertexWeightBoneID(modifier, vertex, bone))
                    indices.append(max(bone_id - 1, 0))
                    weights.append(float(rt.skinOps.getVertexWeight(modifier, vertex, bone)))
                else:
                    indices.append(0)
                    weights.append(0.0)
        return {"joints": joints, "indices": indices, "weights": weights, "influences": influences}

    def write_weights(self, mesh, weights, skeleton=None):
        """Apply skin weights to a mesh, binding it if it is not bound yet.

        Probed: a bind needs a **BoneGeometry** - `rt.Bone()` produces an object no Skin accepts,
        and `addBone` returns True for it while binding nothing - and the write is
        `setVertexWeights`, one call per vertex carrying every influence, since each call replaces
        the vertex's whole weight list.
        """
        rt = _require_pymxs()
        joints = list(weights.get("joints") or [])
        influences = int(weights.get("influences") or 0)
        indices = list(weights.get("indices") or [])
        values = list(weights.get("weights") or [])
        if not joints or influences <= 0:
            return mesh

        modifier = self._skin_modifier(mesh)
        if modifier is None:
            bones = []
            for name in joints:
                node = rt.getNodeByName(name)
                if node is None:
                    raise ValueError("cannot bind silently: no object called " + name)
                bones.append(node)
            modifier = rt.Skin()
            rt.addModifier(mesh, modifier)
            modifier = mesh.modifiers[0]
            for bone in bones:
                rt.skinOps.addBone(modifier, bone, 0)

        for vertex in range(1, int(rt.getNumVerts(mesh)) + 1):
            start = (vertex - 1) * influences
            bone_array = rt.Array(*[int(indices[start + slot]) + 1 for slot in range(influences)])
            weight_array = rt.Array(*[float(values[start + slot]) for slot in range(influences)])
            rt.skinOps.setVertexWeights(modifier, vertex, bone_array, weight_array)
        return mesh

    def iter_targets(self, selection=None):
        rt = _require_pymxs()
        return [
            (_node_name(node), _material_slots(rt, node))
            for node in _collect_geometry_nodes(rt, selection)
        ]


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


def import_rig(path):
    """Create every joint a `.krsr` describes — see `DccPlugin.import_rig`."""
    return _PLUGIN.import_rig(path)


def export_rig(path, selection=None, name=None):
    """Write the selected skeleton as a `.krsr` — see `DccPlugin.export_rig`."""
    return _PLUGIN.export_rig(path, selection, name)


def _flat_matrix(matrix):
    """A 3ds Max `Matrix3` as the family's flat row-major 16, translation in the last row."""
    return [
        matrix.row1.x, matrix.row1.y, matrix.row1.z, 0.0,
        matrix.row2.x, matrix.row2.y, matrix.row2.z, 0.0,
        matrix.row3.x, matrix.row3.y, matrix.row3.z, 0.0,
        matrix.row4.x, matrix.row4.y, matrix.row4.z, 1.0,
    ]


#: The plugin the module-level functions delegate to.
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


def _render_aperture_mm(rt):
    """Max's film back: the render aperture width in millimetres.

    A Max camera has no film-back property — the probe enumerated its properties and there is
    none — so the focal/FOV pair is measured against the render aperture, which defaults to
    36 mm and is what Max itself uses.
    """
    try:
        value = float(rt.GetRendApertureWidth())
    except Exception:
        return 36.0
    return value if value > 0.0 else 36.0


def _readable_materials(rt, library):
    """Yield each real material reachable from a scene library, descending MultiMaterials.

    A MultiMaterial is a container whose sub-materials drive the faces; it is not itself a
    surface. Library entries can also repeat a sub-material or nest containers, so names are
    visited once and in a stable order.
    """
    seen = set()

    def visit(material):
        if material is None:
            return
        try:
            is_multi = rt.classOf(material) == rt.MultiMaterial
        except Exception:
            is_multi = False
        if is_multi:
            try:
                count = int(material.numsubs)
            except Exception:
                return
            for index in range(1, count + 1):
                try:
                    sub = material.materialList[index]
                except Exception:
                    break
                yield from visit(sub)
            return
        name = str(material.name)
        if name in seen:
            return
        seen.add(name)
        yield material

    for material in sorted(library, key=lambda item: str(item.name)):
        yield from visit(material)


def _map_filename(mapping):
    """A texture map's file path, wherever this Max build keeps it."""
    for candidate in (mapping, getattr(mapping, "bitmap", None)):
        if not candidate:
            continue
        for attribute in ("filename", "fileName", "file_name"):
            try:
                value = getattr(candidate, attribute)
            except Exception:
                continue
            if value:
                return str(value)
    return ""


def _property_value(stored):
    """A Max property as a canonical channel value, or None when it is neither.

    Max stores colours on a 0..255 scale, so a triple with a component over 1.0 is divided down
    rather than handed over as if it were linear — the same normalisation the write side makes
    when it checks what a property kept.
    """
    for attributes in (("r", "g", "b"), ("x", "y", "z")):
        if all(hasattr(stored, name) for name in attributes):
            components = [float(getattr(stored, name)) for name in attributes]
            if max(components) > 1.0:
                components = [value / 255.0 for value in components]
            return components
    if isinstance(stored, (int, float)) and not isinstance(stored, bool):
        return float(stored)
    return None


_PLUGIN = MaxPlugin()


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


