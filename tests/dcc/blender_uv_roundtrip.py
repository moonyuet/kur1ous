"""Blender UV round-trip: does the UV layout survive export and import?

    blender -b --factory-startup --python tests/dcc/blender_uv_roundtrip.py

Held to the same standard as the Maya suite: a continuous layout must come back
as one shell, a genuine seam as two, corner UV values must be preserved, and both
encodings must behave identically. Blender stores UVs per loop, so the checks are
coordinate-based (see `_uv_probe.uv_shell_count`).
"""

from __future__ import annotations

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

import _uv_probe as probe  # noqa: E402
from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.blender import export_model, import_model  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_mesh(name, uvs):
    """Two-quad strip with the given corner UVs in polygon-corner order."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(probe.VERTS, [], probe.FACES)
    mesh.update()
    layer = mesh.uv_layers.new(name="UVMap")
    for loop_index, (u, v) in enumerate(uvs):
        layer.data[loop_index].uv = (u, v)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def loop_uvs(obj):
    """Corner UVs in polygon-corner order, as a flat buffer."""
    mesh = obj.data
    layer = mesh.uv_layers.active
    if layer is None:
        return None
    out = []
    for loop in mesh.loops:
        uv = layer.data[loop.index].uv
        out.extend((float(uv[0]), float(uv[1])))
    return out


def decoded(blob):
    _verts, offsets, indices, uvs = _ensure_native().decode_geometry_uv(blob, "Y", 1.0)
    return list(offsets), list(indices), (None if uvs is None else list(uvs))


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_blender_uv_")
    try:
        for case, uvs, expected_shells in probe.CASES:
            for codec in ("ascii", "binary"):
                reset()
                obj = make_mesh(f"uv_{case}", uvs)
                source = loop_uvs(obj)
                source_shells = probe.uv_shell_count(
                    probe.offsets_for(), [i for face in probe.FACES for i in face], source
                )

                label = f"{case}/{codec}"
                check(
                    f"{label}: source has {expected_shells} shell(s)",
                    source_shells == expected_shells,
                    f"got {source_shells}",
                )

                path = os.path.join(root, f"blender_{case}_{codec}.krsm")
                export_model(obj, path, codec)
                offsets, indices, canonical = decoded(
                    open(os.path.splitext(path)[0] + ".krsgeo", "rb").read()
                )

                check(
                    f"{label}: exported UVs match the source",
                    probe.max_uv_delta(source, canonical) < 1e-6,
                    f"delta {probe.max_uv_delta(source, canonical)}",
                )
                check(
                    f"{label}: exported layout keeps {expected_shells} shell(s)",
                    probe.uv_shell_count(offsets, indices, canonical) == expected_shells,
                    f"got {probe.uv_shell_count(offsets, indices, canonical)}",
                )

                reset()
                imported = import_model(path)
                imported_uvs = loop_uvs(imported)
                if imported_uvs is None:
                    check(f"{label}: imported mesh has a UV layer", False)
                    continue
                check(
                    f"{label}: imported UVs match the source",
                    probe.max_uv_delta(source, imported_uvs) < 1e-6,
                    f"delta {probe.max_uv_delta(source, imported_uvs)}",
                )
                imported_shells = probe.uv_shell_count(
                    probe.offsets_for(),
                    [i for face in probe.FACES for i in face],
                    imported_uvs,
                )
                check(
                    f"{label}: imported layout keeps {expected_shells} shell(s)",
                    imported_shells == expected_shells,
                    f"got {imported_shells}",
                )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("blender uv round trip: all checks passed")
    sys.exit(0)


main()
