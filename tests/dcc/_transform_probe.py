"""Shared probe geometry and expected-transform maths for the DCC transform tests.

Every harness authors the **same physical object** and the **same physical
transform**, converting metres into its own authoring units on the way in, then
checks that the exported ``.krsgeo`` decodes to canonical Y-up **metres** equal
to those same physical numbers. Because the expectations are anchored in metres
rather than in whatever unit factor an integration happens to use, this catches
unit and axis mistakes instead of cancelling them out.

Two checks per case:

* **canonical export** — ``decode_geometry_uv(data, "Y", 1.0)`` must equal the
  physical world positions of the probe vertices;
* **round trip** — re-importing must reproduce the original *world* positions.

Canonical space is shared by every DCC, so for one logical case all four
harnesses must report **identical** canonical numbers. That is the hand-off
guarantee the format family exists to provide.

The probe is a tetrahedron (not a cube) so a swapped, flipped or rotated axis
shows up as changed coordinates instead of hiding inside a symmetric shape.
"""

from __future__ import annotations

import json
import math
import os
import tempfile

# Asymmetric on every axis, in METRES: any axis swap or negation changes the set.
VERTS = [
    (0.0, 0.0, 0.0),
    (1.0, 0.0, 0.0),
    (0.0, 2.0, 0.0),
    (0.0, 0.0, 3.0),
]
FACES = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]

IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]

UP_VECTOR = {"Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

# Logical transforms in METRES / DEGREES, in the DCC's own world axes.
CASES = [
    ("identity", {}),
    ("translate", {"translate": (2.0, 3.0, 4.0)}),
    ("rotate90", {"rotate_degrees": 90.0}),
    ("scale2", {"uniform_scale": 2.0}),
    (
        "combined",
        {"translate": (2.0, 3.0, 4.0), "rotate_degrees": 90.0, "uniform_scale": 2.0},
    ),
]


def matmul(a, b):
    """Row-major 4x4 multiply, column-vector convention (a @ b)."""
    out = [0.0] * 16
    for row in range(4):
        for col in range(4):
            out[4 * row + col] = sum(a[4 * row + k] * b[4 * k + col] for k in range(4))
    return out


def translation(vector):
    x, y, z = vector
    return [
        1.0, 0.0, 0.0, x,
        0.0, 1.0, 0.0, y,
        0.0, 0.0, 1.0, z,
        0.0, 0.0, 0.0, 1.0,
    ]


def uniform_scale(value):
    return [
        value, 0.0, 0.0, 0.0,
        0.0, value, 0.0, 0.0,
        0.0, 0.0, value, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def rotation(axis, degrees):
    """Right-handed rotation about ``axis`` (Rodrigues), column-vector form."""
    x, y, z = axis
    length = math.sqrt(x * x + y * y + z * z)
    x, y, z = x / length, y / length, z / length
    angle = math.radians(degrees)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    t = 1.0 - cos_a
    return [
        t * x * x + cos_a, t * x * y - sin_a * z, t * x * z + sin_a * y, 0.0,
        t * x * y + sin_a * z, t * y * y + cos_a, t * y * z - sin_a * x, 0.0,
        t * x * z - sin_a * y, t * y * z + sin_a * x, t * z * z + cos_a, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def apply(matrix, vertex):
    x, y, z = vertex
    return (
        matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
        matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
        matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11],
    )


def world_matrix(translate=(0.0, 0.0, 0.0), up_axis="Y", rotate_degrees=0.0,
                 uniform_scale_value=1.0):
    """``T @ R(up axis) @ S`` — all in metres, in the DCC's own world axes."""
    return matmul(
        translation(translate),
        matmul(rotation(UP_VECTOR[up_axis], rotate_degrees),
               uniform_scale(uniform_scale_value)),
    )


def to_canonical(up_axis):
    """Matrix mapping a DCC's world axes onto canonical Y-up.

    ``Z`` up becomes ``Y`` up through ``Rx(-90)``: ``(x, y, z) -> (x, z, -y)``.
    """
    if up_axis == "Y":
        return list(IDENTITY)
    return rotation((1.0, 0.0, 0.0), -90.0)


def expected_canonical(case_kwargs, up_axis):
    """Canonical-metre positions the exporter should produce, in metres."""
    kwargs = dict(case_kwargs)
    kwargs["up_axis"] = up_axis
    kwargs["uniform_scale_value"] = kwargs.pop("uniform_scale", 1.0)
    matrix = matmul(to_canonical(up_axis), world_matrix(**kwargs))
    return [apply(matrix, vertex) for vertex in VERTS]


def to_authoring(metres, meters_per_unit):
    """Metres -> a DCC's own authoring units."""
    return tuple(value / meters_per_unit for value in metres)


def to_metres(values, meters_per_unit):
    return tuple(value * meters_per_unit for value in values)


def max_delta(left, right):
    """Largest absolute coordinate difference between two position lists."""
    if len(left) != len(right):
        return float("inf")
    return max(
        abs(a - b) for pair_a, pair_b in zip(left, right) for a, b in zip(pair_a, pair_b)
    )


def round_positions(positions, digits=6):
    return [tuple(round(c, digits) for c in p) for p in positions]


def output_path(dcc):
    """Where a harness writes its JSON results (printed so it can be found)."""
    return os.path.join(tempfile.gettempdir(), f"kur1ous_transform_{dcc}.json")


def write_results(dcc, payload):
    path = output_path(dcc)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
    print(f"RESULTS {dcc} -> {path}")
    return path


def report(case, expected, actual, extra=""):
    delta = max_delta(expected, actual)
    status = "ok  " if delta < 1e-5 else "FAIL"
    print(f"  [{status}] {case:22s} delta={delta:.6g} {extra}")
    if delta >= 1e-5:
        print(f"          expected {round_positions(expected)}")
        print(f"          actual   {round_positions(actual)}")
    return delta
