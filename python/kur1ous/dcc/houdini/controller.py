"""Houdini ``DccPlugin`` implementation."""

from __future__ import annotations

import os

from kur1ous.dcc._bake import channels_for
from kur1ous.host import BaseHostController, SkinWeights, register_plugin

from .dataclass import HOUDINI_CONFIG, HOUDINI_LIGHT_TYPES
from .geometry import (
    _DECODE_CODE,
    _DECODE_CODE_CACHE,
    _capture_sop_code,
    _collect_geometries,
    _extract_geometry,
    _install_hda,
    _joint_sop_code,
    _layout_parent_name,
    _obj_node,
    _require_hou,
    _scene_unit_scale,
    _world_matrix,
)
from .materials import (
    _apply_material_def,
    _assign_materials,
    _material_paths,
    _material_slot_map,
    profile_for_material,
    read_scene_materials,
    shader_profile,
)


@register_plugin
class HoudiniPlugin(BaseHostController):
    """Houdini: the hip's unit length, Y-up, row-vector transforms, one OBJ per placement."""

    config = HOUDINI_CONFIG
    persist_decrypted_geometry = True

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
        return read_scene_materials(_require_hou(), selection=selection, notes=notes)

    def look_material(self, slot, definition, **options):
        hou = _require_hou()
        chosen, hint_note = profile_for_material(definition, options.get("shader"))
        node, notes = _apply_material_def(
            hou, slot, definition, chosen, options.get("reuse_existing", True)
        )
        return node, list(notes) + ([hint_note] if hint_note else [])

    def assign_look_materials(self, model, mesh, materials, **options):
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
        hou = _require_hou()
        node = options.get("node")
        cache = options.get("cache", False)
        geometry_path = os.path.splitext(path)[0] + ".krsgeo"

        label = name or model.name

        if node is None:
            container = hou.node("/obj").createNode("geo", label)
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
        return _require_hou().node("/obj").createNode("null", name)

    def set_parent(self, child, parent):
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
        return [node for node in nodes if node.type().name() == "cam"]

    def create_camera(self, camera, name=None):
        hou = _require_hou()
        node = hou.node("/obj").createNode("cam", name or camera.name or "kur1ous_camera")
        node.parm("focal").set(float(camera.focal_length))
        node.parm("aperture").set(float(camera.sensor_width))
        node.parm("near").set(self.clip_to_scene(camera.near_clip))
        node.parm("far").set(self.clip_to_scene(camera.far_clip))
        projection = node.parm("projection")
        if projection is not None:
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
        camera.transform = self.camera_canonical_transform(_world_matrix(node), row_vector=False)
        return camera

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
                light_type.set(HOUDINI_LIGHT_TYPES.get(kind, "point"))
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

        color_tuple = (
            node.parmTuple("light_color").eval()
            if node.parmTuple("light_color")
            else (1.0, 1.0, 1.0)
        )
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
            intensity=float(node.parm("light_intensity").eval())
            if node.parm("light_intensity")
            else 1.0,
            exposure=float(node.parm("light_exposure").eval())
            if node.parm("light_exposure")
            else 0.0,
            color=(float(color_tuple[0]), float(color_tuple[1]), float(color_tuple[2])),
            color_map=color_map,
            transform=self.light_canonical_transform(_world_matrix(node), row_vector=False),
            **kwargs,
        )

    def iter_skeletons(self, selection=None):
        hou = _require_hou()
        nodes = list(selection) if selection else (hou.selectedNodes() or [])
        if not nodes:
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
                        transform=self.rig_canonical_transform(
                            list(point.attribValue("transform"))
                        ),
                    )
                )
        return Rig(name or "rig", joints)

    def set_frame(self, time):
        hou = _require_hou()
        hou.setFrame(int(round(float(time) * float(hou.fps()))))

    def read_animation(self, selection=None):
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
            return SkinWeights.empty(joints).to_dict()

        influences = attribute.size() // 2
        indices = []
        weights = []
        for point in geometry.points():
            raw = point.attribValue("boneCapture")
            for slot in range(influences):
                indices.append(int(round(raw[slot * 2])))
                weights.append(float(raw[slot * 2 + 1]))
        return SkinWeights(
            joints=joints, indices=indices, weights=weights, influences=influences
        ).to_dict()

    def write_weights(self, mesh, weights, skeleton=None):
        _require_hou()
        influences = int(weights.get("influences") or 0)
        indices = list(weights.get("indices") or [])
        values = list(weights.get("weights") or [])
        if influences <= 0:
            raise ValueError("cannot write weights with no influences")

        payload = []
        for point in range(len(indices) // influences):
            for slot in range(influences):
                offset = point * influences + slot
                payload.append(float(indices[offset]))
                payload.append(float(values[offset]))

        node = mesh.parent().createNode("python", f"{mesh.name()}_weights")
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

    # ------------------------------------------------------------------ optics fallbacks

    def tag_locked_node(self, node, locked):
        if node is None:
            return None
        hou = _require_hou()
        target = node
        if isinstance(node, str):
            target = hou.node(node)
        if target is None:
            return node
        try:
            for key, value in (
                ("kur1ous_locked", "1"),
                ("kur1ous_layer", str(locked.layer)),
                ("kur1ous_workspace", str(locked.workspace_id)),
                ("kur1ous_roles", ",".join(locked.roles)),
                ("kur1ous_reason", str(locked.reason)),
                ("kur1ous_source", str(locked.path or "")),
            ):
                parm = target.parm(key)
                if parm is None and hasattr(target, "addSpareParmTuple") and hasattr(hou, "StringParmTemplate"):
                    target.addSpareParmTuple(hou.StringParmTemplate(key, key, 1))
                    parm = target.parm(key)
                if parm is not None:
                    parm.set(value)
        except Exception:
            pass
        if hasattr(target, "setColor") and hasattr(hou, "Color"):
            try:
                target.setColor(hou.Color((0.85, 0.35, 0.2)))
            except Exception:
                pass
        return node

    def tag_locked_material(self, material, locked):
        return self.tag_locked_node(material, locked)

    def create_locked_placeholder(self, layer, name, locked, **options):
        del options
        hou = _require_hou()
        if layer == "geometry":
            container = hou.node("/obj").createNode("geo", name)
            self.tag_locked_node(container, locked)
            box = container.createNode("box", "locked_proxy")
            box.setDisplayFlag(True)
            box.setRenderFlag(True)
            return box.path()
        if layer == "cameras":
            from kur1ous.camera import Camera

            node = self.create_camera(Camera(name=name), name=name)
            return self.tag_locked_node(node, locked)
        node = self.create_empty(name)
        return self.tag_locked_node(node, locked)

    # ------------------------------------------------------------------ simulation caches

    def export_flip_cache(
        self,
        directory,
        node=None,
        frame_range=None,
        config=None,
        vdb_paths=None,
        name=None,
    ):
        from .simulation import export_flip_cache

        return export_flip_cache(
            directory,
            node=node,
            frame_range=frame_range,
            config=config,
            vdb_paths=vdb_paths,
            name=name,
        )

    def export_rbd_cache(
        self,
        directory,
        node=None,
        frame_range=None,
        impact_node=None,
        config=None,
        name=None,
        encoding="binary",
    ):
        from .simulation import export_rbd_cache

        return export_rbd_cache(
            directory,
            node=node,
            frame_range=frame_range,
            impact_node=impact_node,
            config=config,
            name=name,
            encoding=encoding,
        )
