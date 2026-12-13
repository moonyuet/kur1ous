"""Assignment tests: matching a look (`.krsz`) to a model (`.krsm`).

    python tests/test_assigner.py

Covers the rules that decide whether a look may be applied: exact and
case-insensitive matching, ambiguity, duplicate bindings, unused bindings,
layout fan-out and strict mode. Uses the canonical fixtures plus small synthetic
cases for the situations the fixtures do not contain.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
sys.path.insert(0, os.path.dirname(__file__))

from kur1ous.assigner import (  # noqa: E402
    AssignmentError,
    Assigner,
    MatchPolicy,
    plan_assignments,
    plan_for_layout,
)
from kur1ous.layout import Layout, LayoutNode  # noqa: E402
from kur1ous.look import Look, MaterialBinding, TextureRef  # noqa: E402
from kur1ous.model import Model  # noqa: E402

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


def fixture_model():
    return Model.load(os.path.join(FIXTURES, "hero.krsm"))


def fixture_look():
    return Look.load(os.path.join(FIXTURES, "hero_day.krsz"))


def model_with(name, slots):
    return Model(name=name, material_slots=list(slots))


def look_with(name, bindings):
    """bindings: [(slot, material_byte, [(channel, texture_byte), ...]), ...]"""
    out = []
    for slot, material, textures in bindings:
        out.append(
            MaterialBinding(
                slot=slot,
                material_hash=bytes([material] * 32),
                textures=[
                    TextureRef(channel=channel, texture_hash=bytes([byte] * 32))
                    for channel, byte in textures
                ],
            )
        )
    return Look(name=name, bindings=out)


def test_fixture_assignment_is_partial():
    """The canonical look fills two of the model's three slots."""
    model, look = fixture_model(), fixture_look()
    assert model.material_slots == ["skin", "cloth", "eyes"]
    assert [b.slot for b in look.bindings] == ["skin", "eyes"]

    assignment = Assigner(model, look).plan()
    assert assignment.assigned == {"skin": SKIN.hex(), "eyes": EYES.hex()}
    assert assignment.missing == ["cloth"]
    assert assignment.unused == []
    assert assignment.conflicts == [] and assignment.duplicates == []
    assert assignment.unassigned == ["cloth"]
    assert assignment.complete is False

    # The original two entry points keep their behaviour and their order.
    assert Assigner(model, look).assigned() == {"skin": SKIN.hex(), "eyes": EYES.hex()}
    assert Assigner(model, look).missing() == ["cloth"]


def test_slots_keep_model_order_and_are_marked_exact():
    model = model_with("m", ["eyes", "skin"])
    assignment = plan_assignments(fixture_look(), [model]).targets[0]
    assert [entry.slot for entry in assignment.slots] == ["eyes", "skin"]
    assert {entry.matched_by for entry in assignment.slots} == {"exact"}
    # A complete look for this model would leave nothing unused.
    assert assignment.unused == []
    assert assignment.complete is True


def test_textures_survive_in_look_order():
    assignment = Assigner(fixture_model(), fixture_look()).plan()
    skin = assignment.slots[0]
    assert [t.channel for t in skin.textures] == ["albedo", "roughness"]
    assert skin.textures_by_channel() == {
        "albedo": bytes([0x33] * 32).hex(),
        "roughness": bytes([0x44] * 32).hex(),
    }


def test_case_insensitive_fallback():
    look = look_with("L", [("SKIN", 0xAA, [])])
    model = model_with("m", ["skin", "cloth"])

    loose = Assigner(model, look).plan()
    assert loose.assigned == {"skin": bytes([0xAA] * 32).hex()}
    assert loose.slots[0].matched_by == "case-insensitive"
    assert loose.slots[0].binding_slot == "SKIN"
    assert loose.unused == []

    strict_case = MatchPolicy(case_insensitive=False)
    exact_only = Assigner(model, look, policy=strict_case).plan()
    assert exact_only.assigned == {}
    assert exact_only.missing == ["skin", "cloth"]
    assert exact_only.unused == ["SKIN"]


def test_exact_match_beats_case_variant():
    look = look_with("L", [("skin", 0x11, []), ("Skin", 0x22, [])])
    model = model_with("m", ["skin"])
    assignment = Assigner(model, look).plan()
    assert assignment.assigned == {"skin": bytes([0x11] * 32).hex()}
    assert assignment.slots[0].matched_by == "exact"
    assert assignment.unused == ["Skin"]
    assert assignment.complete is True  # unused bindings belong to other models


def test_ambiguous_slot_is_reported_not_guessed():
    # Two bindings differ only by case, so neither is an exact match for "skin".
    look = look_with("L", [("Skin", 0x11, []), ("SKIN", 0x22, [])])
    model = model_with("m", ["skin"])
    assignment = Assigner(model, look).plan()

    assert assignment.assigned == {}
    assert assignment.conflicts and "matches several bindings" in assignment.conflicts[0]
    assert assignment.missing == []  # it is ambiguous, not missing
    assert assignment.unassigned == ["skin"]
    assert assignment.complete is False


def test_duplicate_binding_keeps_the_first_and_reports_it():
    look = look_with("L", [("skin", 0x11, []), ("skin", 0x99, [])])
    assignment = Assigner(model_with("m", ["skin"]), look).plan()
    assert assignment.assigned == {"skin": bytes([0x11] * 32).hex()}
    assert assignment.duplicates == ["skin"]
    assert assignment.complete is False


