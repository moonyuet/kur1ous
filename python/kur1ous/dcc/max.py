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
import math
from array import array

# Allow this file to be used as a standalone 3ds Max script: expose the
# sibling package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous import _ensure_native
from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._export import plan_output_paths, require_polygons, write_pair
from kur1ous.dcc._look import (
    COLOR_CHANNELS,
    DEFAULT_POLICY,
    LookApplication,
    as_rgb,
    as_scalar,
    cannot_apply,
    look_report,
    resolve_material,
)
from kur1ous.look import Look
from kur1ous.model import Model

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


def _selected_node(rt, node=None):
    """Return the first selected object (or the one named by ``node``).

    Kept for single-object callers; :func:`export_model` uses the recursive
    :func:`_collect_geometry_nodes` directly.
    """
    return _selected_nodes(rt, node)[0]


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


def _rotate_verts(verts, rx, ry, rz):
    """Rotate a flat ``x y z x y z ...`` float array by Euler degrees.

    Applies Z, then Y, then X (extrinsic). For single-axis 90-degree rotations
    the order is irrelevant. Returns a new ``array('f')``.
    """
    if not (rx or ry or rz):
        return verts
    cx, sx = math.cos(math.radians(rx)), math.sin(math.radians(rx))
    cy, sy = math.cos(math.radians(ry)), math.sin(math.radians(ry))
    cz, sz = math.cos(math.radians(rz)), math.sin(math.radians(rz))
    out = array("f")
    for i in range(0, len(verts), 3):
        x, y, z = verts[i], verts[i + 1], verts[i + 2]
        x, y = cz * x - sz * y, sz * x + cz * y
        x, z = cy * x + sy * z, -sy * x + cy * z
        y, z = cx * y - sx * z, sx * y + cx * z
        out.extend((x, y, z))
    return out


