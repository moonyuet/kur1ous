"""Blender shader, OpenPBR, light-texture and material-capture helpers."""

from __future__ import annotations

import hashlib
import os
import re
from collections import deque

from kur1ous.dcc._look import as_rgb, as_scalar
from kur1ous.host import BaseMaterialAdapter, is_raw_colorspace

from .dataclass import (
    BLENDER_CHANNELS,
    BLENDER_OPENPBR_DEFAULTS,
    BLENDER_OPENPBR_SOCKETS,
)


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
    """Apply canonical ``'srgb'`` or ``'raw'`` colour space to a Blender image safely."""
    settings = getattr(image, "colorspace_settings", None)
    if settings is None:
        return
    wanted = "Non-Color" if is_raw_colorspace(colorspace) else "sRGB"
    try:
        settings.name = wanted
    except Exception:
        pass


def _blender_openpbr_notes(tree, bsdf):
    """OpenPBR inputs a Principled BSDF exposes that ``.krsmt`` cannot carry, as notes."""
    from kur1ous import openpbr as openpbr_profile

    inputs = {}
    textures = {}
    for input_name, socket_names in BLENDER_OPENPBR_SOCKETS.items():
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
    defaults.update(BLENDER_OPENPBR_DEFAULTS)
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
    pending = deque([emission.inputs["Color"]])
    while pending:
        socket = pending.popleft()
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


def _enable_emission_strength(bsdf, notes):
    strength = _find_socket(bsdf, ("Emission Strength",))
    if strength is not None:
        try:
            strength.default_value = 1.0
        except Exception:
            notes.append("cannot set the Principled emission strength")


class BlenderMaterialAdapter(BaseMaterialAdapter):
    """Blender Principled BSDF adapter built on :class:`BaseMaterialAdapter`."""

    def prepare_material(self, bpy, slot, definition, **options):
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

        return material, {"tree": tree, "bsdf": bsdf, "output": output}, [], set()

    def apply_value(self, bpy, shader, channel, value, context):
        bsdf = context["bsdf"]
        socket = _find_socket(bsdf, BLENDER_CHANNELS.get(channel, ()))
        if socket is None:
            return False, [f"Principled BSDF has no channel for {channel!r}"]
        rgb, scalar = as_rgb(value), as_scalar(value)
        try:
            default = socket.default_value
            if hasattr(default, "__len__") and rgb is not None:
                socket.default_value = tuple((rgb + (1.0,) * 4)[: len(default)])
            elif scalar is not None:
                socket.default_value = scalar
            else:
                return False, [f"cannot use {value!r} for {channel!r}"]
        except Exception:
            return False, [f"cannot set {channel!r} on the Principled BSDF"]
        return True, []

    def apply_texture(self, bpy, shader, channel, path, colorspace, context):
        tree = context["tree"]
        bsdf = context["bsdf"]
        output = context["output"]
        if channel in {"normal", "bump"}:
            normal_socket = _find_socket(bsdf, ("Normal",))
            if normal_socket is None:
                return False, [f"Principled BSDF has no channel for {channel!r}"]
            image = bpy.data.images.load(path, check_existing=True)
            _set_blender_colorspace(image, colorspace)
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
            return True, []
        if channel == "displacement":
            disp_socket = _find_socket(output, ("Displacement",))
            if disp_socket is None:
                return False, ["Material Output has no Displacement socket"]
            image = bpy.data.images.load(path, check_existing=True)
            _set_blender_colorspace(image, colorspace)
            tex_node = tree.nodes.new("ShaderNodeTexImage")
            tex_node.image = image
            disp_node = tree.nodes.new("ShaderNodeDisplacement")
            tree.links.new(tex_node.outputs["Color"], disp_node.inputs["Height"])
            tree.links.new(disp_node.outputs["Displacement"], disp_socket)
            return True, []
        socket = _find_socket(bsdf, BLENDER_CHANNELS.get(channel, ()))
        if socket is None:
            return False, [f"Principled BSDF has no channel for {channel!r}"]
        image = bpy.data.images.load(path, check_existing=True)
        _set_blender_colorspace(image, colorspace)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        source = "Alpha" if channel == "opacity" else "Color"
        tree.links.new(node.outputs[source], socket)
        return True, []

    def after_channel_applied(self, bpy, shader, channel, context, notes, *, is_texture):
        if channel == "emission":
            _enable_emission_strength(context["bsdf"], notes)


_ADAPTER = BlenderMaterialAdapter()


def _apply_material_def(bpy, slot, definition):
    """Build ``definition`` as a Blender material; returns ``(material, notes)``."""
    return _ADAPTER.apply(bpy, slot, definition)


