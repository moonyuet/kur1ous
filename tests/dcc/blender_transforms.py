"""Blender transform fidelity: canonical export + round trip, at two unit scales.

    blender -b --factory-startup --python tests/dcc/blender_transforms.py
"""

from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile

import bpy  # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)
if _HERE in sys.path:
    sys.path.remove(_HERE)
sys.path.insert(0, _HERE)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _transform_probe as probe  # noqa: E402
from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.blender import _scene_unit_scale, export_model, import_model  # noqa: E402

UP_AXIS = "Z"
_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def reset(scale_length):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.scale_length = scale_length


def make_tetra(name, scale_length):
    """Author the probe in Blender units (metres / meters-per-unit)."""
    verts = [probe.to_authoring(vertex, scale_length) for vertex in probe.VERTS]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], probe.FACES)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def set_case(obj, case_kwargs, scale_length):
    obj.location = probe.to_authoring(
        case_kwargs.get("translate", (0.0, 0.0, 0.0)), scale_length
    )
    obj.rotation_euler = (0.0, 0.0, math.radians(case_kwargs.get("rotate_degrees", 0.0)))
    uniform = case_kwargs.get("uniform_scale", 1.0)
    obj.scale = (uniform, uniform, uniform)
    bpy.context.view_layer.update()


def world_metres(obj, scale_length):
    return [
        probe.to_metres(tuple(obj.matrix_world @ vertex.co), scale_length)
        for vertex in obj.data.vertices
    ]


def decoded_canonical(path):
    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()
    verts, _offsets, _indices, _uvs = _ensure_native().decode_geometry_uv(data, "Y", 1.0)
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


def main():
    outdir = tempfile.mkdtemp(prefix="kur1ous_blender_xform_")
    runs = []
    try:
        for scale_length in (1.0, 0.01):
            label_unit = "m" if scale_length == 1.0 else "cm"
            print(
                f"\n== Blender unit scale: {scale_length} "
                f"({label_unit} per Blender unit) =="
            )
            for case, kwargs in probe.CASES:
                reset(scale_length)
                unit_scale = _scene_unit_scale(bpy)
                check(
                    f"{label_unit}/{case}: exporter unit factor is the scene's",
                    # scale_length is stored as a 32-bit float (0.01 -> 0.009999999776),
                    # so compare relatively.
                    abs(unit_scale - scale_length) / scale_length < 1e-6,
                    f"got {unit_scale}",
                )

                obj = make_tetra("probe", scale_length)
                set_case(obj, kwargs, scale_length)
                original = world_metres(obj, scale_length)

                path = os.path.join(outdir, f"blender_{label_unit}_{case}.krsm")
                models = export_model(obj, path)
                if len(models) != 1:
                    check(f"{label_unit}/{case}: single model exported", False, f"got {len(models)}")
                    continue

                actual = decoded_canonical(path)
                expected = probe.expected_canonical(kwargs, UP_AXIS)
                delta = probe.report(f"{label_unit}/{case}", expected, actual)
                if delta >= 1e-5:
                    _FAILURES.append(f"{label_unit}/{case} canonical export")

                reset(scale_length)
                imported = import_model(path)
                bpy.context.view_layer.update()
                imported_world = world_metres(imported, scale_length)
                rt_delta = probe.report(
                    f"{label_unit}/{case} roundtrip", original, imported_world
                )
                if rt_delta >= 1e-5:
                    _FAILURES.append(f"{label_unit}/{case} round trip")

                runs.append(
                    {
                        "unit": label_unit,
                        "unit_scale": unit_scale,
                        "case": case,
                        "expected_canonical": probe.round_positions(expected),
                        "actual_canonical": probe.round_positions(actual),
                        "canonical_delta": delta,
                        "original_world": probe.round_positions(original),
                        "imported_world": probe.round_positions(imported_world),
                        "roundtrip_delta": rt_delta,
                    }
                )
    finally:
        shutil.rmtree(outdir, ignore_errors=True)

    probe.write_results("blender", {"dcc": "blender", "up_axis": UP_AXIS, "runs": runs})
    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("blender transforms: all checks passed")
    sys.exit(0)


DCC = "blender"
HANDOFF_DCCS = ("maya", "blender", "houdini", "max")
# One metre per Blender unit keeps the hand-off readable in physical terms.
HANDOFF_SCALE = 1.0


def handoff_export(directory):
    """Write this DCC's probe cases for the other DCCs to import."""
    import json

    cases = {}
    for case, kwargs in probe.CASES:
        reset(HANDOFF_SCALE)
        obj = make_tetra("probe", HANDOFF_SCALE)
        set_case(obj, kwargs, HANDOFF_SCALE)
        world = world_metres(obj, HANDOFF_SCALE)

        path = os.path.join(directory, f"src_{DCC}_{case}.krsm")
        models = export_model(obj, path)
        cases[case] = {"world_metres": probe.round_positions(world), "models": len(models)}
        print(f"  export {case}: {len(models)} model(s) -> {os.path.basename(path)}")

    with open(os.path.join(directory, f"{DCC}_src.json"), "w", encoding="utf-8") as fh:
        json.dump({"dcc": DCC, "up_axis": UP_AXIS, "cases": cases}, fh, indent=2, sort_keys=True)
    return 0


def handoff_import(directory):
    """Import every other DCC's probe files and record the world positions."""
    import json

    cases = {}
    for source in HANDOFF_DCCS:
        if source == DCC:
            continue
        for case, _kwargs in probe.CASES:
            path = os.path.join(directory, f"src_{source}_{case}.krsm")
            if not os.path.exists(path):
                continue
            reset(HANDOFF_SCALE)
            obj = import_model(path)
            bpy.context.view_layer.update()
            cases[f"{source}_{case}"] = {
                "source": source,
                "case": case,
                "world_metres": probe.round_positions(world_metres(obj, HANDOFF_SCALE)),
            }
            print(f"  import {source}/{case}: ok")

    with open(os.path.join(directory, f"{DCC}_imported.json"), "w", encoding="utf-8") as fh:
        json.dump({"dcc": DCC, "up_axis": UP_AXIS, "cases": cases}, fh, indent=2, sort_keys=True)
    return 0


_mode = os.environ.get("KUR1OUS_HANDOFF_MODE")
_directory = os.environ.get("KUR1OUS_HANDOFF_DIR")
if _mode in ("export", "import") and _directory:
    os.makedirs(_directory, exist_ok=True)
    sys.exit(handoff_export(_directory) if _mode == "export" else handoff_import(_directory))

main()
