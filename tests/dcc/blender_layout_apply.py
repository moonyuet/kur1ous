"""Blender layout hand-off: does a ``.krsly`` land where it says?

    blender -b --factory-startup --python tests/dcc/blender_layout_apply.py

Canonical Y-up metres become Blender's Z-up scene units, and the layout transform is
*local* to the parent, so the fixture parent is deliberately translated.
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

import bpy  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

import _layout_probe as probe  # noqa: E402
from kur1ous.dcc.blender import _scene_unit_scale, export_model, import_layout  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_blender_layout_")
    try:
        for name in ("hero", "crate"):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            obj = bpy.context.active_object
            obj.name = name
            export_model(obj, os.path.join(root, f"{name}.krsm"))
        layout_path = probe.build_layout(os.path.join(root, "set.krsly"))

        created = import_layout(layout_path)
        # matrix_world is only recomputed by a depsgraph evaluation, so read it after
        # an update — the same staleness the exporter has to work around.
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
        check("both nodes were placed", sorted(created) == ["hero", "prop"], f"{sorted(created)}")

        metres = _scene_unit_scale(bpy)
        hero = list(created["hero"].matrix_world.translation)
        prop = list(created["prop"].matrix_world.translation)

        check(
            "the parent sits at its canonical transform",
            probe.close(
                probe.scene_delta_to_canonical(hero, metres, "Z"), probe.PARENT
            ),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(hero, metres, 'Z')]} m",
        )
        check(
            "the child's local transform is offset from the parent, not absolute",
            probe.close(
                probe.scene_delta_to_canonical(prop, metres, "Z"), probe.PROP_WORLD
            ),
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(prop, metres, 'Z')]} m",
        )
        offset = probe.scene_delta_to_canonical(
            [p - h for p, h in zip(prop, hero)], metres, "Z"
        )
        check(
            "the offset between them is the layout's local translation",
            probe.close(offset, probe.LOCAL),
            f"{[round(v, 4) for v in offset]} m",
        )
        check(
            "the child is parented to the node named as its parent",
            created["prop"].parent is created["hero"],
            f"{created['prop'].parent.name if created['prop'].parent else None}",
        )

        # A model-less node is a pure transform that its children hang from.
        empty = import_layout(probe.build_empty_parent_layout(os.path.join(root, "rig_set.krsly")))
        if view_layer is not None:
            view_layer.update()
        child_world = list(empty["crate_01"].matrix_world.translation)
        check(
            "a model-less parent becomes an Empty holding its child",
            probe.close(
                probe.scene_delta_to_canonical(child_world, metres, "Z"),
                probe.EMPTY_PARENT_CHILD_WORLD,
            )
            and empty["crate_01"].parent is empty["rig"],
            f"{[round(v, 4) for v in probe.scene_delta_to_canonical(child_world, metres, 'Z')]} m"
            f" under {empty['crate_01'].parent.name if empty['crate_01'].parent else None}",
        )

        check(

            "the layout node name is used for the object",

            created["prop"].name == "prop",

            f"{created['prop'].name}",

        )


        # Two imports of a model with material slots must keep the exact slot material names.

        from kur1ous.dcc import blender as blender_module

        hero_model = os.path.join(_ROOT, "tests", "fixtures", "hero.krsm")

        first = blender_module._PLUGIN.import_model(hero_model, name="hero_a")

        second = blender_module._PLUGIN.import_model(hero_model, name="hero_b")

        first_materials = [material.name for material in first.data.materials]

        second_materials = [material.name for material in second.data.materials]

        check(

            "model import honors the supplied name",

            first.name == "hero_a" and second.name == "hero_b",

            f"{first.name}, {second.name}",

        )

        check(

            "two instances share exact slot material names",

            first_materials == second_materials

            and bool(first_materials)

            and all("." not in name for name in first_materials)

            and first.data.materials[0] is second.data.materials[0],

            f"{first_materials} vs {second_materials}",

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
    print("blender layout apply: all checks passed")
    sys.exit(0)


main()
