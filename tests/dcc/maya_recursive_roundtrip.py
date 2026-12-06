"""Maya end-to-end checks for recursive selection export and the UV weld.

Run inside Maya (standalone or GUI) with::

    mayapy tests/dcc/maya_recursive_roundtrip.py

Covers the two reported bugs:

1. exporting with only a group / locator / set selected — the meshes *inside*
   it must be exported even though the selected node has no mesh shape of its
   own, and intermediate (construction-history) shapes must never be exported;
2. importing UVs — the shells must arrive sewn, i.e. the imported mesh must have
   the same number of UV shells as the source, not one shell per face.
"""

from __future__ import annotations

import os
import sys
import shutil
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

# Maya's standalone init rewrites sys.path and can put an installed copy of
# kur1ous (site-packages) ahead of this checkout, so pin the checkout *after*
# init and make sure nothing stale is already imported. Without this the suite
# would happily test the wrong code.
while _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)
for _name in [n for n in sys.modules if n == "kur1ous" or n.startswith("kur1ous.")]:
    del sys.modules[_name]

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(
        f"tests are loading kur1ous from {kur1ous.__file__}, not the checkout at {_PYTHON}"
    )
print(f"testing kur1ous from {kur1ous.__file__}")

from maya import cmds  # noqa: E402
from maya.api import OpenMaya as api  # noqa: E402

from kur1ous.dcc.maya import export_model, import_model  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def shape_of(transform):
    return cmds.listRelatives(transform, shapes=True, fullPath=True, type="mesh")[0]


