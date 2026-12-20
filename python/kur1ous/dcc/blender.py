"""Blender integration.

Importing this module does not require ``bpy`` — the DCC package is only
imported inside the functions that need it. Loaded as a Blender add-on it
registers operators and a sidebar panel for models, looks, lights, cameras,
rigs, animation, layouts and MaterialX.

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

from kur1ous.assigner import AssignmentReport, MatchPolicy  # noqa: E402
from kur1ous.dcc._look import (  # noqa: E402
    DEFAULT_POLICY,
    LookApplication,
    as_rgb,
    as_scalar,
)
from kur1ous.look import Look  # noqa: E402
from kur1ous.dcc._plugin import DccPlugin, register as register_plugin  # noqa: E402
from kur1ous.dcc import plugin_actions as _actions  # noqa: E402

bl_info = {
    "name": "Kur1ous",
    "author": "Kayla Man",
    "version": (0, 1, 1),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar > Kur1ous",
    "category": "Import-Export",
    "description": "Import/export models, looks, lights, cameras, rigs, animation and MaterialX",
}

_registered_classes = []


def posed_armature_matrix(parent_matrix, flat):
    """A joint's canonical local transform as an armature-space pose, parent composed.

    This is the arithmetic `create_joint` uses to place an edit bone, which is the only Blender bone
    code in this project a test has passed. A pose bone's `matrix` is the same quantity as an edit
    bone's, so placement and animation are one expression - and nothing is conjugated by hand,
    because Blender decomposes the assignment itself. The earlier version did conjugate, and the
    stress probe showed the result was in the wrong frame: the rig is Z-up, so an asserted "armature
    y of one metre" was the wrong expectation in the first place.
    """
    from mathutils import Matrix

    return parent_matrix @ Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])


def local_from_armature_matrix(parent_matrix, matrix):
    """The inverse: an armature-space pose as the joint's canonical local transform.

    The composition `read_skeleton` already makes for a child, and the same one `read_animation`
    needs: one expression, used by both readers.
    """
    return parent_matrix.inverted() @ matrix


def _require_bpy():
    try:
        import bpy  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Blender
        raise RuntimeError("bpy is only available inside Blender") from exc
    return bpy


# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = "meters"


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


def export_model(obj, path: str, encoding: str = "ascii", layout=None, bake=None):
    """Export one mesh, or every mesh under ``obj``, as ``.krsm`` model(s).

    ``obj`` may be a mesh, a parent empty, a collection, a list of those, or ``None`` for the
    current selection. One mesh writes exactly ``path``; several write ``<stem>_<mesh>.krsm``
    beside it.

    ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out and leaves
    the placement in the layout instead of baking it into the geometry; ``bake="world"`` keeps
    the world placement, which is the default with no layout. The work itself is shared — see
    :class:`kur1ous.dcc._plugin.DccPlugin`.
    """
    return _PLUGIN.export_model(path, encoding, obj, layout, bake)


def import_model(path: str, up_axis: str = "Z"):
    """Import a ``.krsm`` + ``.krsgeo`` pair; the orchestration is in :meth:`DccPlugin.import_model`."""
    return _PLUGIN.import_model(path, up_axis=up_axis)


def import_layout(path, models=None):
    """Place a ``.krsly`` layout's models into the scene, parents first.

    A node with no model becomes an Empty for its children. Returns ``{node name: object}``.
    Shared with every other host.
    """
    return _PLUGIN.import_layout(path, models)


def plan_look_for_layout(
    look: Look, layout, models=None, policy: MatchPolicy = DEFAULT_POLICY
) -> AssignmentReport:
    """Plan one look across a whole ``.krsly``, without importing it first."""
    return _PLUGIN.plan_look_for_layout(look, layout, models, policy)


def plan_look(look: Look, obj=None, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to ``obj``, or to the selection, would assign."""
    return _PLUGIN.plan_look(look, policy, obj)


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

