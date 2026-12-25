"""Houdini layout hand-off: does a ``.krsly`` land where it says?

    hython tests/dcc/houdini_layout_apply.py

Canonical Y-up metres become the hip's unit length, and the layout transform is *local*
to the parent, so the fixture parent is deliberately translated. Houdini parents OBJ nodes
through their input, which is what the suite checks alongside the positions.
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

import _layout_probe as probe  # noqa: E402
from kur1ous.dcc.houdini import _scene_unit_scale, export_model, import_layout  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def world(obj):
    """An OBJ node's world translation as a list of three floats."""
    translate = obj.worldTransform().extractTranslates()
    return [float(translate[0]), float(translate[1]), float(translate[2])]


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_houdini_layout_")
    try:
        for name in ("hero", "crate"):
            hou.hipFile.clear(suppress_save_prompt=True)
            geo = hou.node("/obj").createNode("geo", name)
            box = geo.createNode("box", "box")
            box.setDisplayFlag(True)
            box.setSelected(True, clear_all_selected=True)
            export_model(os.path.join(root, f"{name}.krsm"))
        layout_path = probe.build_layout(os.path.join(root, "set.krsly"))

        created = import_layout(layout_path)
        check("both nodes were placed", sorted(created) == ["hero", "prop"], f"{sorted(created)}")

        metres = _scene_unit_scale(hou)
        hero = world(created["hero"])
        prop = world(created["prop"])
        check(
            "the parent sits at its canonical transform",
            probe.close(probe.scene_delta_to_canonical(hero, metres, "Y"), probe.PARENT),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(hero, metres, 'Y')]} m",
        )
        check(
            "the child's local transform is offset from the parent, not absolute",
            probe.close(probe.scene_delta_to_canonical(prop, metres, "Y"), probe.PROP_WORLD),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(prop, metres, 'Y')]} m",
        )
        offset = probe.scene_delta_to_canonical([p - h for p, h in zip(prop, hero)], metres, "Y")
        check(
            "the offset between them is the layout's local translation",
            probe.close(offset, probe.LOCAL),
            f"{[round(v, 4) for v in offset]} m",
        )
        check(
            "the child is parented to the node named as its parent",
            created["prop"].input(0) == created["hero"],
            f"{created['prop'].input(0)}",
        )

        # A model-less node is a pure transform that its children hang from.
        empty = import_layout(probe.build_empty_parent_layout(os.path.join(root, "rig_set.krsly")))
        child_world = world(empty["crate_01"])
        check(
            "a model-less parent becomes an OBJ Null holding its child",
            probe.close(
                probe.scene_delta_to_canonical(child_world, metres, "Y"),
                probe.EMPTY_PARENT_CHILD_WORLD,
            )
            and empty["crate_01"].input(0) == empty["rig"],
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(child_world, metres, 'Y')]} m",
        )

        check(

            "the layout node name is used for the object",

            created["prop"].name() == "prop",

            f"{created['prop'].name()}",

        )

        ghost = probe.build_layout(os.path.join(root, "ghost.krsly"), models=("hero", "ghost"))
        try:
            import_layout(ghost)
        except ValueError as exc:
            check("a layout naming a model with no file is reported", "ghost" in str(exc), str(exc)[:60])
        else:
            check("a layout naming a model with no file is reported", False)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("houdini layout apply: all checks passed")
    sys.exit(0)


main()
