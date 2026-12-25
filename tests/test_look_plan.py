"""The DCC-facing look seam: planning a look against a scene, without a DCC.

    python tests/test_look_plan.py

``kur1ous.dcc._look`` is deliberately DCC-free, and each integration must import
cleanly outside its host application and explain why a look cannot be applied yet
rather than raising a bare ``NotImplementedError`` from the middle of nowhere.
"""

import importlib.util
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
sys.path.insert(0, os.path.dirname(__file__))

from kur1ous.assigner import plan_assignments  # noqa: E402
from kur1ous.dcc import _look, blender, houdini  # noqa: E402
from kur1ous.look import Look  # noqa: E402
from kur1ous.model import Model  # noqa: E402


def _has_host(name):
    return importlib.util.find_spec(f"kur1ous.dcc.{name}") is not None

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
def _slot_hash_from_fixture(slot):
    """The address the fixture look binds for `slot`, so nothing here hard-codes one."""
    from kur1ous.look import Look

    path = os.path.join(os.path.dirname(__file__), "fixtures", "hero_day.krsz")
    for binding in Look.load(path).bindings:
        if binding.slot == slot:
            return bytes(binding.material_hash)
    raise SystemExit(f"the fixture look has no {slot!r} binding")


SKIN = _slot_hash_from_fixture("skin")
EYES = _slot_hash_from_fixture("eyes")


def fixture_look():
    return Look.load(os.path.join(FIXTURES, "hero_day.krsz"))


def test_report_over_scene_slots():
    """A DCC passes its object's slot names and gets the same plan as the API."""
    slots = ["skin", "cloth", "eyes"]
    report = _look.look_report(fixture_look(), [("heroShape", slots)])
    direct = plan_assignments(fixture_look(), [Model(name="heroShape", material_slots=slots)])
    assert report.to_dict() == direct.to_dict()
    assert report.targets[0].assigned == {"skin": SKIN.hex(), "eyes": EYES.hex()}
    assert report.targets[0].missing == ["cloth"]
    assert report.complete is False


def test_case_insensitive_matching_covers_dcc_naming():
    """Slot names come from material/shading-engine names, which vary in case."""
    report = _look.look_report(fixture_look(), [("pCube1", ["Skin", "Eyes"])])
    assert set(report.targets[0].assigned) == {"Skin", "Eyes"}
    assert {entry.matched_by for entry in report.targets[0].slots} == {"case-insensitive"}
    assert report.targets[0].complete is True


def test_many_objects_are_planned_independently():
    report = _look.look_report(
        fixture_look(),
        [("skin_only", ["skin"]), ("nothing", ["hat"]), ("empty", [])],
    )
    assert [target.model for target in report.targets] == ["skin_only", "nothing", "empty"]
    assert report.targets[0].assigned == {"skin": SKIN.hex()}
    assert report.targets[0].unused == ["eyes"]
    assert report.targets[1].assigned == {}
    assert report.targets[1].unused == ["skin", "eyes"]
    assert report.targets[2].complete is True


def test_cannot_apply_explains_the_gap():
    error = _look.cannot_apply("Maya")
    assert isinstance(error, NotImplementedError)
    text = str(error)
    assert "material parameters" in text
    assert "plan_look" in text
    assert text.startswith("Maya look application is not possible yet")

    extra = str(_look.cannot_apply("Houdini", "extra detail"))
    assert extra.endswith("extra detail")


def test_every_dcc_import_look_is_actionable():
    modules = [(blender, "Blender"), (houdini, "Houdini")]
    if _has_host("maya"):
        from kur1ous.dcc import maya

        modules.append((maya, "Maya"))
    if _has_host("max"):
        from kur1ous.dcc import max as max_module

        modules.append((max_module, "3ds Max"))
    for module, name in modules:
        try:
            module.import_look(fixture_look())
        except NotImplementedError as exc:
            assert "material parameters" in str(exc), (name, str(exc))
        else:
            raise AssertionError(f"{name}.import_look did not report the format gap")


def test_plan_look_needs_its_host_application():
    """Outside a DCC the reporting entry point fails with a clear message."""
    modules = [blender, houdini]
    if _has_host("maya"):
        from kur1ous.dcc import maya

        modules.append(maya)
    if _has_host("max"):
        from kur1ous.dcc import max as max_module

        modules.append(max_module)
    for module in modules:
        try:
            module.plan_look(fixture_look())
        except RuntimeError as exc:
            assert "only available inside" in str(exc), str(exc)
        else:
            raise AssertionError(f"{module.__name__}.plan_look ran outside its DCC")


