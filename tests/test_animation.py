"""Animation member tests: the clip format, and the sampling every consumer relies on.

Run: python tests/test_animation.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.animation import Clip, Key, Track  # noqa: E402


def walk() -> Clip:
    return Clip(
        "hero_walk",
        [
            Track("hip", "tx", [Key(0.0, 0.0), Key(1.0, 0.4), Key(2.0, 0.0)]),
            Track("hip", "ty", [Key(0.0, 0.95, "constant")]),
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
    track = Track("flag", "w", [Key(0.0, 1.0, "constant"), Key(1.0, 0.0)])
    assert track.sample(0.99) == 1.0
    assert track.sample(1.0) == 0.0


def test_a_pose_is_every_channel_at_a_time():
    pose = walk().pose(1.0)
    assert pose[("hip", "tx")] == 0.4
    assert pose[("jaw_open", "weight")] == 1.0


def test_the_address_is_the_payload_hash():
    native = _ensure_native()
    assert native.container_hash(walk().encode()) == native.container_hash(walk().encode())
    other = walk()
    other.tracks[0].keys[1].value = 0.5
    assert native.container_hash(walk().encode()) != native.container_hash(other.encode())


def test_a_clip_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_animation_")
    path = os.path.join(directory, "hero_walk.krsa")
    clip = walk()
    clip.save(path)
    assert Clip.load(path) == clip


if __name__ == "__main__":
    test_a_clip_round_trips()
    test_one_format_carries_joints_and_shape_keys()
    test_sampling_interpolates_holds_and_clamps()
    test_a_constant_key_does_not_drift()
    test_a_pose_is_every_channel_at_a_time()
    test_the_address_is_the_payload_hash()
    test_a_clip_file_can_be_written_and_read_back()
    print("animation tests: ok")
