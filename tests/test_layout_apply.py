"""The DCC-independent half of applying a ``.krsly`` layout.

    python tests/test_layout_apply.py

Model lookup, parent-before-child ordering, and the canonical -> scene transform
conversion each integration relies on. Getting the conventions wrong here would put every
placed model in the wrong place, so the numbers are pinned explicitly.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
sys.path.insert(0, os.path.dirname(__file__))

from kur1ous.dcc._layout import (  # noqa: E402
    canonical_matrix_to_scene,
    canonical_to_scene_point,
    order_layout_nodes,
    resolve_layout_models,
    scene_matrix_to_canonical,
)
from kur1ous.layout import IDENTITY, Layout, LayoutNode  # noqa: E402


def layout_with(*nodes):
    return Layout(name="set", nodes=list(nodes))


def translate(x, y, z):
    matrix = list(IDENTITY)
    matrix[3], matrix[7], matrix[11] = x, y, z
    return matrix


def test_point_conversion():
    assert canonical_to_scene_point(1.0, 2.0, 3.0, "Y") == (1.0, 2.0, 3.0)
    # Canonical Y-up -> Z-up: (x, y, z) -> (x, -z, y)
    assert canonical_to_scene_point(1.0, 2.0, 3.0, "Z") == (1.0, -3.0, 2.0)


def test_identity_and_translation_in_both_conventions():
    assert canonical_matrix_to_scene(IDENTITY) == IDENTITY

    moved = canonical_matrix_to_scene(translate(2.0, 3.0, 4.0))
    assert moved[3] == 2.0 and moved[7] == 3.0 and moved[11] == 4.0, moved

    rows = canonical_matrix_to_scene(translate(2.0, 3.0, 4.0), row_vector=True)
    assert rows[12] == 2.0 and rows[13] == 3.0 and rows[14] == 4.0, rows


def test_z_up_scene_and_units():
    # A canonical +1 m on Y is +1 on Z in a Z-up scene...
    z_up = canonical_matrix_to_scene(translate(0.0, 1.0, 0.0), scene_up="Z")
    assert (z_up[3], z_up[7], z_up[11]) == (0.0, 0.0, 1.0), z_up
    # ...and in centimetre scenes 1 m is 100 units.
    cm = canonical_matrix_to_scene(translate(0.0, 1.0, 0.0), scene_up="Z", metres_per_unit=0.01)
    assert (cm[3], cm[7], cm[11]) == (0.0, 0.0, 100.0), cm
    cm_rows = canonical_matrix_to_scene(
        translate(0.0, 1.0, 0.0), scene_up="Z", metres_per_unit=0.01, row_vector=True
    )
    assert (cm_rows[12], cm_rows[13], cm_rows[14]) == (0.0, 0.0, 100.0), cm_rows


def test_rotation_part_is_untouched_by_units():
    # A rotation is dimensionless: only the translation scales.
    rotated = list(IDENTITY)
    rotated[0], rotated[8] = 0.0, 1.0  # 90 degrees about Y
    rotated[2], rotated[10] = -1.0, 0.0
    rotated[3], rotated[11] = 1.0, 2.0
    converted = canonical_matrix_to_scene(rotated, metres_per_unit=0.01)
    assert (converted[0], converted[2], converted[8], converted[10]) == (0.0, -1.0, 1.0, 0.0)
    assert (converted[3], converted[11]) == (100.0, 200.0)


def test_identity_transform_is_omitted_and_round_trips():
    node = LayoutNode(name="hero", model="hero")
    assert "transform" not in node.to_dict()
    moved = LayoutNode(name="hero", model="hero", transform=translate(1.0, 2.0, 3.0))
    assert "transform" in moved.to_dict()
    layout = Layout(name="set", nodes=[node, moved])
    assert Layout.decode(layout.encode()) == layout


def test_ordering_is_parents_first():
    child = LayoutNode(name="prop", model="crate", parent="hero", transform=IDENTITY)
    parent = LayoutNode(name="hero", model="hero", transform=IDENTITY)
    grandchild = LayoutNode(name="hat", model="hat", parent="prop", transform=IDENTITY)
    # Deliberately listed child-first, deepest last.
    ordered = order_layout_nodes(layout_with(child, parent, grandchild))
    assert [node.name for node in ordered] == ["hero", "prop", "hat"]

    # A node whose parent is not in the layout is a root, and file order survives.
    orphan = LayoutNode(name="lone", model="lone", parent="missing", transform=IDENTITY)
    assert [n.name for n in order_layout_nodes(layout_with(orphan, parent))] == ["lone", "hero"]


def test_ordering_survives_a_cycle():
    a = LayoutNode(name="a", model="a", parent="b", transform=IDENTITY)
    b = LayoutNode(name="b", model="b", parent="a", transform=IDENTITY)
    ordered = order_layout_nodes(layout_with(a, b))
    assert sorted(node.name for node in ordered) == ["a", "b"]


def test_model_resolution(tmp_path=None):
    import tempfile

    root = tempfile.mkdtemp(prefix="kur1ous_layout_")
    try:
        open(os.path.join(root, "hero.krsm"), "wb").close()
        layout = layout_with(
            LayoutNode(name="hero", model="hero"),
            LayoutNode(name="prop", model="crate", parent="hero"),
            LayoutNode(name="empty", model=None),
        )
        found, missing = resolve_layout_models(layout, root)
        assert found == {"hero": os.path.join(root, "hero.krsm")}, found
        assert missing == ["crate"], missing

        # An explicit mapping wins over the folder.
        elsewhere = os.path.join(root, "somewhere.krsm")
        open(elsewhere, "wb").close()
        found, missing = resolve_layout_models(layout, root, {"hero": elsewhere, "crate": elsewhere})
        assert found["hero"] == elsewhere and found["crate"] == elsewhere
        assert missing == []
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def test_z_up_rotation_is_conjugated():
    """A canonical rotation about the up axis becomes one about the scene's up axis.

    Canonical 90 deg about Y maps (x, y, z) -> (z, y, -x); the same rotation in a Z-up
    scene is 90 deg about Z, mapping (a, b, c) -> (-b, a, c). Left-multiplying the axis
    change instead of conjugating it (`C·R` rather than `C·R·C⁻¹`) made even an identity
    transform come out as a rotation, which is what tilted a parented child's offset.
    """
    rotated = [
        0.0, 0.0, 1.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        -1.0, 0.0, 0.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    expected = [
        0.0, -1.0, 0.0, 0.0,
        1.0, 0.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    converted = canonical_matrix_to_scene(rotated, scene_up="Z")
    assert all(abs(a - b) < 1e-6 for a, b in zip(converted, expected)), converted

    # The identity stays the identity in every scene convention.
    assert canonical_matrix_to_scene(IDENTITY, scene_up="Z") == IDENTITY
    assert canonical_matrix_to_scene(IDENTITY, scene_up="Z", metres_per_unit=0.01) == IDENTITY


def test_scene_matrix_to_canonical_inverts_the_forward_one():
    """Forward then back must be the identity, in every convention and unit scale."""
    canonical = [
        0.0, 0.0, 1.0, 1.5,
        0.0, 1.0, 0.0, 2.5,
        -1.0, 0.0, 0.0, -3.5,
        0.0, 0.0, 0.0, 1.0,
    ]
    for scene_up in ("Y", "Z"):
        for metres_per_unit in (1.0, 0.01):
            for row_vector in (False, True):
                forward = canonical_matrix_to_scene(
                    canonical, scene_up, metres_per_unit, row_vector
                )
                back = scene_matrix_to_canonical(
                    forward, scene_up, metres_per_unit, row_vector
                )
                label = (scene_up, metres_per_unit, row_vector)
                assert all(
                    abs(a - b) < 1e-5 for a, b in zip(back, canonical)
                ), f"{label}: {back}"


def test_capture_uses_local_transforms_and_world_for_roots():
    from kur1ous.dcc._layout import capture_layout

    # `rig` is a pure transform; `crate` sits 1 m along X *inside* it; `lone`'s parent is
    # not part of the set, so it is a root and keeps its world placement. Every entry gives
    # only a world matrix — the local one is derived from the parent.
    layout = capture_layout(
        "set",
        [
            ("rig", None, None, translate(0.0, 2.0, 0.0)),
            ("crate", "crate", "rig", translate(1.0, 2.0, 0.0)),
            ("lone", "crate", "missing", translate(5.0, 0.0, 0.0)),
        ],
    )
    assert [node.name for node in layout.nodes] == ["rig", "crate", "lone"]
    rig, crate, lone = layout.nodes
    assert rig.model is None and rig.parent is None
    assert crate.model == "crate" and crate.parent == "rig"
    # The child's transform is parent⁻¹ · child, i.e. its local offset.
    assert (crate.transform[3], crate.transform[7], crate.transform[11]) == (1.0, 0.0, 0.0)
    assert lone.parent is None
    assert (lone.transform[3], lone.transform[7], lone.transform[11]) == (5.0, 0.0, 0.0)


def test_capture_derives_a_rotated_local_transform():
    from kur1ous.dcc._layout import capture_layout

    # The parent is turned 90 deg about Y and moved 2 m up; the child sits at the parent's
    # origin, so its local transform must be identity even though its world is not.
    parent = [
        0.0, 0.0, 1.0, 0.0,
        0.0, 1.0, 0.0, 2.0,
        -1.0, 0.0, 0.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    layout = capture_layout(
        "set",
        [("rig", None, None, parent), ("crate", "crate", "rig", list(parent))],
    )
    crate = layout.nodes[1]
    assert crate.parent == "rig"
    assert all(
        abs(a - b) < 1e-6 for a, b in zip(crate.transform, IDENTITY)
    ), crate.transform


def test_invert_4x4_round_trips():
    from kur1ous.dcc._layout import _invert_4x4, _matmul_4x4

    matrix = [
        0.0, 0.0, 1.0, 1.5,
        0.0, 1.0, 0.0, 2.5,
        -1.0, 0.0, 0.0, -3.5,
        0.0, 0.0, 0.0, 1.0,
    ]
    product = _matmul_4x4(_invert_4x4(matrix), matrix)
    assert all(abs(a - b) < 1e-6 for a, b in zip(product, IDENTITY)), product
    try:
        _invert_4x4([0.0] * 16)
    except ValueError:
        pass
    else:
        raise AssertionError("a singular matrix was inverted without complaint")


def test_capture_names_are_unique():
    from kur1ous.dcc._layout import capture_layout

    layout = capture_layout(
        "dup",
        [
            ("crate", "crate", None, IDENTITY),
            ("crate", "crate", None, IDENTITY),
            ("crate", "crate", "crate", IDENTITY),
        ],
    )
    assert [node.name for node in layout.nodes] == ["crate", "crate_2", "crate_3"]
    # The child pointed at the *first* crate, and it must still point somewhere real.
    assert layout.nodes[2].parent == "crate"


def test_capture_converts_back_out_of_a_z_up_scene_and_centimetres():
    from kur1ous.dcc._layout import capture_layout

    # Blender: 1 m along canonical X and 2 m up sits at scene (1, -2, 0).
    z_up = capture_layout(
        "set", [("hero", "hero", None, translate(1.0, -2.0, 0.0))], scene_up="Z"
    )
    node = z_up.nodes[0]
    assert (node.transform[3], node.transform[7], node.transform[11]) == (1.0, 0.0, 2.0)

    # Maya: 100 internal units is 1 m.
    cm = capture_layout(
        "set",
        [("hero", "hero", None, translate(100.0, 0.0, 0.0))],
        metres_per_unit=0.01,
    )
    assert (cm.nodes[0].transform[3], cm.nodes[0].transform[7]) == (1.0, 0.0)


def test_a_layout_on_disk_plans_by_node_name():
    """One look fans across a set: every placement is its own target, keyed by node name.

    This is the DCC-free half of ``plan_look_for_layout`` — resolving a layout's models
    from disk and planning against them.
    """
    import shutil
    import tempfile

    from kur1ous.assigner import plan_for_layout
    from kur1ous.dcc._layout import load_layout_models
    from kur1ous.look import Look

    fixtures = os.path.join(os.path.dirname(__file__), "fixtures")
    look = Look.load(os.path.join(fixtures, "hero_day.krsz"))

    root = tempfile.mkdtemp(prefix="kur1ous_layout_plan_")
    try:
        # Only the descriptor is needed to plan: slots live in the .krsm, not the blob.
        shutil.copy(os.path.join(fixtures, "hero.krsm"), os.path.join(root, "hero.krsm"))
        layout = layout_with(
            LayoutNode(name="hero_a", model="hero"),
            LayoutNode(name="hero_b", model="hero", parent="hero_a"),
            LayoutNode(name="rig", model=None),
        )

        models_by_name, missing = load_layout_models(layout, root)
        assert missing == [] and list(models_by_name) == ["hero"], (missing, models_by_name)

        report = plan_for_layout(look, layout, models_by_name)
        # The same model placed twice is planned twice, once per placement. A target
        # records the placement in ``node`` and the model it came from in ``model``.
        placements = [
            target.node if getattr(target, "node", None) else target.model
            for target in report.targets
        ]
        assert placements == ["hero_a", "hero_b"], placements
        assert report.targets[0].assigned == report.targets[1].assigned

        # A node with no model is reported, not silently skipped.
        assert [entry.node for entry in report.unresolved] == ["rig"]

        # A placement naming a model with no file is reported rather than planned blind.
        layout.nodes.append(LayoutNode(name="ghost", model="ghost"))
        _models, missing = load_layout_models(layout, root)
        assert missing == ["ghost"], missing
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    test_point_conversion()
    test_identity_and_translation_in_both_conventions()
    test_z_up_scene_and_units()
    test_rotation_part_is_untouched_by_units()
    test_z_up_rotation_is_conjugated()
    test_identity_transform_is_omitted_and_round_trips()
    test_ordering_is_parents_first()
    test_ordering_survives_a_cycle()
    test_model_resolution()
    test_scene_matrix_to_canonical_inverts_the_forward_one()
    test_capture_uses_local_transforms_and_world_for_roots()
    test_capture_derives_a_rotated_local_transform()
    test_invert_4x4_round_trips()
    test_capture_names_are_unique()
    test_capture_converts_back_out_of_a_z_up_scene_and_centimetres()
    test_a_layout_on_disk_plans_by_node_name()
    print("layout apply tests: ok")