def test_material_def_and_resolvers():
    hex_skin = "22" * 32
    direct = _look.MaterialDef(shader="lambert", values={"color": 1.0})
    assert _look.resolve_material({hex_skin: direct}, hex_skin) is direct
    assert _look.resolve_material(None, hex_skin) is None
    assert _look.resolve_material({}, hex_skin) is None

    coerced = _look.resolve_material(
        {
            hex_skin: {
                "shader": "standardSurface",
                "values": {"roughness": 0.4},
                "textures": {"color": "a.png"},
                "name": "n",
            }
        },
        hex_skin,
    )
    assert coerced.shader == "standardSurface"
    assert coerced.value("roughness") == 0.4
    assert coerced.texture("color") == "a.png"
    assert coerced.name == "n"
    assert coerced.value("metallic", 0.0) == 0.0 and coerced.texture("bump") is None

    # Canonical channel names at the top level read as values.
    flat = _look.resolve_material({hex_skin: {"color": (1.0, 0.0, 0.0), "metallic": 1.0}}, hex_skin)
    assert flat.value("color") == (1.0, 0.0, 0.0)
    assert flat.value("metallic") == 1.0
    assert flat.colorspace("color") == "srgb"
    assert flat.colorspace("normal") == "raw"
    assert "normal" in _look.CANONICAL_CHANNELS and "displacement" in _look.CANONICAL_CHANNELS
    assert _look.default_colorspace("roughness") == "raw"

    cs_mat = _look.resolve_material(
        {
            hex_skin: {
                "textures": {"normal": "n.exr", "color": "c.exr"},
                "colorspaces": {"color": "acescg", "normal": "raw"},
            }
        },
        hex_skin,
    )
    assert cs_mat.colorspace("color") == "acescg"
    assert cs_mat.colorspace("normal") == "raw"

    calls = []

    def callable_resolver(address):
        calls.append(address)
        return _look.MaterialDef(shader="lambert") if address == hex_skin else None

    assert _look.resolve_material(callable_resolver, hex_skin).shader == "lambert"
    assert _look.resolve_material(callable_resolver, "ab" * 32) is None
    assert calls == [hex_skin, "ab" * 32]


def test_resolver_returning_junk_is_reported():
    try:
        _look.resolve_material(lambda address: 42, "ab" * 32)
    except TypeError as exc:
        assert "resolver returned int" in str(exc), str(exc)
    else:
        raise AssertionError("a resolver returning an int was accepted")


def test_channel_helpers_broadcast_and_reject():
    assert _look.as_rgb((0.1, 0.2, 0.3)) == (0.1, 0.2, 0.3)
    assert _look.as_rgb(0.5) == (0.5, 0.5, 0.5)  # a scalar colour becomes grey
    assert _look.as_rgb((0.1, 0.2, 0.3, 1.0)) == (0.1, 0.2, 0.3)  # RGBA tolerated
    assert _look.as_rgb("red") is None
    assert _look.as_scalar(2) == 2.0 and _look.as_scalar([0.25]) == 0.25
    assert _look.as_scalar([1.0, 2.0, 3.0]) is None
    assert _look.as_scalar(True) is None


def test_application_reports_applied_notes_and_skips():
    look = fixture_look()
    report = plan_assignments(look, [Model(name="hero", material_slots=["skin", "eyes"])])
    assert report.complete is True

    application = _look.LookApplication(
        report=report,
        applied=[("hero", "skin", "22" * 32)],
        notes=[("hero", "skin", "lambert has no channel for 'metallic'")],
    )
    assert application.complete is True  # a note is a fidelity gap, not a failure
    assert "applied skin on hero" in application.format()
    assert "· skin on hero" in application.format()
    assert str(application) == application.format()

    blocked = _look.LookApplication(report=report, skipped=[("hero", "eyes", "no material")])
    assert blocked.complete is False

    payload = application.to_dict()
    assert payload["complete"] is True
    assert payload["applied"][0] == {
        "target": "hero",
        "slot": "skin",
        "material_hash": "22" * 32,
    }
    assert payload["notes"][0]["note"].startswith("lambert has no channel")


if __name__ == "__main__":
    test_report_over_scene_slots()
    test_case_insensitive_matching_covers_dcc_naming()
    test_many_objects_are_planned_independently()
    test_cannot_apply_explains_the_gap()
    test_every_dcc_import_look_is_actionable()
    test_plan_look_needs_its_host_application()
    test_material_def_and_resolvers()
    test_resolver_returning_junk_is_reported()
    test_channel_helpers_broadcast_and_reject()
    test_application_reports_applied_notes_and_skips()
    print("look plan tests: ok")
