"""3ds Max layout hand-off: does a ``.krsly`` land where it says?

    & "C:\\Program Files\\Autodesk\\3ds Max 2027\\3dsmaxbatch.exe" `
        tests\\dcc\\max_layout_apply.py -v 1 -listenerlog tmp\\max_layout.log
    Select-String -Path tmp\\max_layout.log -Pattern '\\[ok|\\[FAIL|passed'

Canonical Y-up metres become Max's Z-up system units, and the layout transform is *local*
to the parent, so the fixture parent is deliberately translated.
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

from pymxs import runtime as rt  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _layout_probe as probe  # noqa: E402
from kur1ous.dcc.max import _scene_unit_scale, export_model, import_layout  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def world(node):
    position = node.position
    return [float(position.x), float(position.y), float(position.z)]


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_max_layout_")
    try:
        for name in ("hero", "crate"):
            rt.resetMaxFile(rt.name("noPrompt"))
            box = rt.convertTo(rt.Box(), rt.Editable_mesh)
            box.name = name
            rt.select(box)
            export_model(os.path.join(root, f"{name}.krsm"))
        layout_path = probe.build_layout(os.path.join(root, "set.krsly"))

        created = import_layout(layout_path)
        check("both nodes were placed", sorted(created) == ["hero", "prop"], f"{sorted(created)}")

        metres = _scene_unit_scale(rt)
        hero = world(created["hero"])
        prop = world(created["prop"])
        check(
            "the parent sits at its canonical transform",
            probe.close(probe.scene_delta_to_canonical(hero, metres, "Z"), probe.PARENT),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(hero, metres, 'Z')]} m",
        )
        check(
            "the child's local transform is offset from the parent, not absolute",
            probe.close(probe.scene_delta_to_canonical(prop, metres, "Z"), probe.PROP_WORLD),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(prop, metres, 'Z')]} m",
        )
        offset = probe.scene_delta_to_canonical([p - h for p, h in zip(prop, hero)], metres, "Z")
        check(
            "the offset between them is the layout's local translation",
            probe.close(offset, probe.LOCAL),
            f"{[round(v, 4) for v in offset]} m",
        )
        check(
            "the child is parented to the node named as its parent",
            created["prop"].parent == created["hero"],
            f"{created['prop'].parent}",
        )

        # A model-less node is a pure transform that its children hang from.
        empty = import_layout(probe.build_empty_parent_layout(os.path.join(root, "rig_set.krsly")))
        child_world = world(empty["crate_01"])
        check(
            "a model-less parent becomes a Dummy holding its child",
            probe.close(
                probe.scene_delta_to_canonical(child_world, metres, "Z"),
                probe.EMPTY_PARENT_CHILD_WORLD,
            )
            and empty["crate_01"].parent == empty["rig"],
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(child_world, metres, 'Z')]} m",
        )

        check(

            "the layout node name is used for the object",

            created["prop"].name == "prop",

            f"{created['prop'].name}",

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
    print("3ds Max layout apply: all checks passed")
    sys.exit(0)


main()
