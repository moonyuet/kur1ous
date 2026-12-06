"""3ds Max UV round-trip: does the UV layout survive export and import?

    3dsmaxbatch tests/dcc/max_uv_roundtrip.py

3ds Max meshes are triangles, so the two-quad fixture is fan-triangulated. Held to
the same standard as the Maya, Blender and Houdini suites: a continuous layout
returns as one shell, a genuine seam as two, corner UV values are preserved, and
both encodings behave identically.

The shell check is the point of this suite. Writing one map vertex per corner
leaves every triangle as its own UV island, so the values look right while the
shells do not — the symptom Maya had.
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
for path in (_PYTHON, _HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

from pymxs import runtime as rt  # noqa: E402  (only inside 3ds Max)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _uv_probe as probe  # noqa: E402
from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc.max import _apply_corner_uvs, export_model, import_model  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def triangulate(quad_uvs):
    """Fan-triangulate the fixture quads, keeping corner UVs in face order."""
    tris, uvs = [], []
    cursor = 0
    for face in probe.FACES:
        corners = quad_uvs[cursor:cursor + len(face)]
        cursor += len(face)
        for j in range(1, len(face) - 1):
            tris.append((face[0], face[j], face[j + 1]))
            uvs.extend((corners[0], corners[j], corners[j + 1]))
    return tris, uvs


def build_mesh(name, tris, tri_uvs):
    mesh = rt.mesh()
    mesh.numverts = len(probe.VERTS)
    mesh.numfaces = len(tris)
    for i, position in enumerate(probe.VERTS):
        rt.setVert(mesh, i + 1, rt.point3(position[0], position[1], position[2]))
    for i, tri in enumerate(tris):
        rt.setFace(mesh, i + 1, rt.point3(tri[0] + 1, tri[1] + 1, tri[2] + 1))
    rt.update(mesh)
    obj = rt.convertTo(mesh, rt.Editable_mesh)
    obj.name = name
    rt.update(obj)

    flat = probe.flat(tri_uvs)
    _apply_corner_uvs(rt, obj, tris, list(range(len(flat) // 2)), flat)
    rt.update(obj)
    return obj


def read_uvs(obj):
    """(offsets, mesh-vertex indices, flat corner UVs, map vertex count, map ids)."""
    faces = int(rt.getNumFaces(obj))
    map_verts = int(rt.meshop.getNumMapVerts(obj, 1))
    offsets, indices, uvs, map_ids = [0], [], [], []
    for face in range(1, faces + 1):
        face_map_ids = rt.meshop.getMapFace(obj, 1, face)
        vert_ids = rt.getFace(obj, face)
        for corner in range(3):
            map_id = int(face_map_ids[corner])
            point = rt.meshop.getMapVert(obj, 1, map_id)
            indices.append(int(vert_ids[corner]) - 1)
            uvs.extend((float(point.x), float(point.y)))
            map_ids.append(map_id)
        offsets.append(len(indices))
    return offsets, indices, uvs, map_verts, map_ids


def resolve(imported):
    if isinstance(imported, str):
        return rt.getNodeByName(imported)
    return imported


def decoded(path):
    with open(os.path.splitext(path)[0] + ".krsgeo", "rb") as fh:
        _verts, offsets, indices, uvs = _ensure_native().decode_geometry_uv(
            fh.read(), "Z", 1.0
        )
    return list(offsets), list(indices), (None if uvs is None else list(uvs))


def main():
    outdir = os.path.join(os.environ.get("TEMP", "."), "kur1ous_max_uv")
    os.makedirs(outdir, exist_ok=True)

    for case, quad_uvs, expected_shells in probe.CASES:
        tris, tri_uvs = triangulate(quad_uvs)
        corners_total = 3 * len(tris)
        for codec in ("ascii", "binary"):
            label = f"{case}/{codec}"
            rt.resetMaxFile(rt.name("noPrompt"))

            source = build_mesh("uv_source", tris, tri_uvs)
            src_offsets, _, src_uvs, src_map_verts, src_map_ids = read_uvs(source)
            src_flat = probe.flat(tri_uvs)
            check(
                f"{label}: source UVs are as authored",
                probe.max_uv_delta(src_flat, src_uvs) < 1e-6,
                f"delta {probe.max_uv_delta(src_flat, src_uvs)}",
            )
            check(
                f"{label}: source has {expected_shells} welded shell(s)",
                probe.map_shell_count(src_offsets, src_map_ids) == expected_shells,
                f"got {probe.map_shell_count(src_offsets, src_map_ids)} "
                f"from {src_map_verts} map verts for {corners_total} corners",
            )

            path = os.path.join(outdir, f"max_{case}_{codec}.krsm")
            rt.select(source)
            export_model(path, codec)
            out_offsets, out_indices, canonical = decoded(path)
            check(
                f"{label}: exported UVs match the source",
                probe.max_uv_delta(src_flat, canonical) < 1e-6,
                f"delta {probe.max_uv_delta(src_flat, canonical)}",
            )
            check(
                f"{label}: exported layout keeps {expected_shells} shell(s)",
                probe.uv_shell_count(out_offsets, out_indices, canonical) == expected_shells,
                f"got {probe.uv_shell_count(out_offsets, out_indices, canonical)}",
            )

            rt.resetMaxFile(rt.name("noPrompt"))
            imported = resolve(import_model(path))
            in_offsets, _, in_uvs, in_map_verts, in_map_ids = read_uvs(imported)
            check(
                f"{label}: imported UVs match the source",
                probe.max_uv_delta(src_flat, in_uvs) < 1e-6,
                f"delta {probe.max_uv_delta(src_flat, in_uvs)}",
            )
            check(
                f"{label}: imported layout keeps {expected_shells} welded shell(s)",
                probe.map_shell_count(in_offsets, in_map_ids) == expected_shells,
                f"got {probe.map_shell_count(in_offsets, in_map_ids)} "
                f"from {in_map_verts} map verts for {corners_total} corners",
            )

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("3ds Max uv round trip: all checks passed")
    sys.exit(0)


main()
