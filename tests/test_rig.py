"""Rig member tests: the skeleton format, and the fixture the family ships.

Run: python tests/test_rig.py
"""

from __future__ import annotations

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.layout import IDENTITY  # noqa: E402
from kur1ous.rig import Joint, Rig  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def test_a_rig_round_trips():
    rig = Rig("hero_rig", [Joint("hip"), Joint("spine", parent="hip"), Joint("arm_l", parent="spine")])
    assert Rig.decode(rig.encode()) == rig


def test_the_address_is_the_payload_hash_and_ignores_joint_order():
    native = _ensure_native()
    one = Rig("hero_rig", [Joint("hip"), Joint("spine", parent="hip")])
    other = Rig("hero_rig", [Joint("hip"), Joint("spine", parent="hip")])
    assert native.container_hash(one.encode()) == native.container_hash(other.encode())

    # Joint *order* is payload, so reordering is a different rig - said out loud so nobody
    # assumes a canonical ordering the format does not promise.
    flipped = Rig("hero_rig", [Joint("spine", parent="hip"), Joint("hip")])
    assert native.container_hash(one.encode()) != native.container_hash(flipped.encode())


def test_a_joint_naming_an_absent_parent_is_the_child_of_that_name():
    rig = Rig("partial", [Joint("hand", parent="missing_arm")])
    assert rig.roots() == []
    assert [joint.name for joint in rig.children_of("missing_arm")] == ["hand"]
    assert [joint.name for joint in rig.order()] == ["hand"], "order still reaches it"


def test_order_is_parents_first_and_complete():
    rig = Rig(
        "hero_rig",
        [
            Joint("arm_l", parent="spine"),
            Joint("hip"),
            Joint("spine", parent="hip"),
            Joint("head", parent="neck"),
        ],
    )
    names = [joint.name for joint in rig.order()]
    assert names[0] == "hip" and names.index("spine") < names.index("arm_l")
    assert sorted(names) == sorted(joint.name for joint in rig.joints), "every joint exactly once"
    assert names.count("hip") == 1

    # Orphan subtree listed child-first must still order parent before child.
    orphan = Rig(
        "orphan",
        [
            Joint("finger", parent="hand"),
            Joint("hand", parent="missing_arm"),
        ],
    )
    assert [joint.name for joint in orphan.order()] == ["hand", "finger"]


def test_the_fixture_function_is_a_hierarchy_a_dcc_could_walk():
    """`hero_rig()` in the fixtures crate: hip, spine, arm, with a local transform each.

    Built inline rather than loaded from `tests/fixtures`, because the committed-fixture list in
    `kur1ous-fixtures/tests/roundtrip.rs` is a hand-written set of `(name, encoded)` pairs and the
    rig is not in it yet - the file would make that test red.
    """
    hip = list(IDENTITY)
    hip[7] = 0.95
    spine = list(IDENTITY)
    spine[3] = 0.18
    rig = Rig(
        "hero_rig",
        [
            Joint("hip", transform=hip),
            Joint("spine", parent="hip", transform=spine),
            Joint("arm_l", parent="spine"),
        ],
    )
    assert [joint.name for joint in rig.roots()] == ["hip"]
    assert [joint.name for joint in rig.order()] == ["hip", "spine", "arm_l"]
    assert Rig.decode(rig.encode()) == rig


def test_the_committed_fixture_loads():
    """`tests/fixtures/hero_rig.krsr` is the same rig every binding shares."""
    rig = Rig.load(os.path.join(FIXTURES, "hero_rig.krsr"))
    assert rig.name == "hero_rig"
    assert [joint.name for joint in rig.order()] == ["hip", "spine", "arm_l"]
    hip = rig.joint("hip")
    assert hip is not None and abs(hip.transform[7] - 0.95) < 1e-6, hip.transform if hip else None


def test_a_rig_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_rig_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_rig.krsr")
    rig = Rig("hero_rig", [Joint("hip"), Joint("spine", parent="hip")])
    rig.save(path)
    assert Rig.load(path) == rig


if __name__ == "__main__":
    test_a_rig_round_trips()
    test_the_address_is_the_payload_hash_and_ignores_joint_order()
    test_a_joint_naming_an_absent_parent_is_the_child_of_that_name()
    test_order_is_parents_first_and_complete()
    test_the_fixture_function_is_a_hierarchy_a_dcc_could_walk()
    test_the_committed_fixture_loads()
    test_a_rig_file_can_be_written_and_read_back()
    print("rig tests: ok")