def uv_shell_count(node):
    """Number of UV shells, from UV-id connectivity across polygon edges."""
    shape = node if cmds.objectType(node) == "mesh" else shape_of(node)
    selector = api.MSelectionList()
    selector.add(shape)
    fn = api.MFnMesh(selector.getDagPath(0))
    u_values, _ = fn.getUVs()
    _counts, ids = fn.getAssignedUVs()

    parent = list(range(len(u_values)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    corner = 0
    for i in range(fn.numPolygons):
        n = fn.polygonVertexCount(i)
        poly_ids = ids[corner:corner + n]
        for j in range(n):
            union(poly_ids[j], poly_ids[(j + 1) % n])
        corner += n
    return len({find(i) for i in range(len(u_values))})


def corner_uvs(node):
    """Face-vertex UVs in polygon-corner order."""
    shape = node if cmds.objectType(node) == "mesh" else shape_of(node)
    selector = api.MSelectionList()
    selector.add(shape)
    fn = api.MFnMesh(selector.getDagPath(0))
    u_values, v_values = fn.getUVs()
    _, ids = fn.getAssignedUVs()
    return [(u_values[i], v_values[i]) for i in ids]


def build_scene():
    """A group, a nested group, a locator parent, a set and a history shape."""
    cmds.file(new=True, force=True)
    for name in ("cubeA", "cubeB", "cubeC", "cubeD", "cubeE", "cubeF"):
        cmds.polyCube(name=name, w=1, h=1, d=1)

    inner = cmds.group("cubeC", name="inner_grp")
    outer = cmds.group("cubeA", "cubeB", inner, name="outer_grp")

    locator = cmds.spaceLocator(name="loc_parent")[0]
    cmds.parent("cubeD", locator)

    cmds.sets("cubeE", name="exportSet")

    # A transform holding an intermediate (history) shape plus a real mesh.
    history_transform = cmds.createNode("transform", name="history_tr")
    history_shape = cmds.createNode("mesh", name="history_shape", parent=history_transform)
    cmds.setAttr(history_shape + ".intermediateObject", True)
    cmds.parent("cubeF", history_transform)

    cmds.select(clear=True)
    return {
        "outer": outer,
        "locator": locator,
        "set": "exportSet",
        "history": history_transform,
    }


def names_of(models):
    return sorted(model.name for model in models)


def test_recursive_export(root):
    print("\n== recursive selection export ==")
    scene = build_scene()

    # 1. only the outer group selected: nested groups are walked too.
    cmds.select(scene["outer"], replace=True)
    path = os.path.join(root, "group.krsm")
    models = export_model(path)
    check(
        "group selection exports every mesh inside (nested group included)",
        names_of(models) == ["cubeAShape", "cubeBShape", "cubeCShape"],
        f"got {names_of(models)}",
    )
    written = sorted(f for f in os.listdir(root) if f.startswith("group"))
    check(
        "one .krsm + .krsgeo pair per mesh, nothing overwritten",
        written == [
            "group_cubeAShape.krsgeo", "group_cubeAShape.krsm",
            "group_cubeBShape.krsgeo", "group_cubeBShape.krsm",
            "group_cubeCShape.krsgeo", "group_cubeCShape.krsm",
        ],
        f"got {written}",
    )
    check(
        "the literal path is free when a group fans out",
        not os.path.exists(path),
    )

    # 2. only the locator transform selected.
    cmds.select(scene["locator"], replace=True)
    models = export_model(os.path.join(root, "loc.krsm"))
    check(
        "locator selection exports the meshes parented to it",
        names_of(models) == ["cubeDShape"],
        f"got {names_of(models)}",
    )

    # 3. only the set selected.
    cmds.select(scene["set"], replace=True)
    models = export_model(os.path.join(root, "set.krsm"))
    check(
        "set selection exports its members",
        names_of(models) == ["cubeEShape"],
        f"got {names_of(models)}",
    )

    # 4. intermediate/history shapes are never exported.
    cmds.select(scene["history"], replace=True)
    models = export_model(os.path.join(root, "hist.krsm"))
    check(
        "intermediate shapes are skipped",
        names_of(models) == ["cubeFShape"],
        f"got {names_of(models)}",
    )

    # 5. a single mesh keeps the exact path, unchanged behaviour.
    cmds.select("cubeA", replace=True)
    single = os.path.join(root, "single.krsm")
    models = export_model(single)
    check(
        "single mesh writes exactly the requested path",
        len(models) == 1 and os.path.exists(single)
        and os.path.exists(os.path.join(root, "single.krsgeo")),
        f"got {[m.name for m in models]}",
    )

    # 6. a set that contains another set.
    cmds.sets("exportSet", "cubeA", name="outerSet")
    cmds.select("outerSet", replace=True)
    models = export_model(os.path.join(root, "nested_set.krsm"))
    check(
        "nested sets are walked without looping",
        names_of(models) == ["cubeAShape", "cubeEShape"],
        f"got {names_of(models)}",
    )

    # 7. clear, helpful failures.
    cmds.select(clear=True)
    try:
        export_model(os.path.join(root, "nothing.krsm"))
        check("empty selection raises ValueError", False)
    except ValueError as exc:
        check("empty selection raises ValueError", "select a mesh" in str(exc), str(exc))

    empty_group = cmds.group(empty=True, name="empty_grp")
    cmds.select(empty_group, replace=True)
    try:
        export_model(os.path.join(root, "empty.krsm"))
        check("mesh-less group raises ValueError", False)
    except ValueError as exc:
        check("mesh-less group raises ValueError", "no meshes found" in str(exc), str(exc))

    # 8. round-trip a fanned-out group export back into a fresh scene.
    cmds.select(scene["outer"], replace=True)
    models = export_model(os.path.join(root, "rt.krsm"))
    geometry_sizes = [m.geometry_size for m in models]
    cmds.file(new=True, force=True)
    imported = [
        import_model(os.path.join(root, f"rt_{model.name}.krsm")) for model in models
    ]
    check(
        "every fanned-out model imports back",
        len(imported) == 3 and all(cmds.objExists(name) for name in imported),
        f"imported {imported}",
    )
    check("geometry sizes are non-zero", all(size > 0 for size in geometry_sizes))

    # 9. material slots must reach the scene and keep their names. The importer
    # used to create a shading engine per slot without assigning any of them, and
    # to name them "<slot>SG" — so a round trip lost the slots and drifted the
    # names, leaving a look nothing to match against. A slot is the *material* (the
    # shader driving the group), not the group: that is what Blender and 3ds Max
    # record too.
    for model, name in zip(models, imported):
        shapes = cmds.listRelatives(name, shapes=True, fullPath=True) or []
        engines = cmds.listConnections(shapes[0], type="shadingEngine") or [] if shapes else []
        materials = [
            (cmds.listConnections(engine + ".surfaceShader") or [None])[0] for engine in engines
        ]
        check(
            f"{model.name}: recorded slots reach the scene",
            not model.material_slots or materials[:1] == model.material_slots[:1],
            f"recorded {model.material_slots}, assigned {engines} -> {materials}",
        )
    cmds.select(imported[0], replace=True)
    again = export_model(os.path.join(root, "rt_again.krsm"))[0]
    check(
        "slot names survive a round trip",
        again.material_slots[:1] == models[0].material_slots[:1],
        f"{models[0].material_slots} -> {again.material_slots}",
    )


def make_two_quads(name, u_values, v_values, uv_ids):
    """Two quads sharing an edge, with exactly the UVs given (ids per corner).

    Building the UVs explicitly makes the test deterministic: matching UVs on
    the shared edge produce one shell, differing UVs produce a genuine seam.
    """
    points = api.MPointArray([
        api.MPoint(0, 0, 0), api.MPoint(1, 0, 0), api.MPoint(1, 1, 0), api.MPoint(0, 1, 0),
        api.MPoint(2, 1, 0), api.MPoint(2, 0, 0),
    ])
    counts = api.MIntArray([4, 4])
    connects = api.MIntArray([0, 1, 2, 3, 1, 5, 4, 2])
    fn = api.MFnMesh()
    fn.create(points, counts, connects)
    fn.setUVs(u_values, v_values)
    fn.assignUVs(counts, uv_ids)
    transform = cmds.listRelatives(fn.name(), parent=True, fullPath=True)[0]
    return cmds.rename(transform, name)


def roundtrip_uvs(root, name, tag):
    """Export ``name``, re-import it into a fresh scene, return before/after."""
    source_shells = uv_shell_count(name)
    source_uvs = corner_uvs(name)
    path = os.path.join(root, f"{tag}.krsm")
    cmds.select(name, replace=True)
    export_model(path)
    cmds.file(new=True, force=True)
    imported = import_model(path)
    return source_shells, source_uvs, uv_shell_count(imported), corner_uvs(imported)


def test_uv_weld(root):
    print("\n== UV weld on import ==")

    # Continuous UVs: both quads agree on the shared edge, so one shell.
    cmds.file(new=True, force=True)
    make_two_quads(
        "continuous",
        [0, 1, 1, 0, 2, 2],
        [0, 0, 1, 1, 0, 1],
        [0, 1, 2, 3, 1, 4, 5, 2],
    )
    src_shells, src_uvs, got_shells, got_uvs = roundtrip_uvs(root, "continuous", "continuous")
    check("continuous source has exactly one shell", src_shells == 1, f"got {src_shells}")
    check("continuous UVs arrive sewn as one shell", got_shells == 1, f"got {got_shells}")
    check(
        "corner count preserved",
        len(src_uvs) == len(got_uvs),
        f"source {len(src_uvs)}, imported {len(got_uvs)}",
    )
    if len(src_uvs) == len(got_uvs):
        delta = max(
            abs(a - b)
            for pair_a, pair_b in zip(src_uvs, got_uvs)
            for a, b in zip(pair_a, pair_b)
        )
        check("UV values preserved", delta < 1e-5, f"max delta {delta}")

    # Genuine seam: identical topology, but the shared edge holds different UVs.
    cmds.file(new=True, force=True)
    make_two_quads(
        "seamed",
        [0, 1, 1, 0, 1.5, 2.5, 2.5, 1.5],
        [0, 0, 1, 1, 0, 0, 1, 1],
        list(range(8)),
    )
    src_shells, src_uvs, got_shells, got_uvs = roundtrip_uvs(root, "seamed", "seamed")
    check("seamed source has two shells", src_shells == 2, f"got {src_shells}")
    check(
        "genuine UV seams are preserved",
        got_shells == src_shells,
        f"source {src_shells}, imported {got_shells}",
    )
    check(
        "seam corner count preserved",
        len(src_uvs) == len(got_uvs),
        f"source {len(src_uvs)}, imported {len(got_uvs)}",
    )


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_maya_")
    try:
        test_recursive_export(root)
        test_uv_weld(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        return 1
    print("maya recursive export + uv weld: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
