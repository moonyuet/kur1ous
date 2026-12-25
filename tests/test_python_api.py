"""Pure-Python smoke tests for the `kur1ous` package.

These run without the compiled native module: they verify the dataclass JSON
interchange matches the schema the Rust core expects. Native-backed
round-trips (``encode``/``decode``) run once ``maturin develop`` has built
``kur1ous._native``.
"""

import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kur1ous
from kur1ous.light import Light, LightRig
from kur1ous.layout import Layout, LayoutNode
from kur1ous.look import Look, MaterialBinding, TextureRef
from kur1ous.model import Model
from kur1ous.dcc import _plugin  # noqa: E402


def _roundtrip(obj):
    return type(obj).from_dict(json.loads(json.dumps(obj.to_dict())))


def test_model_schema():
    model = Model("hero", ["skin", "cloth", "eyes"], bytes(range(32)), 123456)
    assert _roundtrip(model) == model


def test_look_schema():
    look = Look(
        "hero_day",
        [
            MaterialBinding("skin", bytes(range(32)), [
                TextureRef("albedo", bytes(range(32))),
                TextureRef("roughness", bytes(range(32))),
            ]),
        ],
    )
    assert _roundtrip(look) == look


def test_light_schema():
    rig = LightRig("studio_soft", bytes(range(32)), [Light("key", "area")])
    assert _roundtrip(rig) == rig


def test_layout_schema():
    layout = Layout(
        "hero_set",
        [
            LayoutNode("hero", model="hero"),
            LayoutNode(
                "hero_prop",
                model="crate",
                parent="hero",
                transform=[
                    1.0, 0.0, 0.0, 1.0,
                    0.0, 1.0, 0.0, 0.0,
                    0.0, 0.0, 1.0, 0.5,
                    0.0, 0.0, 0.0, 1.0,
                ],
            ),
        ],
    )
    assert _roundtrip(layout) == layout


def test_assigner():
    model = Model("hero", ["skin", "eyes"])
    look = Look("hero_day", [MaterialBinding("skin", b"\x01" * 32)])
    assigner = kur1ous.assigner.Assigner(model, look)
    assert assigner.assigned() == {"skin": "01" * 32}
    assert assigner.missing() == ["eyes"]


def _apply_matrix(m, x, y, z):
    """Apply a flat, row-major 4x4 (column-vector convention) to a point."""
    return (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
        m[8] * x + m[9] * y + m[10] * z + m[11],
    )


