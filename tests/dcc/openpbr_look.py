"""OpenPBR look profile hand-off in any host: build an OpenPBR material, capture it with notes,
resolve its textures by content address, and build it again from the payload.

    blender -b --factory-startup --python tests/dcc/openpbr_look.py
    hython tests/dcc/openpbr_look.py
    mayapy tests/dcc/openpbr_look.py
    3dsmaxbatch tests/dcc/openpbr_look.py -v 1 -listenerlog <log>
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
for path in (_PYTHON, _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.dcc._look import MaterialDef, resolve_material  # noqa: E402
from kur1ous.look import Look  # noqa: E402

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + str(detail)) if detail else ''}")


def close(actual, expected, tolerance=0.02):
    return (
        actual is not None
        and len(actual) == len(expected)
        and all(abs(float(a) - float(b)) <= tolerance for a, b in zip(actual, expected))
    )


def value_close(actual, expected, tolerance=0.02):
    return actual is not None and abs(float(actual) - expected) <= tolerance


def same_path(left, right):
    return (
        left is not None
        and right is not None
        and os.path.normcase(os.path.normpath(str(left))) == os.path.normcase(os.path.normpath(str(right)))
    )


def host():
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from maya import cmds

        from kur1ous.dcc import maya as module

        return "maya", module, cmds
    except ImportError:
        pass
    try:
        import bpy

        from kur1ous.dcc import blender as module

        return "blender", module, bpy
    except ImportError:
        pass
    try:
        import hou

        from kur1ous.dcc import houdini as module

        return "houdini", module, hou
    except ImportError:
        pass
    import pymxs

    rt = pymxs.runtime
    from kur1ous.dcc import max as module

    return "max", module, rt


def apply(module, slot, definition):
    """Build the definition through the host's look_material primitive."""
    return module._PLUGIN.look_material(slot, definition)


def maya_surface(cmds, material):
    def attr(name):
        if not cmds.attributeQuery(name, node=material, exists=True):
            return None
        raw = cmds.getAttr(f"{material}.{name}")
        if isinstance(raw, list):
            if raw and isinstance(raw[0], (list, tuple)):
                return [float(c) for c in raw[0]]
            return [float(c) for c in raw]
        return float(raw)

    sources = cmds.listConnections(f"{material}.baseColor", source=True) or []
    file_node = next((node for node in sources if cmds.nodeType(node) == "file"), None)
    return {
        "kind": cmds.nodeType(material),
        "base": attr("baseColor"),
        "roughness": attr("specularRoughness"),
        "metallic": attr("baseMetalness"),
        "specular": attr("specularWeight"),
        "emission": attr("emissionColor"),
        "luminance": attr("emissionLuminance"),
        "texture": cmds.getAttr(file_node + ".fileTextureName") if file_node else None,
    }


def blender_surface(bpy, material):
    tree = material.node_tree
    bsdf = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)

    def socket(names):
        if bsdf is None:
            return None
        for name in names:
            if name in bsdf.inputs:
                return bsdf.inputs[name]
        return None

    def value(names):
        found = socket(names)
        if found is None:
            return None
        default = found.default_value
        if hasattr(default, "__len__"):
            values = [float(component) for component in list(default)]
            return values[:3] if len(values) >= 3 else values
        return float(default)

    base_socket = socket(("Base Color",))
    source = (
        next((link.from_node for link in tree.links if link.to_socket == base_socket), None)
        if base_socket is not None
        else None
    )
    texture = None
    if source is not None and source.type == "TEX_IMAGE" and source.image is not None:
        texture = source.image.filepath
    return {
        "kind": bsdf.bl_idname if bsdf else None,
        "base": value(("Base Color",)),
        "roughness": value(("Roughness",)),
        "metallic": value(("Metallic",)),
        "specular": value(("Specular IOR Level", "Specular")),
        "emission": value(("Emission Color", "Emission")),
        "luminance": value(("Emission Strength",)),
        "texture": texture,
    }