def test_unused_bindings_are_reported():
    look = look_with("L", [("skin", 0x11, []), ("hat", 0x33, [])])
    assignment = Assigner(model_with("m", ["skin"]), look).plan()
    assert assignment.unused == ["hat"]
    assert assignment.missing == []
    assert assignment.complete is True
    assert "unused binding for slot: hat" in assignment.problems()[0]


def test_empty_look_and_empty_model():
    empty_look = Look(name="empty", bindings=[])
    model = model_with("m", ["skin", "cloth"])
    assignment = Assigner(model, empty_look).plan()
    assert assignment.assigned == {}
    assert assignment.missing == ["skin", "cloth"]
    assert assignment.complete is False

    look = look_with("L", [("skin", 0x11, [])])
    bare = Assigner(model_with("bare", []), look).plan()
    assert bare.assigned == {}
    assert bare.unused == ["skin"]
    assert bare.complete is True  # nothing to fill, nothing missing


def test_strict_mode_raises_with_every_problem():
    model, look = fixture_model(), fixture_look()
    for call in (
        lambda: plan_assignments(look, [model], MatchPolicy(strict=True)),
        lambda: plan_for_layout(
            look,
            Layout(name="s", nodes=[LayoutNode(name="hero", model="hero")]),
            {"hero": model},
            MatchPolicy(strict=True),
        ),
    ):
        try:
            call()
        except AssignmentError as exc:
            assert "missing slot: cloth" in str(exc), str(exc)
        else:
            raise AssertionError("strict assignment accepted an incomplete look")

    # Lenient mode returns the same plan for inspection instead.
    report = plan_assignments(look, [model])
    assert report.complete is False
    assert report.problems() == ["model 'hero': missing slot: cloth"]

    # Unused bindings do not make a complete plan fail strict mode.
    shared_look = look_with("shared", [("skin", 0x11, []), ("cloth", 0x22, [])])
    one_slot = model_with("m", ["skin"])
    strict_report = plan_assignments(shared_look, [one_slot], MatchPolicy(strict=True))
    assert strict_report.complete is True
    assert strict_report.targets[0].unused == ["cloth"]
    strict_report.raise_if_incomplete()


def test_layout_fan_out():
    layout = Layout(
        name="set",
        nodes=[
            LayoutNode(name="left", model="hero"),
            LayoutNode(name="right", model="hero"),
            LayoutNode(name="prop", model="crate"),
            LayoutNode(name="empty_group", model=None),
        ],
    )
    (hero,) = (fixture_model(),)
    report = plan_for_layout(fixture_look(), layout, {"hero": hero})

    assert [target.node for target in report.targets] == ["left", "right"]
    assert report.assigned["left"] == {"skin": SKIN.hex(), "eyes": EYES.hex()}
    assert report.assigned["right"] == report.assigned["left"]
    assert [(u.node, u.model, u.reason) for u in report.unresolved] == [
        ("prop", "crate", "was not supplied"),
        ("empty_group", "", "node has no model"),
    ]
    assert report.complete is False

    # A look that fills every slot, and a layout whose models are all supplied,
    # is the clean case.
    complete_look = look_with(
        "hero_full",
        [("skin", 0x22, []), ("cloth", 0x33, []), ("eyes", 0x55, [])],
    )
    full = plan_for_layout(complete_look, Layout(
        name="set",
        nodes=[LayoutNode(name="hero", model="hero")],
    ), {"hero": hero})
    assert full.complete is True
    assert full.problems() == []

    # With the partial fixture look the layout resolves, but the target does not:
    # the model has a `cloth` slot the look never binds.
    partial = plan_for_layout(fixture_look(), Layout(
        name="set",
        nodes=[LayoutNode(name="hero", model="hero")],
    ), {"hero": hero})
    assert partial.unresolved == []
    assert partial.targets[0].missing == ["cloth"]
    assert partial.complete is False


def test_report_is_readable_and_serialisable():
    report = plan_assignments(fixture_look(), [fixture_model()])
    text = report.format()
    assert "look 'hero_day': 1 target(s)" in text
    assert "INCOMPLETE" in text
    assert f"skin <- material {SKIN.hex()}" in text
    assert "albedo, roughness" in text
    assert "! missing slot: cloth" in text

    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["look"] == "hero_day"
    assert payload["complete"] is False
    assert payload["targets"][0]["slots"][0]["slot"] == "skin"
    assert payload["targets"][0]["slots"][0]["material_hash"] == SKIN.hex()
    assert payload["targets"][0]["missing"] == ["cloth"]


if __name__ == "__main__":
    test_fixture_assignment_is_partial()
    test_slots_keep_model_order_and_are_marked_exact()
    test_textures_survive_in_look_order()
    test_case_insensitive_fallback()
    test_exact_match_beats_case_variant()
    test_ambiguous_slot_is_reported_not_guessed()
    test_duplicate_binding_keeps_the_first_and_reports_it()
    test_unused_bindings_are_reported()
    test_empty_look_and_empty_model()
    test_strict_mode_raises_with_every_problem()
    test_layout_fan_out()
    test_report_is_readable_and_serialisable()
    print("assigner tests: ok")
