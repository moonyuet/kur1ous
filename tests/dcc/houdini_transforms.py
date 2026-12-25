"""Houdini transform fidelity: canonical export + decode-back.

    hython tests/dcc/houdini_transforms.py

``import_model`` is not exercised: it installs a digital asset and writes
``kur1ous_krsgeo.hda`` next to the package, which a test must not do to a tracked
file. The decode half of the import (which is all the asset does to positions) is
checked directly instead.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

import hou  # noqa: E402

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
from kur1ous.dcc.houdini import _scene_unit_scale, export_model  # noqa: E402

UP_AXIS = "Y"
_BUILD_CODE = """\
import hou
node = hou.pwd()
geo = node.geometry()
verts = {verts!r}
faces = {faces!r}
points = [geo.createPoint() for _ in verts]
for point, position in zip(points, verts):
    point.setPosition(hou.Vector3(position[0], position[1], position[2]))
for face in faces:
    # NB: createPolygon([points]) silently yields a 0-vertex polygon on
    # Houdini 22; build the polygon and add the vertices explicitly.
    poly = geo.createPolygon()
    for index in face:
        poly.addVertex(points[index])
"""
_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def build_scene(unit_scale):
    """OBJ holding one Python SOP that authors the probe in Houdini units."""
    hou.hipFile.clear(suppress_save_prompt=True)
    # A new hip resets the unit length, so set it on every build. `unitlength
    # <metres>` is the real hscript setter; `units -s cm` does not exist (it
    # returns "Unknown command" instead of raising).
    hou.hscript(f"unitlength {unit_scale}")
    obj = hou.node("/obj")
    container = obj.createNode("geo", "probe_geo")
    sop = container.createNode("python", "probe")
    verts = [probe.to_authoring(vertex, unit_scale) for vertex in probe.VERTS]
    sop.parm("python").set(
        _BUILD_CODE.format(verts=verts, faces=[list(face) for face in probe.FACES])
    )
    sop.setDisplayFlag(True)
    sop.setRenderFlag(True)
    container.setDisplayFlag(True)
    return container, sop


def set_case(container, case_kwargs, unit_scale):
    """OBJ transform parms are in Houdini units; rotation about the up axis (Y)."""
    translate = probe.to_authoring(
        case_kwargs.get("translate", (0.0, 0.0, 0.0)), unit_scale
    )
    container.parm("tx").set(translate[0])
    container.parm("ty").set(translate[1])
    container.parm("tz").set(translate[2])
    container.parm("ry").set(case_kwargs.get("rotate_degrees", 0.0))
    uniform = case_kwargs.get("uniform_scale", 1.0)
    for parm in ("sx", "sy", "sz"):
        container.parm(parm).set(uniform)


def source_world_units(sop, container):
    """Source world positions in Houdini units, straight from the hou API."""
    matrix = container.worldTransform()
    out = []
    for point in sop.geometry().points():
        position = point.position() * matrix
        out.append((position[0], position[1], position[2]))
    return out


def decode(path, up_axis, scale):
    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()
    verts, _offsets, _indices, _uvs = _ensure_native().decode_geometry_uv(
        data, up_axis, scale
    )
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


def main():
    outdir = tempfile.mkdtemp(prefix="kur1ous_houdini_xform_")
    runs = []
    try:
        # build_scene applies `unitlength <metres>` after every hipFile.clear,
        # so both settings are genuinely exercised.
        unit_settings = [("m", 1.0), ("cm", 0.01)]

        for label_unit, expected_scale in unit_settings:
            container, sop = build_scene(expected_scale)
            unit_scale = _scene_unit_scale(hou)
            print(f"\n== Houdini unit length: {label_unit} ==")
            check(
                f"{label_unit}: exporter unit factor is metres per unit",
                abs(unit_scale - expected_scale) < 1e-9,
                f"got {unit_scale}, expected {expected_scale}",
            )

            for case, kwargs in probe.CASES:
                container, sop = build_scene(unit_scale)
                set_case(container, kwargs, unit_scale)
                original_units = source_world_units(sop, container)
                original_metres = [
                    probe.to_metres(vertex, unit_scale) for vertex in original_units
                ]

                path = os.path.join(outdir, f"houdini_{label_unit}_{case}.krsm")
                sop.setSelected(True, clear_all_selected=True)
                models = export_model(path)
                if len(models) != 1:
                    check(f"{label_unit}/{case}: single model exported", False, f"got {len(models)}")
                    continue

                actual = decode(path, "Y", 1.0)
                expected = probe.expected_canonical(kwargs, UP_AXIS)
                delta = probe.report(f"{label_unit}/{case}", expected, actual)
                if delta >= 1e-5:
                    _FAILURES.append(f"{label_unit}/{case} canonical export")

                # Decode half of the import: canonical -> Houdini units.
                decoded_units = decode(path, "Y", unit_scale)
                rt_delta = probe.report(
                    f"{label_unit}/{case} decode-back", original_units, decoded_units
                )
                if rt_delta >= 1e-5:
                    _FAILURES.append(f"{label_unit}/{case} decode back")

                runs.append(
                    {
                        "unit": label_unit,
                        "unit_scale": unit_scale,
                        "case": case,
                        "expected_canonical": probe.round_positions(expected),
                        "actual_canonical": probe.round_positions(actual),
                        "canonical_delta": delta,
                        "original_world": probe.round_positions(original_metres),
                        "imported_world": probe.round_positions(
                            [probe.to_metres(v, unit_scale) for v in decoded_units]
                        ),
                        "roundtrip_delta": rt_delta,
                    }
                )
    finally:
        shutil.rmtree(outdir, ignore_errors=True)

    probe.write_results("houdini", {"dcc": "houdini", "up_axis": UP_AXIS, "runs": runs})
    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        return 1
    print("houdini transforms: all checks passed")
    return 0


DCC = "houdini"
HANDOFF_DCCS = ("maya", "blender", "houdini", "max")


def handoff_export(directory):
    """Write this DCC's probe cases for the other DCCs to import."""
    import json

    cases = {}
    for case, kwargs in probe.CASES:
        unit_scale = _scene_unit_scale(hou)
        container, sop = build_scene(unit_scale)  # also clears the hip file
        set_case(container, kwargs, unit_scale)
        world = [
            probe.to_metres(vertex, unit_scale)
            for vertex in source_world_units(sop, container)
        ]

        path = os.path.join(directory, f"src_{DCC}_{case}.krsm")
        sop.setSelected(True, clear_all_selected=True)
        models = export_model(path)
        cases[case] = {"world_metres": probe.round_positions(world), "models": len(models)}
        print(f"  export {case}: {len(models)} model(s) -> {os.path.basename(path)}")

    with open(os.path.join(directory, f"{DCC}_src.json"), "w", encoding="utf-8") as fh:
        json.dump({"dcc": DCC, "up_axis": UP_AXIS, "cases": cases}, fh, indent=2, sort_keys=True)
    return 0


def handoff_import(directory):
    """Import every other DCC's probe files and record the world positions."""
    import json

    from kur1ous.dcc.houdini import import_model

    cases = {}
    hou.hipFile.clear(suppress_save_prompt=True)  # one scene; each import adds a node
    for source in HANDOFF_DCCS:
        if source == DCC:
            continue
        for case, _kwargs in probe.CASES:
            path = os.path.join(directory, f"src_{source}_{case}.krsm")
            if not os.path.exists(path):
                continue
            unit_scale = _scene_unit_scale(hou)
            sop_path = import_model(path)
            node = hou.node(sop_path)
            parent = node.parent()
            matrix = parent.worldTransform() if parent is not None else None
            positions = []
            for point in node.geometry().points():
                position = point.position() * matrix if matrix is not None else point.position()
                positions.append(
                    probe.to_metres(
                        (position[0], position[1], position[2]), unit_scale
                    )
                )
            cases[f"{source}_{case}"] = {
                "source": source,
                "case": case,
                "world_metres": probe.round_positions(positions),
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
