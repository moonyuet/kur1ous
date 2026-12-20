"""Maya integration.

Importing this module does not require ``maya.cmds`` — the DCC package is only
imported inside the functions that need it. It mirrors the Blender integration:
``export_model`` writes a ``.krsm`` + ``.krsgeo`` pair from the selected mesh,
and ``import_model`` rebuilds a mesh from such a pair.

Maya is Y-up. Its API works in Maya's internal linear unit — the centimetre —
whatever the scene's *display* unit is, while canonical ``.krs*`` space is
right-handed, Y-up, meters; geometry is therefore converted with a fixed 0.01
factor on both paths (see :data:`_INTERNAL_METERS_PER_UNIT`).

Selection is walked **recursively** on export: selecting a group, an empty
transform used as a locator, or a set (``objectSet``, display layer, render
layer) exports every mesh underneath it, one ``.krsm`` per mesh.
"""

from __future__ import annotations

import math
import os
import sys
from array import array

# Allow this file to be used as a standalone Maya script: expose the sibling
# package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._plugin import DccPlugin, register as register_plugin
from kur1ous.dcc._look import COLOR_CHANNELS, DEFAULT_POLICY, LookApplication, as_rgb, as_scalar
from kur1ous.look import Look

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = "meters"

# Meters per Maya linear unit. Maya defaults to centimeters.
# Maya's API always works in Maya's internal linear unit — the centimetre —
# regardless of the scene's display unit: ``MFnMesh.getPoints`` and
# ``MDagPath.inclusiveMatrix`` both return centimetres. Geometry conversion must
# therefore use *this* constant and never :func:`_scene_unit_scale`, which
# describes the display unit only. Pairing the display unit with API values
# makes a metre scene export 100x too large and a millimetre scene 10x too small.
_INTERNAL_METERS_PER_UNIT = 0.01

# Node types that hold *other* nodes instead of geometry. Selecting one only
# makes sense if its members are walked recursively.
_SET_TYPES = ("objectSet", "shadingEngine", "displayLayer", "renderLayer")

# Tolerance (in UV space) used when welding coincident UVs on import.
_UV_WELD_TOLERANCE = 1e-6


def quaternion_from_euler(x, y, z):
    """An XYZ euler rotation in radians as `(w, x, y, z)` - Maya's default rotation order."""
    cx, sx = math.cos(x / 2.0), math.sin(x / 2.0)
    cy, sy = math.cos(y / 2.0), math.sin(y / 2.0)
    cz, sz = math.cos(z / 2.0), math.sin(z / 2.0)
    return (
        cx * cy * cz + sx * sy * sz,
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
    )


def _require_cmds():
    try:
        from maya import cmds  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Maya
        raise RuntimeError("maya.cmds is only available inside Maya") from exc
    return cmds


def _require_api():
    try:
        from maya.api import OpenMaya as api  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Maya
        raise RuntimeError("maya.api.OpenMaya is only available inside Maya") from exc
    return api


def _node_name(name) -> str:
    """Strip any component suffix: ``|group|pCubeShape1.f[0:5]`` -> the node."""
    return str(name).split(".")[0]


def _object_type_name(cmds, name) -> str:
    """``cmds.objectType`` that reports "unknown" instead of raising."""
    try:
        return str(cmds.objectType(name))
    except Exception:
        return "unknown"


def _is_intermediate(cmds, shape_path) -> bool:
    """True for construction-history shapes, which must never be exported."""
    try:
        return bool(cmds.getAttr(shape_path + ".intermediateObject"))
    except Exception:
        return False


def _set_members(cmds, name):
    """Return the members of a set, display layer or render layer."""
    node_type = _object_type_name(cmds, name)
    try:
        if node_type == "displayLayer":
            members = cmds.editDisplayLayerMembers(name, query=True)
        elif node_type == "renderLayer":
            members = cmds.editRenderLayerMembers(name, query=True)
        else:
            members = cmds.sets(name, query=True)
    except Exception:
        return []
    return [str(member) for member in (members or [])]


def _descendant_meshes(cmds, name):
    """Return the mesh shapes below ``name``, intermediates excluded."""
    try:
        found = cmds.listRelatives(
            name,
            allDescendents=True,
            fullPath=True,
            type="mesh",
            noIntermediate=True,
        )
    except Exception:
        found = []
    return [str(shape) for shape in (found or [])]


def _collect_mesh_paths(cmds, selection=None):
    """Return every mesh shape reachable from ``selection``, in DAG order.

    Selection entries are walked recursively so that picking a group node, a
    locator-style empty transform, or a set exports the meshes *inside* it
    instead of failing with "has no mesh shape". Sets may contain other sets and
    transforms, so the walk tracks what it has visited and cannot loop.
    """
    if selection is None:
        selection = cmds.ls(selection=True, long=True) or []
    selection = [entry for entry in (selection or []) if entry]
    if not selection:
        raise ValueError("select a mesh, group, locator or set first (or pass mesh=...)")

    ordered = []
    seen = set()
    visited = set()

    def add(shape_path):
        # Normalise to a full DAG path before de-duplicating: the same shape
        # reached through a group (long names) and through a set (which often
        # stores short names) must export once, not twice.
        try:
            resolved = cmds.ls(shape_path, long=True) or []
        except Exception:
            resolved = []
        canonical = str(resolved[0]) if resolved else shape_path
        if canonical not in seen and not _is_intermediate(cmds, canonical):
            seen.add(canonical)
            ordered.append(canonical)

    def visit(name):
        name = _node_name(name)
        if not name or name in visited:
            return
        visited.add(name)

        node_type = _object_type_name(cmds, name)
        if node_type == "mesh":
            add(name)
            return
        if node_type in _SET_TYPES:
            for member in _set_members(cmds, name):
                visit(member)
            return
        # Any other DAG node — transform, group, joint, locator — contributes
        # everything below it. A shape with no mesh descendants contributes
        # nothing, which is the honest answer for a bare locator.
        for shape_path in _descendant_meshes(cmds, name):
            add(shape_path)

    for entry in selection:
        visit(entry)

    if not ordered:
        described = ", ".join(
            f"{entry!r} ({_object_type_name(cmds, _node_name(entry))})"
            for entry in selection[:5]
        )
        raise ValueError(f"no meshes found under the selection: {described}")
    return ordered


def _mesh_handles(api, mesh_paths):
    """Return ``(path, MDagPath, MFnMesh)`` for each mesh path."""
    handles = []
    for mesh_path in mesh_paths:
        selector = api.MSelectionList()
        selector.add(mesh_path)
        dag = selector.getDagPath(0)
        handles.append((mesh_path, dag, api.MFnMesh(dag)))
    return handles


