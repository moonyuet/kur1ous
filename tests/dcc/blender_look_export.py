"""Blender's export side: capture materials back into a look plus payloads.

    blender -b --factory-startup --python tests/dcc/blender_look_export.py

Blender keeps a channel on a Principled BSDF socket, so this checks the reader against the writer:
build a material by hand the way `_apply_material_def` would, capture it, and assert the payload
carries its channels, its wired texture and a shader hint a store can hand to another host.
"""

from __future__ import annotations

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

import bpy  # noqa: E402

from kur1ous.look import Look  # noqa: E402
from kur1ous.store import MaterialStore  # noqa: E402
from kur1ous.dcc.blender import export_look  # noqa: E402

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
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_blender_look_export_")
    try:
        image_path = os.path.join(root, "skin_albedo.png")
        with open(image_path, "wb") as handle:
            handle.write(TINY_PNG)

        skin = bpy.data.materials.new("skin")
        skin.use_nodes = True
        tree = skin.node_tree
        bsdf = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (0.8, 0.55, 0.4, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.35
        bsdf.inputs["Metallic"].default_value = 0.1
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(image_path, check_existing=True)
        tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])

        cloth = bpy.data.materials.new("cloth")
        cloth.use_nodes = True
        cloth_bsdf = next(node for node in cloth.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        cloth_bsdf.inputs["Metallic"].default_value = 0.0

        captured = os.path.join(root, "captured.krsz")
        store = export_look(captured)
        check(
            "export_look captures the materials in the file",
            {"skin", "cloth"}.issubset(set(store.names())),
            f"{store.names()}",
        )

        payload = store.by_name("skin")
        check(
            "a channel held by a wired texture comes back as a texture, not as a default",
            payload is not None and payload.textures.get("color", "").endswith("skin_albedo.png"),
            f"{payload.textures if payload else None}",
        )
        check(
            "scalar channels come back from their sockets",
            payload is not None
            and abs(float(payload.values["roughness"]) - 0.35) < 1e-4
            and abs(float(payload.values["metallic"]) - 0.1) < 1e-4,
            f"roughness={payload.values.get('roughness')} metallic={payload.values.get('metallic')}"
            if payload
            else None,
        )
        check(
            "the payload names the material type Blender has",
            payload is not None and payload.shader == "principled",
            f"{payload.shader if payload else None}",
        )

        look = Look.load(captured)
        bound = [binding.material_hash.hex() for binding in look.bindings]
        reopened = MaterialStore(os.path.join(root, "captured_materials"))
        check(
            "the captured look resolves against a fresh store with nothing missing",
            {"skin", "cloth"}.issubset({binding.slot for binding in look.bindings})
            and reopened.missing(bound) == [],
            f"{[binding.slot for binding in look.bindings]}",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("blender look export: all checks passed")
    sys.exit(0)


main()
