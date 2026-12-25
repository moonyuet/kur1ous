"""Pure-Python tests for recursive selection gathering and output planning.

These run without Maya, Blender, 3ds Max or Houdini: every gather function takes
its DCC module handle as an argument, so faithful fakes cover the recursion,
de-duplication and error paths, and the suites under ``tests/dcc/`` cover the
real applications.

Run with::

    python tests/test_recursive_export.py
"""

import importlib.util
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.dcc._export import (  # noqa: E402
    geometry_path_for,
    plan_output_paths,
    sanitize_name,
    write_pair,
)
from kur1ous.dcc import blender as blender_dcc  # noqa: E402
from kur1ous.dcc import houdini as houdini_dcc  # noqa: E402


def _has_host(name):
    return importlib.util.find_spec(f"kur1ous.dcc.{name}") is not None


# --------------------------------------------------------------------------
# output path planning
# --------------------------------------------------------------------------
def test_sanitize_name():
    assert sanitize_name("hero") == "hero"
    assert sanitize_name("pCube:Shape|v") == "pCube_Shape_v"
    assert sanitize_name("arm L/R") == "arm_L_R"
    assert sanitize_name("   ") == "mesh"
    assert sanitize_name("...") == "mesh"
    assert sanitize_name("café") == "caf"


def test_plan_output_paths():
    # One target keeps the caller's path verbatim, so existing callers are safe.
    assert plan_output_paths(r"D:\out\hero.krsm", ["hero"]) == [r"D:\out\hero.krsm"]
    assert plan_output_paths(r"D:\out\hero.krsm", []) == [r"D:\out\hero.krsm"]

    paths = plan_output_paths(r"D:\out\hero.krsm", ["arm_L", "arm_R"])
    assert paths == [r"D:\out\hero_arm_L.krsm", r"D:\out\hero_arm_R.krsm"]

    # Colliding sanitized names get a numeric suffix instead of overwriting.
    paths = plan_output_paths("hero.krsm", ["a b", "a/b", "a-b"])
    assert len(set(paths)) == 3
    assert paths[0].endswith("hero_a_b.krsm")
    assert paths[1].endswith("hero_a_b_2.krsm")

    # A path without an extension keeps its shape: the mesh name is inserted
    # where the extension would have been, exactly as the single-target case
    # writes the caller's path verbatim.
    paths = plan_output_paths("hero", ["a", "b"])
    assert paths == ["hero_a", "hero_b"]

    assert geometry_path_for(r"D:\out\hero.krsm") == r"D:\out\hero.krsgeo"
    assert geometry_path_for("hero") == "hero.krsgeo"


def test_write_pair():
    from kur1ous.model import Model

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "thing.krsm")
        model = Model("thing", ["slot"], bytes(range(32)), 3)
        geometry_path = write_pair(model, path, b"abc")

        assert os.path.exists(path)
        assert geometry_path == os.path.join(tmp, "thing.krsgeo")
        with open(geometry_path, "rb") as fh:
            assert fh.read() == b"abc"
        assert Model.load(path).name == "thing"