def _world_matrix(dag):
    """Flat, row-major 4x4 world matrix of the mesh in column-vector form.

    Maya stores transforms in row-vector convention (translation in the bottom
    row); the Rust core expects column-vector convention (translation in the
    4th column), so this returns the transpose.
    """
    matrix = dag.inclusiveMatrix()
    m = [matrix[k] for k in range(16)]  # flat, row-major: m00, m01, ..., m33
    # Transpose to column-vector convention (translation in the 4th column).
    return [
        m[0], m[4], m[8], m[12],
        m[1], m[5], m[9], m[13],
        m[2], m[6], m[10], m[14],
        m[3], m[7], m[11], m[15],
    ]


def _extract_geometry(api, fn_mesh):
    """Pull positions, topology and assigned face-vertex UVs via the API."""
    points = fn_mesh.getPoints(api.MSpace.kObject)

    verts = array("f")
    for point in points:
        verts.extend((point.x, point.y, point.z))

    offsets = array("i", [0])
    indices = array("i")
    total = 0
    for i in range(fn_mesh.numPolygons):
        count = fn_mesh.polygonVertexCount(i)
        total += count
        offsets.append(total)
        poly_verts = fn_mesh.getPolygonVertices(i)
        for j in range(count):
            indices.append(int(poly_verts[j]))
    corner_uvs = None
    if fn_mesh.numUVSets:
        u_values, v_values = fn_mesh.getUVs()
        uv_counts, uv_ids = fn_mesh.getAssignedUVs()
        if sum(uv_counts) == len(indices):
            corner_uvs = array("f")
            for uv_id in uv_ids:
                corner_uvs.extend((u_values[uv_id], v_values[uv_id]))
    return verts, offsets, indices, corner_uvs


def _weld_uv_corners(indices, corner_uvs, tolerance=_UV_WELD_TOLERANCE):
    """Collapse per-corner UVs into shared UV indices.

    Giving every polygon corner its own UV index (what the importer used to do)
    leaves coincident UVs un-welded: the UV editor then shows one shell per
    face instead of one sewn pack. Welding on ``(mesh vertex, u, v)`` re-sews
    corners that share a vertex *and* the same UV value, while genuine UV seams
    — same vertex, different UV — stay split.

    Returns ``(u_values, v_values, uv_indices)``, where ``uv_indices`` is in
    polygon-corner order and aligns with ``indices``.
    """
    if corner_uvs is None:
        return None, None, None

    scale = 1.0 / tolerance
    lookup = {}
    u_values = []
    v_values = []
    uv_indices = []
    for corner, vertex in enumerate(indices):
        u = corner_uvs[2 * corner]
        v = corner_uvs[2 * corner + 1]
        key = (int(vertex), round(u * scale), round(v * scale))
        uv_id = lookup.get(key)
        if uv_id is None:
            uv_id = len(u_values)
            lookup[key] = uv_id
            u_values.append(u)
            v_values.append(v)
        uv_indices.append(uv_id)
    return u_values, v_values, uv_indices


def _short_name(path: str) -> str:
    """Strip the leading ``|`` DAG path down to the node name."""
    return path.rsplit("|", 1)[-1]


def _mesh_material_map(cmds, api, fn_mesh):
    """Return ``(material_names, face_slots)`` for one mesh.

    Both come from a single pass over ``getConnectedShaders``, which is the only
    reliable source: ``listConnections`` also reports shading groups the shape is
    still wired to but that own no faces (Maya keeps the shape attached to the
    default ``initialShadingGroup`` after every face is reassigned), and a slot list
    containing a phantom material would not match the exported faces.

    A slot is a *material* — the shader driving the group — because that is what
    Blender and 3ds Max record too. ``face_slots`` is one slot index per polygon, or
    ``None`` when the mesh has no materials at all.
    """
    try:
        shaders, assignments = fn_mesh.getConnectedShaders(0)
    except Exception:
        return [], None

    used = {int(assignment) for assignment in assignments}
    names = []
    index_of_position = {}
    for position, shader in enumerate(shaders):
        if position not in used:
            continue  # connected but owns no faces: not a slot
        try:
            engine = api.MFnDependencyNode(shader).name()
        except Exception:  # pragma: no cover - unreadable shader node
            continue
        connected = cmds.listConnections(engine + ".surfaceShader") or []
        if connected:
            name = connected[0]
        else:
            # A group with no shader still names its slot, minus Maya's convention.
            name = engine[:-3] if engine.endswith("_SG") else engine
        if name not in names:
            names.append(name)
        index_of_position[position] = names.index(name)

    if not names:
        return [], None

    polygon_count = int(fn_mesh.numPolygons)
    face_slots = [0] * polygon_count
    for face, assignment in enumerate(assignments):
        if 0 <= face < polygon_count:
            face_slots[face] = index_of_position.get(int(assignment), 0)
    return names, face_slots


def _layout_name(node) -> str:
    """A layout node name from a Maya node: its last DAG segment, namespaces kept."""
    return str(node).rsplit("|", 1)[-1]


def export_model(path, encoding="ascii", mesh=None, layout=None, bake=None):
    """Export the selected mesh(es) as ``.krsm`` model(s).

    The selection is walked recursively, so a group, an empty transform or a set exports
    every mesh underneath it. One mesh writes exactly ``path``; several write
    ``<stem>_<mesh>.krsm`` beside it.

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out and
    leaves the placement in the layout instead of baking it into the geometry;
    ``bake="world"`` keeps the world placement (the default with no layout). Returns one
    :class:`~kur1ous.model.Model` per mesh, in DAG order.

    The work itself is shared — see :class:`kur1ous.dcc._plugin.DccPlugin`.
    """
    return _PLUGIN.export_model(path, encoding, mesh, layout, bake)


def import_model(path):
    """Import a ``.krsm`` + ``.krsgeo`` pair; the orchestration is in :meth:`DccPlugin.import_model`."""
    return _PLUGIN.import_model(path)


def _face_components(shape, faces):
    """Compact Maya face component strings, e.g. ``shape.f[0:3]``."""
    out = []
    start = previous = None
    for face in sorted(faces):
        if start is None:
            start = previous = face
        elif face == previous + 1:
            previous = face
        else:
            out.append(_face_range(shape, start, previous))
            start = previous = face
    if start is not None:
        out.append(_face_range(shape, start, previous))
    return out


def _face_range(shape, start, end):
    return f"{shape}.f[{start}]" if start == end else f"{shape}.f[{start}:{end}]"


def _ensure_shading_group(cmds, slot):
    """Return the shading group for ``slot`` — ``<slot>_SG`` — creating it if absent.

    The group is Maya's own convention for a material; the *slot name* is the
    material, which is what an export records and what Blender and 3ds Max record
    too.
    """
    name = slot or "kur1ous_material"
    engine_name = f"{name}_SG"
    existing = cmds.ls(engine_name, type="shadingEngine") or []
    if existing:
        return existing[0]
    return cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=engine_name)


