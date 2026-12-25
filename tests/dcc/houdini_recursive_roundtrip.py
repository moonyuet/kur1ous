"""Houdini end-to-end checks for recursive selection export.

Run headless with::

    hython tests/dcc/houdini_recursive_roundtrip.py

Covers the reported bug: selecting a subnet or a geo object — neither of which
has geometry of its own — must export the SOPs inside it.

``import_model`` is deliberately not exercised here: it installs a digital asset
and *writes* ``kur1ous_krsgeo.hda`` next to the package, which a test must not
do to a tracked file. The exported ``.krsgeo`` is decoded directly instead, which
checks the same bytes the importer would read.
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

import kur1ous  # noqa: E402
from kur1ous import _ensure_native  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(
        f"tests are loading kur1ous from {kur1ous.__file__}, not the checkout at {_PYTHON}"
    )
print(f"testing kur1ous from {kur1ous.__file__}")

from kur1ous.dcc.houdini import _parent_object, export_model  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def names_of(models):
    return sorted(model.name for model in models)


def pairs_in(root, stem):
    return sorted(f for f in os.listdir(root) if f.startswith(stem))


def build_scene():
    """geo1 (translated in Y) holding box1, a subnet with inner_box, and an
    empty subnet whose only child produces no geometry."""
    hou.hipFile.clear(suppress_save_prompt=True)
    obj = hou.node("/obj")
    geo = obj.createNode("geo", "geo1")
    # An OBJ node exposes tx/ty/tz, not a "t" tuple, for its translate.
    geo.parm("ty").set(2.0)

    box = geo.createNode("box", "box1")

    sub = geo.createNode("subnet", "sub1")
    inner = sub.createNode("box", "inner_box")
    # Vector parms are tuples: parm("size") is None, parmTuple("size") is it.
    inner.parmTuple("size").set((0.5, 0.5, 0.5))
    inner.setDisplayFlag(True)
    inner.setRenderFlag(True)
    sub.setDisplayFlag(True)
    sub.setRenderFlag(True)

    hollow = geo.createNode("subnet", "hollow_sub")
    hollow.createNode("null", "null1")
    hollow.setDisplayFlag(True)

    box.setDisplayFlag(True)
    box.setRenderFlag(True)
    geo.setSelected(True, clear_all_selected=True)
    return {"geo": geo, "box": box, "sub": sub, "inner": inner, "hollow": hollow}


def decoded_points(path):
    """World-space points from the exported geometry blob."""
    native = _ensure_native()
    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()
    verts, _offsets, _indices, _uvs = native.decode_geometry_uv(data, "Y", 1.0)
    return [(verts[i], verts[i + 1], verts[i + 2]) for i in range(0, len(verts), 3)]


def test_recursive_export(root):
    print("\n== recursive selection export ==")
    scene = build_scene()
    geo, box, sub, inner = scene["geo"], scene["box"], scene["sub"], scene["inner"]

    # 0. the transform-bearing ancestor is resolved past SOP parents.
    check(
        "subnets carry no world transform (so _parent_object must climb)",
        not hasattr(sub, "worldTransform"),
    )
    check(
        "inner SOP resolves to its enclosing OBJ",
        _parent_object(inner) == geo,
        f"got {_parent_object(inner).path() if _parent_object(inner) else None}",
    )

    # 1. only the subnet selected: it has no geometry of its own.
    sub.setSelected(True, clear_all_selected=True)
    models = export_model(os.path.join(root, "subnet.krsm"))
    check(
        "subnet selection exports the SOP inside it",
        names_of(models) == ["inner_box"],
        f"got {names_of(models)}",
    )
    check(
        "a single result keeps the exact path",
        pairs_in(root, "subnet") == ["subnet.krsgeo", "subnet.krsm"],
        f"got {pairs_in(root, 'subnet')}",
    )

    # 2. the exported geometry carries the enclosing OBJ's transform.
    points = decoded_points(os.path.join(root, "subnet.krsm"))
    check("inner geometry has points", len(points) == 8, f"got {len(points)}")
    if points:
        ys = [p[1] for p in points]
        check(
            "OBJ translate is baked into the export",
            abs(min(ys) - 1.75) < 1e-4 and abs(max(ys) - 2.25) < 1e-4,
            f"y range {min(ys)}..{max(ys)} (expected 1.75..2.25)",
        )

    # 3. only the geo object selected: both leaf SOPs, no subnet duplicate.
    geo.setSelected(True, clear_all_selected=True)
    models = export_model(os.path.join(root, "nested.krsm"))
    check(
        "geo selection exports every leaf SOP, without the subnet",
        names_of(models) == ["box1", "inner_box"],
        f"got {names_of(models)}",
    )
    check(
        "one .krsm + .krsgeo pair per SOP, nothing overwritten",
        pairs_in(root, "nested") == [
            "nested_box1.krsgeo", "nested_box1.krsm",
            "nested_inner_box.krsgeo", "nested_inner_box.krsm",
        ],
        f"got {pairs_in(root, 'nested')}",
    )

    # 4. a node path string instead of a selection.
    models = export_model(os.path.join(root, "bypath.krsm"), node="/obj/geo1/sub1")
    check(
        "a node path string works like a selection",
        names_of(models) == ["inner_box"],
        f"got {names_of(models)}",
    )

    # 5. a leaf SOP selected on its own keeps the exact path.
    box.setSelected(True, clear_all_selected=True)
    single = os.path.join(root, "single.krsm")
    models = export_model(single)
    check(
        "leaf SOP writes exactly the requested path",
        len(models) == 1 and os.path.exists(single)
        and os.path.exists(os.path.join(root, "single.krsgeo")),
        f"got {[m.name for m in models]}",
    )

    # 6. clear failures.
    hou.clearAllSelected()
    try:
        export_model(os.path.join(root, "nothing.krsm"))
        check("empty selection raises ValueError", False)
    except ValueError as exc:
        check("empty selection raises ValueError", "select a node" in str(exc), str(exc))

    scene["hollow"].setSelected(True, clear_all_selected=True)
    try:
        export_model(os.path.join(root, "hollow.krsm"))
        check("geometry-less subnet raises ValueError", False)
    except ValueError as exc:
        check(
            "geometry-less subnet raises ValueError",
            "no geometry found" in str(exc),
            str(exc),
        )


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_houdini_")
    try:
        test_recursive_export(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        return 1
    print("houdini recursive export: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