def export_model(path, encoding="ascii", node=None, layout=None, bake=None):
    """Export the selected object(s) as ``.krsm`` model(s).

    Writes each descriptor to its own ``.krsm`` file and the content-addressed
    geometry blob beside it as ``.krsgeo``. The selection is walked recursively,
    so selecting a group head, a container, or any ordinary parent object
    exports every mesh inside it.

    ``node`` optionally names an object, a list of objects, or node objects; the
    current selection is used when omitted. ``encoding`` is the geometry codec:
    "ascii" (readable) or "binary" (compact).

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out — one
    node per mesh, parented by the object hierarchy, each carrying its *local* transform —
    and leaves the placement out of the geometry, so applying the layout reproduces the
    scene instead of doubling the transform. Max's snapshot is always world-space, so the
    object-space bake here *undoes* the node's own transform rather than skipping it.
    ``bake="world"`` keeps the world placement baked in (the default with no layout).
    ``layout`` may be ``True`` for ``<stem>.krsly`` or an explicit path.

    Returns a list of :class:`~kur1ous.model.Model`, one per mesh found, in walk
    order. A single mesh writes exactly ``path``; several meshes write
    ``<stem>_<mesh>.krsm`` next to it, so nothing is silently overwritten.
    """
    from kur1ous.dcc._export import layout_path_for
    from kur1ous.dcc._layout import _invert_4x4, capture_layout

    rt = _require_pymxs()
    native = _ensure_native()
    if bake not in (None, "world", "object"):
        raise ValueError("bake must be 'world', 'object' or None")
    bake_world = (bake == "world") if bake else layout is None

    nodes = _collect_geometry_nodes(rt, node)
    output_paths = plan_output_paths(path, [_node_name(obj) for obj in nodes])
    unit_scale = _scene_unit_scale(rt)

    models = []
    failures = []
    entries = []
    for obj, output_path in zip(nodes, output_paths):
        try:
            mesh = rt.snapshotAsMesh(obj)
        except Exception as exc:  # a spline or a bone can refuse to snapshot
            failures.append(f"{_node_name(obj)}: {exc}")
            continue

        try:
            # snapshotAsMesh returns WORLD-space geometry (verified on 3ds Max
            # 2027: a node at x=100 snapshots at x in [100, 101]), so the node's
            # own transform is already baked into these vertices. Applying
            # _world_matrix on top would transform the mesh twice, and rotating
            # the vertices by the object's own Euler angles would apply the
            # rotation twice as well (while silently ignoring rotation.y). What
            # is left is the single Z-up -> Y-up conversion plus the unit scale.
            verts, offsets, indices, corner_uvs = _extract_geometry(rt, mesh)
            require_polygons(_node_name(obj), offsets, indices)
            material_slots = _material_slots(rt, obj)
            face_slots = None
            if material_slots:
                # Max material ids are 1-based and the slot order is the sub-material
                # order (see _material_slots), so a face's slot index is its id minus
                # one. A mesh with no material records no mapping at all, rather than
                # a meaningless one that would change its content address.
                face_slots = array("i", [
                    max(0, int(rt.getFaceMatID(mesh, face + 1)) - 1)
                    for face in range(int(rt.getNumFaces(mesh)))
                ])
            matrix = _transform_matrix(
                "Z",
                unit_scale,
                _IDENTITY if bake_world else _invert_4x4(_world_matrix(obj)),
            )
            encoded, digest = native.encode_geometry(
                verts, matrix, offsets, indices, encoding, corner_uvs, face_slots
            )
        finally:
            try:
                rt.delete(mesh)
            except Exception:
                pass

        model = Model(
            name=_node_name(obj),
            material_slots=material_slots,
            geometry_hash=bytes(digest),
            geometry_size=len(encoded),
        )
        write_pair(model, output_path, encoded)
        models.append(model)

        if layout:
            entries.append(
                (
                    _node_name(obj),
                    os.path.splitext(os.path.basename(output_path))[0],
                    _node_name(obj.parent) if obj.parent is not None else None,
                    _world_matrix(obj),
                )
            )

    if layout:
        capture_layout(
            os.path.splitext(os.path.basename(path))[0], entries, "Z", unit_scale
        ).save(layout_path_for(path, layout))

    if not models:
        raise ValueError(
            "no meshes could be exported from the selection: " + "; ".join(failures)
        )
    return models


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
    """Rebuild an Editable Mesh from a ``.krsm`` model + its ``.krsgeo`` blob.

    Creates the mesh geometry, writes the decoded UVs to map channel 1,
    assigns placeholder materials, and selects the new object. Geometry is
    decoded straight into 3ds Max's Z-up system units, so the decoded vertices
    are used exactly as they are.

    ``uv_modifier`` optionally stacks a UV modifier on the new object:
    ``"unwrap"`` adds an Unwrap UVW modifier (channel 1, edited in place, so
    the imported UVs are preserved), ``"uvwmap"`` adds a UVW Map modifier
    (procedural projection that replaces channel 1 — see ``_add_uv_modifier``).
    Returns the new object.
    """
    rt = _require_pymxs()
    native = _ensure_native()

    model = Model.load(path)

    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()

    # Z-up: canonical space is Y-up, so decode straight into 3ds Max's Z-up
    # system units. The vertices are used as-is — no extra vertex rotation and
    # no extra scaling, both of which only compensated for the old export's
    # double transform.
    verts_flat, offsets, indices, corner_uvs, face_slots = native.decode_geometry_full(
        data, "Z", _scene_unit_scale(rt)
    )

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
    obj.name = model.name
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


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene.

    Each node's model is imported, parented under the node's parent and then moved to the
    node's transform — the transform is local to the parent, so parenting comes first.
    Matrices are converted from canonical Y-up metres into Max's Z-up axes and system
    units, in Max's row-vector convention (``row4`` is the translation). ``models`` maps a
    model name to a ``.krsm`` path and overrides looking beside the layout. Returns
    ``{node name: node}``, parents first.
    """
    from kur1ous.dcc._layout import (
        canonical_matrix_to_scene,
        order_layout_nodes,
        resolve_layout_models,
    )
    from kur1ous.layout import Layout

    try:
        from pymxs import runtime as rt  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside 3ds Max
        raise RuntimeError("pymxs is only available inside 3ds Max") from exc

    layout = Layout.load(path)
    found, missing = resolve_layout_models(
        layout, os.path.dirname(os.path.abspath(path)), models
    )
    if missing:
        raise ValueError("layout refers to models that were not found: " + ", ".join(missing))

    created = {}
    worlds = {}
    for entry in order_layout_nodes(layout):
        if entry.model:
            child = import_model(found[entry.model])
        else:
            # A model-less node is a pure transform: a Dummy is Max's empty.
            child = rt.Dummy()
            child.name = entry.name
        flat = canonical_matrix_to_scene(
            entry.transform, "Z", _scene_unit_scale(rt), row_vector=True
        )
        # MAXScript's matrix3 takes four row vectors; row4 carries the translation.
        local = rt.Matrix3(
            rt.Point3(flat[0], flat[1], flat[2]),
            rt.Point3(flat[4], flat[5], flat[6]),
            rt.Point3(flat[8], flat[9], flat[10]),
            rt.Point3(flat[12], flat[13], flat[14]),
        )
        parent = created.get(entry.parent)
        if parent is not None:
            child.parent = parent
            world = worlds[entry.parent] * local
        else:
            world = local
        # A node's `.transform` in Max is its *world* matrix, not its local one, so the
        # parent's world has to be composed in here.
        child.transform = world
        if rt.classOf(child) == rt.Editable_mesh:
            # `update` is a geometry refresh, so it is only meaningful for meshes — a
            # model-less node is a Dummy helper and it errors there.
            rt.update(child)
        worlds[entry.name] = world
        created[entry.name] = child
    return created


def plan_look_for_layout(
    look: Look, layout, models=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Plan one look across a whole ``.krsly``, without importing it first.

    Every placement that references a model becomes its own target, keyed by **node
    name**, so the same model placed twice is planned twice — that is what makes one look
    fan across a set. ``models`` maps a model name to a ``.krsm`` path and overrides
    looking beside the layout. Apply the result with :func:`import_layout` followed by
    :func:`import_look`.
    """
    from kur1ous.assigner import plan_for_layout
    from kur1ous.dcc._layout import load_layout_models
    from kur1ous.layout import Layout

    if isinstance(layout, str):
        directory = os.path.dirname(os.path.abspath(layout))
        layout = Layout.load(layout)
    else:
        directory = None
    models_by_name, missing = load_layout_models(layout, directory, models)
    if missing:
        raise ValueError("layout refers to models that were not found: " + ", ".join(missing))
    return plan_for_layout(look, layout, models_by_name, policy)


