"""Per-vertex attributes: a `.krsgeo` section behind flag bit 3."""

from __future__ import annotations

import os
import sys

from array import array

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))

from kur1ous import _ensure_native  # noqa: E402

IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
VERTS = array("f", [-1.0, -1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, -1.0, -1.0, 1.0, -1.0])
OFFSETS = array("i", [0, 4])
INDICES = array("i", [0, 1, 2, 3])


def encode(attributes=None):
    native = _ensure_native()
    blob, _hash = native.encode_geometry(
        VERTS, IDENTITY, OFFSETS, INDICES, "binary", None, None, attributes
    )
    return bytes(blob)


def test_attributes_round_trip_and_are_absent_by_default():
    native = _ensure_native()
    velocity = [[0.0, 0.0, 0.0] for _ in range(4)]
    seeds = [[0.25], [0.5], [0.75], [1.0]]
    blob = encode([("velocity", [v for point in velocity for v in point]), ("seed", [s[0] for s in seeds])])
    decoded = native.decode_geometry_attributes(blob)
    assert [(name, width) for name, width, _data in decoded] == [("velocity", 3), ("seed", 1)]
    assert decoded[0][2] == [v for point in velocity for v in point]
    assert decoded[1][2] == [s[0] for s in seeds]

    assert native.decode_geometry_attributes(encode()) == []


def test_an_empty_attribute_list_is_the_same_as_none():
    assert encode([]) == encode(None)


def test_a_buffer_that_does_not_divide_evenly_is_refused():
    try:
        encode([("velocity", [0.0] * 7)])
    except ValueError as error:
        assert "same number of floats per vertex" in str(error)
    else:
        raise AssertionError("a ragged attribute buffer must be refused")


def test_the_attribute_section_changes_the_address():
    native = _ensure_native()
    plain, _ = native.encode_geometry(VERTS, IDENTITY, OFFSETS, INDICES, "binary", None, None, None)
    attributed, _ = native.encode_geometry(
        VERTS, IDENTITY, OFFSETS, INDICES, "binary", None, None, [("seed", [0.0, 0.0, 0.0, 0.0])]
    )
    assert bytes(plain) != bytes(attributed)
    assert native.sha256_hex(bytes(plain)) != native.sha256_hex(bytes(attributed))


if __name__ == "__main__":
    test_attributes_round_trip_and_are_absent_by_default()
    test_an_empty_attribute_list_is_the_same_as_none()
    test_a_buffer_that_does_not_divide_evenly_is_refused()
    test_the_attribute_section_changes_the_address()
    print("geometry attributes tests: ok")