#: OpenPBR surface input -> Principled BSDF socket names. Blender 5.2 has no separate OpenPBR
#: node: the Principled BSDF is the adapter, so its OpenPBR-named sockets carry the profile.
_BLENDER_OPENPBR_SOCKETS = {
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
_BLENDER_OPENPBR_DEFAULTS = {
    "coat_roughness": 0.03,
    "coat_ior": 1.5,
    "subsurface_radius": (1.0, 0.2, 0.1),
    "thin_film_thickness": 0.0,
    "thin_film_ior": 1.33,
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


def _set_blender_colorspace(image, colorspace):
    """Apply canonical `'srgb'` or `'raw'` colour space to a Blender image safely."""
    settings = getattr(image, "colorspace_settings", None)
    if settings is None:
        return
    wanted = "Non-Color" if str(colorspace).lower() in {"raw", "non-color", "linear"} else "sRGB"
    try:
        settings.name = wanted
    except Exception:
        pass


def _blender_openpbr_notes(tree, bsdf):
    """OpenPBR inputs a Principled BSDF exposes that ``.krsmt`` cannot carry, as notes.

    Only the unsupported inputs are gathered, so the canonical capture stays exactly what
    ``read_materials`` already writes; a value equal to Blender's own default (or the OpenPBR
    default) is not reported, and a texture wired into one is.
    """
    from kur1ous import openpbr as openpbr_profile

    inputs = {}
    textures = {}
    for input_name, socket_names in _BLENDER_OPENPBR_SOCKETS.items():
        if input_name not in openpbr_profile.OPENPBR_INPUTS:
            continue
        if input_name in openpbr_profile.OPENPBR_TO_CANONICAL:
            continue
        socket = _find_socket(bsdf, socket_names)
        if socket is None:
            continue
        source = next((link.from_node for link in tree.links if link.to_socket == socket), None)
        if source is not None and getattr(source, "type", "") == "TEX_IMAGE":
            image = getattr(source, "image", None)
            path = getattr(image, "filepath", "")
            if path:
                textures[input_name] = str(path)
            continue
        default = getattr(socket, "default_value", None)
        if default is None:
            continue
        if hasattr(default, "__len__"):
            values = [float(component) for component in list(default)]
            inputs[input_name] = values[:3] if len(values) == 4 else values
        elif isinstance(default, bool):
            inputs[input_name] = default
        else:
            inputs[input_name] = float(default)
    defaults = dict(openpbr_profile.DEFAULTS)
    defaults.update(_BLENDER_OPENPBR_DEFAULTS)
    capture = openpbr_profile.from_openpbr(
        inputs, textures, shader="principled", defaults=defaults
    )
    return capture.notes


def _blender_light_color_map(tree):
    """The image path driving a light's Emission Colour through its node tree, if any."""
    if tree is None:
        return None
    emission = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeEmission"), None)
    if emission is None:
        return None
    seen = set()
    pending = [emission.inputs["Color"]]
    while pending:
        socket = pending.pop(0)
        if id(socket) in seen:
            continue
        seen.add(id(socket))
        for link in tree.links:
            if link.to_socket != socket:
                continue
            source = link.from_node
            if source.type == "TEX_IMAGE":
                image = getattr(source, "image", None)
                path = getattr(image, "filepath", "")
                if path:
                    return str(path)
            else:
                pending.extend(list(link.from_node.inputs))
    return None


def _blender_wire_light_color_map(bpy, data, path):
    """Wire a colour-map image into a light's Emission Colour (Blender 5.2 light nodes)."""
    try:
        data.use_nodes = True
    except Exception:
        pass
    tree = getattr(data, "node_tree", None)
    if tree is None:
        return
    emission = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeEmission"), None)
    output = next((node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputLight"), None)
    if emission is None:
        emission = tree.nodes.new("ShaderNodeEmission")
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputLight")
    if not any(link.to_node is output for link in tree.links):
        tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    image = bpy.data.images.load(path, check_existing=True)
    texture = next((node for node in tree.nodes if node.name == "kur1ous_color_map"), None)
    if texture is None:
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.name = "kur1ous_color_map"
    texture.image = image
    tree.links.new(texture.outputs["Color"], emission.inputs["Color"])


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
        if channel == "emission":
            strength = _find_socket(bsdf, ("Emission Strength",))
            if strength is not None:
                try:
                    strength.default_value = 1.0
                except Exception:
                    notes.append("cannot set the Principled emission strength")

    for channel, path in definition.textures.items():
        if channel in {"normal", "bump"}:
            normal_socket = _find_socket(bsdf, ("Normal",))
            if normal_socket is None:
                notes.append(f"Principled BSDF has no channel for {channel!r}")
                continue
            image = bpy.data.images.load(path, check_existing=True)
            _set_blender_colorspace(image, definition.colorspace(channel))
            tex_node = tree.nodes.new("ShaderNodeTexImage")
            tex_node.image = image
            if channel == "normal":
                map_node = tree.nodes.new("ShaderNodeNormalMap")
                tree.links.new(tex_node.outputs["Color"], map_node.inputs["Color"])
                tree.links.new(map_node.outputs["Normal"], normal_socket)
            else:
                bump_node = tree.nodes.new("ShaderNodeBump")
                tree.links.new(tex_node.outputs["Color"], bump_node.inputs["Height"])
                tree.links.new(bump_node.outputs["Normal"], normal_socket)
            continue
        if channel == "displacement":
            disp_socket = _find_socket(output, ("Displacement",))
            if disp_socket is None:
                notes.append("Material Output has no Displacement socket")
                continue
            image = bpy.data.images.load(path, check_existing=True)
            _set_blender_colorspace(image, definition.colorspace(channel))
            tex_node = tree.nodes.new("ShaderNodeTexImage")
            tex_node.image = image
            disp_node = tree.nodes.new("ShaderNodeDisplacement")
            tree.links.new(tex_node.outputs["Color"], disp_node.inputs["Height"])
            tree.links.new(disp_node.outputs["Displacement"], disp_socket)
            continue
        socket = _find_socket(bsdf, _BLENDER_CHANNELS.get(channel, ()))
        if socket is None:
            notes.append(f"Principled BSDF has no channel for {channel!r}")
            continue
        image = bpy.data.images.load(path, check_existing=True)
        _set_blender_colorspace(image, definition.colorspace(channel))
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        source = "Alpha" if channel == "opacity" else "Color"
        tree.links.new(node.outputs[source], socket)

    return material, notes


def import_look(
    look: Look,
    resolver=None,
    obj=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
) -> LookApplication:
    """Apply ``look`` to ``obj`` (or the selection); the orchestration is in :meth:`DccPlugin.import_look`."""
    return _PLUGIN.import_look(look, resolver, selection=obj, policy=policy, strict=strict)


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

    class KUR1OUS_OT_action(bpy.types.Operator):
        bl_idname = "kur1ous.action"
        bl_label = "Kur1ous Action"
        bl_description = "Run a Kur1ous import or export operation"
        bl_options = {"REGISTER"}

        action: bpy.props.EnumProperty(
            name="Action",
            description="The catalogue operation to run",
            items=[
                (spec.key, spec.label, spec.description)
                for spec in _actions.ACTIONS
            ],
            default=_actions.ACTIONS[0].key,
        )

        filepath: bpy.props.StringProperty(
            name="File Path",
            subtype="FILE_PATH",
            default="",
        )

        directory: bpy.props.StringProperty(
            name="Directory",
            subtype="DIR_PATH",
            default="",
        )

        def invoke(self, context, event):
            spec = _actions.action_by_key(self.action)
            if spec.kind == "directory":
                context.window_manager.invoke_props_dialog(self)
            else:
                context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            spec = _actions.action_by_key(self.action)
            path = self.directory if spec.kind == "directory" else self.filepath
            if not path:
                self.report({"ERROR"}, "Set a path first")
                return {"CANCELLED"}
            try:
                _actions.run_action("blender", self.action, path)
            except Exception as exc:  # noqa: BLE001 - report host failures in Blender's UI
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report({"INFO"}, f"{spec.label.rstrip('.')}: done")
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
            layout.separator()
            layout.label(text="More operations")
            for spec in _actions.ACTIONS:
                if spec.key in ("import_model", "export_model"):
                    continue
                operator = layout.operator("kur1ous.action", text=spec.label)
                operator.action = spec.key

    _registered_classes = [
        KUR1OUS_OT_export_model,
        KUR1OUS_OT_import_model,
        KUR1OUS_OT_action,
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


@register_plugin
class BlenderPlugin(DccPlugin):
    """Blender: metres, Z-up, column-vector transforms, collections and Empties."""

    name = "blender"
    up_axis = "Z"
    row_vector = False

    def metres_per_unit(self):
        return _scene_unit_scale(_require_bpy())

    def selection(self):
        return list(_require_bpy().context.selected_objects)

    def iter_meshes(self, selection=None):
        bpy = _require_bpy()
        # `matrix_world` is only recomputed by a depsgraph evaluation, so an object moved or
        # parented through the API would otherwise export a stale transform.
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
        # The evaluated mesh is only current after the depsgraph has run; export_cache calls
        # this once per frame, so update the view layer before reading geometry or transforms.
        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            try:
                view_layer.update()
            except Exception:
                pass
        return super().mesh_geometry(mesh)

    def world_matrix(self, mesh):
        # Row-major and already column-vector: Blender's own convention.
        return [float(mesh.matrix_world[i][j]) for i in range(4) for j in range(4)]

    def parent_name(self, mesh):
        return mesh.parent.name if mesh.parent else None


    def look_material(self, slot, definition, **options):
        """Build a Blender material from one definition."""
        bpy = _require_bpy()
        return _apply_material_def(bpy, slot, definition)

    def assign_look_materials(self, model, mesh, materials, **options):
        """Set each built material on the slot of the same name."""
        for slot, material in materials.items():
            for material_slot in mesh.material_slots:
                if (material_slot.name or "") == slot:
                    material_slot.material = material
        return []

    def create_model_mesh(
        self, model, verts_flat, offsets, indices, corner_uvs, face_slots, name=None, **options
    ):
        """Build the mesh, its material slots and its per-face assignment; select and activate it."""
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
            # Reuse a slot's material by name: a second instance of the same model must not
            # create skin.001 / skin.002, or the slot no longer matches the look's material.
            material = bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name)
            mesh.materials.append(material)

        # Per-face materials, when the sidecar recorded them. With no mapping every polygon keeps
        # index 0, which is exactly "all faces use slot 0".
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
        # Blender's per-polygon material index already indexes the recorded slots.
        return (
            [slot.name for slot in mesh.material_slots],
            [int(polygon.material_index) for polygon in mesh.data.polygons],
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
            # A pose bone: `matrix` is armature-space, the same quantity `create_joint` assigns to
            # an edit bone, so the placement arithmetic applies unchanged. The decomposition below
            # would be wrong here - a pose bone's `location` is rest-relative and in the bone's own
            # space, so a canonical transform written into it lands in the wrong frame, which the
            # stress probe measured as location (0, 0, 1) for a metre along canonical Y.
            node.rotation_mode = "QUATERNION"
            parent_matrix = parent.matrix if parent is not None else Matrix.Identity(4)
            node.matrix = posed_armature_matrix(parent_matrix, flat)
            _require_bpy().context.view_layer.update()
            return

        translation, rotation, scale = Matrix(
            [flat[0:4], flat[4:8], flat[8:12], flat[12:16]]
        ).decompose()
        # Location/rotation/scale rather than a matrix: those are unambiguously local to the
        # parent, whereas matrix_world is derived and lags until a depsgraph evaluation.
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
        # Blender is millimetres for both, and its clips are in scene units.
        data.lens = float(camera.focal_length)
        data.sensor_width = float(camera.sensor_width)
        data.clip_start = self.clip_to_scene(camera.near_clip)
        data.clip_end = self.clip_to_scene(camera.far_clip)
        data.type = "ORTHO" if str(camera.kind).lower().startswith("ortho") else "PERSP"
        flat = self.camera_scene_transform(camera)
        node.matrix_basis = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        # matrix_world is derived, so it lags until the depsgraph runs; anything reading it
        # back before that sees the previous value.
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

    _BLENDER_LIGHT_TYPES = {
        "area": "AREA",
        "directional": "SUN",
        "point": "POINT",
        "spot": "SPOT",
        "dome": "AREA",
    }
    _BLENDER_LIGHT_KINDS = {
        "AREA": "area",
        "SUN": "directional",
        "POINT": "point",
        "SPOT": "spot",
    }

    def iter_lights(self, selection=None):
        bpy = _require_bpy()
        candidates = list(selection) if selection else list(bpy.context.selected_objects)
        return [obj for obj in candidates if obj.type == "LIGHT"]

    def create_light(self, light, name=None):
        import math
        from mathutils import Matrix

        bpy = _require_bpy()
        label = name or light.name or "kur1ous_light"
        blender_type = self._BLENDER_LIGHT_TYPES.get(str(light.kind).lower(), "POINT")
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
                data.spot_blend = min(1.0, max(0.0, float(light.penumbra_angle) / float(light.cone_angle)))

        flat = self.light_scene_transform(light)
        node.matrix_basis = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        return node

    def read_light(self, node):
        import math
        from kur1ous.light import Light

        bpy = _require_bpy()
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        data = node.data
        kind = self._BLENDER_LIGHT_KINDS.get(data.type, "point")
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
        # A selection can hold edit bones: import_rig returns them, and a bone has no `type` of its
        # own - its armature does. Resolving instead of demanding one kind of handle is what lets a
        # host-agnostic test hand import_rig's own return value straight back in, which is how the
        # animation suite is written.
        resolved, seen = [], set()
        for candidate in candidates:
            armature = candidate if getattr(candidate, "type", None) == "ARMATURE" else None
            if armature is None:
                # A bone's `id_data` is the Armature *data-block*, which has no `.type` of its own;
                # the object that owns it is what carries a type and a pose. So the lookup goes
                # through the scene's objects rather than the data-block.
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
        """One armature object to hold the bones, entered in edit mode.

        Probed: `edit_bones` only exists in edit mode, and entering it needs the object active.
        """
        bpy = _require_bpy()
        armature = bpy.data.armatures.new(name or "kur1ous_rig")
        node = bpy.data.objects.new(name or "kur1ous_rig", armature)
        collection = getattr(bpy.context, "collection", None) or bpy.context.scene.collection
        collection.objects.link(node)
        bpy.context.view_layer.objects.active = node
        bpy.ops.object.mode_set(mode="EDIT")
        return node

    def read_animation(self, selection=None):
        """Read this scene's bone animation as canonical scalar channels.

        Probed: keys live in the object's action and `scene.render.fps` is the rate, so frames become
        canonical seconds by division. The channels are **baked** frame by frame, each bone's
        armature-space matrix going back through the inverse of the placement arithmetic - so what
        lands in a clip is a canonical transform, not a pose bone's rest-relative location, which is
        in the bone's own space and would have been self-consistent while meaning something no other
        host could apply.
        """
        from mathutils import Matrix

        bpy = _require_bpy()
        fps = float(bpy.context.scene.render.fps)
        channels = {}

        for armature in self.iter_skeletons(selection):
            # pose.bones is invalid while the armature is in edit mode, and import_rig leaves it
            # there: without this Blender segfaults rather than raising, with no traceback at all.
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
        """`{bone name: pose bone}` - Blender's joints are bones, not nodes.

        Probed: a pose bone is only reachable once the armature has left edit mode, the same
        requirement read_skeleton has and the same reason the skin pose needed it.
        """
        bpy = _require_bpy()
        # Resolve selection before leaving edit mode: EditBone structs are freed on mode switch.
        armatures = self.iter_skeletons(selection)
        if getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        targets = {}
        for armature in armatures:
            for bone in armature.pose.bones:
                targets[bone.name] = bone
        return targets

    def set_frame_rate(self, fps):
        """Put Blender's timeline on the clip's rate."""
        _require_bpy().context.scene.render.fps = int(round(fps))

    def set_frame(self, time):
        """Move Blender's timeline to a canonical time, at the rate set from the clip."""
        bpy = _require_bpy()
        bpy.context.scene.frame_set(int(round(time * bpy.context.scene.render.fps)))

    def key_transform(self, node, time, matrix=None, parent=None):
        """Key this handle's channels at a canonical time.

        `matrix` and `parent` are ignored: Blender keys the pose `set_local_transform` already wrote.

        A pose bone or an object: both carry location, rotation_quaternion and scale, which are what
        `set_local_transform` writes. `set_frame_rate` has put the scene on the clip's rate, so the
        timeline is already on the sample's frame and keying records the pose that was just set.
        """
        _require_bpy()
        for path in ("location", "rotation_quaternion", "scale"):
            node.keyframe_insert(data_path=path)

    def create_joint(self, joint, parent=None, skeleton=None):
        from mathutils import Matrix

        armature = skeleton if skeleton is not None else self.open_skeleton()
        bone = armature.data.edit_bones.new(joint.name)
        # Probed: a child bone's `matrix` is armature-space, not parent-relative, so the local
        # transform has to compose the parent's matrix.
        parent_matrix = parent.matrix if parent is not None else Matrix.Identity(4)
        if parent is not None:
            bone.parent = parent
            bone.use_connect = False
        flat = self.rig_scene_transform(joint)
        target = Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])
        if parent is not None:
            # A child bone's matrix is composed in the parent's bone frame; strip the constant
            # Z-up basis from the local transform so the resulting rest matrix is canonical.
            basis = _scene_basis()
            target = basis.inverted() @ target @ basis
        bone.matrix = parent_matrix @ target
        if bone.length == 0.0:
            # A new EditBone has no length; with one, Blender can derive a usable bone matrix.
            # A zero-length bone's matrix becomes singular in a non-metre scene and cannot be
            # inverted when reading a child's parent-relative transform. Give it 10 cm.
            scale = self.metres_per_unit() or 1.0
            bone.length = 0.1 / scale
        return bone

    def read_skeleton(self, nodes, name=None):
        from kur1ous.rig import Joint, Rig

        bpy = _require_bpy()
        # Resolve selection before leaving edit mode: EditBone structs are freed on mode switch.
        armatures = self.iter_skeletons(nodes) or list(nodes)
        if getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        joints = []
        for armature in armatures:
            for bone in armature.data.bones:
                parent = bone.parent
                # `matrix_local` is armature-space, so a joint's local transform is the
                # parent-relative product - the same composition the write side makes.
                local = bone.matrix_local
                if parent is not None:
                    local = parent.matrix_local.inverted() @ local
                else:
                    # A root rest matrix carries Blender's constant Z-up basis; removing it
                    # leaves the canonical transform. A child's parent-relative product has
                    # already cancelled that basis.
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
        """Read this mesh's skin weights.

        Probed: Blender binds through vertex groups whose names are the bone names, so a group's
        name is what travels - the same thing Maya's `skinCluster` reports. Weights come back one
        vertex at a time as `(group, weight)` elements, and the payload wants a rectangular
        `influences` x vertices layout, so the widest vertex decides the width and the rest are
        padded with zero weight.
        """
        names = {group.index: group.name for group in mesh.vertex_groups}

        per_vertex = []
        joints = []
        influences = 0
        for vertex in mesh.data.vertices:
            entries = sorted(
                (
                    (element.group, names[element.group], float(element.weight))
                    for element in vertex.groups
                    if element.weight > 0.0
                ),
                # By group index, not by weight. Slot k of a vertex has to mean the same joint as
                # slot k of the payload, and every other host reports them in joint-list order;
                # sorting by weight instead round-tripped perfectly inside Blender and reordered
                # every entry against Maya, 3ds Max and Houdini.
                key=lambda entry: entry[0],
            )
            for _index, name, _weight in entries:
                if name not in joints:
                    joints.append(name)
            per_vertex.append(entries)
            influences = max(influences, len(entries))

        # The joint list is the mesh's own vertex-group order, because that is the order
        # `write_weights` created them in - so a payload read back is the payload that was written,
        # and every host is comparing the same thing. Building this list from the order weights are
        # encountered instead reordered the whole payload by weight: it round-tripped perfectly
        # inside Blender, and differed from Maya and 3ds Max on every entry.
        joints = [group.name for group in mesh.vertex_groups]
        slot_of = {group.index: slot for slot, group in enumerate(mesh.vertex_groups)}
        # One slot per joint, so the width is the joint count - the same shape Maya, Houdini and
        # 3ds Max report, where a vertex may simply carry a zero against a bone.
        influences = len(joints)

        if influences == 0:
            return {"joints": [], "indices": [], "weights": [], "influences": 0}

        # Slot k is the joint at index k of the joint list, so a payload read back means the same
        # thing as the payload written. The version before this packed each vertex's non-zero
        # influences into the first slots and padded the rest, which put a *different* joint's weight
        # where a zero belonged - and read exactly like an ordering bug, because packing and sorting
        # agree whenever no weight is zero.
        indices = []
        weights = []
        for entries in per_vertex:
            by_slot = {slot_of[index]: weight for index, _name, weight in entries}
            for slot in range(influences):
                indices.append(slot)
                weights.append(by_slot.get(slot, 0.0))
        return {
            "joints": joints,
            "indices": indices,
            "weights": weights,
            "influences": influences,
        }

    def write_weights(self, mesh, weights):
        """Apply skin weights to a mesh.

        This sets the weights; *binding* is the armature modifier, which is the caller's step
        because it is the one that needs the armature.
        """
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

    def read_materials(self, selection=None, notes=None):
        """Read this file's materials back out: `(slot, Material)` pairs.

        The reverse of `_apply_material_def`. Blender keeps a channel on a Principled BSDF input
        socket, so a value is that socket's default and a texture is the Image Texture node wired
        into it — the image's path is what the payload carries. A material with no Principled node
        is skipped rather than guessed at, and one the scene does not use is still captured: a
        look is about materials, not about what happens to be assigned.
        """
        bpy = _require_bpy()
        from kur1ous.material import Material

        captured = []
        for material in sorted(bpy.data.materials, key=lambda item: item.name):
            tree = getattr(material, "node_tree", None)
            if tree is None:
                continue
            bsdf = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
            if bsdf is None:
                continue

            values = {}
            textures = {}
            colorspaces = {}
            for channel, names in _BLENDER_CHANNELS.items():
                socket = _find_socket(bsdf, names)
                if socket is None:
                    continue
                # A wired texture wins over the socket default, which is what the write side
                # does too: it links a node for that channel and leaves the default alone.
                source = next(
                    (link.from_node for link in tree.links if link.to_socket == socket), None
                )
                if source is not None and getattr(source, "type", "") == "TEX_IMAGE":
                    image = getattr(source, "image", None)
                    path = getattr(image, "filepath", "")
                    if path:
                        textures[channel] = str(path)
                        cs = str(
                            getattr(getattr(image, "colorspace_settings", None), "name", "")
                        ).lower()
                        if "non-color" in cs or "raw" in cs:
                            colorspaces[channel] = "raw"
                        elif "srgb" in cs:
                            colorspaces[channel] = "srgb"
                        continue
                default = getattr(socket, "default_value", None)
                if default is None:
                    continue
                if hasattr(default, "__len__"):
                    values[channel] = [float(component) for component in list(default)[:3]]
                else:
                    values[channel] = float(default)

            normal_socket = _find_socket(bsdf, ("Normal",))
            if normal_socket is not None:
                src = next(
                    (link.from_node for link in tree.links if link.to_socket == normal_socket), None
                )
                if src is not None and getattr(src, "type", "") in {"NORMAL_MAP", "BUMP"}:
                    ch = "normal" if src.type == "NORMAL_MAP" else "bump"
                    in_name = "Color" if ch == "normal" else "Height"
                    tex_src = next(
                        (
                            link.from_node
                            for link in tree.links
                            if link.to_node == src and link.to_socket.name == in_name
                        ),
                        None,
                    )
                    if tex_src is not None and getattr(tex_src, "type", "") == "TEX_IMAGE":
                        path = getattr(getattr(tex_src, "image", None), "filepath", "")
                        if path:
                            textures[ch] = str(path)
                            colorspaces[ch] = "raw"

            # Principled keeps an emission colour even when Emission Strength is
            # zero (Blender's default).  The canonical material has no strength
            # field, so a zero-strength emitter must not become a glowing
            # material; for a non-unit strength fold it into the colour.
            if "emission" in values or "emission" in textures:
                strength_socket = _find_socket(bsdf, ("Emission Strength",))
                strength = (
                    float(getattr(strength_socket, "default_value", 1.0))
                    if strength_socket is not None
                    else 1.0
                )
                if strength <= 0.0:
                    values.pop("emission", None)
                    textures.pop("emission", None)
                    colorspaces.pop("emission", None)
                elif strength != 1.0:
                    if "emission" in values:
                        values["emission"] = [
                            float(component) * strength for component in values["emission"]
                        ]
                    elif notes is not None:
                        notes.append(
                            (material.name, "emission strength folded into texture is not representable")
                        )

            if notes is not None:
                notes.extend(
                    (material.name, note) for note in _blender_openpbr_notes(tree, bsdf)
                )
            captured.append(
                (
                    material.name,
                    Material(
                        name=material.name,
                        # Blender has one material type, so the hint names it and is a no-op
                        # on hosts without a matching profile.
                        shader="principled",
                        values=values,
                        textures=textures,
                        colorspaces=colorspaces,
                    ),
                )
            )
        return captured

    def iter_targets(self, selection=None):
        return [
            (mesh.name, [slot.name for slot in mesh.material_slots])
            for mesh in self.iter_meshes(selection)
        ]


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
    """Capture the file's materials as a `.krsz` plus payloads — see `DccPlugin.export_look`."""
    return _PLUGIN.export_look(path, selection, name, texture_directory, notes=notes)


def import_rig(path):
    """Create every joint a `.krsr` describes — see `DccPlugin.import_rig`."""
    return _PLUGIN.import_rig(path)


def export_rig(path, selection=None, name=None):
    """Write the selected skeleton as a `.krsr` — see `DccPlugin.export_rig`."""
    return _PLUGIN.export_rig(path, selection, name)


#: The plugin the module-level functions delegate to.
_PLUGIN = BlenderPlugin()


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