# --------------------------------------------------------------------------
# Maya
# --------------------------------------------------------------------------
class _FakeMayaCmds:
    """Just enough of maya.cmds for _collect_mesh_paths."""

    def __init__(self, types, descendants=None, members=None, intermediates=(),
                 canonical=None):
        self.types = dict(types)
        self.descendants = dict(descendants or {})
        self.members = dict(members or {})
        self.intermediates = set(intermediates)
        # Short name -> long DAG path, as cmds.ls(name, long=True) would answer.
        self.canonical = dict(canonical or {})
        self.ls_calls = 0

    def ls(self, *args, **kwargs):
        if kwargs.get("selection"):
            self.ls_calls += 1
            return ["|group1"]
        names = []
        for arg in args:
            if isinstance(arg, str):
                names.append(arg)
            else:
                names.extend(arg)
        out = []
        for name in names:
            node = self.canonical.get(name, name)
            if node in self.types and node not in out:
                out.append(node)
        return out

    def _resolve(self, name):
        """Short names resolve to long DAG paths, as Maya itself does."""
        return self.canonical.get(name, name)

    def objectType(self, name):
        node = self._resolve(name)
        if node not in self.types:
            raise RuntimeError(f"no such node: {name}")
        return self.types[node]

    def getAttr(self, attr):
        node = self._resolve(attr.rsplit(".", 1)[0])
        return node in self.intermediates

    def listRelatives(self, name, **kwargs):
        assert kwargs.get("allDescendents") is True
        assert kwargs.get("type") == "mesh"
        return self.descendants.get(self._resolve(name)) or None

    def sets(self, name, query=False):
        if name not in self.members:
            raise RuntimeError("not a set")
        return list(self.members[name])

    def editDisplayLayerMembers(self, name, query=False):
        return list(self.members.get(name, []))

    def editRenderLayerMembers(self, name, query=False):
        return list(self.members.get(name, []))


_MAYA_TYPES = {
    "|group1": "transform",
    "|group1|shapeA": "mesh",
    "|group1|shapeB": "mesh",
    "|group1|inner": "transform",
    "|group1|inner|shapeC": "mesh",
    "|group1|innerShape": "mesh",
    "|locator1": "transform",
    "|locator1|shapeD": "mesh",
    "|historyTr": "transform",
    "|historyTr|historyShape": "mesh",
    "|historyTr|realShape": "mesh",
    "|shapeOnly": "mesh",
    "mySet": "objectSet",
    "outerSet": "objectSet",
    "shortSet": "objectSet",
    "loopA": "objectSet",
    "loopB": "objectSet",
    "myLayer": "displayLayer",
    "myRenderLayer": "renderLayer",
    "emptyGroup": "transform",
    "aLocatorShape": "locator",
}

_MAYA_DESCENDANTS = {
    "|group1": [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ],
    "|locator1": ["|locator1|shapeD"],
    "|historyTr": ["|historyTr|historyShape", "|historyTr|realShape"],
    "|group1|inner": ["|group1|inner|shapeC"],
}

_MAYA_MEMBERS = {
    "mySet": ["|group1|shapeA", "|group1|shapeB"],
    "outerSet": ["mySet", "|locator1"],
    # Sets created by the UI or by shaders usually store short names.
    "shortSet": ["shapeB", "innerShape"],
    "loopA": ["loopB"],
    "loopB": ["loopA"],
    "myLayer": ["|group1"],
    "myRenderLayer": ["|group1|innerShape"],
}

# Short name -> long DAG path, as cmds.ls(name, long=True) resolves them.
_MAYA_CANONICAL = {
    "shapeA": "|group1|shapeA",
    "shapeB": "|group1|shapeB",
    "shapeC": "|group1|inner|shapeC",
    "innerShape": "|group1|innerShape",
    "shapeD": "|locator1|shapeD",
    "realShape": "|historyTr|realShape",
    "historyShape": "|historyTr|historyShape",
    "group1": "|group1",
    "locator1": "|locator1",
    "historyTr": "|historyTr",
    "shapeOnly": "|shapeOnly",
}


def _maya_cmds():
    return _FakeMayaCmds(
        _MAYA_TYPES,
        _MAYA_DESCENDANTS,
        _MAYA_MEMBERS,
        intermediates=["|historyTr|historyShape"],
        canonical=_MAYA_CANONICAL,
    )