def houdini_surface(hou, node):
    def parm(names):
        for name in names:
            found = node.parm(name)
            if found is not None:
                return found.eval()
        return None

    def color(prefix):
        values = [parm((prefix + component,)) for component in ("r", "g", "b")]
        return values if all(value is not None for value in values) else None

    textures = {}
    for connection in node.inputConnections():
        input_node = connection.inputNode()
        filename = input_node.parm("file") or input_node.parm("filename")
        if filename is not None:
            # MaterialX reports the source output on inputName() and the destination input on
            # outputName(); name it by the destination input.
            textures[connection.outputName()] = str(filename.eval())
    return {
        "kind": node.type().name(),
        "base": color("base_color"),
        "roughness": parm(("specular_roughness",)),
        "metallic": parm(("base_metalness",)),
        "specular": parm(("specular_weight",)),
        "emission": color("emission_color"),
        "luminance": parm(("emission_luminance",)),
        "texture": textures.get("base_color"),
    }


def max_surface(module, rt, material):
    def value(name):
        try:
            stored = getattr(material, name)
        except Exception:
            return None
        if isinstance(stored, bool):
            return stored
        return module._property_value(stored)

    mapping = getattr(material, "base_color_map", None)
    texture = module._map_filename(mapping) if mapping else None
    return {
        "kind": str(rt.classOf(material)),
        "base": value("base_color"),
        "roughness": value("specular_roughness"),
        "metallic": value("base_metalness"),
        "specular": value("specular_weight"),
        "emission": value("emission_color"),
        "luminance": value("emission_luminance"),
        "texture": texture,
    }


