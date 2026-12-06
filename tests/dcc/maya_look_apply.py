"""Maya look application: does a resolver's material reach the slot it names?

    mayapy tests/dcc/maya_look_apply.py

The fixture look binds ``skin`` and ``eyes``; the mesh built here has a third slot
(``cloth``), so the "missing slot" report is exercised too. Applying a look was
verified by hand while it was written — this suite is what keeps it honest.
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

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

from maya import cmds  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.maya import import_look, plan_look  # noqa: E402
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
    """A cube whose six faces use three materials named after the fixture slots."""
    cmds.file(new=True, force=True)
    cmds.polyCube(name="hero")
    for index, name in enumerate(("skin", "cloth", "eyes")):
        shader = cmds.shadingNode("lambert", asShader=True, name=name)
        engine = cmds.sets(
            renderable=True, noSurfaceShader=True, empty=True, name=name + "_SG"
        )
        cmds.connectAttr(shader + ".outColor", engine + ".surfaceShader")
        cmds.sets(f"hero.f[{index * 2}:{index * 2 + 1}]", edit=True, forceElement=engine)
    cmds.select("hero", replace=True)
    return "hero"


def slot_shader(slot):
    """The shader driving ``slot``'s shading group."""
    connected = cmds.listConnections(f"{slot}_SG.surfaceShader") or []
    return connected[0] if connected else None


def main():
    look = Look.load(os.path.join(FIXTURES, "hero_day.krsz"))
    _bind_fixture_hashes(look)
    resolver = {
        SKIN: MaterialDef(
            shader="standardSurface",
            values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
            textures={"color": "D:/kur1ous/tmp/skin_albedo.png"},
            name="skin",
        ),
        EYES: {"shader": "lambert", "values": {"color": (0.1, 0.2, 0.9)}},
    }

    build_mesh()
    report = plan_look(look)
    check(
        "plan reports the slot the look does not bind",
        report.targets[0].missing == ["cloth"],
        f"missing {report.targets[0].missing}",
    )

    result = import_look(look, resolver)
    check(
        "both bound slots were applied",
        len(result.applied) == 2 and not result.skipped,
        f"applied {len(result.applied)}, skipped {result.skipped}",
    )
    check(
        "the caller's selection is preserved",
        cmds.ls(selection=True) == ["hero"],
        f"{cmds.ls(selection=True)}",
    )

    skin = slot_shader("skin")
    check(
        "skin is a standardSurface named after its slot",
        skin == "skin" and cmds.nodeType(skin) == "standardSurface",
        f"{skin} ({cmds.nodeType(skin) if skin else 'missing'})",
    )
    check(
        "skin took the resolver's scalar channels",
        round(cmds.getAttr(skin + ".specularRoughness"), 3) == 0.35
        and cmds.getAttr(skin + ".metalness") == 1.0,
        f"rough {cmds.getAttr(skin + '.specularRoughness')} metal {cmds.getAttr(skin + '.metalness')}",
    )
    files = cmds.ls(type="file")
    check(
        "the albedo texture drives the colour channel",
        any(
            (cmds.listConnections(node + ".outColor", destination=True) or []) == [skin]
            for node in files
        ),
        f"file nodes {list(files)}",
    )
    eyes = slot_shader("eyes")
    check(
        "eyes took the lambert preset (the placeholder is reused)",
        eyes == "eyes" and cmds.nodeType(eyes) == "lambert",
        f"{eyes}",
    )

    partial = import_look(look, {SKIN: resolver[SKIN]})
    check(
        "a bound slot with no material is skipped by hash",
        len(partial.skipped) == 1 and EYES in partial.skipped[0][2],
        f"{partial.skipped}",
    )
    try:
        import_look(look, {SKIN: resolver[SKIN]}, strict=True)
    except ValueError as exc:
        check(
            "strict mode refuses a partial resolver",
            "could not be fully applied" in str(exc),
            str(exc)[:60],
        )
    else:
        check("strict mode refuses a partial resolver", False)

    # The flag Maya's other hosts do not need: with reuse, an existing shader of the slot's name is
    # kept; without it, the artist's shader is moved aside rather than deleted or overwritten.
    import_look(look, {SKIN: resolver[SKIN]}, reuse_existing=False)
    check(
        "reuse_existing=False moves the artist's shader aside",
        cmds.objExists("skin_replaced") and cmds.objExists("skin"),
        f"replaced={bool(cmds.objExists('skin_replaced'))}",
    )
    check(
        "and builds a new shader of the requested type for the slot",
        slot_shader("skin") == "skin" and cmds.nodeType("skin") == "standardSurface",
        f"{cmds.nodeType('skin') if cmds.objExists('skin') else 'missing'}",
    )
    moved_before = len(cmds.ls("*_replaced") or [])
    import_look(look, {SKIN: resolver[SKIN]})
    moved_after = len(cmds.ls("*_replaced") or [])
    check(
        "with the default, the existing shader is reused and nothing moves aside again",
        moved_before == moved_after and cmds.objExists("skin_replaced"),
        f"{moved_before} -> {moved_after}",
    )

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("maya look apply: all checks passed")
    sys.exit(0)


main()
