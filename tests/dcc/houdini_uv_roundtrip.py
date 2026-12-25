"""Houdini UV round-trip: does the UV layout survive export and import?

    hython tests/dcc/houdini_uv_roundtrip.py

Same standard as the Maya and Blender suites: a continuous layout must come back
as one shell, a genuine seam as two, corner UV values must be preserved, and both
encodings must behave identically. Import goes through the generated HDA, so this
also covers the decoder that ships as `kur1ous_krsgeo.hda` — which is backed up
and restored because importing regenerates it.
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

import hou  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _uv_probe as probe  # noqa: E402
from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.houdini import export_model, import_model  # noqa: E402

_HDA = os.path.join(_PYTHON, "kur1ous", "dcc", "kur1ous_krsgeo.hda")

_BUILD_CODE = """\
import hou
node = hou.pwd()
geo = node.geometry()
geo.clear()
verts = {verts!r}
faces = {faces!r}
face_uvs = {uvs!r}
points = [geo.createPoint() for _ in verts]
for point, position in zip(points, verts):
    point.setPosition(hou.Vector3(*position))
uv_attrib = geo.addAttrib(hou.attribType.Vertex, 'uv', (0.0, 0.0, 0.0))
for face, uvs in zip(faces, face_uvs):
    # NB: createPolygon([points]) silently yields a 0-vertex polygon on
    # Houdini 22; build the polygon and add the vertices explicitly.
    poly = geo.createPolygon()
    for index, (u, v) in zip(face, uvs):
        vertex = poly.addVertex(points[index])
        vertex.setAttribValue(uv_attrib, (u, v, 0.0))
"""

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def per_face(uvs):
    out, cursor = [], 0
    for face in probe.FACES:
        out.append(uvs[cursor:cursor + len(face)])
        cursor += len(face)
    return out


def build(uvs):
    hou.hipFile.clear(suppress_save_prompt=True)
    container = hou.node("/obj").createNode("geo", "probe")
    sop = container.createNode("python", "uv_probe")
    sop.parm("python").set(
        _BUILD_CODE.format(verts=probe.VERTS, faces=probe.FACES, uvs=per_face(uvs))
    )
    sop.setDisplayFlag(True)
    sop.setRenderFlag(True)
    return container, sop


def topology(geo):
    offsets, indices = [0], []
    for prim in geo.prims():
        for vertex in prim.vertices():
            indices.append(vertex.point().number())
        offsets.append(len(indices))
    return offsets, indices


def corner_uvs(geo):
    """Vertex (corner) UVs in polygon-corner order, as a flat buffer."""
    attrib = geo.findVertexAttrib("uv")
    if attrib is None:
        return None
    out = []
    for prim in geo.prims():
        for vertex in prim.vertices():
            value = vertex.attribValue(attrib)
            out.extend((float(value[0]), float(value[1])))
    return out


def decoded(blob):
    _verts, offsets, indices, uvs = _ensure_native().decode_geometry_uv(blob, "Y", 1.0)
    return list(offsets), list(indices), (None if uvs is None else list(uvs))


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_houdini_uv_")
    backup = os.path.join(root, "hda_backup.hda")
    had_hda = os.path.exists(_HDA)
    if had_hda:
        shutil.copy2(_HDA, backup)
    try:
        for case, uvs, expected_shells in probe.CASES:
            for codec in ("ascii", "binary"):
                _container, sop = build(uvs)
                geo = sop.geometry()
                source = corner_uvs(geo)
                offsets, indices = topology(geo)
                label = f"{case}/{codec}"
                check(
                    f"{label}: source has {expected_shells} shell(s)",
                    probe.uv_shell_count(offsets, indices, source) == expected_shells,
                    f"got {probe.uv_shell_count(offsets, indices, source)}",
                )

                path = os.path.join(root, f"houdini_{case}_{codec}.krsm")
                sop.setSelected(True, clear_all_selected=True)
                export_model(path, codec)
                with open(os.path.splitext(path)[0] + ".krsgeo", "rb") as fh:
                    out_offsets, out_indices, canonical = decoded(fh.read())

                check(
                    f"{label}: exported UVs match the source",
                    probe.max_uv_delta(source, canonical) < 1e-6,
                    f"delta {probe.max_uv_delta(source, canonical)}",
                )
                check(
                    f"{label}: exported layout keeps {expected_shells} shell(s)",
                    probe.uv_shell_count(out_offsets, out_indices, canonical) == expected_shells,
                    f"got {probe.uv_shell_count(out_offsets, out_indices, canonical)}",
                )

                hou.hipFile.clear(suppress_save_prompt=True)
                node = hou.node(import_model(path))
                imported_geo = node.geometry()
                imported = corner_uvs(imported_geo)
                if imported is None:
                    check(f"{label}: imported geometry has a uv attribute", False)
                    continue
                in_offsets, in_indices = topology(imported_geo)
                check(
                    f"{label}: imported UVs match the source",
                    probe.max_uv_delta(source, imported) < 1e-6,
                    f"delta {probe.max_uv_delta(source, imported)}",
                )
                check(
                    f"{label}: imported layout keeps {expected_shells} shell(s)",
                    probe.uv_shell_count(in_offsets, in_indices, imported) == expected_shells,
                    f"got {probe.uv_shell_count(in_offsets, in_indices, imported)}",
                )
    finally:
        # Importing regenerates the shipped HDA; keep the checkout byte-stable.
        if had_hda:
            shutil.copy2(backup, _HDA)
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("houdini uv round trip: all checks passed")
    sys.exit(0)


main()
