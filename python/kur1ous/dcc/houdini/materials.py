"""Houdini shader profiles, OpenPBR, Material SOP and material-capture helpers."""

from __future__ import annotations

from kur1ous.dcc._look import as_rgb, as_scalar
from kur1ous.host import BaseMaterialAdapter, group_ranges

from .dataclass import (
    DEFAULT_PROFILE,
    HOUDINI_OPENPBR_PARMS,
    MATERIAL_ATTR,
    PROFILES,
    PROFILES_BY_TYPE,
    ShaderProfile,
)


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
    """The profile a material should be built with, and a note when its hint was ignored."""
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
    """Return the material path assigned to each polygon, in polygon order."""
    attrib = geo.findPrimAttrib(MATERIAL_ATTR)
    fallback = ""
    if obj is not None:
        parm = obj.parm(MATERIAL_ATTR)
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
    """Map material paths to ``(slot names, per-polygon slot indices)``."""
    names = []
    for path in paths:
        name = path.rsplit("/", 1)[-1] if path else ""
        if name and name not in names:
            names.append(name)
    if not names:
        return [], None

    index_of = {name: index for index, name in enumerate(names)}
    slots = [index_of.get(path.rsplit("/", 1)[-1] if path else "", 0) for path in paths]
    return names, slots


def _prim_group(prims):
    """Houdini primitive group syntax, e.g. ``0-2 5 7-8``."""
    return " ".join(
        f"{start}-{end}" if start != end else str(start) for start, end in group_ranges(prims)
    )


def _material_network(hou):
    """Houdini's default material network (``/mat``), created if the scene has none."""
    network = hou.node("/mat")
    if network is None:
        network = hou.node("/").createNode("matnet", "mat")
    return network


def _ensure_material_node(hou, slot, profile=None, reuse=True):
    """Return the material named ``slot`` in ``/mat``, creating it when absent."""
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


def _ensure_image_node(material, path, channel=None):
    """An ``mtlximage`` node for ``path`` beside ``material``, unique per channel."""
    parent = material.parent()
    name = f"{material.name()}_{channel}_image" if channel else f"{material.name()}_image"
    image = parent.node(name)
    if image is None:
        image = parent.createNode("mtlximage", name)
    try:
        image.parm("file").set(path)
    except Exception:
        pass
    return image


def _apply_factors(node, profile, channel):
    for parm_name, factor in profile.factors.get(channel, ()):
        parm = node.parm(parm_name)
        if parm is not None:
            parm.set(factor)


def _read_openpbr_node(node, notes=None):
    """Read a Houdini ``mtlxopen_pbr_surface`` through the shared OpenPBR profile."""
    inputs = {}
    for input_name, parm_names in HOUDINI_OPENPBR_PARMS.items():
        parms = [node.parm(name) for name in parm_names]
        if any(parm is None for parm in parms):
            continue
        values = [parm.eval() for parm in parms]
        if input_name == "geometry_normal" and all(abs(float(value)) < 1e-6 for value in values):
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
            candidate = connection.inputName()
            if candidate not in HOUDINI_OPENPBR_PARMS:
                candidate = connection.outputName()
            textures[candidate] = path

    return _ADAPTER.capture_openpbr(
        inputs, textures, name=node.name(), shader="openpbr", notes=notes
    )


class HoudiniMaterialAdapter(BaseMaterialAdapter):
    """Houdini profile-driven material adapter built on :class:`BaseMaterialAdapter`."""

    def prepare_material(self, hou, slot, definition, **options):
        profile = options.get("profile") or DEFAULT_PROFILE
        reuse = options.get("reuse", True)
        node = _ensure_material_node(hou, slot, profile, reuse)
        return node, profile, [], set()

    def apply_value(self, hou, node, channel, value, profile):
        parms = profile.channels.get(channel)
        if parms is None:
            return False, [
                profile.notes.get(channel)
                or f"{profile.type_name} has no channel for {channel!r}"
            ]
        rgb, scalar = as_rgb(value), as_scalar(value)
        parms_found = [node.parm(name) for name in parms]
        notes = []
        if len(parms) == 3 and rgb is not None and all(parms_found):
            for parm, component in zip(parms_found, rgb):
                parm.set(component)
        elif len(parms) == 1 and scalar is not None and parms_found[0] is not None:
            parms_found[0].set(scalar)
        elif len(parms) == 3 and rgb is not None:
            notes.append(f"{profile.type_name} is missing colour parms for {channel!r}")
        elif len(parms) == 1 and scalar is not None:
            notes.append(f"{profile.type_name} is missing {parms[0]!r} for {channel!r}")
        else:
            notes.append(f"cannot use {value!r} for {channel!r}")
        if channel in profile.notes:
            notes.append(profile.notes[channel])
        return True, notes

    def apply_texture(self, hou, node, channel, path, colorspace, profile):
        parm_name = profile.texture_parms.get(channel)
        if parm_name is not None and node.parm(parm_name) is not None:
            node.parm(parm_name).set(path)
            flag = node.parm(parm_name.replace("_texture", "_useTexture"))
            if flag is not None:
                flag.set(1)
            if channel in ("normal", "bump") and node.parm("baseBumpAndNormal_enable") is not None:
                node.parm("baseBumpAndNormal_enable").set(1)
                if channel == "normal" and node.parm("baseNormal_colorspace") is not None:
                    try:
                        node.parm("baseNormal_colorspace").set(colorspace)
                    except Exception:
                        pass
            elif channel == "displacement" and node.parm("dispTex_enable") is not None:
                node.parm("dispTex_enable").set(1)
            return True, []
        input_name = profile.texture_inputs.get(channel)
        if input_name is not None:
            try:
                node.setNamedInput(input_name, _ensure_image_node(node, path, channel=channel), "out")
            except Exception as exc:
                return False, [f"could not wire {channel!r} into {profile.type_name}: {exc}"]
            return True, []
        return False, [
            profile.notes.get("textures")
            or f"{profile.type_name} has no texture channel for {channel!r}"
        ]

    def after_channel_applied(self, hou, node, channel, profile, notes, *, is_texture):
        _apply_factors(node, profile, channel)


_ADAPTER = HoudiniMaterialAdapter()


def _apply_material_def(hou, slot, definition, profile=None, reuse=True):
    """Point the material for ``slot`` at ``definition``; returns ``(node, notes)``."""
    return _ADAPTER.apply(hou, slot, definition, profile=profile, reuse=reuse)


def _assign_materials(
    hou,
    geometry_node,
    material_slots,
    face_slots=None,
    profile=None,
    reuse=True,
    resolved_materials=None,
):
    """Add or refresh the Material SOP assigning ``material_slots`` per polygon."""
    if not material_slots:
        return None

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


def read_scene_materials(hou, selection=None, notes=None):
    """Read ``/mat`` back into payload form as ``(slot, Material)`` pairs."""
    from kur1ous.material import Material

    folder = hou.node("/mat")
    if folder is None:
        return []

    captured = []
    for node in sorted(folder.children(), key=lambda child: child.name()):
        entry = PROFILES_BY_TYPE.get(node.type().name())
        if entry is None:
            continue
        profile_name, profile = entry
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
                if input_name not in (connection.inputName(), connection.outputName()):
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
