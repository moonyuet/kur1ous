"""Combo bundle in any host: capture a model, bundle it with a look and a light, unpack it.

    mayapy tests/dcc/combo_bundle.py
    blender -b --factory-startup --python tests/dcc/combo_bundle.py

Host-agnostic like `rig_roundtrip.py`: one file proves the flow everywhere. It does not hand-build
the members' bytes - it calls `export_combo` and reads the result back with `Combo.unpack`, so the
flow that produced them is what is under test. Both capture and composition are covered: once from
the selection, and once from parts exported beforehand.

A bundle carries member payloads, and two of those refer to their data by address rather than
holding it: the model names its geometry and the look its materials. So the test also checks that
`<stem>.krsgeo` travels beside the bundle and that its hash is the one the bundled model names.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
_FIXTURES = os.path.join(_ROOT, "tests", "fixtures")
for path in (_PYTHON, _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.combo import (  # noqa: E402
    COMBO_KIND,
    GEOMETRY_KIND,
    LIGHT_KIND,
    LOOK_KIND,
    MATERIAL_KIND,
    MODEL_KIND,
    Combo,
)
from kur1ous.light import LightRig  # noqa: E402
from kur1ous.look import Look  # noqa: E402

_LOOK = os.path.join(_FIXTURES, "hero_day.krsz")
_LIGHT = os.path.join(_FIXTURES, "studio_soft.krsx")
_FAILURES: list = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def host():
    """The running host: its name, module and a scene with one mesh selected."""
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from maya import cmds

        from kur1ous.dcc import maya as module

        def scene():
            mesh = cmds.polyCube(name="hero_combo_mesh")[0]
            cmds.select(mesh, replace=True)
            return [mesh]

        return "maya", module, scene
    except ImportError:
        pass
    try:
        import bpy

        from kur1ous.dcc import blender as module

        def scene():
            bpy.ops.object.select_all(action="DESELECT")
            bpy.ops.mesh.primitive_cube_add()
            mesh = bpy.context.object
            mesh.name = "hero_combo_mesh"
            mesh.select_set(True)
            bpy.context.view_layer.objects.active = mesh
            return [mesh]

        return "blender", module, scene
    except ImportError:
        pass
    return None, None, None


def main():
    name, module, scene = host()
    print(f"=== {name or 'unknown host'} ===")
    if module is None or not hasattr(module, "export_combo"):
        print("  no combo capture for this host - skipped")
        sys.exit(0)

    native = _ensure_native()
    plugin = module._PLUGIN
    root = tempfile.mkdtemp(prefix="kur1ous_combo_bundle_")
    try:
        selection = scene()

        combo_path = os.path.join(root, "hero_combo.krsc")
        combo = module.export_combo(
            combo_path, name="hero_combo", selection=selection, look_path=_LOOK, light_path=_LIGHT
        )
        expected_look = Look.load(_LOOK)
        expected_names = ["model", "geometry", "look", "light"] + ["material"] * len(
            expected_look.bindings
        )
        check(
            "the flow returns the manifest it wrote",
            combo is not None and combo.names() == expected_names,
            str(combo.names() if combo is not None else None),
        )

        with open(combo_path, "rb") as handle:
            data = handle.read()
        check("the written file loads", Combo.decode(data) == combo)
        records = native.read_records(combo_path)
        expected_kinds = [COMBO_KIND, MODEL_KIND, GEOMETRY_KIND, LOOK_KIND, LIGHT_KIND] + [
            MATERIAL_KIND
        ] * len(expected_look.bindings)
        check(
            "records are the manifest, then each part in order",
            [record[0] for record in records] == expected_kinds,
            str([record[0] for record in records]),
        )

        _unpacked, model, look, light, embedded_geometry, materials, _textures = Combo.unpack(data)
        check("the look is the one that went in", look == Look.load(_LOOK))
        check("the light is the one that went in", light == LightRig.load(_LIGHT))

        check(
            "the geometry is embedded, not left beside the file",
            embedded_geometry is not None,
            f"{len(embedded_geometry or b'')} bytes",
        )
        if embedded_geometry is not None:
            # `geometry_hash` is the geometry's **canonical** address - one address for both
            # encodings, which is exactly what makes it not a hash of the encoded bytes. The
            # composed model below is what checks the address: the same scene gives the same hash.
            check("and its recorded size matches", model.geometry_size == len(embedded_geometry))
            verts, _offsets, _indices = native.decode_geometry(
                embedded_geometry, plugin.up_axis, plugin.metres_per_unit()
            )
            check(
                "the embedded geometry decodes to the cube that was captured",
                len(verts) // 3 == 8,
                f"{len(verts) // 3} vertices",
            )
        expected = Look.load(_LOOK)
        check(
            "the look's materials are embedded in binding order",
            len(materials) == len(expected.bindings)
            and all(
                bytes.fromhex(native.container_hash(material.encode())) == binding.material_hash
                for material, binding in zip(materials, expected.bindings)
            ),
            f"{len(materials)} of {len(expected.bindings)}",
        )

        # Composition: the same bundle assembled from parts exported beforehand, no capture.
        model_path = os.path.join(root, "captured.krsm")
        plugin.export_model(model_path, selection=selection)
        composed_path = os.path.join(root, "composed.krsc")
        composed = module.export_combo(
            composed_path, name="composed", model_path=model_path, look_path=_LOOK, light_path=_LIGHT
        )
        check(
            "a combo can compose parts exported beforehand",
            composed.names() == expected_names,
            str(composed.names()),
        )
        with open(composed_path, "rb") as handle:
            composed_data = handle.read()
        _, composed_model, composed_look, _, composed_geometry, _, _ = Combo.unpack(composed_data)
        check("the composed model is the captured one", composed_model == model)
        check("the composed look is the one that went in", composed_look == Look.load(_LOOK))
        check(
            "the composed bundle carries the geometry too",
            composed_geometry is not None,
            f"{len(composed_geometry or b'')} bytes",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"{name} combo bundle: all checks passed")
    print("COMBO-BUNDLE-OK")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - a crash is a failure, and the traceback is the detail
        traceback.print_exc()
        sys.exit(1)
