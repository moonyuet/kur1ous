"""3ds Max look application: does a resolver's material reach the slot it names?

    & "C:\\Program Files\\Autodesk\\3ds Max 2027\\3dsmaxbatch.exe" `
        tests\\dcc\\max_look_apply.py -v 1 -listenerlog tmp\\max_look.log
    Select-String -Path tmp\\max_look.log -Pattern '\\[ok|\\[FAIL|passed'

The fixture look binds ``skin`` and ``eyes``; the multi-material built here has a
third sub-material (``cloth``), so both the "missing slot" report and the fact that
untouched slots stay untouched are exercised.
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

from pymxs import runtime as rt  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.max import import_look, plan_look  # noqa: E402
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
    """An Editable_mesh whose multi-material has three sub-materials."""
    rt.resetMaxFile(rt.name("noPrompt"))
    box = rt.convertTo(rt.Box(), rt.Editable_mesh)
    box.name = "hero"
    material = rt.multiMaterial(numsubs=3)
    for index, name in enumerate(("skin", "cloth", "eyes")):
        sub = rt.standardMaterial()
        sub.name = name
        material.materialList[index + 1] = sub
    box.material = material
    rt.update(box)
    rt.select(box)
    return box


def sub_materials(box):
    current = box.material
    out = []
    for index in range(1, int(current.numsubs) + 1):
        try:
            out.append(current.materialList[index])
        except Exception:
            break
    return out


def prop(material, names):
    for name in names:
        if hasattr(material, name):
            return getattr(material, name)
    return None


def components(value):
    """Colour components normalised to 0..1 (Max stores swatches on a 0..255 scale)."""
    for attrs in (("r", "g", "b"), ("x", "y", "z")):
        if value is not None and all(hasattr(value, a) for a in attrs):
            values = [float(getattr(value, a)) for a in attrs]
            if max(values) > 1.0:
                values = [item / 255.0 for item in values]
            return [round(item, 3) for item in values]
    return None


def main():
    look = Look.load(os.path.join(FIXTURES, "hero_day.krsz"))
    _bind_fixture_hashes(look)
    resolver = {
        SKIN: MaterialDef(
            values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
            textures={"color": "D:/kur1ous/tmp/skin_albedo.png"},
            name="skin",
        ),
        EYES: {"values": {"color": (0.1, 0.2, 0.9)}},
    }

    box = build_mesh()
    report = plan_look(look)
    check(
        "plan matches the fixture look by name",
        report.targets[0].assigned.get("skin") == SKIN
        and report.targets[0].assigned.get("eyes") == EYES,
        f"assigned {sorted(report.targets[0].assigned)}",
    )

    result = import_look(look, resolver)
    check(
        "both bound slots were applied",
        len(result.applied) == 2 and not result.skipped,
        f"applied {len(result.applied)}, skipped {result.skipped}",
    )

    subs = sub_materials(box)
    check("the multi-material still has three sub-materials", len(subs) == 3, f"{len(subs)}")
    skin = subs[0]
    check(
        "slot 1 was replaced in place by a PhysicalMaterial named skin",
        rt.classOf(skin) == rt.PhysicalMaterial and str(skin.name) == "skin",
        f"{skin.name} ({rt.classOf(skin)})",
    )
    check(
        "skin took the resolver's channel values",
        components(prop(skin, ("base_color", "baseColor", "diffuse"))) == [0.8, 0.2, 0.2]
        and round(float(prop(skin, ("roughness", "glossiness"))), 3) == 0.35
        and round(float(prop(skin, ("metalness", "metallic"))), 3) == 1.0,
        f"{components(prop(skin, ('base_color', 'baseColor', 'diffuse')))}",
    )
    # Texture application: Max stores maps in per-channel map properties, so the
    # bitmap has to land in one of them with the resolver's filename.
    map_name, bitmap = None, None
    for candidate in ("base_color_map", "baseColor_map", "diffuseMap", "diffuse_map"):
        if hasattr(skin, candidate) and getattr(skin, candidate) is not None:
            map_name, bitmap = candidate, getattr(skin, candidate)
            break
    check(
        "the albedo texture lands in the material's colour map",
        bitmap is not None
        and rt.classOf(bitmap) == rt.Bitmaptexture
        and str(bitmap.filename).replace("\\", "/").endswith("skin_albedo.png"),
        f"{map_name} -> {bitmap.filename if bitmap is not None else None}",
    )
    cloth = subs[1]
    check(
        "the unbound slot is left alone",
        str(cloth.name) == "cloth" and rt.classOf(cloth) == rt.StandardMaterial,
        f"{cloth.name} ({rt.classOf(cloth)})",
    )
    check(
        "eyes was applied too",
        str(subs[2].name) == "eyes",
        f"{subs[2].name} ({rt.classOf(subs[2])})",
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

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("3ds Max look apply: all checks passed")
    sys.exit(0)


main()
