"""Hostless regression tests for Blender/core DCC export fixes #1-#4.

Run: python tests/test_blender_export_fixes.py
"""

from __future__ import annotations

from array import array
import os
import sys
import tempfile
import types
import warnings

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.combo import Combo  # noqa: E402
from kur1ous.dcc._plugin import DccPlugin  # noqa: E402
from kur1ous.dcc.blender import controller as blender_controller  # noqa: E402
from kur1ous.dcc.blender import geometry as blender_geometry  # noqa: E402
from kur1ous.dcc.blender import materials as blender_materials  # noqa: E402
from kur1ous.layout import IDENTITY  # noqa: E402
from kur1ous.material import Material  # noqa: E402


class _FakePropArray:
    """Minimal Blender RNA collection supporting len() and foreach_get()."""

    def __init__(self, values: dict[str, list[float | int]], count: int) -> None:
        self._values = values
        self._count = count

    def __len__(self) -> int:
        return self._count

    def foreach_get(self, attr: str, out) -> None:
        src = self._values[attr]
        for i, val in enumerate(src):
            out[i] = val


class _FakeEvaluatedMesh:
    def __init__(self, verts, loop_starts, loop_verts, face_mats, uvs, materials):
        self.vertices = _FakePropArray({"co": verts}, len(verts) // 3)
        self.polygons = _FakePropArray(
            {"loop_start": loop_starts, "material_index": face_mats},
            len(loop_starts),
        )
        self.loops = _FakePropArray({"vertex_index": loop_verts}, len(loop_verts))
        if uvs is not None:
            uv_layer = types.SimpleNamespace(data=_FakePropArray({"uv": uvs}, len(loop_verts) * 2))
            self.uv_layers = types.SimpleNamespace(active=uv_layer)
        else:
            self.uv_layers = types.SimpleNamespace(active=None)
        self.materials = list(materials)


class _FakeEvalObject:
    def __init__(self, ev_mesh):
        self._ev_mesh = ev_mesh
        self.cleared = 0

    def to_mesh(self):
        return self._ev_mesh

    def to_mesh_clear(self):
        self.cleared += 1


class _FakeBlenderMeshObj:
    def __init__(self, name, ev_mesh, *, base_poly_count=1, obj_slots=(), hide_render=False, visible=True):
        self.name = name
        self.type = "MESH"
        self.hide_render = hide_render
        self._visible = visible
        self.material_slots = [types.SimpleNamespace(name=s) for s in obj_slots]
        self.data = types.SimpleNamespace(
            polygons=[types.SimpleNamespace(material_index=0) for _ in range(base_poly_count)]
        )
        self._eval = _FakeEvalObject(ev_mesh)
        self.eval_calls = 0
        self.matrix_world = [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        self.parent = None
        self.children = ()
        self.instance_collection = None

    def visible_get(self):
        return self._visible

    def evaluated_get(self, _depsgraph):
        self.eval_calls += 1
        return self._eval


def test_fix1_evaluated_mesh_geometry_and_material_slots() -> None:
    # Base mesh has 1 polygon and 0 object slots; evaluated mesh (Subdiv + Set Material)
    # has 2 quads and 2 material slots with out-of-range index clamped cleanly.
    verts = [
        0, 0, 0,  1, 0, 0,  1, 1, 0,  0, 1, 0,
        2, 0, 0,  2, 1, 0,
    ]
    loop_starts = [0, 4]
    loop_verts = [0, 1, 2, 3, 1, 4, 5, 2]
    face_mats = [0, 5]  # 5 should clamp to slot index 1
    uvs = [0, 0, 1, 0, 1, 1, 0, 1, 1, 0, 2, 0, 2, 1, 1, 1]
    ev_mats = [types.SimpleNamespace(name="stone"), types.SimpleNamespace(name="moss")]
    ev_mesh = _FakeEvaluatedMesh(verts, loop_starts, loop_verts, face_mats, uvs, ev_mats)
    obj = _FakeBlenderMeshObj("bridge_subdiv", ev_mesh, base_poly_count=1, obj_slots=())

    fake_bpy = types.SimpleNamespace(
        context=types.SimpleNamespace(
            evaluated_depsgraph_get=lambda: object(),
            view_layer=types.SimpleNamespace(update=lambda: None),
        )
    )
    fake_np = types.SimpleNamespace(
        float32=float,
        int32=int,
        empty=lambda n, dtype=float: [0 if dtype is int else 0.0] * n,
        clip=lambda arr, lo, hi: [max(lo, min(hi, x)) for x in arr],
    )
    orig_req_geo = blender_geometry._require_bpy
    orig_req_ctrl = blender_controller._require_bpy
    orig_np = blender_geometry._numpy
    blender_geometry._require_bpy = lambda: fake_bpy
    blender_controller._require_bpy = lambda: fake_bpy
    blender_geometry._numpy = lambda: fake_np
    try:
        plugin = blender_controller.BlenderPlugin()
        v, offsets, indices, corner_uvs, slots, face_slots = plugin.mesh_geometry(obj)
        assert obj.eval_calls == 1 and obj._eval.cleared == 1
        assert len(v) == 18
        assert list(offsets) == [0, 4, 8]
        assert list(indices) == loop_verts
        assert corner_uvs is not None and len(corner_uvs) == 16
        assert slots == ["stone", "moss"]
        assert list(face_slots) == [0, 1]

        slots2, face_slots2 = plugin.material_slots(obj)
        assert obj.eval_calls == 2 and obj._eval.cleared == 2
        assert slots2 == ["stone", "moss"]
        assert list(face_slots2) == [0, 1]
    finally:
        blender_geometry._require_bpy = orig_req_geo
        blender_controller._require_bpy = orig_req_ctrl
        blender_geometry._numpy = orig_np


def test_fix2_gather_meshes_visibility_and_skip_zero_poly() -> None:
    class _Obj:
        def __init__(self, name, **kw):
            self.name = name
            self.type = "MESH"
            self.children = ()
            self.instance_collection = None
            for k, v in kw.items():
                setattr(self, k, v)

    visible = _Obj("vis", hide_render=False, visible_get=lambda: True)
    hidden_render = _Obj("hid_r", hide_render=True, visible_get=lambda: True)
    hidden_vp = _Obj("hid_v", hide_render=False, visible_get=lambda: False)
    legacy_fake = _Obj("fake")
    coll = types.SimpleNamespace(name="root", objects=[visible, hidden_render, hidden_vp, legacy_fake], children=())
    bpy = types.SimpleNamespace(
        types=types.SimpleNamespace(),
        context=types.SimpleNamespace(selected_objects=[], active_object=None),
    )

    found = [o.name for o in blender_geometry._gather_meshes(bpy, coll)]
    assert found == ["vis", "fake"], found

    found_all = [o.name for o in blender_geometry._gather_meshes(bpy, coll, include_hidden=True)]
    assert found_all == ["vis", "hid_r", "hid_v", "fake"], found_all

    # Multi-mesh export_model warns and skips zero-poly meshes; single-mesh still raises.
    class _FakePlugin(DccPlugin):
        name = "fake_fix2"
        up_axis = "Y"

        def metres_per_unit(self):
            return 1.0

        def selection(self):
            return []

        def iter_meshes(self, selection=None):
            return list(selection)

        def mesh_name(self, mesh):
            return mesh["name"]

        def extract_geometry(self, mesh):
            return mesh["verts"], mesh["offsets"], mesh["indices"], mesh["uvs"]

        def world_matrix(self, mesh):
            return list(IDENTITY)

        def parent_name(self, mesh):
            return None

        def material_slots(self, mesh):
            return mesh["slots"], mesh["face_slots"]

        def create_empty(self, name):
            return name

        def set_parent(self, child, parent):
            return child

        def set_local_transform(self, node, matrix, parent=None):
            pass

        def read_materials(self, selection=None):
            return []

    quad = {
        "name": "good",
        "verts": array("f", [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0]),
        "offsets": array("i", [0, 4]),
        "indices": array("i", [0, 1, 2, 3]),
        "uvs": array("f", [0, 0, 1, 0, 1, 1, 0, 1]),
        "slots": ["matA"],
        "face_slots": array("i", [0]),
    }
    empty = {
        "name": "guides",
        "verts": array("f", []),
        "offsets": array("i", [0]),
        "indices": array("i", []),
        "uvs": None,
        "slots": [],
        "face_slots": None,
    }
    plugin = _FakePlugin()
    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "scene.krsm")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            models = plugin.export_model(out_path, encoding="binary", selection=[quad, empty])
        assert [m.name for m in models] == ["good"]
        assert any("guides" in str(w.message) for w in caught)

        try:
            plugin.export_model(out_path, encoding="binary", selection=[empty])
        except ValueError as exc:
            assert "no polygons" in str(exc)
        else:
            raise AssertionError("single zero-poly mesh should still raise ValueError")


def test_fix3_packed_textures_and_non_principled_materials() -> None:
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
    packed_img = types.SimpleNamespace(
        name="raccoon-base_color",
        filepath="//..\\assets\\raccoon-base_color.png",
        packed_file=types.SimpleNamespace(data=png_bytes),
        packed_files=[],
        colorspace_settings=types.SimpleNamespace(name="sRGB"),
    )

    class _Socket:
        def __init__(self, name, *, linked=False, links=(), default=None):
            self.name = name
            self.is_linked = linked
            self.links = list(links)
            self.default_value = default

    class _Node:
        def __init__(self, ntype, inputs=(), outputs=(), image=None):
            self.type = ntype
            self.inputs = list(inputs)
            self.outputs = list(outputs)
            self.image = image

    # 1) Principled BSDF with packed texture
    p_base_sock = _Socket("Base Color", default=(0.8, 0.8, 0.8, 1.0))
    p_tex = _Node("TEX_IMAGE", outputs=[_Socket("Color")], image=packed_img)
    p_bsdf = _Node("BSDF_PRINCIPLED", inputs=[p_base_sock])
    p_link = types.SimpleNamespace(from_node=p_tex, to_socket=p_base_sock)
    p_mat = types.SimpleNamespace(
        name="p_hero",
        node_tree=types.SimpleNamespace(nodes=[p_tex, p_bsdf], links=[p_link]),
    )

    # 2) Non-Principled GROUP shader linked upstream to an RGB node
    rgb_node = _Node("RGB", outputs=[_Socket("Color", default=(0.2, 0.6, 0.3, 1.0))])
    grp_in = _Socket("Base Color", linked=True, links=[types.SimpleNamespace(from_node=rgb_node)])
    grp_node = _Node("GROUP", inputs=[grp_in])
    g_mat = types.SimpleNamespace(
        name="gouache_leaf",
        diffuse_color=(0.7, 0.7, 0.7, 1.0),
        node_tree=types.SimpleNamespace(nodes=[rgb_node, grp_node], links=[]),
    )

    # 3) Non-Principled EMISSION shader
    em_in = _Socket("Color", default=(0.9, 0.4, 0.1, 1.0))
    em_node = _Node("EMISSION", inputs=[em_in])
    e_mat = types.SimpleNamespace(
        name="glow_fog",
        diffuse_color=(0.7, 0.7, 0.7, 1.0),
        node_tree=types.SimpleNamespace(nodes=[em_node], links=[]),
    )

    fake_bpy = types.SimpleNamespace(
        data=types.SimpleNamespace(materials=[p_mat, g_mat, e_mat])
    )
    notes = []
    with tempfile.TemporaryDirectory() as tex_dir:
        captured = dict(
            blender_materials.read_scene_materials(
                fake_bpy, notes=notes, texture_directory=tex_dir
            )
        )
        assert set(captured) == {"p_hero", "gouache_leaf", "glow_fog"}

        p_path = captured["p_hero"].textures["color"]
        assert os.path.isfile(p_path) and p_path.endswith(".png")
        with open(p_path, "rb") as handle:
            assert handle.read() == png_bytes

        leaf = captured["gouache_leaf"]
        assert [round(c, 2) for c in leaf.values["color"]] == [0.2, 0.6, 0.3]

        glow = captured["glow_fog"]
        assert [round(c, 2) for c in glow.values["color"]] == [0.9, 0.4, 0.1]
        assert [round(c, 2) for c in glow.values["emission"]] == [0.9, 0.4, 0.1]

        assert sum("non-Principled" in note for _name, note in notes) == 2


def test_fix4_export_combo_merges_multi_mesh() -> None:
    class _FakeComboPlugin(DccPlugin):
        name = "fake_fix4"
        up_axis = "Y"

        def metres_per_unit(self):
            return 1.0

        def selection(self):
            return []

        def iter_meshes(self, selection=None):
            return list(selection)

        def mesh_name(self, mesh):
            return mesh["name"]

        def extract_geometry(self, mesh):
            return mesh["verts"], mesh["offsets"], mesh["indices"], mesh["uvs"]

        def world_matrix(self, mesh):
            return list(mesh["world"])

        def parent_name(self, mesh):
            return None

        def material_slots(self, mesh):
            return mesh["slots"], mesh["face_slots"]

        def create_empty(self, name):
            return name

        def set_parent(self, child, parent):
            return child

        def set_local_transform(self, node, matrix, parent=None):
            pass

        def read_materials(self, selection=None, notes=None, texture_directory=None):
            return [
                ("slotA", Material(name="slotA", shader="principled", values={"color": [0.8, 0.2, 0.1]})),
                ("slotB", Material(name="slotB", shader="principled", values={"color": [0.1, 0.7, 0.2]})),
            ]

    m1 = {
        "name": "part1",
        "verts": array("f", [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0]),
        "offsets": array("i", [0, 4]),
        "indices": array("i", [0, 1, 2, 3]),
        "uvs": array("f", [0, 0, 1, 0, 1, 1, 0, 1]),
        "slots": ["slotA"],
        "face_slots": array("i", [0]),
        "world": IDENTITY,
    }
    translated = [
        1.0, 0.0, 0.0, 5.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    m2 = {
        "name": "part2",
        "verts": array("f", [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0]),
        "offsets": array("i", [0, 4]),
        "indices": array("i", [0, 1, 2, 3]),
        "uvs": None,  # exercises zero-UV padding when merging with m1
        "slots": ["slotB", "slotA"],
        "face_slots": array("i", [0]),
        "world": translated,
    }
    plugin = _FakeComboPlugin()
    native = _ensure_native()
    with tempfile.TemporaryDirectory() as tmp:
        out_combo = os.path.join(tmp, "merged.krsc")
        try:
            plugin.export_combo(out_combo, selection=[m1, m2], merge=False)
        except ValueError as exc:
            assert "merge=True" in str(exc)
        else:
            raise AssertionError("merge=False should reject multi-mesh selection")

        plugin.export_combo(out_combo, name="merged_scene", selection=[m1, m2], encoding="binary", merge=True)
        with open(out_combo, "rb") as handle:
            data = handle.read()
        combo, model, look, light, geo_bytes, materials, _textures = Combo.unpack(data)
        assert combo.name == "merged_scene"
        assert model.material_slots == ["slotA", "slotB"]
        assert light is None
        assert len(materials) == 2
        assert look is not None and len(look.bindings) == 2
        verts, offsets, indices, uvs, face_slots = native.decode_geometry_full(geo_bytes, "Y", 1.0)
        assert len(verts) == 24  # 8 verts * 3
        assert len(offsets) == 3  # 2 quads
        assert len(indices) == 8
        assert uvs is not None and len(uvs) == 16
        assert list(face_slots) == [0, 1]
        # m2 vertex 0 should be translated to x=5.0
        assert abs(verts[12] - 5.0) < 1e-5


def main() -> None:
    tests = [
        test_fix1_evaluated_mesh_geometry_and_material_slots,
        test_fix2_gather_meshes_visibility_and_skip_zero_poly,
        test_fix3_packed_textures_and_non_principled_materials,
        test_fix4_export_combo_merges_multi_mesh,
    ]
    for test in tests:
        test()
    print(f"blender export fixes: {len(tests)} checks passed")


if __name__ == "__main__":
    main()