def test_maya_transform_matrix():

    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]

    # Y-up: object centimeters scale down to meters, no axis change.
    y_up = _plugin.axis_matrix("Y", 0.01, identity)
    assert _apply_matrix(y_up, 100.0, 50.0, 25.0) == (1.0, 0.5, 0.25)

    # Z-up source maps (x, y, z) -> (x, z, -y) before scaling.
    z_up = _plugin.axis_matrix("Z", 0.01, identity)
    assert _apply_matrix(z_up, 100.0, 50.0, 25.0) == (1.0, 0.25, -0.5)

    # World translation flows through and is scaled too (1, 2, 3 cm -> m).
    translated = [
        1.0, 0.0, 0.0, 1.0,
        0.0, 1.0, 0.0, 2.0,
        0.0, 0.0, 1.0, 3.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    y_up = _plugin.axis_matrix("Y", 0.01, translated)
    assert _apply_matrix(y_up, 0.0, 0.0, 0.0) == (0.01, 0.02, 0.03)


def test_houdini_helpers():
    from kur1ous.dcc import houdini

    class _FakeHou:
        """Replies to `unitlength` the way Houdini 22 actually does."""

        def __init__(self, reply):
            self.reply = reply

        def hscript(self, command):
            assert command == "unitlength", command
            return self.reply, ""

    # `units -q length` does not exist in Houdini 22, which is why this reads
    # the `unitlength` reply instead.
    assert houdini._scene_unit_scale(_FakeHou("Unit Length: 1 meters\n")) == 1.0
    assert houdini._scene_unit_scale(_FakeHou("Unit Length: 0.01 meters\n")) == 0.01
    assert houdini._scene_unit_scale(_FakeHou("Unit Length: 0.3048 meters\n")) == 0.3048
    # Houdini prints the unit it normalised to; unit names are still accepted.
    assert houdini._scene_unit_scale(_FakeHou("Unit Length: 1 feet\n")) == 0.3048
    # A missing or degenerate reply falls back to metres, never to zero.
    assert houdini._scene_unit_scale(_FakeHou("Unknown command: unitlength\n")) == 1.0
    assert houdini._scene_unit_scale(_FakeHou("Unit Length: 0 meters\n")) == 1.0

    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    # Y-up: Houdini meters need no axis change or scale.
    y_up = _plugin.axis_matrix("Y", 1.0, identity)
    assert _apply_matrix(y_up, 10.0, 20.0, 30.0) == (10.0, 20.0, 30.0)


def test_max_helpers():
    if importlib.util.find_spec("kur1ous.dcc.max") is None:
        return
    from kur1ous.dcc import max as max_dcc

    class _FakeUnits:
        def __init__(self, scale):
            self.SystemScale = scale

    class _FakeRt:
        def __init__(self, scale):
            self.units = _FakeUnits(scale)

    # Inches -> meters.
    assert max_dcc._scene_unit_scale(_FakeRt(0.0254)) == 0.0254
    assert max_dcc._scene_unit_scale(_FakeRt(0.01)) == 0.01

    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    # Z-up source maps (x, y, z) -> (x, z, -y) before scaling.
    z_up = _plugin.axis_matrix("Z", 0.0254, identity)
    assert _apply_matrix(z_up, 100.0, 50.0, 25.0) == (2.54, 0.635, -1.27)


def test_nuke_helpers(tmp_path=None):
    if importlib.util.find_spec("kur1ous.dcc.nuke") is None:
        return
    import os
    import tempfile

    from kur1ous.dcc import nuke

    # OBJ parsing: one quad + one triangle.
    with tempfile.TemporaryDirectory() as tmp:
        obj_path = os.path.join(tmp, "box.obj")
        with open(obj_path, "w") as fh:
            fh.write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\n")
            fh.write("f 1 2 3 4\nf 1 2 5\n")

        verts, offsets, indices = nuke._parse_obj(obj_path)
        assert list(verts) == [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        assert list(offsets) == [0, 4, 7]
        assert list(indices) == [0, 1, 2, 3, 0, 1, 4]

        # OBJ writing round-trips vertex count and face topology.
        # OBJ negative indices are relative to the end (and 1-based): -1 is the last one.
        negative_path = os.path.join(tmp, "negative.obj")
        with open(negative_path, "w") as fh:
            fh.write("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n")
            fh.write("vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n")
            fh.write("f -4/-4 -3/-3 -2/-2 -1/-1\n")
        nv, no, ni, nuv = nuke._parse_obj(negative_path, with_uv=True)
        assert list(nv) == [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0]
        assert list(no) == [0, 4]
        assert list(ni) == [0, 1, 2, 3], list(ni)
        assert list(nuv) == [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0], list(nuv)

        out_obj = nuke._write_obj(obj_path, verts, offsets, indices)
        with open(out_obj) as fh:
            text = fh.read()
        assert text.count("\nv ") == 5
        assert "f 1 2 3 4" in text

    # Nuke is Y-up with no unit system: identity transform.
    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    y_up = _plugin.axis_matrix("Y", 1.0, identity)
    assert _apply_matrix(y_up, 1.0, 2.0, 3.0) == (1.0, 2.0, 3.0)


if __name__ == "__main__":
    test_model_schema()
    test_look_schema()
    test_light_schema()
    test_layout_schema()
    test_assigner()
    test_maya_transform_matrix()
    test_houdini_helpers()
    test_max_helpers()
    test_nuke_helpers()
    print("python api smoke tests: ok")
