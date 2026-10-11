"""Maya transform fidelity: canonical export + round trip, in cm, m and mm scenes.

Maya's API (``MFnMesh.getPoints``, ``MDagPath.inclusiveMatrix``) always works in
Maya's internal linear unit — centimetres — no matter what the scene's display
unit is. This harness therefore authors the probe at 100x and checks the
bounding box as an independent confirmation, so a unit mistake cannot cancel out
between the expectation and the code under test.

    mayapy tests/dcc/maya_transforms.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

while _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
for _name in [n for n in sys.modules if n == "kur1ous" or n.startswith("kur1ous.")]:
    del sys.modules[_name]

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _transform_probe as probe  # noqa: E402
from maya import cmds  # noqa: E402
from maya.api import OpenMaya as api  # noqa: E402

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.maya import export_model, import_model  # noqa: E402

# Maya transforms are *attributes*, and attribute values are in the scene's display unit,
# while the API itself is always centimetres. Reading a transform back therefore needs the
# display unit, which is why this parse lives with the test rather than in the module.
_LINEAR_UNITS = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "km": 1000.0,
    "in": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
}


def _metres_per_unit(cmds) -> float:
    """Metres in Maya's display linear unit for the current scene."""
    try:
        unit = cmds.currentUnit(query=True, linear=True)
    except (AttributeError, RuntimeError):
        return 0.01
    return _LINEAR_UNITS.get(str(unit).lower(), 0.01)


UP_AXIS = "Y"
# Maya's internal linear unit. Verified at runtime through exactWorldBoundingBox.
MAYA_INTERNAL_METERS_PER_UNIT = 0.01
KNOWN_UNIT_SCALE = {"cm": 0.01, "m": 1.0, "mm": 0.001}
_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def make_tetra(name):
    """Author the probe in Maya's internal units (centimetres)."""
    points = api.MPointArray(
        [
            api.MPoint(*probe.to_authoring(vertex, MAYA_INTERNAL_METERS_PER_UNIT))
            for vertex in probe.VERTS
        ]
    )
    counts = api.MIntArray([3] * len(probe.FACES))
    connects = api.MIntArray([index for face in probe.FACES for index in face])
    fn = api.MFnMesh()
    fn.create(points, counts, connects)
    transform = cmds.listRelatives(fn.name(), parent=True, fullPath=True)[0]
    return cmds.rename(transform, name), fn


def set_case(transform, case_kwargs, current_unit_scale):
    """Transform attributes are in the scene's *display* units."""
    translate = probe.to_authoring(
        case_kwargs.get("translate", (0.0, 0.0, 0.0)), current_unit_scale
    )
    scale = case_kwargs.get("uniform_scale", 1.0)
    cmds.setAttr(transform + ".translate", *translate)
    cmds.setAttr(transform + ".rotateY", case_kwargs.get("rotate_degrees", 0.0))
    cmds.setAttr(transform + ".scale", scale, scale, scale)


def world_metres(transform):
    """World positions in metres, via the API's internal-unit space."""
    shape = cmds.listRelatives(transform, shapes=True, fullPath=True, type="mesh")[0]
    selector = api.MSelectionList()
    selector.add(shape)
    fn = api.MFnMesh(selector.getDagPath(0))
    return [
        probe.to_metres((point.x, point.y, point.z), MAYA_INTERNAL_METERS_PER_UNIT)
        for point in fn.getPoints(api.MSpace.kWorld)
    ]


def decoded_canonical(path):
    """Canonical Y-up metres, straight out of the geometry blob."""
    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()
    verts, _offsets, _indices, _uvs = _ensure_native().decode_geometry_uv(data, "Y", 1.0)
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