def plan_look(
    look: Look, node=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Report what applying ``look`` to the current selection would assign.

    Reads the material slots of every selected geometry node — the same slots an
    export records.
    """
    try:
        from pymxs import runtime as rt  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside 3ds Max
        raise RuntimeError("pymxs is only available inside 3ds Max") from exc

    targets = [
        (str(obj.name), _material_slots(rt, obj))
        for obj in _collect_geometry_nodes(rt, node)
    ]
    return look_report(look, targets, policy)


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


def _apply_material_def(rt, slot, definition):
    """Build ``definition`` as a 3ds Max material; returns ``(material, notes)``."""
    material = _new_material(rt, definition.name or slot or "kur1ous_material")
    if material is None:
        return None, ["this 3ds Max build exposes no material class"]

    notes = []
    for channel, value in definition.values.items():
        if not _set_max_channel(rt, material, channel, value):
            notes.append(f"material has no channel for {channel!r}")

    for channel, path in definition.textures.items():
        try:
            texture = rt.Bitmaptexture(filename=path)
        except Exception:
            notes.append(f"could not load a bitmap for {channel!r} from {path!r}")
            continue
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
    """Apply ``look`` to the selected geometry using ``resolver``.

    ``resolver`` maps a binding's hex material address to a
    ``kur1ous.dcc._look.MaterialDef`` (a mapping or a callable) and comes second so
    that ``import_look(look, {hex: material_def})`` reads naturally. Passing none
    raises the format-gap error, because a binding holds only content addresses.
    ``node`` follows :func:`export_model`. ``strict`` raises when a planned slot could
    not be built.
    """
    if resolver is None:
        raise cannot_apply("3ds Max")
    try:
        from pymxs import runtime as rt  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside 3ds Max
        raise RuntimeError("pymxs is only available inside 3ds Max") from exc

    objects = _collect_geometry_nodes(rt, node)
    targets = [(str(obj.name), _material_slots(rt, obj)) for obj in objects]
    report = look_report(look, targets, policy)
    by_name = {str(obj.name): obj for obj in objects}

    applied = []
    skipped = []
    notes = []
    for target in report.targets:
        obj = by_name.get(target.model)
        for entry in target.slots:
            definition = resolve_material(resolver, entry.material, entry.slot)
            if definition is None:
                skipped.append((target.model, entry.slot, f"no material for {entry.material}"))
                continue
            material, channel_notes = _apply_material_def(rt, entry.slot, definition)
            if material is None:
                skipped.append(
                    (target.model, entry.slot, "; ".join(channel_notes) or "no material built")
                )
                continue
            if obj is not None:
                _assign_material_to_slot(rt, obj, entry.slot, material)
                rt.update(obj)
            applied.append((target.model, entry.slot, entry.material))
            notes.extend((target.model, entry.slot, note) for note in channel_notes)

    result = LookApplication(report=report, applied=applied, skipped=skipped, notes=notes)
    if strict and not result.complete:
        raise ValueError(
            "3ds Max: look could not be fully applied:\n  "
            + "\n  ".join(f"{target} {slot}: {reason}" for target, slot, reason in skipped)
        )
    return result
