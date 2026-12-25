"""Blender end-to-end checks for recursive selection export.

Run headless with::

    blender -b --factory-startup --python tests/dcc/blender_recursive_roundtrip.py

Covers the reported bug: exporting when only a parent empty, a collection empty,
or a collection is selected must export the meshes inside it.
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

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(
        f"tests are loading kur1ous from {kur1ous.__file__}, not the checkout at {_PYTHON}"
    )
print(f"testing kur1ous from {kur1ous.__file__}")

from kur1ous.dcc.blender import export_model, import_model, register, unregister  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def add_mesh(name, collection=None, location=(0.0, 0.0, 0.0)):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)]
    )
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def add_empty(name):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def select_only(objects):
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0] if objects else None


def names_of(models):
    return sorted(model.name for model in models)


def pairs_in(root, stem):
    return sorted(f for f in os.listdir(root) if f.startswith(stem))


def test_recursive_export(root):
    print("\n== recursive selection export ==")

    # 1. parent empty with two mesh children.
    reset()
    parent = add_empty("grp_empty")
    child_a = add_mesh("mesh_a")
    child_b = add_mesh("mesh_b", location=(5.0, 0.0, 0.0))
    child_a.parent = parent
    child_b.parent = parent
    select_only([parent])
    models = export_model(None, os.path.join(root, "grp.krsm"))
    check(
        "parent empty selection exports its mesh children",
        names_of(models) == ["mesh_a", "mesh_b"],
        f"got {names_of(models)}",
    )
    check(
        "one .krsm + .krsgeo pair per mesh",
        pairs_in(root, "grp") == [
            "grp_mesh_a.krsgeo", "grp_mesh_a.krsm",
            "grp_mesh_b.krsgeo", "grp_mesh_b.krsm",
        ],
        f"got {pairs_in(root, 'grp')}",
    )

    # 2. a mesh that parents another mesh contributes its whole subtree.
    reset()
    mesh_parent = add_mesh("mesh_parent")
    mesh_child = add_mesh("mesh_child")
    mesh_child.parent = mesh_parent
    select_only([mesh_parent])
    models = export_model(None, os.path.join(root, "meshtree.krsm"))
    check(
        "mesh parent exports itself and its subtree",
        names_of(models) == ["mesh_child", "mesh_parent"],
        f"got {names_of(models)}",
    )

    # 3. collection empty: the meshes live in a collection, not in the tree.
    reset()
    collection = bpy.data.collections.new("inst_coll")
    bpy.context.scene.collection.children.link(collection)
    add_mesh("coll_a", collection)
    add_mesh("coll_b", collection)
    empty = add_empty("coll_empty")
    empty.instance_type = "COLLECTION"
    empty.instance_collection = collection
    select_only([empty])
    models = export_model(None, os.path.join(root, "coll_empty.krsm"))
    check(
        "collection empty exports the instanced collection's meshes",
        names_of(models) == ["coll_a", "coll_b"],
        f"got {names_of(models)}",
    )

    # 4. the collection itself, passed directly.
    models = export_model(collection, os.path.join(root, "coll.krsm"))
    check(
        "collection passed directly exports its meshes",
        names_of(models) == ["coll_a", "coll_b"],
        f"got {names_of(models)}",
    )
    check(
        "objects are not double-counted",
        len(models) == 2,
        f"got {len(models)}",
    )

    # 5. a single mesh keeps the exact path.
    reset()
    solo = add_mesh("solo_mesh")
    single = os.path.join(root, "single.krsm")
    models = export_model(solo, single)
    check(
        "single mesh writes exactly the requested path",
        len(models) == 1 and os.path.exists(single)
        and os.path.exists(os.path.join(root, "single.krsgeo")),
        f"got {[m.name for m in models]}",
    )

    # 6. multi-object selection, mixing parented and unparented meshes.
    reset()
    alpha = add_mesh("alpha")
    beta = add_mesh("beta", location=(0.0, 3.0, 0.0))
    gamma = add_mesh("gamma")
    gamma.parent = beta
    select_only([alpha, beta])
    models = export_model(None, os.path.join(root, "mixed.krsm"))
    check(
        "multi-object selection is de-duplicated",
        names_of(models) == ["alpha", "beta", "gamma"],
        f"got {names_of(models)}",
    )

    # 7. clear failures.
    reset()
    select_only([])
    try:
        export_model(None, os.path.join(root, "nothing.krsm"))
        check("empty selection raises ValueError", False)
    except ValueError as exc:
        check("empty selection raises ValueError", "select a mesh" in str(exc), str(exc))

    lonely = add_empty("lonely_empty")
    select_only([lonely])
    try:
        export_model(None, os.path.join(root, "lonely.krsm"))
        check("mesh-less empty raises ValueError", False)
    except ValueError as exc:
        check("mesh-less empty raises ValueError", "no meshes found" in str(exc), str(exc))


def test_roundtrip(root):
    print("\n== round trip ==")
    reset()
    parent = add_empty("rt_parent")
    first = add_mesh("rt_a")
    second = add_mesh("rt_b", location=(5.0, 0.0, 0.0))
    first.parent = parent
    second.parent = parent
    select_only([parent])
    models = export_model(None, os.path.join(root, "rt.krsm"))
    check("round-trip export produced two models", len(models) == 2, f"got {len(models)}")

    sizes = {}
    for model in models:
        sizes[model.name] = model.geometry_size

    reset()
    imported = [
        import_model(os.path.join(root, f"rt_{model.name}.krsm")) for model in models
    ]
    check(
        "every mesh imports back",
        sorted(obj.name for obj in imported) == ["rt_a", "rt_b"],
        f"got {sorted(obj.name for obj in imported)}",
    )
    check(
        "vertex counts survive",
        all(len(obj.data.vertices) == 4 for obj in imported),
        f"got {[len(obj.data.vertices) for obj in imported]}",
    )
    check("geometry sizes are non-zero", all(size > 0 for size in sizes.values()))

    by_name = {obj.name: obj for obj in imported}
    moved = [v.co.x for v in by_name["rt_b"].data.vertices] if "rt_b" in by_name else []
    check(
        "world offset survives the round trip",
        bool(moved) and abs(max(moved) - 6.0) < 1e-4,
        f"max x {max(moved) if moved else None} (expected 6.0)",
    )


def test_operators(root):
    print("\n== add-on operators ==")
    reset()
    parent = add_empty("op_parent")
    add_mesh("op_a").parent = parent
    add_mesh("op_b").parent = parent
    select_only([parent])

    register()
    try:
        operator = bpy.types.KUR1OUS_OT_export_model
        check("export operator polls on a selected empty", bool(operator.poll(bpy.context)))

        result = bpy.ops.kur1ous.export_model(filepath=os.path.join(root, "op.krsm"))
        check("export operator finishes", result == {"FINISHED"}, f"got {result}")
        check(
            "export operator wrote both meshes",
            pairs_in(root, "op") == [
                "op_op_a.krsgeo", "op_op_a.krsm",
                "op_op_b.krsgeo", "op_op_b.krsm",
            ],
            f"got {pairs_in(root, 'op')}",
        )

        result = bpy.ops.kur1ous.import_model(filepath=os.path.join(root, "op_op_a.krsm"))
        check("import operator finishes", result == {"FINISHED"}, f"got {result}")
    finally:
        unregister()


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_blender_")
    try:
        test_recursive_export(root)
        test_roundtrip(root)
        test_operators(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("blender recursive export: all checks passed")
    sys.exit(0)


if __name__ == "__main__":
    main()
