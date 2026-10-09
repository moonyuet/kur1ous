"""3ds Max transform fidelity: canonical export + round trip, in metres and inches.

Run headless (Python's stdout only reaches the listener log):

    & "C:\\Program Files\\Autodesk\\3ds Max 2027\\3dsmaxbatch.exe" `
        tests\\dcc\\max_transforms.py -v 1 -listenerlog tmp\\max_xform.log

MAXScript semantics this harness relies on (each verified below, not assumed):

* ``getVert <node> i`` returns **world**-space coordinates, while
  ``getVert <node>.mesh i`` returns object space;
* ``snapshotAsMesh <node>`` returns a TriMesh value already in **world** space.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

from pymxs import runtime as rt  # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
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
from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.max import _scene_unit_scale, export_model, import_model  # noqa: E402

UP_AXIS = "Z"
_UNIT_TYPES = (("meters", 1.0), ("inches", 0.0254))
_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def reset(unit_type, unit_scale):
    rt.resetMaxFile(rt.name("noPrompt"))
    try:
        rt.units.SystemType = rt.name(unit_type)
    except Exception as exc:  # noqa: BLE001
        print(f"    (SystemType assignment failed: {type(exc).__name__}: {exc})")
    if abs(_scene_unit_scale(rt) - unit_scale) > 1e-9:
        try:
            rt.units.SystemScale = unit_scale
        except Exception as exc:  # noqa: BLE001
            print(f"    (SystemScale assignment failed: {type(exc).__name__}: {exc})")


def make_tetra(name, unit_scale):
    """Author the probe as a TriMesh in system units, then convert to a node."""
    verts = [probe.to_authoring(vertex, unit_scale) for vertex in probe.VERTS]
    mesh = rt.mesh()
    mesh.numverts = len(verts)
    mesh.numfaces = len(probe.FACES)
    for index, (x, y, z) in enumerate(verts):
        rt.setVert(mesh, index + 1, rt.Point3(x, y, z))
    for index, (a, b, c) in enumerate(probe.FACES):
        rt.setFace(mesh, index + 1, rt.Point3(a + 1, b + 1, c + 1))
    rt.update(mesh)
    obj = rt.convertTo(mesh, rt.Editable_mesh)
    obj.name = name
    rt.resetTransform(obj)
    rt.resetScale(obj)
    rt.update(obj)
    return obj


def set_case(obj, case_kwargs, unit_scale):
    """Positions are in system units; the rotation matches the other DCCs.

    Two 3ds Max quirks are handled here, both measured on 3ds Max 2027:

    * its Euler ``rotation`` property is clockwise-positive about Z
      (``eulerAngles(0, 0, +90)`` maps (1, 0, 0) to (0, -1, 0), while MAXScript's
      ``rotate obj 90 Z`` maps it to (0, 1, 0)), so a right-handed +90 about the
      up axis is ``-90`` in this property;
    * ``pos`` must be assigned **last**. Setting ``rotation`` on a node that
      already has a position rotates that position vector as well, giving
      ``R @ T @ S`` instead of ``T @ R @ S`` (measured: v1 becomes (-3, 4, 4)
      rather than (2, 5, 4)).
    """
    uniform = case_kwargs.get("uniform_scale", 1.0)
    obj.rotation = rt.eulerAngles(
        0.0, 0.0, -case_kwargs.get("rotate_degrees", 0.0)
    )
    obj.scale = rt.Point3(uniform, uniform, uniform)
    obj.pos = rt.Point3(
        *probe.to_authoring(case_kwargs.get("translate", (0.0, 0.0, 0.0)), unit_scale)
    )
    rt.update(obj)


def _verts_from(callable_get, count):
    positions = []
    for i in range(count):
        point = callable_get(i + 1)
        positions.append((float(point.x), float(point.y), float(point.z)))
    return positions


def world_metres(obj, unit_scale):
    """World-space verts (MAXScript's node-level getVert), converted to metres."""
    return [
        probe.to_metres(vertex, unit_scale)
        for vertex in _verts_from(lambda i: rt.getVert(obj, i), int(rt.getNumVerts(obj)))
    ]


def decoded_canonical(path):
    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()
    verts, _offsets, _indices, _uvs = _ensure_native().decode_geometry_uv(data, "Y", 1.0)
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


def probe_semantics():
    """Establish getVert/snapshotAsMesh spaces rather than assuming them."""
    print("\n== MAXScript space semantics ==")
    reset("meters", 1.0)
    obj = make_tetra("space_probe", 1.0)
    obj.pos = rt.Point3(100.0, 0.0, 0.0)
    rt.update(obj)

    node_x = sorted(float(rt.getVert(obj, i + 1).x) for i in range(4))
    try:
        base_x = sorted(float(rt.getVert(obj.mesh, i + 1).x) for i in range(4))
    except Exception as exc:  # noqa: BLE001
        base_x = None
        print(f"    (obj.mesh unavailable: {type(exc).__name__}: {exc})")

    snapshot = rt.snapshotAsMesh(obj)
    snap_x = sorted(float(rt.getVert(snapshot, i + 1).x) for i in range(4))
    rt.delete(snapshot)

    print(f"    node verts (getVert node)      x: {[round(x, 4) for x in node_x]}")
    if base_x is not None:
        print(f"    object verts (getVert .mesh)   x: {[round(x, 4) for x in base_x]}")
    print(f"    snapshot verts (snapshotAsMesh)x: {[round(x, 4) for x in snap_x]}")

    check("getVert on a node returns world space", max(node_x) > 99.0, f"max {max(node_x)}")
    if base_x is not None:
        check(
            "getVert on node.mesh returns object space",
            max(base_x) < 10.0,
            f"max {max(base_x)}",
        )
    check(
        "snapshotAsMesh returns WORLD space (the exporter treats it as object space)",
        max(snap_x) > 99.0,
        f"max {max(snap_x)} -- 100 means the node transform is already baked in",
    )


def main():
    print(f"3ds Max {rt.maxVersion()}")
    outdir = tempfile.mkdtemp(prefix="kur1ous_max_xform_")
    runs = []
    try:
        probe_semantics()

        for unit_type, expected_scale in _UNIT_TYPES:
            print(f"\n== 3ds Max system units: {unit_type} ==")
            reset(unit_type, expected_scale)
            unit_scale = _scene_unit_scale(rt)
            check(
                f"{unit_type}: exporter unit factor is metres per system unit",
                abs(unit_scale - expected_scale) < 1e-9,
                f"got {unit_scale}, expected {expected_scale}",
            )

            for case, kwargs in probe.CASES:
                reset(unit_type, expected_scale)
                unit_scale = _scene_unit_scale(rt)
                obj = make_tetra("probe", unit_scale)
                set_case(obj, kwargs, unit_scale)
                original = world_metres(obj, unit_scale)

                path = os.path.join(outdir, f"max_{unit_type}_{case}.krsm")
                rt.select(obj)
                models = export_model(path)
                if len(models) != 1:
                    check(f"{unit_type}/{case}: single model exported", False, f"got {len(models)}")
                    continue

                actual = decoded_canonical(path)
                expected = probe.expected_canonical(kwargs, UP_AXIS)
                delta = probe.report(f"{unit_type}/{case}", expected, actual)
                if delta >= 1e-5:
                    _FAILURES.append(f"{unit_type}/{case} canonical export")

                reset(unit_type, expected_scale)
                imported = import_model(path)
                imported_world = world_metres(imported, _scene_unit_scale(rt))
                rt_delta = probe.report(
                    f"{unit_type}/{case} roundtrip", original, imported_world
                )
                if rt_delta >= 1e-5:
                    _FAILURES.append(f"{unit_type}/{case} round trip")

                runs.append(
                    {
                        "unit": unit_type,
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

    probe.write_results("max", {"dcc": "max", "up_axis": UP_AXIS, "runs": runs})
    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("3ds Max transforms: all checks passed")
    sys.exit(0)


DCC = "max"
HANDOFF_DCCS = ("maya", "blender", "houdini", "max")
# 3ds Max's own out-of-the-box system unit, so the hand-off is what a user gets.
HANDOFF_UNIT = ("inches", 0.0254)


def handoff_export(directory):
    """Write this DCC's probe cases for the other DCCs to import."""
    import json

    cases = {}
    for case, kwargs in probe.CASES:
        reset(*HANDOFF_UNIT)
        unit_scale = _scene_unit_scale(rt)
        obj = make_tetra("probe", unit_scale)
        set_case(obj, kwargs, unit_scale)
        world = world_metres(obj, unit_scale)

        path = os.path.join(directory, f"src_{DCC}_{case}.krsm")
        rt.select(obj)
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
            reset(*HANDOFF_UNIT)
            imported = import_model(path)
            cases[f"{source}_{case}"] = {
                "source": source,
                "case": case,
                "world_metres": probe.round_positions(
                    world_metres(imported, _scene_unit_scale(rt))
                ),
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
