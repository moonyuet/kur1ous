"""Blend shape member tests: the set format, and the count check every consumer relies on.

Run: python tests/test_blend.py
"""

from __future__ import annotations

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.blend import BlendSet, Shape  # noqa: E402


def hero_blend() -> BlendSet:
    """Three vertices, two shapes — a quad's worth of offsets."""
    return BlendSet(
        "hero_blend",
        3,
        [
            Shape("smile", [0.0, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.02, 0.0]),
            Shape("blink", [0.0, -0.01, 0.0, 0.0, -0.01, 0.0, 0.0, 0.0, 0.0]),
        ],
    )


def test_a_blend_set_round_trips():
    blend = hero_blend()
    assert BlendSet.decode(blend.encode()) == blend


def test_offsets_are_three_floats_per_vertex_in_order():
    blend = hero_blend()
    assert blend.is_consistent()
    assert blend.names() == ["smile", "blink"]
    smile = blend.shape("smile")
    assert smile is not None and smile.vertex_count() == 3
    assert smile.at(0) == [0.0, 0.02, 0.0]
    assert smile.at(1) == [0.0, 0.0, 0.0]
    assert smile.at(3) is None, "a vertex the shape does not have"
    assert smile.at(-1) is None, "negative indices are not vertices"
    assert blend.shape("frown") is None


def test_a_set_whose_shapes_disagree_is_refused_by_the_core():
    wrong = BlendSet("bad", 4, [Shape("smile", [0.0] * 9)])
    assert not wrong.is_consistent()
    try:
        wrong.encode()
    except Exception as exc:
        assert "3 vertices" in str(exc), str(exc)
    else:
        raise AssertionError("the core wrote a set whose shapes disagree")


def test_uneven_offsets_are_refused_too():
    uneven = BlendSet("bad", 1, [Shape("smile", [0.0, 0.0])])
    assert not uneven.is_consistent(), "two floats are not a vertex"


def test_an_empty_set_is_refused_by_the_core():
    for empty in (BlendSet("empty", 3, []), BlendSet("no_vertices", 0, [])):
        try:
            empty.encode()
        except Exception as exc:
            assert "empty" in str(exc), str(exc)
        else:
            raise AssertionError("the core wrote an empty blend set")


def test_a_shape_with_no_name_is_refused_by_the_core():
    unnamed = BlendSet("bad", 1, [Shape("  ", [0.0, 0.0, 0.0])])
    try:
        unnamed.encode()
    except Exception as exc:
        assert "has no name" in str(exc), str(exc)
    else:
        raise AssertionError("the core wrote an unnamed blend shape")


def test_non_finite_offsets_are_refused_by_the_core():
    bad = BlendSet("bad", 1, [Shape("smile", [0.0, float("nan"), 0.0])])
    assert bad.is_consistent()
    try:
        bad.encode()
    except Exception as exc:
        message = str(exc)
        assert (
            "not finite" in message or "NaN" in message or "JSON cannot represent" in message
        ), message
    else:
        raise AssertionError("the core wrote a NaN blend shape")


def test_the_address_is_the_payload_hash():
    native = _ensure_native()
    assert native.container_hash(hero_blend().encode()) == native.container_hash(hero_blend().encode())
    other = hero_blend()
    other.shapes[0].offsets[1] = 0.5
    assert native.container_hash(hero_blend().encode()) != native.container_hash(other.encode())


def test_a_blend_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_blend_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_blend.krsb")
    blend = hero_blend()
    blend.save(path)
    assert BlendSet.load(path) == blend


if __name__ == "__main__":
    test_a_blend_set_round_trips()
    test_offsets_are_three_floats_per_vertex_in_order()
    test_a_set_whose_shapes_disagree_is_refused_by_the_core()
    test_uneven_offsets_are_refused_too()
    test_an_empty_set_is_refused_by_the_core()
    test_a_shape_with_no_name_is_refused_by_the_core()
    test_non_finite_offsets_are_refused_by_the_core()
    test_the_address_is_the_payload_hash()
    test_a_blend_file_can_be_written_and_read_back()
    print("blend tests: ok")
