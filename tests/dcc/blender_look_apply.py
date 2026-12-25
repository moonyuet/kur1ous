"""Blender look application: does a resolver's material reach the slot it names?

    blender -b --factory-startup --python tests/dcc/blender_look_apply.py

The fixture look binds ``skin`` and ``eyes``; the mesh built here has a third slot
(``cloth``), so the "missing slot" report is exercised too.
"""

from __future__ import annotations

import os
import sys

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

from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.blender import import_look, plan_look  # noqa: E402
from kur1ous.look import Look  # noqa: E402

FIXTURES = os.path.join(_ROOT, "tests", "fixtures")
SKIN = ""  # both filled from the fixture look in main()
EYES = ""

def _slot_hash(look, slot):
    """The address the fixture look binds for `slot`, so nothing here hard-codes one."""
    for binding in look.bindings:
        if binding.slot == slot:
            return binding.material_hash.hex()
    raise SystemExit(f"the fixture look has no {slot!r} binding")


def _bind_fixture_hashes(look):
    """Fill the module-level SKIN/EYES from the fixture look once it is loaded."""
    global SKIN, EYES
    SKIN = _slot_hash(look, "skin")
    EYES = _slot_hash(look, "eyes")

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def build_mesh():
    """A two-quad strip whose polygons use three materials named after the slots."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mesh = bpy.data.meshes.new("hero")
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 1, 0), (2, 0, 0)],
        [],
        [(0, 1, 2, 3), (1, 5, 4, 2)],
    )
    mesh.update()
    for name in ("skin", "cloth", "eyes"):
        mesh.materials.append(bpy.data.materials.new(name))
    for index, polygon in enumerate(mesh.polygons):
        polygon.material_index = min(index, 2)
    obj = bpy.data.objects.new("hero", mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def bsdf_of(material):
    return next(
        (node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"),
        None,
    )


def main():
    look = Look.load(os.path.join(FIXTURES, "hero_day.krsz"))
    _bind_fixture_hashes(look)
    resolver = {
        SKIN: MaterialDef(
            values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
            name="skin",
        ),
        EYES: {"values": {"color": (0.1, 0.2, 0.9)}},
    }
    # The strip only has two polygons, so the third slot is unbound by geometry but
    # still present on the mesh — the plan reports it as unused on the look side.
    obj = build_mesh()

    report = plan_look(look, obj)
    check(
        "plan matches the fixture look by name",
        report.targets[0].assigned.get("skin") == SKIN
        and report.targets[0].assigned.get("eyes") == EYES,
        f"assigned {sorted(report.targets[0].assigned)}",
    )

    result = import_look(look, resolver, obj)
    check(
        "both bound slots were applied",
        len(result.applied) == 2 and not result.skipped,
        f"applied {len(result.applied)}, skipped {result.skipped}",
    )

    skin_material = next(slot.material for slot in obj.material_slots if slot.name == "skin")
    skin_bsdf = bsdf_of(skin_material)
    check(
        "skin drives the Principled BSDF",
        skin_bsdf is not None,
        f"{skin_material.name}",
    )
    check(
        "skin took the resolver's channel values",
        [round(v, 3) for v in skin_bsdf.inputs["Base Color"].default_value] == [0.8, 0.2, 0.2, 1.0]
        and round(skin_bsdf.inputs["Roughness"].default_value, 3) == 0.35
        and round(skin_bsdf.inputs["Metallic"].default_value, 3) == 1.0,
        f"{list(skin_bsdf.inputs['Base Color'].default_value)}",
    )
    eyes_bsdf = bsdf_of(
        next(slot.material for slot in obj.material_slots if slot.name == "eyes")
    )
    check(
        "eyes took its own values",
        [round(v, 3) for v in eyes_bsdf.inputs["Base Color"].default_value] == [0.1, 0.2, 0.9, 1.0],
        f"{list(eyes_bsdf.inputs['Base Color'].default_value)}",
    )

    partial = import_look(look, {SKIN: resolver[SKIN]}, obj)
    check(
        "a bound slot with no material is skipped by hash",
        len(partial.skipped) == 1 and EYES in partial.skipped[0][2],
        f"{partial.skipped}",
    )
    try:
        import_look(look, {SKIN: resolver[SKIN]}, obj, strict=True)
    except ValueError as exc:
        check(
            "strict mode refuses a partial resolver",
            "could not be fully applied" in str(exc),
            str(exc)[:60],
        )
    else:
        check("strict mode refuses a partial resolver", False)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("blender look apply: all checks passed")
    sys.exit(0)


main()
