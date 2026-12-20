"""Animation member tests: the clip format, and the sampling every consumer relies on.

Run: python tests/test_animation.py
"""

from __future__ import annotations

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.animation import Clip, Key, Track  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def walk() -> Clip:
    return Clip(
        "hero_walk",
        [
            Track("hip", "tx", [Key(0.0, 0.0), Key(1.0, 0.4), Key(2.0, 0.0)]),
            Track("hip", "ty", [Key(0.0, 0.95, "held")]),
            Track("jaw_open", "weight", [Key(0.0, 0.0), Key(1.0, 1.0)]),
        ],
    )


def test_a_clip_round_trips():
    clip = walk()
    assert Clip.decode(clip.encode()) == clip


def test_one_format_carries_joints_and_shape_keys():
    clip = walk()
    assert clip.targets() == ["hip", "jaw_open"]
    assert clip.duration() == 2.0
    assert clip.track("hip", "tx") is not None
    assert clip.track("hip", "tz") is None


def test_sampling_interpolates_holds_and_clamps():
    hip = walk().track("hip", "tx")
    assert hip is not None
    assert hip.sample(0.5) == 0.2
    assert hip.sample(-1.0) == 0.0, "holds before the first key"
    assert hip.sample(9.0) == 0.0, "holds after the last"
    held = walk().track("hip", "ty")
    assert held is not None and held.sample(100.0) == 0.95


def test_a_constant_key_does_not_drift():
    track = Track("flag", "w", [Key(0.0, 1.0, "held"), Key(1.0, 0.0)])
    assert track.sample(0.99) == 1.0
    assert track.sample(1.0) == 0.0


def test_non_finite_times_sample_nothing():
    track = walk().track("hip", "tx")
    assert track is not None
    assert track.sample(float("nan")) is None
    assert track.sample(float("inf")) is None
    assert walk().pose(float("nan")) == {}


def test_unsorted_or_duplicate_keys_are_refused_by_the_core():
    for keys in (
        [Key(1.0, 0.0), Key(0.0, 1.0)],
        [Key(0.5, 0.0), Key(0.5, 1.0)],
    ):
        clip = Clip("bad", [Track("hip", "tx", keys)])
        try:
            clip.encode()
        except Exception as exc:
            assert "sorted" in str(exc), str(exc)
        else:
            raise AssertionError("the core wrote unsorted key times")


def test_a_pose_is_every_channel_at_a_time():
    pose = walk().pose(1.0)
    assert pose[("hip", "tx")] == 0.4
    assert pose[("jaw_open", "weight")] == 1.0


def test_the_canonical_fixture_loads():
    assert Clip.load(os.path.join(FIXTURES, "hero_walk.krsa")) == walk()


def test_the_address_is_the_payload_hash():
    native = _ensure_native()
    assert native.container_hash(walk().encode()) == native.container_hash(walk().encode())
    other = walk()
    other.tracks[0].keys[1].value = 0.5
    assert native.container_hash(walk().encode()) != native.container_hash(other.encode())


def test_a_clip_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_animation_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_walk.krsa")
    clip = walk()
    clip.save(path)
    assert Clip.load(path) == clip


if __name__ == "__main__":
    test_a_clip_round_trips()
    test_one_format_carries_joints_and_shape_keys()
    test_sampling_interpolates_holds_and_clamps()
    test_a_constant_key_does_not_drift()
    test_non_finite_times_sample_nothing()
    test_unsorted_or_duplicate_keys_are_refused_by_the_core()
    test_a_pose_is_every_channel_at_a_time()
    test_the_address_is_the_payload_hash()
    test_the_canonical_fixture_loads()
    test_a_clip_file_can_be_written_and_read_back()
    print("animation tests: ok")
