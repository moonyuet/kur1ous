"""Maya layout hand-off: does a ``.krsly`` land where it says?

    mayapy tests/dcc/maya_layout_apply.py

Canonical metres become Maya's centimetres, and the layout transform is *local* to the
parent, so the fixture parent is deliberately translated (see ``_layout_probe``).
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
    if path not in sys.path:
        sys.path.insert(0, path)

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

from maya import cmds  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _layout_probe as probe  # noqa: E402
from kur1ous.dcc.maya import _INTERNAL_METERS_PER_UNIT, export_model, import_layout  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_maya_layout_")
    try:
        for name in ("hero", "crate"):
            cmds.file(new=True, force=True)
            cmds.polyCube(name=name)
            cmds.select(name, replace=True)
            export_model(os.path.join(root, f"{name}.krsm"))
        layout_path = probe.build_layout(os.path.join(root, "set.krsly"))

        created = import_layout(layout_path)
        check("both nodes were placed", sorted(created) == ["hero", "prop"], f"{sorted(created)}")

        hero = cmds.xform(created["hero"], query=True, worldSpace=True, translation=True)
        prop = cmds.xform(created["prop"], query=True, worldSpace=True, translation=True)
        metres = _INTERNAL_METERS_PER_UNIT

        parent_metres = [value * metres for value in hero]
        check(
            "the parent sits at its canonical transform",
            probe.close(parent_metres, probe.PARENT),
            f"{[round(v, 4) for v in parent_metres]} m",
        )
        world_metres = [value * metres for value in prop]
        check(
            "the child's local transform is offset from the parent, not absolute",
            probe.close(world_metres, probe.PROP_WORLD),
            f"{[round(v, 4) for v in world_metres]} m",
        )
        offset = probe.scene_delta_to_canonical(
            [p - h for p, h in zip(prop, hero)], metres, "Y"
        )
        check(
            "the offset between them is the layout's local translation",
            probe.close(offset, probe.LOCAL),
            f"{[round(v, 4) for v in offset]} m",
        )
        check(
            "the child is parented to the node named as its parent",
            (cmds.listRelatives(created["prop"], parent=True) or [None])[0]
            == created["hero"].rsplit("|", 1)[-1],
            f"{cmds.listRelatives(created['prop'], parent=True)}",
        )

        # A model-less node is a pure transform that its children hang from.
        empty = import_layout(probe.build_empty_parent_layout(os.path.join(root, "rig_set.krsly")))
        child_world = cmds.xform(empty["crate_01"], query=True, worldSpace=True, translation=True)
        parent_of = (cmds.listRelatives(empty["crate_01"], parent=True) or [None])[0]
        check(
            "a model-less parent becomes an empty group holding its child",
            probe.close(
                [value * metres for value in child_world], probe.EMPTY_PARENT_CHILD_WORLD
            )
            and parent_of is not None
            and parent_of.split("|")[-1] == "rig",
            f"{[round(v * metres, 4) for v in child_world]} m under {parent_of}",
        )

        check(

            "the layout node name is used for the transform",

            created["prop"].rsplit("|", 1)[-1] == "prop",

            f"{created['prop']}",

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
    print("maya layout apply: all checks passed")
    sys.exit(0)


main()
