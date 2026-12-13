"""DCC-free tests for shared DCC math and plugin template flows."""

from __future__ import annotations

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.dcc._bake import channels_for, quaternion_from_matrix, quaternion_matrix  # noqa: E402
from kur1ous.dcc._plugin import DccPlugin, posed_transform  # noqa: E402
from kur1ous.library import Library  # noqa: E402
from kur1ous.material import Material  # noqa: E402


def _close_seq(actual, expected, tol: float = 1e-6) -> bool:
    return len(actual) == len(expected) and all(abs(a - b) <= tol for a, b in zip(actual, expected))


def test_quaternion_from_matrix_round_trips_sign_and_axis() -> None:
    cases = [
        (math.cos(math.pi / 4), math.sin(math.pi / 4), 0.0, 0.0),  # +90 X
        (math.cos(math.pi / 4), 0.0, math.sin(math.pi / 4), 0.0),  # +90 Y
        (math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4)),  # +90 Z
        (0.5, 0.5, -0.5, 0.5),
        (0.0, 1.0, 0.0, 0.0),  # 180 X (non-trace branch)
        (0.0, 0.0, 1.0, 0.0),  # 180 Y (non-trace branch)
        (0.0, 0.0, 0.0, 1.0),  # 180 Z (non-trace branch)
    ]
    for q in cases:
        mat = quaternion_matrix(q)
        out = quaternion_from_matrix(mat, (1.0, 1.0, 1.0))
        dot = sum(a * b for a, b in zip(q, out))
        assert dot > 0.999999, f"quaternion inverted/mismatched: in={q}, out={out}"


def test_channels_for_extracts_column_scales_under_rotation() -> None:
    q = (math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4))  # +90 Z
    mat = quaternion_matrix(q)
    scale = (2.0, 3.0, 4.0)
    for col in range(3):
        for row in range(3):
            mat[row * 4 + col] *= scale[col]
    mat[3], mat[7], mat[11] = 1.5, -2.5, 3.5

    ch = dict(channels_for("joint", mat))
    assert _close_seq(
        (ch["translations.x"], ch["translations.y"], ch["translations.z"]),
        (1.5, -2.5, 3.5),
    )
    assert _close_seq(
        (ch["scales.x"], ch["scales.y"], ch["scales.z"]),
        scale,
    ), ch
    q_out = (ch["rotations.qw"], ch["rotations.qx"], ch["rotations.qy"], ch["rotations.qz"])
    assert sum(a * b for a, b in zip(q, q_out)) > 0.999999, q_out


def test_posed_transform_preserves_rest_and_normalizes_quaternions() -> None:
    q_rest = (math.cos(math.pi / 4), 0.0, math.sin(math.pi / 4), 0.0)
    rest = quaternion_matrix(q_rest)
    for col, s in enumerate((2.0, 3.0, 4.0)):
        for row in range(3):
            rest[row * 4 + col] *= s
    rest[3], rest[7], rest[11] = 1.0, 2.0, 3.0

    # Keying only translation must preserve rest rotation and scale.
    posed = posed_transform({("hip", "translations.y"): 5.0}, "hip", rest)
    expected = list(rest)
    expected[7] = 5.0
    assert _close_seq(posed, expected), (posed, expected)

    # Non-unit linearly interpolated quaternion must be normalized so rotation stays orthonormal.
    unnorm = posed_transform(
        {("hip", "rotations.qw"): 2.0, ("hip", "rotations.qz"): 2.0},
        "hip",
        [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
    )
    c0_len = sum(unnorm[r * 4] ** 2 for r in range(3)) ** 0.5
    assert abs(c0_len - 1.0) < 1e-6, c0_len  # normalized quaternion keeps unit scale (not 8.0)


def test_export_library_preserves_explicit_and_stem_name() -> None:
    class DummyPlugin(DccPlugin):
        name = "dummy"
        up_axis = "Y"

        def metres_per_unit(self):
            return 1.0

        def selection(self):
            return []

        def iter_meshes(self, selection=None):
            return []

        def mesh_name(self, mesh):
            return "m"

        def node_name(self, mesh):
            return "m"

        def parent_name(self, mesh):
            return None

        def extract_geometry(self, mesh):
            raise NotImplementedError

        def world_matrix(self, mesh):
            raise NotImplementedError

        def material_slots(self, mesh):
            return [], None

        def create_model_mesh(self, *args, **kwargs):
            raise NotImplementedError

        def create_empty(self, name):
            return name

        def set_parent(self, child, parent):
            return child

        def set_local_transform(self, node, matrix, parent=None):
            pass

        def look_material(self, slot, definition, **options):
            return None, []

        def read_materials(self, selection=None):
            return [
                ("skin", Material(name="skin", values={"roughness": 0.3})),
                ("eyes", Material(name="eyes", values={"roughness": 0.1})),
            ]

    plugin = DummyPlugin()
    with tempfile.TemporaryDirectory() as tmpdir:
        explicit_path = os.path.join(tmpdir, "pal.krsl")
        lib = plugin.export_library(explicit_path, name="studio_palette")
        assert lib.name == "studio_palette", lib.name
        assert Library.load(explicit_path).name == "studio_palette"

        stem_path = os.path.join(tmpdir, "hero_palette.krsl")
        lib2 = plugin.export_library(stem_path)
        assert lib2.name == "hero_palette", lib2.name


if __name__ == "__main__":
    test_quaternion_from_matrix_round_trips_sign_and_axis()
    test_channels_for_extracts_column_scales_under_rotation()
    test_posed_transform_preserves_rest_and_normalizes_quaternions()
    test_export_library_preserves_explicit_and_stem_name()
    print("dcc shared tests: ok")