def _detect_image_extension(data: bytes, fallback: str) -> str:
    """Infer an image file extension from magic bytes when a packed image lacks one."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"v/1\x01":
        return ".exr"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    if data[:10] == b"#?RADIANCE" or data[:7] == b"#?RGBE\n":
        return ".hdr"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return fallback if fallback else ".bin"


def _resolve_image_path(image, texture_directory=None) -> str:
    """Return a disk path for ``image``, unpacking embedded data when possible."""
    if image is None:
        return ""
    raw_filepath = str(getattr(image, "filepath", "") or "")
    if texture_directory is not None:
        packed_data = None
        packed_file = getattr(image, "packed_file", None)
        if packed_file is not None and getattr(packed_file, "data", None) is not None:
            packed_data = bytes(packed_file.data)
        else:
            packed_files = getattr(image, "packed_files", None)
            if packed_files:
                first_packed = packed_files[0]
                if getattr(first_packed, "data", None) is not None:
                    packed_data = bytes(first_packed.data)
        if packed_data:
            dest_dir = os.fspath(texture_directory)
            os.makedirs(dest_dir, exist_ok=True)
            digest = hashlib.sha256(packed_data).hexdigest()
            image_name = str(getattr(image, "name", "") or "texture")
            raw_base, raw_ext = os.path.splitext(image_name)
            raw_ext = raw_ext.lower()
            known_exts = {
                ".png", ".jpg", ".jpeg", ".exr", ".tif", ".tiff", ".hdr", ".webp", ".tga", ".bmp",
            }
            if raw_ext not in known_exts:
                fp_ext = os.path.splitext(raw_filepath)[1].lower()
                raw_ext = fp_ext if fp_ext in known_exts else ""
            ext = _detect_image_extension(packed_data, raw_ext)
            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_base.strip()).strip("._-") or "texture"
            dest = os.path.join(dest_dir, f"{safe_stem}_{digest[:12]}{ext}")
            if not os.path.isfile(dest):
                with open(dest, "wb") as handle:
                    handle.write(packed_data)
            return dest
    return raw_filepath


def _extract_upstream_rgb(socket, max_depth: int = 8):
    """Walk upstream from a shader socket looking for a concrete RGB colour."""
    if socket is None:
        return None
    if not getattr(socket, "is_linked", False):
        default = getattr(socket, "default_value", None)
        if default is not None and hasattr(default, "__len__") and len(default) >= 3:
            return [max(0.0, min(1.0, float(default[i]))) for i in range(3)]
        return None

    queue = deque([(link.from_node, 0) for link in getattr(socket, "links", ())])
    seen = set()
    while queue:
        node, depth = queue.popleft()
        if id(node) in seen or depth > max_depth:
            continue
        seen.add(id(node))
        ntype = getattr(node, "type", "")
        if ntype == "RGB":
            outputs = getattr(node, "outputs", ())
            if outputs:
                color = getattr(outputs[0], "default_value", None)
                if color is not None and hasattr(color, "__len__") and len(color) >= 3:
                    return [max(0.0, min(1.0, float(color[i]))) for i in range(3)]
        elif ntype == "VALTORGB":
            ramp = getattr(node, "color_ramp", None)
            elems = getattr(ramp, "elements", ()) if ramp is not None else ()
            if elems:
                mid = elems[len(elems) // 2].color
                return [max(0.0, min(1.0, float(mid[i]))) for i in range(3)]
        elif ntype == "EMISSION":
            color_sock = _find_socket(node, ("Color",))
            if color_sock is not None and not getattr(color_sock, "is_linked", False):
                color = getattr(color_sock, "default_value", None)
                if color is not None and hasattr(color, "__len__") and len(color) >= 3:
                    return [max(0.0, min(1.0, float(color[i]))) for i in range(3)]
        elif ntype in {"MIX", "MIX_RGB"}:
            for name in ("A", "B", "Color1", "Color2"):
                inp = _find_socket(node, (name,))
                if inp is not None and not getattr(inp, "is_linked", False):
                    dv = getattr(inp, "default_value", None)
                    if dv is not None and hasattr(dv, "__len__") and len(dv) >= 3:
                        return [max(0.0, min(1.0, float(dv[i]))) for i in range(3)]
        for inp in getattr(node, "inputs", ()):
            if getattr(inp, "is_linked", False):
                for link in getattr(inp, "links", ()):
                    queue.append((link.from_node, depth + 1))
    return None


def _read_custom_material(material, texture_directory=None, notes=None):
    """Best-effort canonical material capture for non-Principled Blender shaders."""
    from kur1ous.material import Material

    tree = getattr(material, "node_tree", None)
    values = {"roughness": 0.75, "metallic": 0.0}
    textures = {}
    colorspaces = {}
    rgb = None

    if tree is not None:
        imgs = []
        seen = set()
        for node in tree.nodes:
            if getattr(node, "type", "") == "TEX_IMAGE":
                image = getattr(node, "image", None)
                if image is not None and id(image) not in seen:
                    seen.add(id(image))
                    path = _resolve_image_path(image, texture_directory)
                    if path:
                        imgs.append((str(getattr(image, "name", "") or ""), path))

        normal_path = next((p for n, p in imgs if "normal" in n.lower()), None)
        if normal_path:
            textures["normal"] = normal_path
            colorspaces["normal"] = "raw"

        exclude_tokens = ("shading_id", "normal", "height", "brush_strokes", "oil_paint", "paper_fine")
        prefer_tokens = ("base_color", "color", "albedo", "eyes", "brick", "leaf", "streaks")
        candidates = [(n, p) for (n, p) in imgs if not any(tok in n.lower() for tok in exclude_tokens)]
        color_path = None
        for tok in prefer_tokens:
            color_path = next((p for n, p in candidates if tok in n.lower()), None)
            if color_path:
                break
        if color_path is None and candidates:
            color_path = candidates[0][1]

        if color_path:
            textures["color"] = color_path
            colorspaces["color"] = "srgb"
        else:
            for node in tree.nodes:
                ntype = getattr(node, "type", "")
                if ntype == "GROUP":
                    for sock_name in ("Base Color", "Color", "Result"):
                        rgb = _extract_upstream_rgb(_find_socket(node, (sock_name,)))
                        if rgb is not None:
                            break
                elif ntype in {"BSDF_DIFFUSE", "EMISSION"}:
                    rgb = _extract_upstream_rgb(_find_socket(node, ("Color",)))
                if rgb is not None:
                    break

    if "color" not in textures:
        if rgb is None:
            dc = getattr(material, "diffuse_color", (0.7, 0.7, 0.7, 1.0))
            rgb = [max(0.0, min(1.0, float(dc[i]))) for i in range(3)]
        values["color"] = rgb

    if tree is not None and any(getattr(n, "type", "") == "EMISSION" for n in tree.nodes):
        if "color" in values:
            values["emission"] = list(values["color"])

    if notes is not None:
        notes.append((material.name, "captured approximate surface from non-Principled shader graph"))

    return Material(
        name=material.name,
        shader="principled",
        values=values,
        textures=textures,
        colorspaces=colorspaces,
    )


def read_scene_materials(bpy, selection=None, notes=None, texture_directory=None):
    """Read this file's materials back out as ``(slot, Material)`` pairs."""
    from kur1ous.material import Material

    captured = []
    for material in sorted(bpy.data.materials, key=lambda item: item.name):
        tree = getattr(material, "node_tree", None)
        bsdf = (
            next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
            if tree is not None
            else None
        )
        if bsdf is None:
            captured.append(
                (
                    material.name,
                    _read_custom_material(
                        material, texture_directory=texture_directory, notes=notes
                    ),
                )
            )
            continue

        values = {}
        textures = {}
        colorspaces = {}
        for channel, names in BLENDER_CHANNELS.items():
            socket = _find_socket(bsdf, names)
            if socket is None:
                continue
            source = next(
                (link.from_node for link in tree.links if link.to_socket == socket), None
            )
            if source is not None and getattr(source, "type", "") == "TEX_IMAGE":
                image = getattr(source, "image", None)
                path = _resolve_image_path(image, texture_directory)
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
                    path = _resolve_image_path(getattr(tex_src, "image", None), texture_directory)
                    if path:
                        textures[ch] = str(path)
                        colorspaces[ch] = "raw"

        output = next((node for node in tree.nodes if node.type == "OUTPUT_MATERIAL"), None)
        if output is not None:
            disp_socket = _find_socket(output, ("Displacement",))
            if disp_socket is not None:
                disp_src = next(
                    (link.from_node for link in tree.links if link.to_socket == disp_socket), None
                )
                tex_src = None
                if disp_src is not None and getattr(disp_src, "type", "") == "TEX_IMAGE":
                    tex_src = disp_src
                elif disp_src is not None and getattr(disp_src, "type", "") == "DISPLACEMENT":
                    tex_src = next(
                        (
                            link.from_node
                            for link in tree.links
                            if link.to_node == disp_src and link.to_socket.name == "Height"
                        ),
                        None,
                    )
                if tex_src is not None and getattr(tex_src, "type", "") == "TEX_IMAGE":
                    path = _resolve_image_path(getattr(tex_src, "image", None), texture_directory)
                    if path:
                        textures["displacement"] = str(path)
                        colorspaces["displacement"] = "raw"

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
                    shader="principled",
                    values=values,
                    textures=textures,
                    colorspaces=colorspaces,
                ),
            )
        )
    return captured