def main():
    outdir = tempfile.mkdtemp(prefix="kur1ous_maya_xform_")
    runs = []
    try:
        for unit in ("cm", "m", "mm"):
            cmds.file(new=True, force=True)
            cmds.currentUnit(linear=unit)
            current_unit_scale = _metres_per_unit(cmds)
            print(
                f"\n== Maya scene units: {unit} "
                f"(exporter unit factor {current_unit_scale}) =="
            )
            check(
                f"{unit}: exporter unit factor matches the known value",
                abs(current_unit_scale - KNOWN_UNIT_SCALE[unit]) < 1e-12,
                f"got {current_unit_scale}, expected {KNOWN_UNIT_SCALE[unit]}",
            )

            for case, kwargs in probe.CASES:
                cmds.file(new=True, force=True)
                # A new scene resets the linear unit to Maya's default (cm).
                cmds.currentUnit(linear=unit)
                current_unit_scale = _metres_per_unit(cmds)

                transform, _fn = make_tetra("probe")

                # Independent confirmation that the authored object really is
                # 1 m x 2 m x 3 m, and that the internal unit is centimetres.
                bbox = cmds.exactWorldBoundingBox(transform)  # display units
                bbox_metres = probe.to_metres(bbox[3:6], current_unit_scale)
                check(
                    f"{unit}/{case}: probe authored at 1x2x3 metres",
                    probe.max_delta([bbox_metres], [(1.0, 2.0, 3.0)]) < 1e-6,
                    f"bounding box {tuple(round(c, 6) for c in bbox_metres)} m",
                )

                set_case(transform, kwargs, current_unit_scale)
                cmds.select(transform, replace=True)
                original = world_metres(transform)

                path = os.path.join(outdir, f"maya_{unit}_{case}.krsm")
                models = export_model(path)
                if len(models) != 1:
                    check(f"{unit}/{case}: single model exported", False, f"got {len(models)}")
                    continue

                actual = decoded_canonical(path)
                expected = probe.expected_canonical(kwargs, UP_AXIS)
                delta = probe.report(f"{unit}/{case}", expected, actual)
                if delta >= 1e-5:
                    _FAILURES.append(f"{unit}/{case} canonical export")

                cmds.file(new=True, force=True)
                cmds.currentUnit(linear=unit)
                imported = import_model(path)
                imported_world = world_metres(imported)
                rt_delta = probe.report(
                    f"{unit}/{case} roundtrip", original, imported_world
                )
                if rt_delta >= 1e-5:
                    _FAILURES.append(f"{unit}/{case} round trip")

                runs.append(
                    {
                        "unit": unit,
                        "unit_scale": current_unit_scale,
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

    probe.write_results("maya", {"dcc": "maya", "up_axis": UP_AXIS, "runs": runs})
    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        return 1
    print("maya transforms: all checks passed")
    return 0


DCC = "maya"
HANDOFF_DCCS = ("maya", "blender", "houdini", "max")


def handoff_export(directory):
    """Write this DCC's probe cases for the other DCCs to import."""
    import json

    cases = {}
    for case, kwargs in probe.CASES:
        cmds.file(new=True, force=True)
        unit_scale = _metres_per_unit(cmds)  # transform attributes use display units
        transform, _fn = make_tetra("probe")
        set_case(transform, kwargs, unit_scale)
        cmds.select(transform, replace=True)
        world = world_metres(transform)

        path = os.path.join(directory, f"src_{DCC}_{case}.krsm")
        models = export_model(path)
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
            cmds.file(new=True, force=True)  # default scene: centimetres
            transform = import_model(path)
            cases[f"{source}_{case}"] = {
                "source": source,
                "case": case,
                "world_metres": probe.round_positions(world_metres(transform)),
            }
            print(f"  import {source}/{case}: ok")

    with open(os.path.join(directory, f"{DCC}_imported.json"), "w", encoding="utf-8") as fh:
        json.dump({"dcc": DCC, "up_axis": UP_AXIS, "cases": cases}, fh, indent=2, sort_keys=True)
    return 0


if __name__ == "__main__":
    _mode = os.environ.get("KUR1OUS_HANDOFF_MODE")
    _directory = os.environ.get("KUR1OUS_HANDOFF_DIR")
    if _mode in ("export", "import") and _directory:
        os.makedirs(_directory, exist_ok=True)
        sys.exit(
            handoff_export(_directory) if _mode == "export" else handoff_import(_directory)
        )
    sys.exit(main())