def test_maya_recursive_collection():
    if not _has_host("maya"):
        return
    from kur1ous.dcc import maya as maya_dcc

    cmds = _maya_cmds()

    # A group transform: every mesh below it, in DAG order, intermediate shapes
    # dropped.
    assert maya_dcc._collect_mesh_paths(cmds, ["|group1"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ]

    # A locator transform.
    assert maya_dcc._collect_mesh_paths(cmds, ["|locator1"]) == ["|locator1|shapeD"]

    # A selected mesh shape resolves to itself.
    assert maya_dcc._collect_mesh_paths(cmds, ["|shapeOnly"]) == ["|shapeOnly"]

    # Component suffixes are stripped before the node is looked up.
    assert maya_dcc._collect_mesh_paths(cmds, ["|group1|shapeB.f[0:3]"]) == [
        "|group1|shapeB"
    ]

    # History shapes are never exported.
    assert maya_dcc._collect_mesh_paths(cmds, ["|historyTr"]) == ["|historyTr|realShape"]
    # Selecting only an intermediate shape has nothing to export.
    try:
        maya_dcc._collect_mesh_paths(cmds, ["|historyTr|historyShape"])
        raise AssertionError("an intermediate shape alone should raise")
    except ValueError as exc:
        assert "no meshes found" in str(exc)

    # Sets, sets of sets, display layers and render layers.
    assert maya_dcc._collect_mesh_paths(cmds, ["mySet"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
    ]
    assert maya_dcc._collect_mesh_paths(cmds, ["outerSet"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|locator1|shapeD",
    ]
    assert maya_dcc._collect_mesh_paths(cmds, ["myLayer"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ]
    assert maya_dcc._collect_mesh_paths(cmds, ["myRenderLayer"]) == ["|group1|innerShape"]

    # De-duplication across overlapping selections.
    assert maya_dcc._collect_mesh_paths(cmds, ["|group1", "|group1|shapeA", "mySet"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ]

    # A set that stores short names resolves them, and a shape already collected
    # through its group is not exported twice.
    assert maya_dcc._collect_mesh_paths(cmds, ["shortSet"]) == [
        "|group1|shapeB",
        "|group1|innerShape",
    ]
    assert maya_dcc._collect_mesh_paths(cmds, ["|group1", "shortSet"]) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ]

    # Sets that contain each other must not loop forever.
    try:
        maya_dcc._collect_mesh_paths(cmds, ["loopA"])
        raise AssertionError("a cyclic set should not resolve to any mesh")
    except ValueError as exc:
        assert "no meshes found" in str(exc)

    # Clear failures.
    try:
        maya_dcc._collect_mesh_paths(cmds, [])
        raise AssertionError("empty selection should raise")
    except ValueError as exc:
        assert "select a mesh, group, locator or set first" in str(exc)

    try:
        maya_dcc._collect_mesh_paths(cmds, ["emptyGroup"])
        raise AssertionError("a mesh-less group should raise")
    except ValueError as exc:
        assert "no meshes found" in str(exc)
        assert "'emptyGroup' (transform)" in str(exc)

    try:
        maya_dcc._collect_mesh_paths(cmds, ["aLocatorShape"])
        raise AssertionError("a bare locator shape should raise")
    except ValueError as exc:
        assert "no meshes found" in str(exc)

    # No explicit selection falls back to cmds.ls.
    cmds = _maya_cmds()
    assert maya_dcc._collect_mesh_paths(cmds) == [
        "|group1|shapeA",
        "|group1|shapeB",
        "|group1|inner|shapeC",
        "|group1|innerShape",
    ]
    assert cmds.ls_calls == 1


def test_maya_uv_weld():
    if not _has_host("maya"):
        return
    from kur1ous.dcc import maya as maya_dcc

    # Two quads sharing an edge, agreeing on the shared UVs: the shared mesh
    # vertices must end up on shared UV indices.
    indices = [0, 1, 2, 3, 1, 5, 4, 2]
    #                face A (v0 v1 v2 v3)   face B (v1 v5 v4 v2)
    corner_uvs = [0, 0, 1, 0, 1, 1, 0, 1, 1, 0, 2, 0, 2, 1, 1, 1]
    u_values, v_values, uv_indices = maya_dcc._weld_uv_corners(indices, corner_uvs)

    assert uv_indices[1] == uv_indices[4]  # vertex 1 shares one UV point
    assert uv_indices[2] == uv_indices[7]  # vertex 2 shares one UV point
    assert len(u_values) == 6  # 8 corners welded down to 6 UV points
    assert len(v_values) == 6
    assert uv_indices[uv_indices.index(1)] == 1
    assert (u_values[1], v_values[1]) == (1, 0)

    # A genuine seam — same vertex, different UV — must stay split.
    seam_uvs = [0, 0, 1, 0, 1, 1, 0, 1, 1.5, 0, 2.5, 0, 2.5, 1, 1.5, 1]
    u_values, v_values, uv_indices = maya_dcc._weld_uv_corners(indices, seam_uvs)
    assert uv_indices[1] != uv_indices[4]
    assert uv_indices[2] != uv_indices[7]
    assert len(u_values) == 8

    # Identical UVs on *different* vertices are not welded together.
    u_values, v_values, uv_indices = maya_dcc._weld_uv_corners(
        [0, 1], [0.5, 0.5, 0.5, 0.5]
    )
    assert uv_indices == [0, 1]

    # Sub-tolerance differences weld, larger ones do not.
    _, _, uv_indices = maya_dcc._weld_uv_corners([0, 0], [1.0, 1.0, 1.0 + 1e-9, 1.0])
    assert uv_indices[0] == uv_indices[1]
    _, _, uv_indices = maya_dcc._weld_uv_corners([0, 0], [1.0, 1.0, 1.001, 1.0])
    assert uv_indices[0] != uv_indices[1]

    # No UVs at all stays a no-op.
    assert maya_dcc._weld_uv_corners(indices, None) == (None, None, None)


# --------------------------------------------------------------------------
# Blender
# --------------------------------------------------------------------------
class _FakeBlenderObject:
    def __init__(self, name, type="MESH", children=(), instance_collection=None):
        self.name = name
        self.type = type
        self._children = list(children)
        self.instance_collection = instance_collection

    @property
    def children_recursive(self):
        out = []
        stack = list(self._children)
        while stack:
            child = stack.pop(0)
            out.append(child)
            stack.extend(child._children)
        return out


class _FakeCollection:
    def __init__(self, name="collection", objects=(), children=()):
        self.name = name
        self.objects = list(objects)
        self.children = list(children)


class _FakeBpy:
    class types:  # no Collection attribute: exercises the duck-typed path
        pass

    class context:
        selected_objects = []
        active_object = None


def _blender_bpy(selected=(), active=None):
    bpy = _FakeBpy
    bpy.context.selected_objects = list(selected)
    bpy.context.active_object = active
    return bpy


def test_blender_gather():
    mesh_a = _FakeBlenderObject("mesh_a")
    mesh_b = _FakeBlenderObject("mesh_b")
    parent = _FakeBlenderObject("grp_empty", type="EMPTY", children=[mesh_a, mesh_b])

    names = lambda objs: [obj.name for obj in objs]

    # A parent empty contributes its children.
    assert names(blender_dcc._gather_meshes(_blender_bpy(), parent)) == ["mesh_a", "mesh_b"]

    # Selection-based lookup.
    bpy = _blender_bpy(selected=[parent], active=parent)
    assert names(blender_dcc._gather_meshes(bpy, None)) == ["mesh_a", "mesh_b"]

    # Nested empties.
    deep = _FakeBlenderObject("deep", type="EMPTY", children=[_FakeBlenderObject("mesh_c")])
    inner = _FakeBlenderObject("inner", type="EMPTY", children=[deep])
    outer = _FakeBlenderObject("outer", type="EMPTY", children=[inner, mesh_a])
    assert names(blender_dcc._gather_meshes(_blender_bpy(), outer)) == ["mesh_a", "mesh_c"]

    # A mesh that parents another mesh contributes both, and is not lost.
    child_mesh = _FakeBlenderObject("child_mesh")
    mesh_parent = _FakeBlenderObject("mesh_parent", children=[child_mesh])
    assert names(blender_dcc._gather_meshes(_blender_bpy(), mesh_parent)) == [
        "mesh_parent",
        "child_mesh",
    ]

    # A collection, and a collection empty instancing it.
    coll_a = _FakeBlenderObject("coll_a")
    coll_b = _FakeBlenderObject("coll_b")
    child_coll = _FakeCollection("child_coll", [coll_b])
    collection = _FakeCollection("inst_coll", [coll_a], [child_coll])
    assert names(blender_dcc._gather_meshes(_blender_bpy(), collection)) == [
        "coll_a",
        "coll_b",
    ]

    empty = _FakeBlenderObject("coll_empty", type="EMPTY", instance_collection=collection)
    assert names(blender_dcc._gather_meshes(_blender_bpy(), empty)) == ["coll_a", "coll_b"]

    # A mesh reachable both as a child and through an instance collection is
    # only exported once.
    both = _FakeBlenderObject("both", children=[coll_a], instance_collection=collection)
    assert names(blender_dcc._gather_meshes(_blender_bpy(), both)) == ["both", "coll_a", "coll_b"]

    # Multi-object selection.
    bpy = _blender_bpy(selected=[parent, collection])
    assert names(blender_dcc._gather_meshes(bpy, None)) == [
        "mesh_a",
        "mesh_b",
        "coll_a",
        "coll_b",
    ]

    # Failures.
    try:
        blender_dcc._gather_meshes(_blender_bpy(), None)
        raise AssertionError("an empty selection should raise")
    except ValueError as exc:
        assert "select a mesh, empty or collection first" in str(exc)

    lonely = _FakeBlenderObject("lonely", type="EMPTY")
    try:
        blender_dcc._gather_meshes(_blender_bpy(), lonely)
        raise AssertionError("a mesh-less empty should raise")
    except ValueError as exc:
        assert "no meshes found" in str(exc)


# --------------------------------------------------------------------------
# 3ds Max
# --------------------------------------------------------------------------
_GEOMETRY = "GeometryClass"
_OTHER = "HelperClass"


class _FakeMaxNode:
    def __init__(self, name, super_class=_GEOMETRY, cls="Box", children=()):
        self.name = name
        self.super_class = super_class
        self.cls = cls
        self.children = list(children)


class _FakeRt:
    GeometryClass = _GEOMETRY
    Targetobject = "Targetobject"

    def __init__(self, nodes=None, selection=()):
        self.nodes = dict(nodes or {})
        self._selection = list(selection)

    def getNodeByName(self, name):
        return self.nodes.get(name)

    def getCurrentSelection(self):
        return list(self._selection)

    def superClassOf(self, node):
        return node.super_class

    def classOf(self, node):
        return node.cls


def _max_rt(selection=(), nodes=None):
    return _FakeRt(nodes, selection)


def test_max_recursive_collection():
    if not _has_host("max"):
        return
    from kur1ous.dcc import max as max_dcc

    names = lambda nodes: [node.name for node in nodes]

    box_a = _FakeMaxNode("box_a")
    box_b = _FakeMaxNode("box_b")
    dummy = _FakeMaxNode("dummy", _OTHER, "Dummy", [box_a, box_b])

    # A non-geometry parent contributes its geometry children.
    assert names(max_dcc._collect_geometry_nodes(_max_rt(nodes={"dummy": dummy}), "dummy")) == [
        "box_a",
        "box_b",
    ]

    # Nested parents and recursion order (depth-first).
    box_c = _FakeMaxNode("box_c")
    inner = _FakeMaxNode("inner", _OTHER, "Dummy", [box_c])
    dummy.children.append(inner)
    assert names(max_dcc._collect_geometry_nodes(_max_rt(nodes={"dummy": dummy}), "dummy")) == [
        "box_a",
        "box_b",
        "box_c",
    ]

    # A group head: members are children.
    member_a = _FakeMaxNode("member_a")
    member_b = _FakeMaxNode("member_b")
    group = _FakeMaxNode("group_head", _OTHER, "GroupHead", [member_a, member_b])
    assert names(
        max_dcc._collect_geometry_nodes(_max_rt(nodes={"group_head": group}), "group_head")
    ) == ["member_a", "member_b"]

    # A container: content nodes are children (Autodesk.Max SDK).
    content_a = _FakeMaxNode("content_a")
    container = _FakeMaxNode("container", "ContainerClass", "Container", [content_a])
    assert names(
        max_dcc._collect_geometry_nodes(_max_rt(nodes={"container": container}), "container")
    ) == ["content_a"]

    # Target objects are geometry-class but must never be exported.
    target = _FakeMaxNode("target", _GEOMETRY, "Targetobject")
    ok_box = _FakeMaxNode("ok_box")
    holder = _FakeMaxNode("holder", _OTHER, "Dummy", [target, ok_box])
    assert names(max_dcc._collect_geometry_nodes(_max_rt(nodes={"holder": holder}), "holder")) == [
        "ok_box"
    ]

    # A geometry node that parents other objects contributes its whole subtree.
    child_box = _FakeMaxNode("child_box")
    parent_box = _FakeMaxNode("parent_box", _GEOMETRY, "Box", [child_box])
    assert names(
        max_dcc._collect_geometry_nodes(_max_rt(nodes={"parent_box": parent_box}), "parent_box")
    ) == ["parent_box", "child_box"]

    # Overlapping selection entries are de-duplicated.
    rt = _max_rt(selection=[group, member_a])
    assert names(max_dcc._collect_geometry_nodes(rt)) == ["member_a", "member_b"]

    # Explicit node objects and names.
    rt = _max_rt(nodes={"dummy": dummy})
    assert names(max_dcc._collect_geometry_nodes(rt, dummy)) == ["box_a", "box_b", "box_c"]

    # Failures.
    try:
        max_dcc._collect_geometry_nodes(_max_rt())
        raise AssertionError("an empty selection should raise")
    except ValueError as exc:
        assert "select an object, group or container first" in str(exc)

    lonely = _FakeMaxNode("lonely", _OTHER, "Dummy")
    try:
        max_dcc._collect_geometry_nodes(_max_rt(nodes={"lonely": lonely}), "lonely")
        raise AssertionError("a geometry-less parent should raise")
    except ValueError as exc:
        assert "no meshes found" in str(exc)

    try:
        max_dcc._collect_geometry_nodes(_max_rt(nodes={}), "missing")
        raise AssertionError("a missing object should raise")
    except ValueError as exc:
        assert "object not found" in str(exc)


# --------------------------------------------------------------------------
# Houdini
# --------------------------------------------------------------------------
class _FakeGeometry:
    def __init__(self, points=0, prims=0):
        self._points = points
        self._prims = prims

    def points(self):
        return [None] * self._points

    def prims(self):
        return [None] * self._prims


class _FakeHou:
    class SopNode:
        pass

    def __init__(self, nodes=None, selection=()):
        self.nodes = dict(nodes or {})
        self._selection = list(selection)

    def selectedNodes(self):
        return list(self._selection)

    def node(self, path):
        return self.nodes.get(path)


class _FakeType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class _FakeSop(_FakeHou.SopNode):
    def __init__(self, name, path, parent=None, geometry=None, children=()):
        self._name = name
        self._path = path
        self._parent = parent
        self._geometry = geometry
        self._children = list(children)

    def name(self):
        return self._name

    def path(self):
        return self._path

    def type(self):
        return _FakeType("subnet" if self._children else "box")

    def parent(self):
        return self._parent

    def children(self):
        return list(self._children)

    def allSubChildren(self):
        out = []
        stack = list(self._children)
        while stack:
            child = stack.pop(0)
            out.append(child)
            stack.extend(child._children)
        return out

    def geometry(self):
        return self._geometry


class _FakeObjNode:
    """An /obj level node: no SopNode base class, but it has worldTransform."""

    def __init__(self, name, path, children=(), parent=None):
        self._name = name
        self._path = path
        self._children = list(children)
        self._parent = parent

    def name(self):
        return self._name

    def path(self):
        return self._path

    def type(self):
        return _FakeType("geo")

    def parent(self):
        return self._parent

    def children(self):
        return list(self._children)

    def allSubChildren(self):
        out = []
        stack = list(self._children)
        while stack:
            child = stack.pop(0)
            out.append(child)
            stack.extend(child._children)
        return out

    def worldTransform(self):
        return None


def test_houdini_gather():
    hou = _FakeHou()
    names = lambda triples: [sop.name() for sop, _obj, _geo in triples]

    # A geo object holding a box and a subnet with an inner box. The net is
    # walked for leaf SOPs; the subnet itself only proxies its display child.
    inner = _FakeSop("inner_box", "/obj/geo1/sub1/inner_box", geometry=_FakeGeometry(8, 6))
    subnet = _FakeSop("sub1", "/obj/geo1/sub1", geometry=_FakeGeometry(8, 6), children=[inner])
    inner._parent = subnet
    box = _FakeSop("box1", "/obj/geo1/box1", geometry=_FakeGeometry(8, 6))
    geo = _FakeObjNode("geo1", "/obj/geo1", children=[box, subnet])
    subnet._parent = geo
    box._parent = geo

    hou.nodes = {"/obj/geo1": geo}

    triples = houdini_dcc._collect_geometries(hou, [geo])
    assert names(triples) == ["box1", "inner_box"]
    assert all(obj is geo for _sop, obj, _geo in triples)

    # Selecting only the subnet exports the SOP inside it, not the subnet.
    assert names(houdini_dcc._collect_geometries(hou, [subnet])) == ["inner_box"]

    # A leaf SOP exports itself.
    assert names(houdini_dcc._collect_geometries(hou, [box])) == ["box1"]

    # A content-less SOP inside a walked network is skipped, so an empty null
    # does not become an empty model.
    empty = _FakeSop("null1", "/obj/geo1/null1", parent=geo, geometry=_FakeGeometry(0, 0))
    geo._children.append(empty)
    assert names(houdini_dcc._collect_geometries(hou, [geo])) == ["box1", "inner_box"]

    # The enclosing OBJ is found even from deep inside subnets.
    assert houdini_dcc._parent_object(inner) is geo
    assert houdini_dcc._parent_object(box) is geo

    # Node paths resolve like selections.
    hou.nodes["/obj/geo1/sub1"] = subnet
    assert names(houdini_dcc._collect_geometries(hou, "/obj/geo1/sub1")) == ["inner_box"]

    # Failures.
    try:
        houdini_dcc._collect_geometries(hou, [])
        raise AssertionError("an empty selection should raise")
    except ValueError as exc:
        assert "select a node with geometry first" in str(exc)

    hollow = _FakeSop("hollow", "/obj/geo1/hollow", geometry=_FakeGeometry(0, 0),
                      children=[_FakeSop("null1", "/obj/geo1/hollow/null1",
                                         geometry=_FakeGeometry(0, 0))])
    try:
        houdini_dcc._collect_geometries(hou, [hollow])
        raise AssertionError("a geometry-less subnet should raise")
    except ValueError as exc:
        assert "no geometry found" in str(exc)

    try:
        houdini_dcc._collect_geometries(hou, "/obj/missing")
        raise AssertionError("a missing node should raise")
    except ValueError as exc:
        assert "node not found" in str(exc)


if __name__ == "__main__":
    test_sanitize_name()
    test_plan_output_paths()
    test_write_pair()
    test_maya_recursive_collection()
    test_maya_uv_weld()
    test_blender_gather()
    test_max_recursive_collection()
    test_houdini_gather()
    print("recursive export unit tests: ok")
