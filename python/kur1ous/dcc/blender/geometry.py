"""Blender geometry, collection/hierarchy traversal, armature math and skin-weight helpers."""

from __future__ import annotations

from collections import deque

from kur1ous.host import BaseGeometryAdapter, require_host_module

from .dataclass import BLENDER_CONFIG


def posed_armature_matrix(parent_matrix, flat):
    """A joint's canonical local transform as an armature-space pose, parent composed."""
    from mathutils import Matrix

    return parent_matrix @ Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])


def local_from_armature_matrix(parent_matrix, matrix):
    """The inverse: an armature-space pose as the joint's canonical local transform."""
    return parent_matrix.inverted() @ matrix


def _require_bpy():
    return require_host_module("bpy", "Blender")


def _scene_basis():
    """Blender's Z-up, column-vector change of basis from canonical axes."""
    from mathutils import Matrix

    return Matrix(
        [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, -1.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )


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


def _is_exportable_mesh(obj, *, include_hidden: bool = False) -> bool:
    """True when ``obj`` is a MESH eligible for export."""
    if getattr(obj, "type", None) != "MESH":
        return False
    if not include_hidden:
        if bool(getattr(obj, "hide_render", False)):
            return False
        visible_get = getattr(obj, "visible_get", None)
        if callable(visible_get) and not visible_get():
            return False
    return True


def _iter_collection_meshes(collection, *, include_hidden: bool = False):
    """Yield the MESH objects in ``collection`` and its child collections."""
    for member in getattr(collection, "objects", None) or []:
        if _is_exportable_mesh(member, include_hidden=include_hidden):
            yield member
    for child in getattr(collection, "children", None) or []:
        yield from _iter_collection_meshes(child, include_hidden=include_hidden)


def _descendant_objects(obj):
    """Breadth-first descendants of ``obj``, with a fallback for older Blender."""
    recursive = getattr(obj, "children_recursive", None)
    if recursive is not None:
        return list(recursive)
    out = []
    queue = deque(getattr(obj, "children", None) or [])
    while queue:
        child = queue.popleft()
        out.append(child)
        queue.extend(getattr(child, "children", None) or [])
    return out


def _gather_meshes(bpy, target, *, include_hidden: bool = False):
    """Return the MESH objects reachable from ``target``, de-duplicated."""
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
            for member in _iter_collection_meshes(obj, include_hidden=include_hidden):
                add(member)
            return
        if _is_exportable_mesh(obj, include_hidden=include_hidden):
            add(obj)
        instance = getattr(obj, "instance_collection", None)
        if instance is not None:
            for member in _iter_collection_meshes(instance, include_hidden=include_hidden):
                add(member)
        for child in _descendant_objects(obj):
            if _is_exportable_mesh(child, include_hidden=include_hidden):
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


def _material_slots_from_mesh(obj, mesh):
    """Return ``(slot_names, face_slots)`` read from an evaluated Blender mesh."""
    np = _numpy()
    ev_mats = list(getattr(mesh, "materials", None) or ())
    if ev_mats:
        slot_names = [mat.name if mat is not None else "" for mat in ev_mats]
    else:
        obj_slots = getattr(obj, "material_slots", None) or ()
        slot_names = [slot.name or "" for slot in obj_slots]

    poly_count = len(mesh.polygons)
    if not slot_names or poly_count == 0:
        return slot_names, None

    face_slots = np.empty(poly_count, dtype=np.int32)
    mesh.polygons.foreach_get("material_index", face_slots)
    face_slots = np.clip(face_slots, 0, len(slot_names) - 1)
    return slot_names, face_slots


def _extract_mesh_geometry(obj):
    """Pull positions, topology, active UVs, and material slots in one evaluated pass."""
    np = _numpy()
    bpy = _require_bpy()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        vert_count = len(mesh.vertices)
        poly_count = len(mesh.polygons)
        loop_count = len(mesh.loops)

        verts = np.empty(vert_count * 3, dtype=np.float32)
        if vert_count > 0:
            mesh.vertices.foreach_get("co", verts)

        offsets = np.empty(poly_count + 1, dtype=np.int32)
        if poly_count > 0:
            loop_start = np.empty(poly_count, dtype=np.int32)
            mesh.polygons.foreach_get("loop_start", loop_start)
            offsets[:-1] = loop_start
        offsets[-1] = loop_count

        loop_verts = np.empty(loop_count, dtype=np.int32)
        if loop_count > 0:
            mesh.loops.foreach_get("vertex_index", loop_verts)

        corner_uvs = None
        if loop_count > 0 and mesh.uv_layers.active is not None:
            corner_uvs = np.empty(loop_count * 2, dtype=np.float32)
            mesh.uv_layers.active.data.foreach_get("uv", corner_uvs)

        slot_names, face_slots = _material_slots_from_mesh(obj, mesh)
        return verts, offsets, loop_verts, corner_uvs, slot_names, face_slots
    finally:
        evaluated.to_mesh_clear()


def _extract_geometry(obj):
    """Pull positions, polygon topology and active UVs from the evaluated mesh."""
    np = _numpy()
    bpy = _require_bpy()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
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
    finally:
        evaluated.to_mesh_clear()


class BlenderGeometryAdapter(BaseGeometryAdapter):
    """Blender geometry adapter inheriting shared utilities and weight packing."""

    def require_runtime(self):
        return _require_bpy()

    def scene_unit_scale(self, runtime) -> float:
        return _scene_unit_scale(runtime)

    def read_weights(self, mesh):
        joints = [group.name for group in mesh.vertex_groups]
        slot_of = {group.index: slot for slot, group in enumerate(mesh.vertex_groups)}
        influences = len(joints)

        if influences == 0:
            return self.empty_weights()

        indices = []
        weights = []
        for vertex in mesh.data.vertices:
            by_slot = {
                slot_of[element.group]: float(element.weight)
                for element in vertex.groups
                if element.weight > 0.0 and element.group in slot_of
            }
            for slot in range(influences):
                indices.append(slot)
                weights.append(by_slot.get(slot, 0.0))
        return self.pack_weights(joints, indices, weights, influences)

    def write_weights(self, mesh, weights):
        joints = list(weights.get("joints") or [])
        for name in joints:
            if name not in mesh.vertex_groups:
                mesh.vertex_groups.new(name=name)

        influences = int(weights.get("influences") or 0)
        indices = list(weights.get("indices") or [])
        values = list(weights.get("weights") or [])
        if influences <= 0:
            return mesh

        for vertex_index in range(len(mesh.data.vertices)):
            for slot in range(influences):
                offset = vertex_index * influences + slot
                if offset >= len(indices):
                    break
                weight = values[offset] if offset < len(values) else 0.0
                if weight <= 0.0:
                    continue
                mesh.vertex_groups[joints[indices[offset]]].add(
                    [vertex_index], float(weight), "REPLACE"
                )
        return mesh


_GEOMETRY = BlenderGeometryAdapter()
# Ensure BLENDER_CONFIG stays referenced for default unit scale if needed.
_DEFAULT_UNIT_SCALE = BLENDER_CONFIG.default_metres_per_unit


def read_mesh_weights(mesh):
    """Read a mesh's vertex-group skin weights in rectangular joint-list order."""
    return _GEOMETRY.read_weights(mesh)


def write_mesh_weights(mesh, weights):
    """Apply skin weights to a mesh via vertex groups."""
    return _GEOMETRY.write_weights(mesh, weights)
