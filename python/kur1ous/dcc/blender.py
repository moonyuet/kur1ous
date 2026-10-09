"""Blender integration.

Importing this module does not require ``bpy`` — the DCC package is only
imported inside the functions that need it. Loaded as a Blender add-on it
registers "Import/Export .krsm" operators and a small sidebar panel.

Export walks the selection recursively: picking a collection empty, a parent
empty, a collection itself, or the whole selection exports every mesh under it,
one ``.krsm`` per mesh.
"""

import os
import sys

# Allow this file to be installed as a standalone Blender add-on: expose the
# sibling package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.assigner import AssignmentReport, MatchPolicy  # noqa: E402
from kur1ous.dcc._export import plan_output_paths, require_polygons, write_pair  # noqa: E402
from kur1ous.dcc._look import (  # noqa: E402
    COLOR_CHANNELS,
    DEFAULT_POLICY,
    LookApplication,
    as_rgb,
    as_scalar,
    cannot_apply,
    look_report,
    resolve_material,
)
from kur1ous.look import Look  # noqa: E402
from kur1ous.model import Model  # noqa: E402

bl_info = {
    "name": "Kur1ous",
    "author": "Kayla Man",
    "version": (0, 1, 0),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar > Kur1ous",
    "category": "Import-Export",
    "description": "Import/export .krsm models; look application lands in v0.2",
}

_registered_classes = []


def _require_bpy():
    try:
        import bpy  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Blender
        raise RuntimeError("bpy is only available inside Blender") from exc
    return bpy


# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = "meters"


def _scene_unit_scale(bpy) -> float:
    """Meters per Blender unit in the current scene (1.0 when unavailable)."""
    try:
        return float(bpy.context.scene.unit_settings.scale_length)
    except (AttributeError, TypeError):
        return 1.0


def _numpy():
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("numpy is required for the geometry codec") from exc
    return np


def _is_collection(bpy, obj) -> bool:
    """True for a ``bpy.types.Collection`` (duck-typed so fakes work too)."""
    collection_type = getattr(getattr(bpy, "types", None), "Collection", None)
    if collection_type is not None and isinstance(obj, collection_type):
        return True
    return hasattr(obj, "objects") and hasattr(obj, "children") and not hasattr(obj, "type")


def _iter_collection_meshes(collection):
    """Yield the MESH objects in ``collection`` and its child collections."""
    for member in getattr(collection, "objects", None) or []:
        if getattr(member, "type", None) == "MESH":
            yield member
    for child in getattr(collection, "children", None) or []:
        yield from _iter_collection_meshes(child)


def _descendant_objects(obj):
    """Depth-first descendants of ``obj``, with a fallback for older Blender."""
    recursive = getattr(obj, "children_recursive", None)
    if recursive is not None:
        return list(recursive)
    out = []
    stack = list(getattr(obj, "children", None) or [])
    while stack:
        child = stack.pop(0)
        out.append(child)
        stack.extend(getattr(child, "children", None) or [])
    return out


def _gather_meshes(bpy, target):
    """Return the MESH objects reachable from ``target``, de-duplicated.

    ``target`` may be a mesh object, any other object whose descendants are
    walked recursively (a parent empty, a collection empty, an armature),
    a collection, an iterable of those, or ``None`` to use the current
    selection.
    """
    if target is None:
        selected = list(getattr(bpy.context, "selected_objects", None) or [])
        if not selected:
            active = getattr(bpy.context, "active_object", None) or getattr(
                bpy.context, "object", None
            )
            selected = [active] if active is not None else []
        if not selected:
            raise ValueError("select a mesh, empty or collection first (or pass obj=...)")
        targets = selected
    elif isinstance(target, (list, tuple, set)):
        targets = list(target)
    else:
        targets = [target]

    ordered = []
    seen = set()

    def add(obj):
        if obj is not None and obj not in seen:
            seen.add(obj)
            ordered.append(obj)

    def walk(obj):
        if obj is None:
            return
        if _is_collection(bpy, obj):
            for member in _iter_collection_meshes(obj):
                add(member)
            return
        if getattr(obj, "type", None) == "MESH":
            add(obj)
            # A mesh can still parent other objects, and every selection entry
            # contributes its whole subtree, so keep walking.
        # A collection empty instances its objects without parenting them, so
        # both the instance collection and the parent/child tree are walked.
        instance = getattr(obj, "instance_collection", None)
        if instance is not None:
            for member in _iter_collection_meshes(instance):
                add(member)
        for child in _descendant_objects(obj):
            if getattr(child, "type", None) == "MESH":
                add(child)

    for candidate in targets:
        walk(candidate)

    if not ordered:
        described = ", ".join(
            f"{getattr(item, 'name', item)!r} ({getattr(item, 'type', 'collection')})"
            for item in targets[:5]
        )
        raise ValueError(f"no meshes found under the selection: {described}")
    return ordered