def _ensure_material(cmds, slot):
    """Return ``(shading group, shader)`` for ``slot``, creating what is missing.

    An existing shader of that name is reused, so importing the same model twice (or
    round-tripping it) does not multiply materials and the recorded slot name stays
    stable.
    """
    name = slot or "kur1ous_material"

    shader = None
    for candidate in cmds.ls(name) or []:
        try:
            if cmds.attributeQuery("outColor", node=candidate, exists=True):
                shader = candidate
                break
        except Exception:  # pragma: no cover - unreadable node
            continue
    if shader is None:
        shader = cmds.shadingNode("standardSurface", asShader=True, name=name)

    engine = _ensure_shading_group(cmds, name)
    cmds.connectAttr(f"{shader}.outColor", f"{engine}.surfaceShader", force=True)
    return engine, shader


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene, parents first.

    A node with no model becomes an empty group for its children. Returns
    ``{node name: transform}``. Shared with every other host — see
    :class:`kur1ous.dcc._plugin.DccPlugin`.
    """
    return _PLUGIN.import_layout(path, models)


def plan_look_for_layout(
    look: Look, layout, models=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Plan one look across a whole ``.krsly``, without importing it first.

    Each placement that references a model is its own target, keyed by node name, so one
    look fans across a set. Shared by every host (``kur1ous.dcc._layout``).
    """
    return _PLUGIN.plan_look_for_layout(look, layout, models, policy)


def plan_look(look: Look, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to the current selection would assign.

    Reads the material slots of every selected mesh — the same slots an export records — so
    a look that does not fit the scene is visible before anything is created in it.
    """
    return _PLUGIN.plan_look(look, policy)


# Shader presets a resolver may name, and the attribute each canonical channel maps
# to on them. A preset that lacks an attribute simply reports the channel as a note.
_MAYA_SHADERS = {
    "": "standardSurface",
    "standard_surface": "standardSurface",
    "standardSurface": "standardSurface",
    "openpbr": "openPBRSurface",
    "openPBRSurface": "openPBRSurface",
    "lambert": "lambert",
    "blinn": "blinn",
    "phong": "phong",
}

_MAYA_CHANNELS = {
    "color": "baseColor",
    "roughness": "specularRoughness",
    "metallic": "metalness",
    "specular": "specular",
    "emission": "emissionColor",
    "opacity": "opacity",
}

#: OpenPBR surface (Maya 2027 ``openPBRSurface``): canonical channel -> Maya attribute.
_MAYA_OPENPBR_CHANNELS = {
    "color": "baseColor",
    "roughness": "specularRoughness",
    "metallic": "baseMetalness",
    "specular": "specularWeight",
    "emission": "emissionColor",
    "opacity": "geometryOpacity",
}

#: OpenPBR surface input -> Maya attribute on ``openPBRSurface`` (capture, and unmapped notes).
_MAYA_OPENPBR_INPUTS = {
    "base_weight": "baseWeight",
    "base_color": "baseColor",
    "base_metalness": "baseMetalness",
    "base_diffuse_roughness": "baseDiffuseRoughness",
    "specular_weight": "specularWeight",
    "specular_color": "specularColor",
    "specular_roughness": "specularRoughness",
    "specular_roughness_anisotropy": "specularRoughnessAnisotropy",
    "specular_ior": "specularIOR",
    "transmission_weight": "transmissionWeight",
    "transmission_color": "transmissionColor",
    "transmission_depth": "transmissionDepth",
    "transmission_scatter": "transmissionScatter",
    "transmission_scatter_anisotropy": "transmissionScatterAnisotropy",
    "transmission_dispersion": "transmissionDispersionScale",
    "subsurface_weight": "subsurfaceWeight",
    "subsurface_color": "subsurfaceColor",
    "subsurface_radius": "subsurfaceRadius",
    "subsurface_radius_scale": "subsurfaceRadiusScale",
    "subsurface_scatter_anisotropy": "subsurfaceScatterAnisotropy",
    "coat_weight": "coatWeight",
    "coat_color": "coatColor",
    "coat_roughness": "coatRoughness",
    "coat_roughness_anisotropy": "coatRoughnessAnisotropy",
    "coat_ior": "coatIOR",
    "coat_darkening": "coatDarkening",
    "fuzz_weight": "fuzzWeight",
    "fuzz_color": "fuzzColor",
    "fuzz_roughness": "fuzzRoughness",
    "thin_film_weight": "thinFilmWeight",
    "thin_film_thickness": "thinFilmThickness",
    "thin_film_ior": "thinFilmIOR",
    "emission_color": "emissionColor",
    "emission_luminance": "emissionLuminance",
    "geometry_opacity": "geometryOpacity",
    "geometry_thin_walled": "geometryThinWalled",
    "geometry_coat_normal": "geometryCoatNormal",
    "geometry_coat_tangent": "geometryCoatTangent",
}


def _set_channel(cmds, node, attribute, value):
    """Set ``node.attribute`` from a canonical channel value; False when it cannot.

    Driven by the attribute's own type: a colour attribute takes an RGB triple (a
    plain number becomes grey), a scalar attribute takes a float. A channel a texture
    already drives is disconnected first, so applying a look twice replaces that
    texture instead of failing on a connected attribute.
    """
    if not cmds.attributeQuery(attribute, node=node, exists=True):
        return False
    try:
        kind = cmds.getAttr(f"{node}.{attribute}", type=True)
    except Exception:  # pragma: no cover - unreadable attribute
        return False

    if kind.endswith("3"):  # double3, float3, ...: a colour or vector attribute
        rgb = as_rgb(value)
        if rgb is None:
            return False
        # No `type` hint: Maya infers the compound type from the attribute, and
        # naming it wrongly (double3 on standardSurface's float3 baseColor) is
        # rejected outright.
        arguments = (rgb[0], rgb[1], rgb[2])
    else:
        scalar = as_scalar(value)
        if scalar is None:
            return False
        arguments = (scalar,)

    plug = f"{node}.{attribute}"
    try:
        cmds.setAttr(plug, *arguments)
        return True
    except RuntimeError:
        pass

    for source in cmds.listConnections(plug, source=True, destination=False, plugs=True) or []:
        try:
            cmds.disconnectAttr(source, plug)
        except RuntimeError:  # pragma: no cover - already gone
            pass
    try:
        cmds.setAttr(plug, *arguments)
        return True
    except RuntimeError:
        return False


def _set_maya_colorspace(cmds, file_node, colorspace):
    """Apply canonical `'srgb'` or `'raw'` colour space to a Maya file node safely."""
    if not cmds.attributeQuery("colorSpace", node=file_node, exists=True):
        return
    wanted = "Raw" if str(colorspace).lower() in {"raw", "non-color", "linear"} else "sRGB"
    for candidate in (wanted, "Raw" if wanted == "Raw" else "Utility - sRGB - Texture"):
        try:
            cmds.setAttr(f"{file_node}.colorSpace", candidate, type="string")
            return
        except RuntimeError:
            continue


def _maya_displacement_texture(cmds, engine):
    """The file texture wired into a shading group's displacement shader, if any."""
    try:
        if not cmds.attributeQuery("displacementShader", node=engine, exists=True):
            return None
        for node in (
            cmds.listConnections(f"{engine}.displacementShader", source=True, destination=False)
            or []
        ):
            if cmds.nodeType(node) == "file":
                path = cmds.getAttr(node + ".fileTextureName")
                if path:
                    return str(path)
            if cmds.nodeType(node) == "displacementShader":
                for source in (
                    cmds.listConnections(f"{node}.displacement", source=True, destination=False)
                    or []
                ):
                    if cmds.nodeType(source) == "file":
                        path = cmds.getAttr(source + ".fileTextureName")
                        if path:
                            return str(path)
    except Exception:
        return None
    return None