def main():
    name, module, runtime = host()
    root = tempfile.mkdtemp(prefix=f"kur1ous_openpbr_{name}_")
    try:
        image = os.path.join(root, "skin_albedo.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)
        image_digest = hashlib.sha256(TINY_PNG).hexdigest()

        values = {
            "color": [0.8, 0.3, 0.2],
            "roughness": 0.35,
            "metallic": 0.2,
            "specular": 0.6,
            "emission": [1.0, 0.25, 0.1],
        }
        if name != "max":
            # Max's OpenPBR material exposes geometry_opacity only as a map, not a scalar.
            values["opacity"] = 0.9
        definition = MaterialDef(shader="openpbr", values=values, textures={"color": image})

        built, build_notes = apply(module, "openpbr_skin", definition)
        check(f"{name} built a material", built is not None, str(build_notes))
        check(
            f"{name} apply left no unsupported mapped channel",
            not build_notes,
            str(build_notes),
        )
        if built is None:
            raise SystemExit("no material was built")

        if name == "maya":
            read = lambda material: maya_surface(runtime, material)
            runtime.setAttr(f"{built}.coatWeight", 0.4)
            kind_expected = "openPBRSurface"
        elif name == "blender":
            read = lambda material: blender_surface(runtime, material)
            bsdf = next(
                node
                for node in built.node_tree.nodes
                if node.type == "BSDF_PRINCIPLED"
            )
            bsdf.inputs["Coat Weight"].default_value = 0.4
            kind_expected = "ShaderNodeBsdfPrincipled"
        elif name == "houdini":
            read = lambda material: houdini_surface(runtime, material)
            built.parm("coat_weight").set(0.4)
            kind_expected = "mtlxopen_pbr_surface"
        else:
            read = lambda material: max_surface(module, runtime, material)
            module._set_max_property(runtime, built, "coat_weight", 0.4)
            box = runtime.Box()
            box.material = built

        surface = read(built)
        if name == "max":
            check(f"{name} built the OpenPBR material", "OpenPBR" in str(surface["kind"]), str(surface["kind"]))
        else:
            check(f"{name} built the OpenPBR adapter", surface["kind"] == kind_expected, str(surface["kind"]))
        if surface["texture"] is None:
            check(f"{name} base colour", close(surface["base"], [0.8, 0.3, 0.2]), str(surface["base"]))
        check(f"{name} roughness", value_close(surface["roughness"], 0.35), str(surface["roughness"]))
        check(f"{name} metallic", value_close(surface["metallic"], 0.2), str(surface["metallic"]))
        check(f"{name} specular weight", value_close(surface["specular"], 0.6), str(surface["specular"]))
        check(f"{name} emission colour", close(surface["emission"], [1.0, 0.25, 0.1]), str(surface["emission"]))
        check(f"{name} emission luminance", value_close(surface["luminance"], 1.0), str(surface["luminance"]))
        check(f"{name} base colour texture", same_path(surface["texture"], image), str(surface["texture"]))

        look_path = os.path.join(root, "openpbr.krsz")
        notes = []
        store = module.export_look(
            look_path,
            texture_directory=os.path.join(root, "textures"),
            notes=notes,
        )
        check(
            f"{name} capture reported the unmapped OpenPBR input",
            any("coat_weight" in note for _slot, note in notes),
            str(notes),
        )

        look = Look.load(look_path)
        captured = None
        captured_slot = None
        captured_address = None
        for binding in look.bindings:
            address = binding.material_hash.hex()
            raw = store.raw(address)
            if raw is None:
                continue
            roughness = raw.values.get("roughness")
            if isinstance(roughness, (int, float)) and abs(float(roughness) - 0.35) < 0.02:
                captured, captured_slot, captured_address = raw, binding.slot, address
                break
        binding_details = [
            (
                binding.slot,
                binding.material_hash.hex()[:8],
                store.raw(binding.material_hash.hex()).values
                if store.raw(binding.material_hash.hex()) is not None
                else None,
            )
            for binding in look.bindings
        ]
        check(
            f"{name} exported the material into the look",
            captured is not None,
            binding_details,
        )
        if captured is None:
            raise SystemExit("the look did not carry the OpenPBR material")

        expected_hint = "principled" if name == "blender" else "openpbr"
        check(f"{name} material shader hint is {expected_hint}", captured.shader == expected_hint, captured.shader)
        check(
            f"{name} captured roughness/metallic/specular",
            value_close(captured.values.get("roughness"), 0.35)
            and value_close(captured.values.get("metallic"), 0.2)
            and value_close(captured.values.get("specular"), 0.6),
            str(captured.values),
        )
        check(
            f"{name} captured emission",
            close(captured.values.get("emission"), [1.0, 0.25, 0.1]),
            str(captured.values.get("emission")),
        )
        check(
            f"{name} texture reference became a content address",
            captured.textures.get("color") == image_digest,
            str(captured.textures.get("color")),
        )
        check(
            f"{name} base colour is not also a value",
            "color" not in captured.values,
            str(sorted(captured.values)),
        )

        resolved = store.resolve(captured_address)
        texture_path = resolved.textures.get("color") if resolved is not None else None
        check(
            f"{name} resolved the texture back to a file",
            texture_path is not None
            and os.path.isfile(texture_path)
            and hashlib.sha256(open(texture_path, "rb").read()).hexdigest() == image_digest,
            str(texture_path),
        )

        definition2 = resolve_material(store, captured_address, captured_slot)
        check(
            f"{name} resolver returned a MaterialDef with the OpenPBR hint",
            definition2 is not None and definition2.shader == expected_hint,
            f"{definition2.shader if definition2 else None}",
        )
        built2, notes2 = apply(module, f"{captured_slot}_reimported", definition2)
        check(f"{name} rebuilt the material from the payload", built2 is not None, str(notes2))
        surface2 = read(built2) if built2 is not None else {}
        if name == "max":
            check(
                f"{name} reimport built the OpenPBR material",
                "OpenPBR" in str(surface2.get("kind")),
                str(surface2.get("kind")),
            )
        else:
            check(
                f"{name} reimport built the OpenPBR adapter",
                surface2.get("kind") == kind_expected,
                str(surface2.get("kind")),
            )
        check(
            f"{name} reimport kept the roughness",
            value_close(surface2.get("roughness"), 0.35),
            str(surface2.get("roughness")),
        )
        check(
            f"{name} reimport wired the resolved texture",
            same_path(surface2.get("texture"), texture_path),
            f"{surface2.get('texture')} vs {texture_path}",
        )

        print("OPENPBR-LOOK-OK")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if _FAILURES:
            raise SystemExit(f"FAILED ({len(_FAILURES)}): {', '.join(_FAILURES)}")


if __name__ == "__main__":
    main()