def _transform_matrix(obj, scale: float, world=None):
    """Row-major 4x4 mapping object-local space to canonical Y-up meters.

    ``world`` overrides the object's own world matrix. Passing the canonical identity
    leaves the geometry in object space, which is what a captured layout needs — the
    placement then lives in the layout instead of being baked twice.
    """
    np = _numpy()
    if world is None:
        # Build the world matrix explicitly from ``matrix_world`` rows. Converting a
        # mathutils.Matrix via ``np.asarray`` follows the buffer protocol, which
        # exposes column-major data and can yield the transpose (pushing the
        # translation into the bottom row, which the Rust core ignores).
        array = np.array(
            [[obj.matrix_world[i][j] for j in range(4)] for i in range(4)],
            dtype=np.float32,
        )
    else:
        array = np.array(world, dtype=np.float32).reshape(4, 4)
    axis = np.array(
        [
            [1,  0, 0, 0],
            [0,  0, 1, 0],
            [0, -1, 0, 0],
            [0,  0, 0, 1],
        ],
        dtype=np.float32,
    )

    return axis @ (scale * array)


def _extract_geometry(obj):
    """Pull positions, polygon topology and active UVs via foreach_get."""
    np = _numpy()
    mesh = obj.data
    # this is something we need to study to make sure the
    # export is correct in Maya and Houdini
    verts = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", verts)

    loop_start = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", loop_start)
    loop_total = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", loop_total)
    loop_verts = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_verts)

    offsets = np.empty(len(mesh.polygons) + 1, dtype=np.int32)
    offsets[:-1] = loop_start
    offsets[-1] = len(mesh.loops)
    corner_uvs = None
    if mesh.uv_layers.active is not None:
        corner_uvs = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", corner_uvs)
    return verts, offsets, loop_verts, corner_uvs


def export_model(obj, path: str, encoding: str = "ascii", layout=None, bake=None):
    """Export one mesh, or every mesh under ``obj``, as ``.krsm`` model(s).

    ``obj`` may be a mesh object, a parent empty, a collection empty, a
    collection, a list of those, or ``None`` to export the current selection.
    Each mesh writes its own ``.krsm`` descriptor plus the content-addressed
    ``.krsgeo`` blob beside it. ``encoding`` is the geometry codec: "ascii"
    (readable) or "binary" (compact).

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out — one
    node per mesh, parented by the object hierarchy, each carrying its *local* transform —
    and leaves the placement out of the geometry, so applying the layout reproduces the
    scene instead of doubling the transform. ``bake="world"`` keeps the world placement
    baked in (the default when no layout is asked for). ``layout`` may be ``True`` for
    ``<stem>.krsly`` or an explicit path.

    Returns a list of :class:`~kur1ous.model.Model`, one per mesh found. A
    single mesh writes exactly ``path``; several meshes write
    ``<stem>_<mesh>.krsm`` next to it, so nothing is silently overwritten.
    """
    from kur1ous.dcc._export import layout_path_for
    from kur1ous.dcc._layout import capture_layout
    from kur1ous.layout import IDENTITY

    bpy = _require_bpy()
    native = _ensure_native()
    if bake not in (None, "world", "object"):
        raise ValueError("bake must be 'world', 'object' or None")
    bake_world = (bake == "world") if bake else layout is None

    # ``matrix_world`` is only recomputed by a depsgraph evaluation, so an
    # object moved or parented through the API (or freshly created) would
    # otherwise export with a stale — usually identity — transform.
    view_layer = getattr(bpy.context, "view_layer", None)
    if view_layer is not None:
        try:
            view_layer.update()
        except Exception:
            pass

    meshes = _gather_meshes(bpy, obj)
    output_paths = plan_output_paths(path, [mesh_obj.name for mesh_obj in meshes])
    unit_scale = _scene_unit_scale(bpy)
    entries = []

    models = []
    np = _numpy()
    for mesh_obj, output_path in zip(meshes, output_paths):
        verts, offsets, loop_verts, corner_uvs = _extract_geometry(mesh_obj)
        require_polygons(mesh_obj.name, offsets, loop_verts)
        # Per-face materials: Blender's material index per polygon is already an
        # index into the slots recorded below, so it maps straight through.
        face_slots = np.asarray(
            [int(polygon.material_index) for polygon in mesh_obj.data.polygons],
            dtype=np.int32,
        )
        # Use Y-up for Blender export as it is the convention for Blender's
        # coordinate system.
        matrix = _transform_matrix(mesh_obj, unit_scale, None if bake_world else IDENTITY)

        encoded, digest = native.encode_geometry(
            verts,
            matrix.flatten().tolist(),
            offsets,
            loop_verts,
            encoding,
            corner_uvs,
            face_slots,
        )

        model = Model(
            name=mesh_obj.name,
            material_slots=[slot.name for slot in mesh_obj.material_slots],
            geometry_hash=bytes(digest),
            geometry_size=len(encoded),
        )
        write_pair(model, output_path, encoded)
        models.append(model)

        if layout:
            world = [
                float(mesh_obj.matrix_world[i][j]) for i in range(4) for j in range(4)
            ]
            entries.append(
                (
                    mesh_obj.name,
                    os.path.splitext(os.path.basename(output_path))[0],
                    mesh_obj.parent.name if mesh_obj.parent else None,
                    world,
                )
            )

    if layout:
        capture_layout(
            os.path.splitext(os.path.basename(path))[0], entries, "Z", unit_scale
        ).save(layout_path_for(path, layout))

    return models