def _read_openpbr_shader(cmds, shader, notes=None):
    """Read a Maya ``openPBRSurface`` into a canonical Material through the OpenPBR profile.

    Every OpenPBR input the node exposes is read; the profile maps the supported ones to
    canonical channels and reports the rest (coat, transmission, subsurface, fuzz, thin film,
    the factors) explicitly into ``notes``. The normal map is the one texture that comes in
    through ``normalCamera`` — a ``bump2d`` in normal mode — like every Maya shader.
    """
    from kur1ous import openpbr as openpbr_profile

    inputs = {}
    textures = {}
    colorspaces = {}
    for input_name, attribute in _MAYA_OPENPBR_INPUTS.items():
        if not cmds.attributeQuery(attribute, node=shader, exists=True):
            continue
        sources = (
            cmds.listConnections(f"{shader}.{attribute}", source=True, destination=False) or []
        )
        file_node = next((node for node in sources if cmds.nodeType(node) == "file"), None)
        if file_node is not None:
            path = cmds.getAttr(file_node + ".fileTextureName")
            if path:
                textures[input_name] = str(path)
                if cmds.attributeQuery("colorSpace", node=file_node, exists=True):
                    cs = str(cmds.getAttr(f"{file_node}.colorSpace") or "").lower()
                    if "raw" in cs:
                        colorspaces[input_name] = "raw"
                    elif "srgb" in cs:
                        colorspaces[input_name] = "srgb"
            continue
        try:
            raw = cmds.getAttr(f"{shader}.{attribute}")
        except Exception:  # pragma: no cover - unreadable attribute
            continue
        if isinstance(raw, bool):
            inputs[input_name] = raw
        elif isinstance(raw, list):
            inputs[input_name] = [float(component) for component in raw[0]]
        else:
            inputs[input_name] = float(raw)

    extra_notes = []
    if cmds.attributeQuery("normalCamera", node=shader, exists=True):
        for bump_node in cmds.listConnections(f"{shader}.normalCamera", source=True) or []:
            if cmds.nodeType(bump_node) != "bump2d":
                continue
            interp = int(cmds.getAttr(f"{bump_node}.bumpInterp"))
            for fnode in cmds.listConnections(f"{bump_node}.bumpValue", source=True) or []:
                if cmds.nodeType(fnode) != "file":
                    continue
                path = cmds.getAttr(f"{fnode}.fileTextureName")
                if path and interp == 1:
                    textures["geometry_normal"] = str(path)
                    colorspaces["geometry_normal"] = "raw"
                elif path:
                    extra_notes.append(
                        "openPBRSurface bump (height) texture is not an OpenPBR input; not carried"
                    )
                break
            break

    name = _layout_name(shader)
    capture = openpbr_profile.from_openpbr(
        inputs,
        textures,
        name=name,
        shader=openpbr_profile.SHADER_HINT,
        colorspaces=colorspaces,
    )
    if notes is not None:
        notes.extend((name, note) for note in list(capture.notes) + extra_notes)
    return capture.material


def _apply_material_def(cmds, slot, definition, reuse=True):
    """Build ``definition`` as the material for ``slot``.

    With ``reuse``, an existing shader of the requested type is kept, and one of another type is
    moved aside — renamed, never deleted — so the new shader can take the slot's name, which is
    what an export records. With ``reuse=False`` the existing shader is moved aside whatever its
    type, so a look builds *beside* the artist's material rather than over it — what Houdini's
    ``reuse_existing`` means, and the last host where that choice was missing. Returns
    ``(shader, notes)``: the shader now driving the slot, and the canonical channels it has no
    attribute for.
    """
    requested = definition.shader.strip()
    shader_type = _MAYA_SHADERS.get(requested, requested or "standardSurface")
    base = definition.name or slot or "kur1ous_material"

    engine, current = _ensure_material(cmds, slot)
    if current is not None and (not reuse or cmds.nodeType(current) != shader_type):
        cmds.rename(current, f"{base}_replaced")
        current = None
    shader = current if current is not None else cmds.shadingNode(
        shader_type, asShader=True, name=base
    )

    notes = []
    openpbr = shader_type == "openPBRSurface"
    channels = _MAYA_OPENPBR_CHANNELS if openpbr else _MAYA_CHANNELS
    skipped: set = set()
    if openpbr:
        from kur1ous import openpbr as openpbr_profile

        surface = openpbr_profile.to_openpbr(definition)
        skipped = set(surface.unmapped)
        notes.extend(
            f"{shader_type} (OpenPBR) has no channel for {channel!r}"
            for channel in surface.unmapped
        )
    for channel, value in definition.values.items():
        if channel in skipped:
            continue
        attribute = channels.get(channel)
        if attribute is None or not _set_channel(cmds, shader, attribute, value):
            notes.append(f"{shader_type} has no channel for {channel!r}")
            continue
        if (
            openpbr
            and channel == "emission"
            and cmds.attributeQuery("emissionLuminance", node=shader, exists=True)
        ):
            cmds.setAttr(f"{shader}.emissionLuminance", 1.0)

    cmds.connectAttr(f"{shader}.outColor", f"{engine}.surfaceShader", force=True)

    for channel, path in definition.textures.items():
        if channel in skipped:
            continue
        if channel in ({"normal"} if openpbr else {"normal", "bump"}):
            if not cmds.attributeQuery("normalCamera", node=shader, exists=True):
                notes.append(f"{shader_type} has no channel for {channel!r}")
                continue
            file_node = cmds.shadingNode("file", asTexture=True, name=f"{base}_{channel}_tex")
            cmds.setAttr(f"{file_node}.fileTextureName", path, type="string")
            _set_maya_colorspace(cmds, file_node, definition.colorspace(channel))
            bump_node = cmds.shadingNode("bump2d", asUtility=True, name=f"{base}_{channel}_bump")
            cmds.setAttr(f"{bump_node}.bumpInterp", 1 if channel == "normal" else 0)
            cmds.connectAttr(f"{file_node}.outAlpha", f"{bump_node}.bumpValue", force=True)
            cmds.connectAttr(f"{bump_node}.outNormal", f"{shader}.normalCamera", force=True)
            continue
        if channel == "displacement":
            file_node = cmds.shadingNode("file", asTexture=True, name=f"{base}_{channel}_tex")
            cmds.setAttr(f"{file_node}.fileTextureName", path, type="string")
            _set_maya_colorspace(cmds, file_node, definition.colorspace(channel))
            disp_node = cmds.shadingNode(
                "displacementShader", asShader=True, name=f"{base}_disp"
            )
            cmds.connectAttr(f"{file_node}.outAlpha", f"{disp_node}.displacement", force=True)
            cmds.connectAttr(
                f"{disp_node}.displacement", f"{engine}.displacementShader", force=True
            )
            continue
        attribute = _MAYA_CHANNELS.get(channel)
        if attribute is None or not cmds.attributeQuery(attribute, node=shader, exists=True):
            notes.append(f"{shader_type} has no channel for {channel!r}")
            continue
        file_node = cmds.shadingNode("file", asTexture=True, name=f"{base}_{channel}_tex")
        cmds.setAttr(f"{file_node}.fileTextureName", path, type="string")
        _set_maya_colorspace(cmds, file_node, definition.colorspace(channel))
        # A colour or compound float3 channel (including opacity on standardSurface) takes
        # the texture's colour; a scalar channel takes its alpha.
        attr_type = cmds.getAttr(f"{shader}.{attribute}", type=True)
        source = "outColor" if channel in COLOR_CHANNELS or attr_type in ("float3", "double3") else "outAlpha"
        cmds.connectAttr(f"{file_node}.{source}", f"{shader}.{attribute}", force=True)

    return shader, notes


