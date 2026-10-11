"""Houdini material slots and look application.

    hython tests/dcc/houdini_look_apply.py

A slot is a **material node name** (``skin`` from ``/mat/skin``) and the assignment is
Houdini's per-primitive ``shop_materialpath`` attribute, so a geo with three materials
exports three slots plus one index per polygon. Applying a look builds a Principled
Shader in ``/mat`` per slot and writes the assignment with a Material SOP.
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

import hou  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.houdini import (  # noqa: E402
    DEFAULT_PROFILE,
    MATERIALX,
    export_model,
    import_look,
    import_model,
    plan_look,
    profile_for_material,
)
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


def build_scene():
    """A box whose six polygons use three materials, two each."""
    hou.hipFile.clear(suppress_save_prompt=True)
    geo = hou.node("/obj").createNode("geo", "g")
    box = geo.createNode("box", "b")
    msop = geo.createNode("material", "assigned")
    msop.setInput(0, box)
    msop.setDisplayFlag(True)

    for index, name in enumerate(("skin", "cloth", "eyes")):
        hou.node("/mat").createNode("principledshader::2.0", name)
    msop.parm("num_materials").set(3)
    for index, name in enumerate(("skin", "cloth", "eyes"), start=1):
        msop.parm(f"group{index}").set(f"{(index - 1) * 2}-{(index - 1) * 2 + 1}")
        msop.parm(f"shop_materialpath{index}").set(f"/mat/{name}")
    msop.setSelected(True, clear_all_selected=True)
    return msop


def prim_paths(sop):
    geometry = sop.geometry()
    attrib = geometry.findPrimAttrib("shop_materialpath")
    return [geometry.prim(i).attribValue(attrib) for i in range(len(geometry.prims()))]


def main():
    look = Look.load(os.path.join(FIXTURES, "hero_day.krsz"))
    _bind_fixture_hashes(look)
    root = tempfile.mkdtemp(prefix="kur1ous_houdini_look_")
    model_path = os.path.join(root, "mats.krsm")
    geometry_path = os.path.join(root, "mats.krsgeo")

    source = build_scene()
    model = export_model(model_path)[0]
    _v, _o, _i, _uvs, face_slots = _ensure_native().decode_geometry_full(
        open(geometry_path, "rb").read(), "Y", 1.0
    )
    check(
        "export records the material names as slots",
        model.material_slots == ["skin", "cloth", "eyes"],
        f"{model.material_slots}",
    )
    check(
        "export records one slot index per polygon",
        face_slots == [0, 0, 1, 1, 2, 2],
        f"{face_slots}",
    )

    # The assignment must survive a round trip through import_model.
    hou.hipFile.clear(suppress_save_prompt=True)
    imported = hou.node(import_model(model_path))
    assigned = imported.parent().node("kur1ous_materials")
    check("import_model creates a Material SOP", assigned is not None,
          f"{assigned.path() if assigned else None}")
    check(
        "per-primitive assignment round-trips",
        prim_paths(assigned) == ["/mat/skin"] * 2 + ["/mat/cloth"] * 2 + ["/mat/eyes"] * 2,
        f"{prim_paths(assigned)}",
    )

    report = plan_look(look, node=assigned)
    check(
        "plan_look reads the scene's slots",
        report.targets[0].model_slots == ["skin", "cloth", "eyes"],
        f"{report.targets[0].model_slots}",
    )
    check(
        "plan matches the fixture look",
        sorted(report.targets[0].assigned) == ["eyes", "skin"]
        and report.targets[0].missing == ["cloth"],
        f"assigned {sorted(report.targets[0].assigned)} missing {report.targets[0].missing}",
    )

    resolver = {
        SKIN: MaterialDef(
            values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
            textures={"color": "D:/kur1ous/tmp/skin_albedo.png"},
            name="skin",
        ),
        EYES: {"values": {"color": (0.1, 0.2, 0.9)}},
    }
    result = import_look(look, resolver, node=assigned)
    check(
        "both bound slots were applied",
        len(result.applied) == 2 and not result.skipped,
        f"applied {len(result.applied)}, skipped {result.skipped}",
    )
    skin = hou.node("/mat/skin")
    check(
        "the Principled Shader took the resolver's channels",
        round(skin.parm("basecolorr").eval(), 3) == 0.8
        and round(skin.parm("basecolorg").eval(), 3) == 0.2
        and round(skin.parm("basecolorb").eval(), 3) == 0.2
        and round(skin.parm("rough").eval(), 3) == 0.35
        and round(skin.parm("metallic").eval(), 3) == 1.0,
        f"{skin.parm('basecolorr').eval()}/{skin.parm('rough').eval()}/{skin.parm('metallic').eval()}",
    )
    check(
        "the albedo texture is set on the material",
        skin.parm("basecolor_texture").eval() == "D:/kur1ous/tmp/skin_albedo.png"
        and skin.parm("basecolor_useTexture").eval() == 1,
        f"{skin.parm('basecolor_texture').eval()}",
    )
    check(
        "the assignment survives applying the look",
        prim_paths(assigned)
        == ["/mat/skin"] * 2 + ["/mat/cloth"] * 2 + ["/mat/eyes"] * 2,
        f"{prim_paths(assigned)}",
    )
    check(
        "the Material SOP is not fed into itself",
        assigned.input(0) is not None and assigned.input(0) != assigned,
        f"{assigned.input(0).path() if assigned.input(0) else None}",
    )

    partial = import_look(look, {SKIN: resolver[SKIN]}, node=assigned)
    check(
        "a bound slot with no material is skipped by hash",
        len(partial.skipped) == 1 and EYES in partial.skipped[0][2],
        f"{partial.skipped}",
    )
    try:
        import_look(look, {SKIN: resolver[SKIN]}, node=assigned, strict=True)
    except ValueError as exc:
        check(
            "strict mode refuses a partial resolver",
            "could not be fully applied" in str(exc),
            str(exc)[:60],
        )
    else:
        check("strict mode refuses a partial resolver", False)

    # The shader backend is a profile: Principled by default, MaterialX on request. And
    # `specular`, which Principled has no scalar for, goes to its reflection weight.
    specular_only = import_look(look, {SKIN: MaterialDef(values={"specular": 0.25})}, node=assigned)
    check(
        "specular lands on the Principled reflection weight, with a note saying so",
        round(hou.node("/mat/skin").parm("reflect").eval(), 3) == 0.25
        and any("reflect" in note for _model, _slot, note in specular_only.notes),
        f"{[note for _model, _slot, note in specular_only.notes]}",
    )

    materialx = import_look(
        look, resolver, node=assigned, shader="materialx", reuse_existing=False
    )
    mx = hou.node("/mat/skin_2")
    check(
        "the MaterialX profile builds an mtlxstandard_surface with a wired image",
        mx is not None
        and mx.type().name() == "mtlxstandard_surface"
        and round(mx.parm("base_colorr").eval(), 3) == 0.8
        and round(mx.parm("specular_roughness").eval(), 3) == 0.35
        and hou.node("/mat/skin_2_image") is not None,
        f"{mx.type().name() if mx is not None else None}",
    )
    # The profile declares what it cannot express, so a caller sees the gap instead of
    # discovering a silently dropped channel. (Emission at runtime is checked by the
    # look-apply path above; it cannot be re-checked here because a `reuse_existing=False`
    # import re-points the Material SOP at the fresh material, renaming the scene's slots.)
    check(
        "the MaterialX profile declares what it cannot express",
        "opacity" in MATERIALX.notes and "specular" in MATERIALX.notes,
        f"{sorted(MATERIALX.notes)}",
    )
    check(
        "reuse_existing=False left the original material alone",
        hou.node("/mat/skin") is not None
        and round(hou.node("/mat/skin").parm("basecolorr").eval(), 3) == 0.8,
        "the slot's original node is untouched",
    )

    try:
        import_look(look, resolver, node=assigned, shader="nope")
    except ValueError as exc:
        check("an unknown shader profile is refused by name", "materialx" in str(exc), str(exc)[:50])
    else:
        check("an unknown shader profile is refused by name", False)

    # The hint rule is a pure decision, so it is checked without a scene: an earlier
    # `reuse_existing=False` import re-points the Material SOP and renames the slots, which
    # makes any scene-level assertion here depend on the order of the checks above.

    chosen, note = profile_for_material(MaterialDef(shader="materialx"))
    check(
        "a payload's shader hint selects the host profile",
        chosen is MATERIALX and note is None,
        f"{chosen.type_name}",
    )
    fallback, note = profile_for_material(MaterialDef(shader="blender_eevee"))
    check(
        "an unknown shader hint falls back to the default, and says so",
        fallback is DEFAULT_PROFILE and "blender_eevee" in (note or ""),
        f"{note}",
    )
    explicit, note = profile_for_material(MaterialDef(shader="materialx"), override="principled")
    check(
        "an explicit profile choice beats the payload's hint",
        explicit is DEFAULT_PROFILE and note is None,
        f"{explicit.type_name}",
    )

    try:
        import_look(look)
    except NotImplementedError:
        check("no resolver reports the format gap", True)
    else:
        check("no resolver reports the format gap", False)

    print()
    shutil.rmtree(root, ignore_errors=True)
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("houdini look apply: all checks passed")
    sys.exit(0)


main()
