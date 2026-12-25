"""DCC-free regression tests for core API fixes, per-host packages and host bug fixes.

Run: python tests/test_dcc_host_fixes.py
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)

import kur1ous  # noqa: E402
from kur1ous import openpbr, reference  # noqa: E402
from kur1ous.dcc import _export, _layout, houdini  # noqa: E402
from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.blender import materials as blender_materials  # noqa: E402
from kur1ous.dcc.blender import geometry as blender_geometry  # noqa: E402
from kur1ous.dcc.houdini import materials as houdini_materials  # noqa: E402
from kur1ous.host import (  # noqa: E402
    BaseGeometryAdapter,
    BaseHostController,
    BaseMaterialAdapter,
    HostConfig,
    ShaderProfile,
    SkinWeights,
    group_ranges,
    is_raw_colorspace,
    normalize_colorspace,
    require_host_module,
)


def _has_host(name: str) -> bool:
    return importlib.util.find_spec(f"kur1ous.dcc.{name}") is not None


def _available_hosts() -> tuple:
    return ("blender", "houdini") + tuple(h for h in ("maya", "max") if _has_host(h))


def test_package_exports_match_all() -> None:
    for name in kur1ous.__all__:
        assert hasattr(kur1ous, name), f"kur1ous.__all__ advertises missing attribute {name!r}"


def test_reference_load_member_supports_texture() -> None:
    fixture = os.path.join(_ROOT, "tests", "fixtures", "hero_texture.krstx")
    loaded = reference.load_member(fixture)
    assert isinstance(loaded, kur1ous.texture.Texture)
    assert len(loaded) > 0


def test_openpbr_textured_emission_luminance() -> None:
    capture = openpbr.from_openpbr(
        {"emission_color": (1.0, 0.5, 0.25), "emission_luminance": 0.0},
        {"emission_luminance": "em_mask.png"},
        name="glow",
    )
    assert capture.material.values.get("emission") == [1.0, 0.5, 0.25]
    assert "emission_luminance" in capture.unmapped
    assert any("emission_luminance" in note for note in capture.notes)


def test_per_host_package_layout() -> None:
    for host in _available_hosts():
        for sub in ("dataclass", "geometry", "materials", "controller"):
            mod = importlib.import_module(f"kur1ous.dcc.{host}.{sub}")
            assert mod is not None
    assert importlib.import_module("kur1ous.dcc.blender.ui") is not None
    hda_path = os.path.join(houdini._HDA_DIR, "kur1ous_krsgeo.hda")
    assert os.path.isfile(hda_path), f"expected HDA at {hda_path}"


def test_shared_uv_weld_and_transpose() -> None:
    indices = [0, 1, 2, 3, 1, 5, 4, 2]
    corner_uvs = [0, 0, 1, 0, 1, 1, 0, 1, 1, 0, 2, 0, 2, 1, 1, 1]
    u, v, ids = _export.weld_uv_corners(indices, corner_uvs)
    assert len(u) == len(v) == 6
    assert ids[1] == ids[4]
    if _has_host("maya"):
        from kur1ous.dcc import maya

        assert maya._weld_uv_corners(indices, corner_uvs) == (u, v, ids)

    mat = [1.0, 0.0, 0.0, 2.0, 0.0, 1.0, 0.0, 3.0, 0.0, 0.0, 1.0, 4.0, 0.0, 0.0, 0.0, 1.0]
    transposed = _layout.transpose_4x4(mat)
    assert transposed[12:15] == [2.0, 3.0, 4.0]
    assert _layout.transpose_4x4(transposed) == mat


def test_maya_openpbr_texture_attrs_and_emission_luminance() -> None:
    if not _has_host("maya"):
        return
    from kur1ous.dcc.maya import materials as maya_materials
    class _FakeMayaCmds:
        def __init__(self):
            self.attrs = {}
            self.connections = []
            self.nodes = {"skin_SG": "shadingEngine"}

        def ls(self, name=None, type=None):
            if name and name in self.nodes:
                return [name]
            return []

        def sets(self, renderable=True, noSurfaceShader=True, empty=True, name=""):
            self.nodes[name] = "shadingEngine"
            return name

        def shadingNode(self, node_type, asShader=False, asTexture=False, asUtility=False, name=""):
            self.nodes[name] = node_type
            return name

        def nodeType(self, node):
            return self.nodes.get(node, "")

        def rename(self, old, new):
            self.nodes[new] = self.nodes.pop(old)
            return new

        def attributeQuery(self, attr, node="", exists=True):
            return attr in {
                "outColor",
                "baseColor",
                "baseMetalness",
                "specularWeight",
                "geometryOpacity",
                "emissionColor",
                "emissionLuminance",
                "fileTextureName",
                "colorSpace",
            }

        def getAttr(self, plug, type=False):
            if type:
                if plug.endswith((".baseColor", ".emissionColor")):
                    return "float3"
                return "float"
            return self.attrs.get(plug, 0.0)

        def setAttr(self, plug, *values, type=None):
            self.attrs[plug] = values[0] if len(values) == 1 else list(values)

        def connectAttr(self, src, dst, force=True):
            self.connections.append((src, dst))

        def listConnections(self, plug, source=True, destination=False, plugs=False):
            return []

    cmds = _FakeMayaCmds()
    definition = MaterialDef(
        shader="openpbr",
        textures={
            "metallic": "metal.png",
            "specular": "spec.png",
            "opacity": "opac.png",
            "emission": "emit.png",
        },
    )
    shader, notes = maya_materials._apply_material_def(cmds, "skin", definition)
    assert not notes, notes
    assert (f"{shader}_metallic_tex.outAlpha", f"{shader}.baseMetalness") in cmds.connections
    assert (f"{shader}_specular_tex.outAlpha", f"{shader}.specularWeight") in cmds.connections
    assert (f"{shader}_opacity_tex.outAlpha", f"{shader}.geometryOpacity") in cmds.connections
    assert (f"{shader}_emission_tex.outColor", f"{shader}.emissionColor") in cmds.connections
    assert cmds.attrs.get(f"{shader}.emissionLuminance") == 1.0


def test_maya_iter_skeletons_dedupes_and_queries_once() -> None:
    if not _has_host("maya"):
        return
    from kur1ous.dcc import maya

    parent_queries = []

    class _FakeMayaCmds:
        def objectType(self, name):
            return "joint"

        def listRelatives(self, name, allDescendents=False, parent=False, type=None):
            if allDescendents:
                return ["child"] if name == "root" else []
            if parent:
                parent_queries.append(name)
                return ["root"] if name == "child" else []
            return []

    plugin = maya.MayaPlugin()
    original = sys.modules.get("maya")
    original_cmds = sys.modules.get("maya.cmds")
    fake_cmds = _FakeMayaCmds()
    fake_pkg = types.ModuleType("maya")
    fake_pkg.__path__ = []
    fake_pkg.cmds = fake_cmds
    sys.modules["maya"] = fake_pkg
    sys.modules["maya.cmds"] = fake_cmds
    try:
        roots = plugin.iter_skeletons(["root", "child"])
    finally:
        if original is None:
            sys.modules.pop("maya", None)
        else:
            sys.modules["maya"] = original
        if original_cmds is None:
            sys.modules.pop("maya.cmds", None)
        else:
            sys.modules["maya.cmds"] = original_cmds
    assert roots == ["root"]
    assert parent_queries == ["root", "child"], parent_queries


def test_blender_emission_tex_displacement_and_weights() -> None:
    class _Socket:
        def __init__(self, name, default_value=0.0):
            self.name = name
            self.default_value = default_value

    class _SocketMap(dict):
        def __iter__(self):
            return iter(self.values())

    class _Node:
        def __init__(self, node_type, inputs=(), outputs=()):
            self.type = node_type
            self.inputs = _SocketMap((s.name, s) for s in inputs)
            self.outputs = _SocketMap((s.name, s) for s in outputs)
            self.image = None

    class _Link:
        def __init__(self, from_node, from_socket, to_node, to_socket):
            self.from_node = from_node
            self.from_socket = from_socket
            self.to_node = to_node
            self.to_socket = to_socket

    class _Nodes(list):
        def new(self, bl_idname):
            if bl_idname == "ShaderNodeTexImage":
                node = _Node("TEX_IMAGE", outputs=[_Socket("Color"), _Socket("Alpha")])
            elif bl_idname == "ShaderNodeBsdfPrincipled":
                node = _Node(
                    "BSDF_PRINCIPLED",
                    inputs=[
                        _Socket("Base Color", (0.8, 0.8, 0.8, 1.0)),
                        _Socket("Emission Color", (0.0, 0.0, 0.0, 1.0)),
                        _Socket("Emission Strength", 0.0),
                        _Socket("Normal", (0.0, 0.0, 0.0)),
                    ],
                    outputs=[_Socket("BSDF")],
                )
            elif bl_idname == "ShaderNodeOutputMaterial":
                node = _Node(
                    "OUTPUT_MATERIAL",
                    inputs=[_Socket("Surface"), _Socket("Displacement")],
                )
            elif bl_idname == "ShaderNodeDisplacement":
                node = _Node(
                    "DISPLACEMENT",
                    inputs=[_Socket("Height")],
                    outputs=[_Socket("Displacement")],
                )
            else:
                raise AssertionError(bl_idname)
            self.append(node)
            return node

    class _Links(list):
        def new(self, from_socket, to_socket):
            from_node = next(n for n in nodes if from_socket in n.outputs.values())
            to_node = next(n for n in nodes if to_socket in n.inputs.values())
            self.append(_Link(from_node, from_socket, to_node, to_socket))

    nodes = _Nodes()
    links = _Links()
    tree = types.SimpleNamespace(nodes=nodes, links=links)
    material = types.SimpleNamespace(name="mat", use_nodes=False, node_tree=tree)

    class _Image:
        def __init__(self, filepath):
            self.filepath = filepath
            self.colorspace_settings = types.SimpleNamespace(name="sRGB")

    fake_bpy = types.SimpleNamespace(
        data=types.SimpleNamespace(
            materials=types.SimpleNamespace(
                get=lambda name: None,
                new=lambda name: material,
            ),
            images=types.SimpleNamespace(load=lambda path, check_existing=True: _Image(path)),
        )
    )
    definition = MaterialDef(
        name="mat",
        textures={"emission": "emit.png", "displacement": "disp.exr"},
    )
    built, notes = blender_materials._apply_material_def(fake_bpy, "mat", definition)
    assert built is material and not notes
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    assert bsdf.inputs["Emission Strength"].default_value == 1.0

    fake_bpy.data.materials = [material]
    captured = blender_materials.read_scene_materials(fake_bpy)
    assert captured[0][1].textures["emission"] == "emit.png"
    assert captured[0][1].textures["displacement"] == "disp.exr"
    assert captured[0][1].colorspaces["displacement"] == "raw"

    # Weights read in vertex-group order, rectangular.
    g0 = types.SimpleNamespace(index=0, name="hip")
    g1 = types.SimpleNamespace(index=1, name="spine")
    v0 = types.SimpleNamespace(
        groups=[
            types.SimpleNamespace(group=1, weight=0.7),
            types.SimpleNamespace(group=0, weight=0.3),
        ]
    )
    mesh = types.SimpleNamespace(
        vertex_groups=[g0, g1],
        data=types.SimpleNamespace(vertices=[v0]),
    )
    w = blender_geometry.read_mesh_weights(mesh)
    assert w == {"joints": ["hip", "spine"], "indices": [0, 1], "weights": [0.3, 0.7], "influences": 2}


def test_houdini_decode_and_material_fixes() -> None:
    assert "geo.createPolygon()" in houdini._DECODE_CODE_CACHE
    assert "addVertex(" in houdini._DECODE_CODE_CACHE
    assert "_UNITS" not in houdini._DECODE_CODE

    class _Parm:
        def __init__(self, value=0.0):
            self.value = value

        def set(self, value):
            self.value = value

        def eval(self):
            return self.value

    class _Node:
        def __init__(self, type_name, name, parent):
            self._type = type_name
            self._name = name
            self._parent = parent
            self.parms = {}
            self.named_inputs = {}
            self._connections = []

        def type(self):
            return types.SimpleNamespace(name=lambda: self._type)

        def name(self):
            return self._name

        def parent(self):
            return self._parent

        def parm(self, name):
            if name not in self.parms:
                self.parms[name] = _Parm()
            return self.parms[name]

        def setNamedInput(self, input_name, src, output_name):
            self.named_inputs[input_name] = src
            self._connections.append(
                types.SimpleNamespace(
                    inputNode=lambda s=src: s,
                    inputName=lambda o=output_name: o,
                    outputName=lambda i=input_name: i,
                )
            )

        def inputConnections(self):
            return list(self._connections)

    class _MatNet:
        def __init__(self):
            self._children = {}

        def node(self, name):
            return self._children.get(name)

        def children(self):
            return list(self._children.values())

        def createNode(self, type_name, name):
            node = _Node(type_name, name, self)
            self._children[name] = node
            return node

    matnet = _MatNet()
    fake_hou = types.SimpleNamespace(node=lambda path: matnet if path == "/mat" else None)

    definition = MaterialDef(
        name="hero",
        shader="openpbr",
        textures={
            "color": "color.png",
            "roughness": "rough.png",
            "emission": "emit.png",
        },
    )
    node, notes = houdini_materials._apply_material_def(
        fake_hou, "hero", definition, profile=houdini.OPENPBR
    )
    assert not notes, notes
    assert len({n.name() for n in node.named_inputs.values()}) == 3
    assert node.named_inputs["base_color"].parm("file").eval() == "color.png"
    assert node.named_inputs["specular_roughness"].parm("file").eval() == "rough.png"
    assert node.named_inputs["emission_color"].parm("file").eval() == "emit.png"
    assert node.parm("emission_luminance").eval() == 1.0

    # Principled bump texture enables baseBumpAndNormal_enable.
    p_def = MaterialDef(name="wall", textures={"bump": "bump.png"})
    p_node, p_notes = houdini_materials._apply_material_def(
        fake_hou, "wall", p_def, profile=houdini.PRINCIPLED
    )
    assert not p_notes, p_notes
    assert p_node.parm("baseBumpAndNormal_enable").eval() == 1

    # read_scene_materials finds MaterialX texture via outputName().
    mx_def = MaterialDef(name="mx", shader="materialx", textures={"color": "mx_col.png"})
    houdini_materials._apply_material_def(fake_hou, "mx", mx_def, profile=houdini.MATERIALX)
    captured = dict(houdini_materials.read_scene_materials(fake_hou))
    assert captured["mx"].textures["color"] == "mx_col.png"


def test_max_normal_bump_and_openpbr_emission() -> None:
    if not _has_host("max"):
        return
    from kur1ous.dcc.max import materials as max_materials
    class _Bitmap:
        def __init__(self, filename):
            self.filename = filename

    class _NormalBump:
        def __init__(self, normal_map=None):
            self.normal_map = normal_map

    class _OpenPBR:
        def __init__(self):
            self.name = ""
            self.emission_weight = 0.0
            self.emission_luminance = 0.0
            self.emission_color_map = None
            self.emission_color_map_on = False

    class _FakeRt:
        Normal_Bump = _NormalBump
        MultiMaterial = type("MultiMaterial", (), {})
        OpenPBR_Material = _OpenPBR

        def classOf(self, obj):
            return type(obj)

        def OpenPBR(self):
            return _OpenPBR()

        def Bitmaptexture(self, filename="", gamma=2.2):
            return _Bitmap(filename)

    rt = _FakeRt()
    nb = _NormalBump(_Bitmap("n.png"))
    assert max_materials._map_filename(nb) == "n.png"

    mat_normal = types.SimpleNamespace(name="norm_mat", bump_map=nb)
    mat_bump = types.SimpleNamespace(name="bump_mat", bump_map=_Bitmap("b.png"))
    rt.sceneMaterials = [mat_normal, mat_bump]
    captured = dict(max_materials.read_scene_materials(rt))
    assert captured["norm_mat"].textures == {"normal": "n.png"}
    assert captured["norm_mat"].colorspaces == {"normal": "raw"}
    assert captured["bump_mat"].textures == {"bump": "b.png"}
    assert captured["bump_mat"].colorspaces == {"bump": "raw"}

    built, notes = max_materials._apply_material_def(
        rt, "emit_slot", MaterialDef(shader="openpbr", textures={"emission": "e.png"})
    )
    assert built is not None and not notes, notes
    assert built.emission_weight == 1.0
    assert built.emission_luminance == 1.0


def test_shared_host_base_layer() -> None:
    cfg = HostConfig(name="demo", up_axis="Z", units="cm", row_vector=True, default_metres_per_unit=0.01)
    assert (cfg.name, cfg.up_axis, cfg.default_metres_per_unit) == ("demo", "Z", 0.01)

    profile = ShaderProfile(type_name="demo_shader", channels={"color": ("r", "g", "b")})
    assert profile.type_name == "demo_shader"

    empty = SkinWeights.empty(["hip"])
    assert empty.to_dict() == {"joints": ["hip"], "indices": [], "weights": [], "influences": 1}
    assert SkinWeights.from_dict(empty.to_dict()) == empty

    assert group_ranges([]) == []
    assert group_ranges([5]) == [(5, 5)]
    assert group_ranges([0, 2, 1, 5, 7, 8]) == [(0, 2), (5, 5), (7, 8)]
    if _has_host("maya"):
        from kur1ous.dcc import maya

        assert maya._face_components("pCubeShape1", [0, 2, 1, 5, 7, 8]) == [
            "pCubeShape1.f[0:2]",
            "pCubeShape1.f[5]",
            "pCubeShape1.f[7:8]",
        ]
    assert houdini._prim_group([0, 2, 1, 5, 7, 8]) == "0-2 5 7-8"

    assert is_raw_colorspace("Non-Color") is True
    assert is_raw_colorspace("sRGB") is False
    assert normalize_colorspace("linear") == "raw"
    assert normalize_colorspace("sRGB") == "srgb"

    try:
        require_host_module("kur1ous_nonexistent_dcc_mod", "DemoDCC")
    except RuntimeError as exc:
        assert "DemoDCC" in str(exc)
    else:
        raise AssertionError("expected RuntimeError for missing host module")

    facade_names = (
        "import_layout",
        "plan_look_for_layout",
        "import_camera",
        "export_camera",
        "import_light",
        "export_light",
        "import_mtlx",
        "export_mtlx",
        "export_look",
        "import_rig",
        "export_rig",
        "export_combo",
        "export_cache",
        "export_library",
    )
    for host_name in _available_hosts():
        mod = importlib.import_module(f"kur1ous.dcc.{host_name}")
        assert isinstance(mod._PLUGIN, BaseHostController), host_name
        geo_cls = next(
            v for k, v in vars(mod).items() if k.endswith("GeometryAdapter")
        )
        mat_cls = next(
            v for k, v in vars(mod).items() if k.endswith("MaterialAdapter")
        )
        assert issubclass(geo_cls, BaseGeometryAdapter), host_name
        assert issubclass(mat_cls, BaseMaterialAdapter), host_name
        for fn_name in facade_names:
            fn = getattr(mod, fn_name)
            assert callable(fn) and fn.__module__ == mod.__name__, (host_name, fn_name, fn.__module__)


def main() -> None:
    tests = [
        test_package_exports_match_all,
        test_reference_load_member_supports_texture,
        test_openpbr_textured_emission_luminance,
        test_per_host_package_layout,
        test_shared_uv_weld_and_transpose,
        test_maya_openpbr_texture_attrs_and_emission_luminance,
        test_maya_iter_skeletons_dedupes_and_queries_once,
        test_blender_emission_tex_displacement_and_weights,
        test_houdini_decode_and_material_fixes,
        test_max_normal_bump_and_openpbr_emission,
        test_shared_host_base_layer,
    ]
    for test in tests:
        test()
    print(f"dcc host fixes: {len(tests)} checks passed")


if __name__ == "__main__":
    main()