def import_look(
    look: Look,
    resolver=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
    reuse_existing: bool = True,
) -> LookApplication:
    """Apply ``look`` to the selected meshes; the orchestration is in :meth:`DccPlugin.import_look`."""
    return _PLUGIN.import_look(
        look, resolver, policy=policy, strict=strict, reuse_existing=reuse_existing
    )


@register_plugin
class MayaPlugin(DccPlugin):
    """Maya: centimetres, Y-up, row-vector transforms, a selection-based API.

    The mesh descriptor this plugin passes around is the ``(mesh_path, dag, fn_mesh)``
    triple :func:`_mesh_handles` already yields, so one walk serves geometry, transform and
    materials instead of three.
    """

    name = "maya"
    up_axis = "Y"
    row_vector = True

    def metres_per_unit(self):
        return _INTERNAL_METERS_PER_UNIT

    def selection(self):
        return _require_cmds().ls(selection=True) or []

    def iter_meshes(self, selection=None):
        api = _require_api()
        return list(_mesh_handles(api, _collect_mesh_paths(_require_cmds(), selection)))

    def mesh_name(self, mesh):
        return _short_name(mesh[0])

    def node_name(self, mesh):
        """The transform, not the shape: a layout places objects, not their geometry."""
        transform = (_require_cmds().listRelatives(mesh[0], parent=True) or [None])[0]
        return _layout_name(transform) if transform else _short_name(mesh[0])

    def extract_geometry(self, mesh):
        return _extract_geometry(_require_api(), mesh[2])

    def world_matrix(self, mesh):
        return _world_matrix(mesh[1])

    def parent_name(self, mesh):
        cmds = _require_cmds()
        transform = (cmds.listRelatives(mesh[0], parent=True) or [None])[0]
        if not transform:
            return None
        above = cmds.listRelatives(transform, parent=True)
        return _layout_name(above[0]) if above else None


    def look_scope(self, selection=None):
        """Restore the caller's selection: building shaders moves it."""
        from contextlib import contextmanager

        cmds = _require_cmds()

        @contextmanager
        def scope():
            previous = cmds.ls(selection=True, long=True) or []
            try:
                yield
            finally:
                remaining = [node for node in previous if cmds.objExists(node)]
                if remaining:
                    cmds.select(remaining, replace=True)

        return scope()

    def look_material(self, slot, definition, **options):
        """Build a shader and connect it to the slot's shading engine."""
        cmds = _require_cmds()
        return _apply_material_def(cmds, slot, definition, options.get("reuse_existing", True))

    def create_model_mesh(
        self, model, verts_flat, offsets, indices, corner_uvs, face_slots, name=None, **options
    ):
        """Build the mesh, its shading engines and its per-face assignment; select the transform."""
        cmds = _require_cmds()
        api = _require_api()

        points = api.MPointArray()
        for i in range(0, len(verts_flat), 3):
            points.append(api.MPoint(verts_flat[i], verts_flat[i + 1], verts_flat[i + 2]))

        counts = api.MIntArray()
        for i in range(len(offsets) - 1):
            counts.append(offsets[i + 1] - offsets[i])

        connects = api.MIntArray()
        for index in indices:
            connects.append(index)

        fn_mesh = api.MFnMesh()
        fn_mesh.create(points, counts, connects)
        if corner_uvs is not None:
            u_values, v_values, uv_indices = _weld_uv_corners(indices, corner_uvs)
            fn_mesh.setUVs(array("f", u_values), array("f", v_values))
            fn_mesh.assignUVs(counts, array("i", uv_indices))

        shape_path = fn_mesh.name()
        transform = cmds.listRelatives(shape_path, parent=True, fullPath=True)[0]
        transform = cmds.rename(transform, name or model.name)

        engines = [_ensure_material(cmds, slot)[0] for slot in model.material_slots]
        shapes = cmds.listRelatives(transform, shapes=True, fullPath=True) or []
        if engines and shapes:
            shape = shapes[0]
            groups = {}
            for face, slot in enumerate(face_slots or []):
                if 0 <= slot < len(engines):
                    groups.setdefault(slot, []).append(face)
            if not groups:
                # No assignment recorded: the whole mesh takes the first slot.
                groups = {0: list(range(len(offsets) - 1))}
            for slot, faces in groups.items():
                cmds.sets(_face_components(shape, faces), edit=True, forceElement=engines[slot])

        cmds.select(transform, replace=True)
        return transform

    def material_slots(self, mesh):
        return _mesh_material_map(_require_cmds(), _require_api(), mesh[2])

    def create_empty(self, name):
        # A group with no members is Maya's empty transform.
        return _require_cmds().group(empty=True, name=name)

    def set_parent(self, child, parent):
        moved = _require_cmds().parent(child, parent)
        return moved[0] if moved else child

    def set_local_transform(self, node, matrix, parent=None):
        # `xform -matrix` is the object's own matrix, i.e. local to the parent it now has.
        _require_cmds().xform(node, matrix=matrix)

    def iter_cameras(self, selection=None):
        cmds = _require_cmds()
        nodes = list(selection) if selection else (cmds.ls(selection=True) or [])
        shapes = []
        for node in nodes:
            found = cmds.listRelatives(node, shapes=True, type="camera") or []
            if not found and cmds.objectType(node) == "camera":
                found = [node]
            shapes.extend(found)
        return shapes

    def create_camera(self, camera, name=None):
        from kur1ous.dcc.camera import mm_to_inches

        cmds = _require_cmds()
        transform, shape = cmds.camera(name=name or camera.name or "kur1ous_camera")[:2]
        cmds.setAttr(shape + ".focalLength", float(camera.focal_length))
        # Maya states a film back in inches; its clips are metres-to-scene-units like every
        # other host's, so that conversion is the plugin's.
        cmds.setAttr(shape + ".horizontalFilmAperture", mm_to_inches(float(camera.sensor_width)))
        cmds.setAttr(shape + ".nearClipPlane", self.clip_to_scene(camera.near_clip))
        cmds.setAttr(shape + ".farClipPlane", self.clip_to_scene(camera.far_clip))
        if str(camera.kind).lower().startswith("ortho"):
            cmds.setAttr(shape + ".orthographic", 1)
        cmds.xform(transform, matrix=self.camera_scene_transform(camera))
        return transform

    def read_camera(self, node):
        from kur1ous.camera import Camera
        from kur1ous.dcc.camera import inches_to_mm

        cmds = _require_cmds()
        transform = (cmds.listRelatives(node, parent=True) or [node])[0]
        camera = Camera(
            name=_layout_name(transform),
            kind="orthographic" if cmds.getAttr(node + ".orthographic") else "perspective",
            focal_length=float(cmds.getAttr(node + ".focalLength")),
            sensor_width=inches_to_mm(float(cmds.getAttr(node + ".horizontalFilmAperture"))),
            near_clip=self.clip_from_scene(cmds.getAttr(node + ".nearClipPlane")),
            far_clip=self.clip_from_scene(cmds.getAttr(node + ".farClipPlane")),
        )
        camera.transform = self.camera_canonical_transform(
            cmds.xform(transform, query=True, matrix=True, worldSpace=True)
        )
        return camera

    _MAYA_LIGHT_TYPES = {
        "area": "areaLight",
        "directional": "directionalLight",
        "point": "pointLight",
        "spot": "spotLight",
        "dome": "ambientLight",
    }
    _MAYA_LIGHT_KINDS = {
        "areaLight": "area",
        "directionalLight": "directional",
        "pointLight": "point",
        "spotLight": "spot",
        "ambientLight": "dome",
        "aiSkyDomeLight": "dome",
    }

    def iter_lights(self, selection=None):
        cmds = _require_cmds()
        nodes = list(selection) if selection else (cmds.ls(selection=True) or [])
        shapes = []
        light_types = tuple(self._MAYA_LIGHT_KINDS)
        for node in nodes:
            if cmds.objectType(node) in light_types:
                shapes.append(node)
                continue
            for shape in cmds.listRelatives(node, shapes=True) or []:
                if cmds.objectType(shape) in light_types:
                    shapes.append(shape)
        return shapes

    def create_light(self, light, name=None):
        cmds = _require_cmds()
        kind = str(light.kind).lower()
        node_type = self._MAYA_LIGHT_TYPES.get(kind, "pointLight")
        if kind == "dome":
            try:
                if cmds.pluginInfo("mtoa", query=True, loaded=True):
                    node_type = "aiSkyDomeLight"
            except Exception:
                pass
        label = name or light.name or "kur1ous_light"
        shape = cmds.shadingNode(node_type, asLight=True)
        transform = (cmds.listRelatives(shape, parent=True, fullPath=True) or [shape])[0]
        transform = cmds.rename(transform, label)
        shape = (cmds.listRelatives(transform, shapes=True, fullPath=True) or [shape])[0]
        cmds.setAttr(f"{shape}.intensity", float(light.intensity))
        cmds.setAttr(
            f"{shape}.color",
            float(light.color[0]),
            float(light.color[1]),
            float(light.color[2]),
            type="double3",
        )
        if light.color_map:
            try:
                file_node = cmds.shadingNode("file", asTexture=True, name=f"{label}_color_map")
                cmds.setAttr(f"{file_node}.fileTextureName", light.color_map, type="string")
                cmds.connectAttr(f"{file_node}.outColor", f"{shape}.color", force=True)
            except Exception:
                pass
        if cmds.attributeQuery("aiExposure", node=shape, exists=True):
            cmds.setAttr(f"{shape}.aiExposure", float(light.exposure))
        if node_type == "spotLight":
            if light.cone_angle is not None:
                cmds.setAttr(f"{shape}.coneAngle", float(light.cone_angle))
            if light.penumbra_angle is not None:
                cmds.setAttr(f"{shape}.penumbraAngle", float(light.penumbra_angle))
        if node_type == "areaLight":
            # Maya 2027 areaLight has width/height in scene linear units (no spread attribute).
            if light.width is not None and cmds.attributeQuery("width", node=shape, exists=True):
                cmds.setAttr(f"{shape}.width", self.clip_to_scene(light.width))
            if light.height is not None and cmds.attributeQuery("height", node=shape, exists=True):
                cmds.setAttr(f"{shape}.height", self.clip_to_scene(light.height))
        cmds.xform(transform, matrix=self.light_scene_transform(light))
        return transform

    def read_light(self, node):
        from kur1ous.light import Light

        cmds = _require_cmds()
        transform = (cmds.listRelatives(node, parent=True) or [node])[0]
        node_type = cmds.objectType(node)
        kind = self._MAYA_LIGHT_KINDS.get(node_type, "point")
        color_rgb = cmds.getAttr(f"{node}.color")[0]
        color_map = None
        try:
            sources = cmds.listConnections(f"{node}.color", source=True, destination=False) or []
        except Exception:  # pragma: no cover - unreadable connection
            sources = []
        file_node = next((source for source in sources if cmds.nodeType(source) == "file"), None)
        if file_node is not None:
            map_path = cmds.getAttr(file_node + ".fileTextureName")
            if map_path:
                color_map = str(map_path)
                # A driven attribute reads back as black; the map now carries the colour.
                color_rgb = (1.0, 1.0, 1.0)
        exposure = (
            float(cmds.getAttr(f"{node}.aiExposure"))
            if cmds.attributeQuery("aiExposure", node=node, exists=True)
            else 0.0
        )
        cone_angle = (
            float(cmds.getAttr(f"{node}.coneAngle"))
            if node_type == "spotLight"
            else None
        )
        penumbra_angle = (
            float(cmds.getAttr(f"{node}.penumbraAngle"))
            if node_type == "spotLight"
            else None
        )
        width = None
        height = None
        if node_type == "areaLight":
            if cmds.attributeQuery("width", node=node, exists=True):
                raw_width = float(cmds.getAttr(f"{node}.width"))
                if raw_width > 0.0:
                    width = self.clip_from_scene(raw_width)
            if cmds.attributeQuery("height", node=node, exists=True):
                raw_height = float(cmds.getAttr(f"{node}.height"))
                if raw_height > 0.0:
                    height = self.clip_from_scene(raw_height)
        return Light(
            name=_layout_name(transform),
            kind=kind,
            intensity=float(cmds.getAttr(f"{node}.intensity")),
            exposure=exposure,
            color=(float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2])),
            cone_angle=cone_angle,
            penumbra_angle=penumbra_angle,
            color_map=color_map,
            width=width,
            height=height,
            transform=self.light_canonical_transform(
                cmds.xform(transform, query=True, matrix=True, worldSpace=True)
            ),
        )

    def iter_skeletons(self, selection=None):
        cmds = _require_cmds()
        nodes = list(selection) if selection else (cmds.ls(selection=True) or [])
        joints = []
        for node in nodes:
            if cmds.objectType(node) == "joint":
                joints.append(node)
            joints.extend(cmds.listRelatives(node, allDescendents=True, type="joint") or [])
        # Only the topmost joints: a child is reached through its parent, so returning both
        # would read the same skeleton twice.
        return [
            joint
            for joint in joints
            if (cmds.listRelatives(joint, parent=True) or [None])[0] is None
            or cmds.objectType((cmds.listRelatives(joint, parent=True) or [None])[0]) != "joint"
        ]

    def _scene_fps(self):
        """Maya's rate, from its time unit - the same map read_animation uses."""
        cmds = _require_cmds()
        unit = str(cmds.currentUnit(query=True, time=True))
        # set_frame_rate puts Maya on the "<n>fps" form, which the named units do not cover: without
        # this a scene retimed to 24fps fell back to the 24.0 default and looked right by accident.
        if unit.endswith("fps"):
            try:
                return float(unit[:-3])
            except ValueError:
                pass
        rates = {"film": 24.0, "pal": 25.0, "ntsc": 30.0, "game": 15.0, "show": 48.0}
        return rates.get(unit, 24.0)

    def set_frame_rate(self, fps):
        """Put Maya's timeline on the clip's rate."""
        _require_cmds().currentUnit(time="{}fps".format(int(round(fps))))

    def set_frame(self, time):
        """Move Maya's timeline to a canonical time, converted at Maya's own rate."""
        _require_cmds().currentTime(time * self._scene_fps())

    def animation_targets(self, selection=None):
        """`{joint name: node}` - in Maya a joint is a node, so it animates itself."""
        cmds = _require_cmds()
        targets = {}
        for root in self.iter_skeletons(selection):
            for node in [root] + (cmds.listRelatives(root, allDescendents=True, type="joint") or []):
                targets[str(node).rsplit("|", 1)[-1]] = node
        return targets

    def read_animation(self, selection=None):
        """Read this scene's joint animation as canonical scalar channels.

        Probed: `keyframe` reports keys in **frames** and `currentUnit` reports the scene's rate, so
        the frames are divided by the rate to reach the canonical seconds a clip stores. Joints key
        euler angles and a clip carries quaternions, so each key is converted - pointwise, which is
        valid because a keyed value is a sample rather than a curve.
        """
        cmds = _require_cmds()
        fps = self._scene_fps()

        channels = {}
        components = ("qw", "qx", "qy", "qz")
        for root in self.iter_skeletons(selection):
            for node in [root] + (cmds.listRelatives(root, allDescendents=True, type="joint") or []):
                target = str(node).rsplit("|", 1)[-1]
                # One entry per keyed attribute, so six channels replay each frame six times:
                # the frames are a set, not a list.
                for frame in sorted(set(cmds.keyframe(node, query=True, timeChange=True) or [])):
                    time = float(frame) / fps
                    for axis, channel in zip("XYZ", ("x", "y", "z")):
                        # Back through the same conversion the apply side uses: a joint is placed from
                        # canonical metres, so reading its centimetres as canonical inflates a round
                        # trip by a hundred. Rotations need none of this - a quaternion is unitless,
                        # which is why only translation failed.
                        value = self.clip_from_scene(
                            cmds.getAttr("{}.translate{}".format(node, axis), time=frame)
                        )
                        channels.setdefault((target, "translations." + channel), []).append((time, value))
                    euler = [cmds.getAttr("{}.rotate{}".format(node, axis), time=frame) for axis in "XYZ"]
                    quaternion = quaternion_from_euler(*[math.radians(value) for value in euler])
                    for component, value in zip(components, quaternion):
                        channels.setdefault((target, "rotations." + component), []).append((time, value))
        return fps, channels

    def key_transform(self, node, time, matrix=None, parent=None):
        """Key this joint's channels at a canonical time, converted at Maya's own rate.

        `matrix` and `parent` are ignored: Maya keys the pose `set_local_transform` already wrote.

        Maya animates in frames, and `set_frame_rate` has put its timeline on the clip's rate, so
        a canonical time lands on the frame it was sampled from. `translate`, `rotate` and `scale`
        are the channel groups `set_local_transform` writes.
        """
        cmds = _require_cmds()
        for channel in ("translate", "rotate", "scale"):
            cmds.setKeyframe(node, attribute=channel, time=time * self._scene_fps())

    def create_joint(self, joint, parent=None, skeleton=None):
        cmds = _require_cmds()
        cmds.select(clear=True)
        node = cmds.joint(name=joint.name)
        if parent is not None:
            # Parent first, then place: parenting moves a joint, so a transform set before it
            # would be undone.
            node = (cmds.parent(node, parent) or [node])[0]
        self.set_local_transform(node, self.rig_scene_transform(joint), parent)
        return node

    def read_skeleton(self, nodes, name=None):
        from kur1ous.rig import Joint, Rig

        cmds = _require_cmds()
        joints = []
        for root in nodes:
            found = [root] + (cmds.listRelatives(root, allDescendents=True, type="joint") or [])
            for node in found:
                parent = (cmds.listRelatives(node, parent=True) or [None])[0]
                joints.append(
                    Joint(
                        name=_layout_name(node),
                        parent=(
                            _layout_name(parent)
                            if parent is not None and cmds.objectType(parent) == "joint"
                            else None
                        ),
                        # Maya's `xform -matrix` is parent-relative, which is what a joint's
                        # local transform is.
                        transform=self.rig_canonical_transform(
                            cmds.xform(node, query=True, matrix=True)
                        ),
                    )
                )
        return Rig(name or "rig", joints)

    def _skin_cluster(self, mesh):
        """The `skinCluster` bound to this mesh, if there is one.

        Probed: `listConnections` finds nothing here - a bound mesh reports its deformer through
        `listHistory`, which is what this walks.
        """
        cmds = _require_cmds()
        for node in cmds.listHistory(mesh, pruneDagObjects=True) or []:
            if cmds.objectType(node) == "skinCluster":
                return node
        return None

    def read_weights(self, mesh):
        """Read this mesh's skin weights.

        Probed: a `skinCluster` keeps a `weightList` indexed by vertex, and each entry's `weights`
        indexed by influence - so the read is one indexed `getAttr` per value rather than a query
        per vertex, which would be unusable on a real mesh. It is already the rectangle the payload
        wants, so no padding is needed here.
        """
        cmds = _require_cmds()
        cluster = self._skin_cluster(mesh)
        if cluster is None:
            return {"joints": [], "indices": [], "weights": [], "influences": 0}

        joints = list(cmds.skinCluster(cluster, query=True, influence=True) or [])
        influences = len(joints)
        vertex_count = cmds.polyEvaluate(mesh, vertex=True)
        if not joints or not vertex_count:
            return {"joints": joints, "indices": [], "weights": [], "influences": influences}

        indices = []
        values = []
        for vertex in range(vertex_count):
            for influence in range(influences):
                value = float(
                    cmds.getAttr("{}.weightList[{}].weights[{}]".format(cluster, vertex, influence))
                )
                indices.append(influence)
                values.append(value)
        return {
            "joints": joints,
            "indices": indices,
            "weights": values,
            "influences": influences,
        }

    def write_weights(self, mesh, weights):
        """Apply skin weights to a mesh, binding it if it is not bound yet.

        Maya needs the joints present to bind at all, which is why the payload carries names: the
        bind and the weights arrive together.
        """
        cmds = _require_cmds()
        joints = list(weights.get("joints") or [])
        influences = int(weights.get("influences") or 0)
        indices = list(weights.get("indices") or [])
        values = list(weights.get("weights") or [])
        if not joints or influences <= 0:
            return mesh

        cluster = self._skin_cluster(mesh)
        if cluster is None:
            present = [name for name in joints if cmds.objExists(name)]
            if len(present) != len(joints):
                raise ValueError(
                    "cannot bind silently: these joints do not exist: "
                    + ", ".join(name for name in joints if name not in present)
                )
            cluster = cmds.skinCluster(
                *(present + [mesh]), toSelectedBones=True, name="{}_skin".format(mesh)
            )[0]

        for vertex in range(len(values) // influences if influences else 0):
            for influence in range(influences):
                offset = vertex * influences + influence
                if offset >= len(indices) or offset >= len(values):
                    break
                joint_index = int(indices[offset])
                if not 0 <= joint_index < len(joints):
                    continue
                attribute = "{}.weightList[{}].weights[{}]".format(cluster, vertex, joint_index)
                cmds.setAttr(attribute, float(values[offset]))
        return mesh

    def read_materials(self, selection=None, notes=None):
        """Read the scene's materials back out: `(slot, Material)` pairs.

        The reverse of `_apply_material_def`. A Maya material is a shader node driving a shading
        group, so the slot is the shader's name (which is what the write side names it), the hint
        is its node type — which `_MAYA_SHADERS` maps back on the way in — and values come from
        the attributes `_MAYA_CHANNELS` names. A texture is read from the attribute's *source*
        rather than its value, because a driven attribute holds no number worth reading, and a
        `file` node is the only thing that counts as one.
        """
        cmds = _require_cmds()
        from kur1ous.material import Material

        captured = []
        for engine in sorted(cmds.ls(type="shadingEngine") or []):
            shaders = [
                node
                for node in cmds.listConnections(f"{engine}.surfaceShader", source=True) or []
                if cmds.attributeQuery("outColor", node=node, exists=True)
            ]
            if not shaders:
                continue
            shader = shaders[0]

            if cmds.nodeType(shader) == "openPBRSurface":
                name = _layout_name(shader)
                material = _read_openpbr_shader(cmds, shader, notes)
                displacement = _maya_displacement_texture(cmds, engine)
                if displacement:
                    material.textures["displacement"] = displacement
                    material.colorspaces["displacement"] = "raw"
                captured.append((name, material))
                continue

            values = {}
            textures = {}
            colorspaces = {}
            for channel, attribute in _MAYA_CHANNELS.items():
                if not cmds.attributeQuery(attribute, node=shader, exists=True):
                    continue
                sources = (
                    cmds.listConnections(
                        f"{shader}.{attribute}", source=True, destination=False
                    )
                    or []
                )
                file_node = next(
                    (node for node in sources if cmds.nodeType(node) == "file"), None
                )
                if file_node is not None:
                    path = cmds.getAttr(file_node + ".fileTextureName")
                    if path:
                        textures[channel] = str(path)
                        if cmds.attributeQuery("colorSpace", node=file_node, exists=True):
                            cs = str(cmds.getAttr(f"{file_node}.colorSpace") or "").lower()
                            if "raw" in cs:
                                colorspaces[channel] = "raw"
                            elif "srgb" in cs:
                                colorspaces[channel] = "srgb"
                        continue
                try:
                    raw = cmds.getAttr(f"{shader}.{attribute}")
                except Exception:  # pragma: no cover - unreadable attribute
                    continue
                if isinstance(raw, list):
                    values[channel] = [float(component) for component in raw[0]]
                else:
                    values[channel] = float(raw)

            if cmds.attributeQuery("normalCamera", node=shader, exists=True):
                for bump_node in cmds.listConnections(f"{shader}.normalCamera", source=True) or []:
                    if cmds.nodeType(bump_node) != "bump2d":
                        continue
                    interp = cmds.getAttr(f"{bump_node}.bumpInterp")
                    ch = "normal" if int(interp) == 1 else "bump"
                    for fnode in cmds.listConnections(f"{bump_node}.bumpValue", source=True) or []:
                        if cmds.nodeType(fnode) == "file":
                            path = cmds.getAttr(f"{fnode}.fileTextureName")
                            if path:
                                textures[ch] = str(path)
                                colorspaces[ch] = "raw"
                            break

            displacement = _maya_displacement_texture(cmds, engine)
            if displacement:
                textures["displacement"] = displacement
                colorspaces["displacement"] = "raw"

            name = _layout_name(shader)
            captured.append(
                (
                    name,
                    Material(
                        name=name,
                        shader=cmds.nodeType(shader),
                        values=values,
                        textures=textures,
                        colorspaces=colorspaces,
                    ),
                )
            )
        return captured

    def iter_targets(self, selection=None):
        cmds = _require_cmds()
        api = _require_api()
        targets = []
        for mesh_path, _dag, fn_mesh in _mesh_handles(
            api, _collect_mesh_paths(cmds, selection)
        ):
            names, _face_slots = _mesh_material_map(cmds, api, fn_mesh)
            targets.append((_short_name(mesh_path), names))
        return targets


def import_camera(path):
    """Create every camera a `.krsam`-style `.krscam` describes — see `DccPlugin.import_camera`."""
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


def import_rig(path):
    """Create every joint a `.krsr` describes — see `DccPlugin.import_rig`."""
    return _PLUGIN.import_rig(path)


def export_rig(path, selection=None, name=None):
    """Write the selected skeleton as a `.krsr` — see `DccPlugin.export_rig`."""
    return _PLUGIN.export_rig(path, selection, name)


#: The plugin the module-level functions delegate to.
_PLUGIN = MayaPlugin()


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


