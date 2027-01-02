"""Blender ``DccPlugin`` implementation."""

from __future__ import annotations

import math

from kur1ous.host import BaseHostController, register_plugin

from .dataclass import BLENDER_CONFIG, BLENDER_LIGHT_KINDS, BLENDER_LIGHT_TYPES
from .geometry import (
    _extract_geometry,
    _extract_mesh_geometry,
    _gather_meshes,
    _material_slots_from_mesh,
    _numpy,
    _require_bpy,
    _scene_basis,
    _scene_unit_scale,
    local_from_armature_matrix,
    posed_armature_matrix,
    read_mesh_weights,
    write_mesh_weights,
)
from .materials import (
    _apply_material_def,
    _blender_light_color_map,
    _blender_wire_light_color_map,
    read_scene_materials,
)


@register_plugin
class BlenderPlugin(BaseHostController):
    """Blender: metres, Z-up, column-vector transforms, collections and Empties."""

    config = BLENDER_CONFIG

    def metres_per_unit(self):
        return _scene_unit_scale(_require_bpy())

    def selection(self):
        return list(_require_bpy().context.selected_objects)

    def iter_meshes(self, selection=None):
        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            try:
                view_layer.update()
            except Exception:
                pass
        return _gather_meshes(bpy, selection)

    def mesh_name(self, mesh):
        return mesh.name

    def extract_geometry(self, mesh):
        return _extract_geometry(mesh)

    def mesh_geometry(self, mesh):
        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            try:
                view_layer.update()
            except Exception:
                pass
        return _extract_mesh_geometry(mesh)

    def world_matrix(self, mesh):
        return [float(mesh.matrix_world[i][j]) for i in range(4) for j in range(4)]

    def parent_name(self, mesh):
        return mesh.parent.name if mesh.parent else None

    def look_material(self, slot, definition, **options):
        bpy = _require_bpy()
        return _apply_material_def(bpy, slot, definition)

    def assign_look_materials(self, model, mesh, materials, **options):
        for slot, material in materials.items():
            for material_slot in mesh.material_slots:
                if (material_slot.name or "") == slot:
                    material_slot.material = material
        return []

    def create_model_mesh(
        self, model, verts_flat, offsets, indices, corner_uvs, face_slots, name=None, **options
    ):
        bpy = _require_bpy()
        np = _numpy()

        verts = np.asarray(verts_flat, dtype=np.float32).reshape(-1, 3)
        polys = [indices[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]
        label = name or model.name

        mesh = bpy.data.meshes.new(label)
        mesh.from_pydata(verts, [], polys)
        mesh.update()
        if corner_uvs is not None:
            uv_layer = mesh.uv_layers.new(name="UVMap")
            uv_layer.data.foreach_set("uv", np.asarray(corner_uvs, dtype=np.float32))

        for slot_name in model.material_slots:
            material_name = slot_name or f"{label}.slot"
            material = bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name)
            mesh.materials.append(material)

        if face_slots is not None:
            for polygon, slot in zip(mesh.polygons, face_slots):
                if 0 <= int(slot) < len(model.material_slots):
                    polygon.material_index = int(slot)

        obj = bpy.data.objects.new(label, mesh)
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

    def material_slots(self, mesh):
        evaluated_get = getattr(mesh, "evaluated_get", None)
        if callable(evaluated_get):
            bpy = _require_bpy()
            evaluated = evaluated_get(bpy.context.evaluated_depsgraph_get())
            ev_mesh = evaluated.to_mesh()
            try:
                return _material_slots_from_mesh(mesh, ev_mesh)
            finally:
                evaluated.to_mesh_clear()
        slot_names = [slot.name or "" for slot in mesh.material_slots]
        if not slot_names:
            return slot_names, None
        max_slot = len(slot_names) - 1
        return (
            slot_names,
            [max(0, min(max_slot, int(polygon.material_index))) for polygon in mesh.data.polygons],
        )

    def create_empty(self, name):
        bpy = _require_bpy()
        empty = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(empty)
        return empty

    def set_parent(self, child, parent):
        from mathutils import Matrix

        child.parent = parent
        child.matrix_parent_inverse = Matrix.Identity(4)
        return child

    def set_local_transform(self, node, matrix, parent=None):
        from mathutils import Matrix

        flat = list(matrix)
        if hasattr(node, "bone"):
            node.rotation_mode = "QUATERNION"
            parent_matrix = parent.matrix if parent is not None else Matrix.Identity(4)
            node.matrix = posed_armature_matrix(parent_matrix, flat)
            _require_bpy().context.view_layer.update()
            return

        translation, rotation, scale = Matrix(
            [flat[0:4], flat[4:8], flat[8:12], flat[12:16]]
        ).decompose()
        node.location = translation
        node.rotation_mode = "QUATERNION"
        node.rotation_quaternion = rotation
        node.scale = scale

    def iter_cameras(self, selection=None):
        bpy = _require_bpy()
        candidates = list(selection) if selection else list(bpy.context.selected_objects)
        return [obj for obj in candidates if obj.type == "CAMERA"]

    def create_camera(self, camera, name=None):
        from mathutils import Matrix

        bpy = _require_bpy()
        label = name or camera.name or "kur1ous_camera"
        data = bpy.data.cameras.new(label)
        node = bpy.data.objects.new(label, data)
        bpy.context.scene.collection.objects.link(node)
        data.lens = float(camera.focal_length)
        data.sensor_width = float(camera.sensor_width)
        data.clip_start = self.clip_to_scene(camera.near_clip)
        data.clip_end = self.clip_to_scene(camera.far_clip)
        data.type = "ORTHO" if str(camera.kind).lower().startswith("ortho") else "PERSP"
        flat = self.camera_scene_transform(camera)
        node.matrix_basis = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        return node

    def read_camera(self, node):
        from kur1ous.camera import Camera

        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        data = node.data
        camera = Camera(
            name=node.name,
            kind="orthographic" if data.type == "ORTHO" else "perspective",
            focal_length=float(data.lens),
            sensor_width=float(data.sensor_width),
            near_clip=self.clip_from_scene(data.clip_start),
            far_clip=self.clip_from_scene(data.clip_end),
        )
        camera.transform = self.camera_canonical_transform(
            [float(node.matrix_world[i][j]) for i in range(4) for j in range(4)]
        )
        return camera

    def iter_lights(self, selection=None):
        bpy = _require_bpy()
        candidates = list(selection) if selection else list(bpy.context.selected_objects)
        return [obj for obj in candidates if obj.type == "LIGHT"]

    def create_light(self, light, name=None):
        from mathutils import Matrix

        bpy = _require_bpy()
        label = name or light.name or "kur1ous_light"
        blender_type = BLENDER_LIGHT_TYPES.get(str(light.kind).lower(), "POINT")
        data = bpy.data.lights.new(label, type=blender_type)
        node = bpy.data.objects.new(label, data)
        bpy.context.scene.collection.objects.link(node)

        data.energy = float(light.intensity)
        data.color = tuple(float(c) for c in light.color[:3])
        if light.color_temperature is not None:
            if hasattr(data, "use_temperature"):
                data.use_temperature = True
            if hasattr(data, "temperature"):
                data.temperature = float(light.color_temperature)
        if light.color_map:
            _blender_wire_light_color_map(bpy, data, light.color_map)
        if hasattr(data, "exposure"):
            data.exposure = float(light.exposure)
        if blender_type == "AREA":
            if light.width is not None:
                data.size = self.clip_to_scene(light.width)
            if light.height is not None:
                data.shape = "RECTANGLE"
                data.size_y = self.clip_to_scene(light.height)
            if light.spread is not None and hasattr(data, "spread"):
                data.spread = math.radians(float(light.spread))
        elif blender_type == "SPOT":
            if light.cone_angle is not None:
                data.spot_size = math.radians(float(light.cone_angle))
            if light.penumbra_angle is not None and light.cone_angle:
                data.spot_blend = min(
                    1.0, max(0.0, float(light.penumbra_angle) / float(light.cone_angle))
                )

        flat = self.light_scene_transform(light)
        node.matrix_basis = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        return node

    def read_light(self, node):
        from kur1ous.light import Light

        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        data = node.data
        kind = BLENDER_LIGHT_KINDS.get(data.type, "point")
        color_map = None
        tree = getattr(data, "node_tree", None)
        if tree is not None and bool(getattr(data, "use_nodes", False)):
            color_map = _blender_light_color_map(tree)
        color_temperature = None
        if bool(getattr(data, "use_temperature", False)):
            color_temperature = float(getattr(data, "temperature", 0.0) or 0.0)
        kwargs = {}
        if data.type == "AREA":
            kwargs["width"] = self.clip_from_scene(data.size)
            kwargs["height"] = self.clip_from_scene(
                data.size_y if getattr(data, "shape", "SQUARE") == "RECTANGLE" else data.size
            )
            if hasattr(data, "spread"):
                kwargs["spread"] = math.degrees(float(data.spread))
        elif data.type == "SPOT":
            cone = math.degrees(float(data.spot_size))
            kwargs["cone_angle"] = cone
            kwargs["penumbra_angle"] = cone * float(data.spot_blend)

        return Light(
            name=node.name,
            kind=kind,
            intensity=float(data.energy),
            exposure=float(getattr(data, "exposure", 0.0)),
            color=tuple(float(c) for c in data.color[:3]),
            color_map=color_map,
            color_temperature=color_temperature,
            transform=self.light_canonical_transform(
                [float(node.matrix_world[i][j]) for i in range(4) for j in range(4)]
            ),
            **kwargs,
        )

    def iter_skeletons(self, selection=None):
        bpy = _require_bpy()
        candidates = list(selection) if selection else list(bpy.data.objects)
        resolved, seen = [], set()
        for candidate in candidates:
            armature = candidate if getattr(candidate, "type", None) == "ARMATURE" else None
            if armature is None:
                owner = getattr(candidate, "id_data", None)
                if owner is not None:
                    for obj in bpy.data.objects:
                        if getattr(obj, "type", None) == "ARMATURE" and obj.data is owner:
                            armature = obj
                            break
            if armature is not None and armature.as_pointer() not in seen:
                seen.add(armature.as_pointer())
                resolved.append(armature)
        return resolved

    def open_skeleton(self, name=None):
        bpy = _require_bpy()
        armature = bpy.data.armatures.new(name or "kur1ous_rig")
        node = bpy.data.objects.new(name or "kur1ous_rig", armature)
        collection = getattr(bpy.context, "collection", None) or bpy.context.scene.collection
        collection.objects.link(node)
        bpy.context.view_layer.objects.active = node
        bpy.ops.object.mode_set(mode="EDIT")
        return node

    def read_animation(self, selection=None):
        from mathutils import Matrix

        bpy = _require_bpy()
        fps = float(bpy.context.scene.render.fps)
        channels = {}

        for armature in self.iter_skeletons(selection):
            bpy.context.view_layer.objects.active = armature
            if bpy.context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            action = armature.animation_data.action if armature.animation_data else None
            if action is None:
                continue
            first, last = (int(value) for value in action.frame_range)
            for frame in range(first, last + 1):
                bpy.context.scene.frame_set(frame)
                time = frame / fps
                for bone in armature.pose.bones:
                    parent = bone.parent.matrix if bone.parent is not None else Matrix.Identity(4)
                    local = local_from_armature_matrix(parent, bone.matrix)
                    canonical = self.rig_canonical_transform(
                        [float(local[r][c]) for r in range(4) for c in range(4)]
                    )
                    translation, quaternion, scale = Matrix(
                        [canonical[0:4], canonical[4:8], canonical[8:12], canonical[12:16]]
                    ).decompose()
                    for channel, value in (
                        ("translations.x", translation[0]), ("translations.y", translation[1]),
                        ("translations.z", translation[2]),
                        ("rotations.qw", quaternion[0]), ("rotations.qx", quaternion[1]),
                        ("rotations.qy", quaternion[2]), ("rotations.qz", quaternion[3]),
                        ("scales.x", scale[0]), ("scales.y", scale[1]), ("scales.z", scale[2]),
                    ):
                        channels.setdefault((bone.name, channel), []).append((time, float(value)))
        return fps, channels

    def animation_targets(self, selection=None):
        bpy = _require_bpy()
        armatures = self.iter_skeletons(selection)
        if getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        targets = {}
        for armature in armatures:
            for bone in armature.pose.bones:
                targets[bone.name] = bone
        return targets

    def set_frame_rate(self, fps):
        _require_bpy().context.scene.render.fps = int(round(fps))

    def set_frame(self, time):
        bpy = _require_bpy()
        bpy.context.scene.frame_set(int(round(time * bpy.context.scene.render.fps)))

    def key_transform(self, node, time, matrix=None, parent=None):
        _require_bpy()
        for path in ("location", "rotation_quaternion", "scale"):
            node.keyframe_insert(data_path=path)

    def create_joint(self, joint, parent=None, skeleton=None):
        from mathutils import Matrix

        armature = skeleton if skeleton is not None else self.open_skeleton()
        bone = armature.data.edit_bones.new(joint.name)
        parent_matrix = parent.matrix if parent is not None else Matrix.Identity(4)
        if parent is not None:
            bone.parent = parent
            bone.use_connect = False
        flat = self.rig_scene_transform(joint)
        target = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        if parent is not None:
            basis = _scene_basis()
            target = basis.inverted() @ target @ basis
        bone.matrix = parent_matrix @ target
        if bone.length == 0.0:
            scale = self.metres_per_unit() or 1.0
            bone.length = 0.1 / scale
        return bone

    def read_skeleton(self, nodes, name=None):
        from kur1ous.rig import Joint, Rig

        bpy = _require_bpy()
        armatures = self.iter_skeletons(nodes) or list(nodes)
        if getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        joints = []
        for armature in armatures:
            for bone in armature.data.bones:
                parent = bone.parent
                local = bone.matrix_local
                if parent is not None:
                    local = parent.matrix_local.inverted() @ local
                else:
                    local = _scene_basis().inverted() @ local
                flat = [local[i][j] for i in range(4) for j in range(4)]
                scale = self.metres_per_unit()
                for index in (3, 7, 11):
                    flat[index] *= scale
                joints.append(
                    Joint(
                        name=bone.name,
                        parent=parent.name if parent is not None else None,
                        transform=flat,
                    )
                )
        return Rig(name or "rig", joints)

    def read_weights(self, mesh):
        return read_mesh_weights(mesh)

    def write_weights(self, mesh, weights):
        return write_mesh_weights(mesh, weights)

    def read_materials(self, selection=None, notes=None, texture_directory=None):
        return read_scene_materials(
            _require_bpy(),
            selection=selection,
            notes=notes,
            texture_directory=texture_directory,
        )

    def iter_targets(self, selection=None):
        return [
            (mesh.name, [slot.name for slot in mesh.material_slots])
            for mesh in self.iter_meshes(selection)
        ]

    # ------------------------------------------------------------------ optics fallbacks

    def tag_locked_node(self, node, locked):
        if node is None:
            return None
        try:
            node["kur1ous_locked"] = True
            node["kur1ous_layer"] = locked.layer
            node["kur1ous_workspace"] = locked.workspace_id
            node["kur1ous_roles"] = ",".join(locked.roles)
            node["kur1ous_reason"] = locked.reason
            if locked.path:
                node["kur1ous_source"] = locked.path
        except (TypeError, AttributeError):
            pass
        return node

    def tag_locked_material(self, material, locked):
        if material is None:
            return None
        try:
            material["kur1ous_locked"] = True
            material["kur1ous_layer"] = locked.layer
            material["kur1ous_workspace"] = locked.workspace_id
            material["kur1ous_roles"] = ",".join(locked.roles)
            material["kur1ous_reason"] = locked.reason
        except (TypeError, AttributeError):
            pass
        return material

    def create_locked_placeholder(self, layer, name, locked, **options):
        del options
        if layer == "cameras":
            from kur1ous.camera import Camera

            node = self.create_camera(Camera(name=name), name=name)
            return self.tag_locked_node(node, locked)
        node = self.create_empty(name)
        display_map = {
            "geometry": "CUBE",
            "rig": "ARROWS",
            "layout": "PLAIN_AXES",
            "light": "PLAIN_AXES",
        }
        display_type = display_map.get(layer, "PLAIN_AXES")
        try:
            node.empty_display_type = display_type
        except AttributeError:
            pass
        return self.tag_locked_node(node, locked)

    # ------------------------------------------------------------------ simulation caches

    def export_rbd_cache(
        self,
        directory,
        objects=None,
        frame_range=None,
        bake=True,
        config=None,
        name=None,
        encoding="binary",
        impulse_threshold=0.5,
    ):
        from .simulation import export_rbd_cache

        return export_rbd_cache(
            directory,
            objects=objects,
            frame_range=frame_range,
            bake=bake,
            config=config,
            name=name,
            encoding=encoding,
            impulse_threshold=impulse_threshold,
        )

    def export_flip_cache(
        self,
        directory,
        obj=None,
        particle_system=None,
        frame_range=None,
        config=None,
        vdb_paths=None,
        name=None,
    ):
        from .simulation import export_flip_cache

        return export_flip_cache(
            directory,
            obj=obj,
            particle_system=particle_system,
            frame_range=frame_range,
            config=config,
            vdb_paths=vdb_paths,
            name=name,
        )