def import_model(path: str, up_axis: str = "Z"):
    """Rebuild a mesh in the scene from a ``.krsm`` model + its ``.krsgeo`` blob.

    Creates the mesh geometry, material slots, and a scene object. ``up_axis``
    is the axis the data is converted into: "Z" for Blender's Z-up scene (the
    default), "Y" to keep the data Y-up. Returns the new object.
    """
    bpy = _require_bpy()
    native = _ensure_native()
    np = _numpy()
    model = Model.load(path)

    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()

    verts_flat, offsets, indices, corner_uvs, face_slots = native.decode_geometry_full(
        data, up_axis, _scene_unit_scale(bpy)
    )
    verts = np.asarray(verts_flat, dtype=np.float32).reshape(-1, 3)
    polys = [indices[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]

    mesh = bpy.data.meshes.new(model.name)
    mesh.from_pydata(verts, [], polys)
    mesh.update()
    if corner_uvs is not None:
        uv_layer = mesh.uv_layers.new(name="UVMap")
        uv_layer.data.foreach_set("uv", np.asarray(corner_uvs, dtype=np.float32))

    for slot_name in model.material_slots:
        material = bpy.data.materials.new(slot_name or model.name + ".slot")
        mesh.materials.append(material)

    # Per-face materials, when the sidecar recorded them. With no mapping every
    # polygon keeps index 0, which is exactly "all faces use slot 0".
    if face_slots is not None:
        for polygon, slot in zip(mesh.polygons, face_slots):
            if 0 <= int(slot) < len(model.material_slots):
                polygon.material_index = int(slot)

    obj = bpy.data.objects.new(model.name, mesh)
    collection = getattr(bpy.context, "collection", None) or bpy.context.scene.collection
    collection.objects.link(obj)

    view_layer = getattr(bpy.context, "view_layer", None)
    if view_layer is not None:
        try:
            bpy.ops.object.select_all(action="DESELECT")
        except RuntimeError:
            pass
        obj.select_set(True)
        view_layer.objects.active = obj

    return obj


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene.

    Each node's model is imported, parented under the node's parent and then placed at the
    node's transform — the transform is local to the parent, so parenting comes first. A
    node with no model is a pure transform: an Empty for children to hang on. Matrices are
    converted from canonical Y-up metres into Blender's Z-up axes and scene units, with
    translation in the fourth column as Blender expects; the child's world matrix is the
    parent's world times that local matrix. ``models`` maps a model name to a ``.krsm`` path
    and overrides looking beside the layout. Returns ``{node name: object}``, parents first.
    """
    from mathutils import Matrix

    from kur1ous.dcc._layout import (
        canonical_matrix_to_scene,
        order_layout_nodes,
        resolve_layout_models,
    )
    from kur1ous.layout import Layout

    bpy = _require_bpy()
    layout = Layout.load(path)
    found, missing = resolve_layout_models(
        layout, os.path.dirname(os.path.abspath(path)), models
    )
    if missing:
        raise ValueError("layout refers to models that were not found: " + ", ".join(missing))

    created = {}
    for entry in order_layout_nodes(layout):
        if entry.model:
            child = import_model(found[entry.model])
        else:
            # A model-less node is a pure transform: an Empty for children to hang on.
            child = bpy.data.objects.new(entry.name, None)
            bpy.context.scene.collection.objects.link(child)
        flat = canonical_matrix_to_scene(entry.transform, "Z", _scene_unit_scale(bpy))
        translation, rotation, scale = Matrix(
            [flat[0:4], flat[4:8], flat[8:12], flat[12:16]]
        ).decompose()
        parent = created.get(entry.parent)
        if parent is not None:
            child.parent = parent
            child.matrix_parent_inverse = Matrix.Identity(4)
        # Set location/rotation/scale rather than a matrix: those are unambiguously
        # local to the parent, whereas matrix_world is derived and needs a depsgraph
        # evaluation to read back.
        child.location = translation
        child.rotation_mode = "QUATERNION"
        child.rotation_quaternion = rotation
        child.scale = scale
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


def plan_look(look: Look, obj=None, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to the current selection would assign.

    Reads each mesh's material slot names — the same slots an export records.
    ``obj`` follows :func:`export_model`: a mesh, a parent or collection empty, a
    collection, or ``None`` for the current selection.
    """
    bpy = _require_bpy()
    targets = [
        (mesh_obj.name, [slot.name or "" for slot in mesh_obj.material_slots])
        for mesh_obj in _gather_meshes(bpy, obj)
    ]
    return look_report(look, targets, policy)


# Canonical channel -> Principled BSDF socket names. Blender renames these between
# releases, so a miss is reported as a note rather than failing the apply.
_BLENDER_CHANNELS = {
    "color": ("Base Color",),
    "roughness": ("Roughness",),
    "metallic": ("Metallic",),
    "specular": ("Specular IOR Level", "Specular"),
    "emission": ("Emission Color", "Emission"),
    "opacity": ("Alpha",),
}


def _find_socket(node, names):
    """Return the first input socket matching ``names`` (case-insensitive fallback)."""
    for name in names:
        if name in node.inputs:
            return node.inputs[name]
    wanted = {name.lower() for name in names}
    for socket in node.inputs:
        if socket.name.lower() in wanted:
            return socket
    return None


def _apply_material_def(bpy, slot, definition):
    """Build ``definition`` as a Blender material; returns ``(material, notes)``."""
    material = bpy.data.materials.get(slot) if slot else None
    if material is None:
        material = bpy.data.materials.new(definition.name or slot or "kur1ous_material")
    material.use_nodes = True
    tree = material.node_tree

    bsdf = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    output = next((node for node in tree.nodes if node.type == "OUTPUT_MATERIAL"), None)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputMaterial")
    if not any(link.to_node is output for link in tree.links):
        tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    notes = []
    for channel, value in definition.values.items():
        socket = _find_socket(bsdf, _BLENDER_CHANNELS.get(channel, ()))
        if socket is None:
            notes.append(f"Principled BSDF has no channel for {channel!r}")
            continue
        rgb, scalar = as_rgb(value), as_scalar(value)
        try:
            default = socket.default_value
            if hasattr(default, "__len__") and rgb is not None:
                socket.default_value = tuple((rgb + (1.0,) * 4)[: len(default)])
            elif scalar is not None:
                socket.default_value = scalar
            else:
                notes.append(f"cannot use {value!r} for {channel!r}")
        except Exception:
            notes.append(f"cannot set {channel!r} on the Principled BSDF")

    for channel, path in definition.textures.items():
        socket = _find_socket(bsdf, _BLENDER_CHANNELS.get(channel, ()))
        if socket is None:
            notes.append(f"Principled BSDF has no channel for {channel!r}")
            continue
        image = bpy.data.images.load(path, check_existing=True)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        source = "Color" if channel in COLOR_CHANNELS else "Alpha"
        tree.links.new(node.outputs[source], socket)

    return material, notes


def import_look(
    look: Look,
    resolver=None,
    obj=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
) -> LookApplication:
    """Apply ``look`` to the selected meshes using ``resolver``.

    ``resolver`` maps a binding's hex material address to a
    ``kur1ous.dcc._look.MaterialDef`` (a mapping or a callable), and comes second so
    that ``import_look(look, {hex: material_def})`` reads naturally. Passing none
    raises the format-gap error, because a binding holds only content addresses.
    ``obj`` follows :func:`export_model`. ``strict`` raises when a planned slot could
    not be built.
    """
    if resolver is None:
        raise cannot_apply("Blender")
    bpy = _require_bpy()

    meshes = _gather_meshes(bpy, obj)
    targets = [(mesh_obj.name, [slot.name or "" for slot in mesh_obj.material_slots]) for mesh_obj in meshes]
    report = look_report(look, targets, policy)
    objects = {mesh_obj.name: mesh_obj for mesh_obj in meshes}

    applied = []
    skipped = []
    notes = []
    for target in report.targets:
        mesh_obj = objects.get(target.model)
        for entry in target.slots:
            definition = resolve_material(resolver, entry.material, entry.slot)
            if definition is None:
                skipped.append((target.model, entry.slot, f"no material for {entry.material}"))
                continue
            material, channel_notes = _apply_material_def(bpy, entry.slot, definition)
            if mesh_obj is not None:
                for material_slot in mesh_obj.material_slots:
                    if (material_slot.name or "") == entry.slot:
                        material_slot.material = material
            applied.append((target.model, entry.slot, entry.material))
            notes.extend((target.model, entry.slot, note) for note in channel_notes)

    result = LookApplication(report=report, applied=applied, skipped=skipped, notes=notes)
    if strict and not result.complete:
        raise ValueError(
            "Blender: look could not be fully applied:\n  "
            + "\n  ".join(f"{target} {slot}: {reason}" for target, slot, reason in skipped)
        )
    return result


def register():
    """Register the add-on (called by Blender when enabled)."""
    bpy = _require_bpy()
    global _registered_classes

    class KUR1OUS_OT_export_model(bpy.types.Operator):
        bl_idname = "kur1ous.export_model"
        bl_label = "Export .krsm Model"
        bl_description = (
            "Export the selected objects to content-addressed .krsm models; "
            "empties, collection empties and collections export every mesh under them"
        )
        bl_options = {"REGISTER"}
        filename_ext = ".krsm"

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        up_axis: bpy.props.EnumProperty(
            name="Up Axis",
            description="Scene up axis to convert from",
            items=[("Z", "Z Up (Blender)", ""), ("Y", "Y Up", "")],
            default="Z",
        )

        encoding: bpy.props.EnumProperty(
            name="Encoding",
            description="Geometry codec",
            items=[("ascii", "ASCII (readable)", ""), ("binary", "Binary (compact)", "")],
            default="ascii",
        )

        @classmethod
        def poll(cls, context):
            if getattr(context, "selected_objects", None):
                return True
            return getattr(context, "active_object", None) is not None

        def invoke(self, context, event):
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            if not self.filepath:
                self.report({"ERROR"}, "Set a file path first")
                return {"CANCELLED"}
            targets = list(getattr(context, "selected_objects", None) or [])
            if not targets:
                active = getattr(context, "active_object", None)
                targets = [active] if active is not None else None
            try:
                models = export_model(targets, self.filepath, self.encoding)
            except (ValueError, OSError, RuntimeError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            geometry_bytes = sum(model.geometry_size for model in models)
            self.report(
                {"INFO"},
                f"Exported {len(models)} model(s) from {len(targets or [])} object(s): "
                f"{geometry_bytes} geometry bytes",
            )
            return {"FINISHED"}

    class KUR1OUS_OT_import_model(bpy.types.Operator):
        bl_idname = "kur1ous.import_model"
        bl_label = "Import .krsm Model"
        bl_description = "Rebuild a mesh from a .krsm model + its .krsgeo geometry"
        bl_options = {"REGISTER"}
        filename_ext = ".krsm"

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        up_axis: bpy.props.EnumProperty(
            name="Up Axis",
            description="Scene up axis to convert to",
            items=[("Z", "Z Up (Blender)", ""), ("Y", "Y Up", "")],
            default="Z",
        )

        def invoke(self, context, event):
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            if not self.filepath:
                self.report({"ERROR"}, "Set a file path first")
                return {"CANCELLED"}
            try:
                obj = import_model(self.filepath, self.up_axis)
            except (ValueError, OSError, RuntimeError, KeyError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report({"INFO"}, f"Imported {obj.name!r}")
            return {"FINISHED"}

    class KUR1OUS_PT_panel(bpy.types.Panel):
        bl_idname = "KUR1OUS_PT_panel"
        bl_label = "Kur1ous"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Kur1ous"

        def draw(self, context):
            layout = self.layout
            active = context.active_object
            selected = list(getattr(context, "selected_objects", None) or [])
            layout.label(text="Active: " + (active.name if active else "None"))
            layout.label(text=f"Selected: {len(selected)} object(s)")
            layout.operator("kur1ous.import_model")
            layout.operator("kur1ous.export_model")

    _registered_classes = [
        KUR1OUS_OT_export_model,
        KUR1OUS_OT_import_model,
        KUR1OUS_PT_panel,
    ]
    for cls in _registered_classes:
        bpy.utils.register_class(cls)


def unregister():
    """Unregister the add-on (called when Blender disables it)."""
    bpy = _require_bpy()
    for cls in reversed(_registered_classes):
        bpy.utils.unregister_class(cls)
    _registered_classes.clear()
