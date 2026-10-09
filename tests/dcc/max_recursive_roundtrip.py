"""3ds Max end-to-end checks for recursive selection export.

Run headless (3ds Max 2027 has no ``3dsmaxpy.exe``; ``3dsmaxbatch`` runs a Python
script directly, and Python's stdout only reaches the listener log)::

    & "C:\\Program Files\\Autodesk\\3ds Max 2027\\3dsmaxbatch.exe" `
        tests\\dcc\\max_recursive_roundtrip.py -v 1 -listenerlog tmp\\max.log
    Get-Content tmp\\max.log -Tail 40

It can equally be run from the 3ds Max Python console.

Covers the reported bug: selecting a group head or a container — neither of
which is geometry itself — must export the meshes inside it. Both are reached
through the same ``node.children`` idiom, so the group and parent-object cases
below exercise the code path a container uses.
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
for _name in [n for n in sys.modules if n == "kur1ous" or n.startswith("kur1ous.")]:
    del sys.modules[_name]

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(
        f"tests are loading kur1ous from {kur1ous.__file__}, not the checkout at {_PYTHON}"
    )
print(f"testing kur1ous from {kur1ous.__file__}")

from kur1ous.dcc.max import (  # noqa: E402
    _collect_geometry_nodes,
    _is_geometry_node,
    export_model,
    import_model,
)

_FAILURES = []
_SKIPPED = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def skip(label, reason):
    _SKIPPED.append(label)
    print(f"  [skip] {label} :: {reason}")


def reset():
    rt.resetMaxFile(rt.name("noPrompt"))


def make_box(name, pos=(0.0, 0.0, 0.0)):
    box = rt.Box(length=1.0, width=1.0, height=1.0, pos=rt.Point3(*pos))
    box.name = name
    return box


def select_only(nodes):
    rt.clearSelection()
    for node in nodes:
        rt.selectMore(node)


def names_of(models):
    return sorted(model.name for model in models)


def pairs_in(root, stem):
    return sorted(f for f in os.listdir(root) if f.startswith(stem))


def test_helpers():
    print("\n== node classification ==")
    reset()
    box = make_box("class_box")
    dummy = rt.Dummy()
    dummy.name = "class_dummy"

    check("a Box is geometry", _is_geometry_node(rt, box) is True)
    check("a Dummy is not geometry", _is_geometry_node(rt, dummy) is False)
    try:
        # pymxs only bridges a few MAXScript globals (classOf, isKindOf,
        # superClassOf, execute, ...), so isContainerNode needs execute().
        is_container = bool(rt.execute('isContainerNode (getNodeByName "class_dummy")'))
        check("isContainerNode reports False for a Dummy", is_container is False)
    except Exception as exc:  # noqa: BLE001
        skip("isContainerNode is callable", f"{type(exc).__name__}: {exc}")


def test_parent_object(root):
    print("\n== export through a parent object ==")
    reset()
    dummy = rt.Dummy()
    dummy.name = "dummy_parent"
    box_a = make_box("parent_box_a", (0.0, 0.0, 0.0))
    box_b = make_box("parent_box_b", (20.0, 0.0, 0.0))
    box_a.parent = dummy
    box_b.parent = dummy

    select_only([dummy])
    models = export_model(os.path.join(root, "dummy.krsm"))
    check(
        "Dummy selection exports the meshes parented to it",
        names_of(models) == ["parent_box_a", "parent_box_b"],
        f"got {names_of(models)}",
    )
    check(
        "one .krsm + .krsgeo pair per mesh",
        pairs_in(root, "dummy") == [
            "dummy_parent_box_a.krsgeo", "dummy_parent_box_a.krsm",
            "dummy_parent_box_b.krsgeo", "dummy_parent_box_b.krsm",
        ],
        f"got {pairs_in(root, 'dummy')}",
    )

    # Nested parents are walked all the way down.
    inner = rt.Dummy()
    inner.name = "dummy_inner"
    inner.parent = dummy
    box_c = make_box("parent_box_c", (40.0, 0.0, 0.0))
    box_c.parent = inner
    select_only([dummy])
    models = export_model(os.path.join(root, "nested.krsm"))
    check(
        "nested parents are walked",
        names_of(models) == ["parent_box_a", "parent_box_b", "parent_box_c"],
        f"got {names_of(models)}",
    )

    # Explicit node argument, no scene selection.
    rt.clearSelection()
    models = export_model(os.path.join(root, "byname.krsm"), node="dummy_parent")
    check(
        "node= works without a selection",
        names_of(models) == ["parent_box_a", "parent_box_b", "parent_box_c"],
        f"got {names_of(models)}",
    )


def test_group(root):
    print("\n== export through a group head ==")
    reset()
    make_box("grp_box_a", (0.0, 0.0, 0.0))
    make_box("grp_box_b", (20.0, 0.0, 0.0))
    try:
        select_only([rt.getNodeByName("grp_box_a"), rt.getNodeByName("grp_box_b")])
        # MAXScript's group takes one node collection ("group wanted 1, got 2").
        rt.execute('group selection name:"test_group"')
    except Exception as exc:  # noqa: BLE001
        skip("group head export", f"could not create a group headlessly: {type(exc).__name__}: {exc}")
        return

    head = rt.getNodeByName("test_group")
    if head is None:
        skip("group head export", "group head node not found after group()")
        return

    check("group head is not geometry", _is_geometry_node(rt, head) is False)
    check(
        "group members are children of the group head",
        sorted(str(child.name) for child in head.children) == ["grp_box_a", "grp_box_b"],
        f"got {sorted(str(child.name) for child in head.children)}",
    )

    select_only([head])
    models = export_model(os.path.join(root, "group.krsm"))
    check(
        "group head selection exports its members",
        names_of(models) == ["grp_box_a", "grp_box_b"],
        f"got {names_of(models)}",
    )

    # Selecting the head and a member must not export the member twice.
    member = rt.getNodeByName("grp_box_a")
    select_only([head, member])
    models = export_model(os.path.join(root, "dedupe.krsm"))
    check(
        "head + member selection is de-duplicated",
        names_of(models) == ["grp_box_a", "grp_box_b"],
        f"got {names_of(models)}",
    )


def test_container(root):
    print("\n== export through a container ==")
    reset()
    box_a = make_box("cont_box_a", (0.0, 0.0, 0.0))
    box_b = make_box("cont_box_b", (20.0, 0.0, 0.0))

    def find_container():
        for child in rt.rootnode.children:
            try:
                if bool(rt.execute(f'isContainerNode (getNodeByName "{child.name}")')):
                    return child
            except Exception:  # noqa: BLE001
                return None
        return None

    # Creating a container with objects selected puts those objects inside it.
    select_only([box_a, box_b])
    last_error = None
    container = None
    for expression in ("CreateContainer()", 'CreateContainer name:"test_container"'):
        try:
            rt.execute(expression)
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            continue
        container = find_container()
        if container is not None:
            break
    if container is None:
        skip(
            "container export",
            f"could not create a container headlessly ({last_error})",
        )
        return

    check(
        "container content nodes are children of the container",
        sorted(str(child.name) for child in container.children)
        == ["cont_box_a", "cont_box_b"],
        f"got {sorted(str(child.name) for child in container.children)}",
    )
    check("a container is not geometry", _is_geometry_node(rt, container) is False)

    select_only([container])
    models = export_model(os.path.join(root, "container.krsm"))
    check(
        "container selection exports its content",
        names_of(models) == ["cont_box_a", "cont_box_b"],
        f"got {names_of(models)}",
    )


def test_single_and_failures(root):
    print("\n== single object, selection collection and failures ==")
    reset()
    solo = make_box("solo_box")
    single = os.path.join(root, "single.krsm")
    select_only([solo])
    models = export_model(single)
    check(
        "single mesh writes exactly the requested path",
        len(models) == 1 and os.path.exists(single)
        and os.path.exists(os.path.join(root, "single.krsgeo")),
        f"got {[m.name for m in models]}",
    )

    rt.clearSelection()
    try:
        export_model(os.path.join(root, "nothing.krsm"))
        check("empty selection raises ValueError", False)
    except ValueError as exc:
        check("empty selection raises ValueError", "select an object" in str(exc), str(exc))

    dummy = rt.Dummy()
    dummy.name = "lonely_dummy"
    select_only([dummy])
    try:
        export_model(os.path.join(root, "lonely.krsm"))
        check("geometry-less parent raises ValueError", False)
    except ValueError as exc:
        check(
            "geometry-less parent raises ValueError",
            "no meshes found" in str(exc),
            str(exc),
        )

    # The collector itself, with no scene selection at all.
    reset()
    make_box("collect_box")
    collector = rt.Dummy()
    collector.name = "collect_dummy"
    rt.getNodeByName("collect_box").parent = collector
    try:
        nodes = _collect_geometry_nodes(rt, collector)
        check(
            "_collect_geometry_nodes finds the geometry",
            [str(node.name) for node in nodes] == ["collect_box"],
            f"got {[str(n.name) for n in nodes]}",
        )
    except Exception as exc:  # noqa: BLE001
        check("_collect_geometry_nodes finds the geometry", False, f"{type(exc).__name__}: {exc}")


def test_roundtrip(root):
    print("\n== round trip ==")
    reset()
    dummy = rt.Dummy()
    dummy.name = "rt_parent"
    make_box("rt_box_a", (0.0, 0.0, 0.0)).parent = dummy
    make_box("rt_box_b", (20.0, 0.0, 0.0)).parent = dummy
    select_only([dummy])
    models = export_model(os.path.join(root, "rt.krsm"))
    check("round-trip export produced two models", len(models) == 2, f"got {len(models)}")

    for model in models:
        try:
            obj = import_model(os.path.join(root, f"rt_{model.name}.krsm"))
        except Exception as exc:  # noqa: BLE001
            check(f"{model.name} imports back", False, f"{type(exc).__name__}: {exc}")
            continue
        verts = int(rt.getNumVerts(obj))
        check(f"{model.name} imports back with vertices", verts > 0, f"got {verts}")


def test_material_slots(root):
    """Multi-material slots must survive export and import.

    They used to vanish entirely: ``numsubs`` reports one more entry than
    ``materialList`` holds, reading past the end raised ``IndexError``, and the
    reader's bare ``except: return []`` turned that into "no slots" — so every
    multi-material object exported with an empty slot list.
    """
    print("\n== material slots ==")
    reset()
    box = rt.convertTo(make_box("slot_box", (0.0, 0.0, 0.0)), rt.Editable_mesh)
    box.name = "slot_box"
    material = rt.multiMaterial(numsubs=3)
    for i, name in enumerate(("skin", "cloth", "eyes")):
        sub = rt.standardMaterial()
        sub.name = name
        material.materialList[i + 1] = sub
    box.material = material
    rt.update(box)
    select_only([box])

    models = export_model(os.path.join(root, "slots.krsm"))
    check(
        "multi-material export records three slots",
        len(models) == 1 and models[0].material_slots == ["skin", "cloth", "eyes"],
        f"got {models[0].material_slots if models else None}",
    )

    reset()
    imported = import_model(os.path.join(root, "slots.krsm"))
    select_only([imported])
    again = export_model(os.path.join(root, "slots_again.krsm"))[0]
    check(
        "slot names survive a round trip",
        again.material_slots == ["skin", "cloth", "eyes"],
        f"got {again.material_slots}",
    )


def main():
    print(f"3ds Max {rt.maxVersion()}")
    root = tempfile.mkdtemp(prefix="kur1ous_max_")
    try:
        test_helpers()
        test_parent_object(root)
        test_group(root)
        test_container(root)
        test_single_and_failures(root)
        test_roundtrip(root)
        test_material_slots(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _SKIPPED:
        print(f"SKIPPED ({len(_SKIPPED)}): " + "; ".join(_SKIPPED))
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        return 1
    print("3ds Max recursive export: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
