"""Houdini geometry, SOP traversal, transform, HDA and KineFX SOP-generation helpers."""

from __future__ import annotations

import os
from array import array

from kur1ous.host import BaseGeometryAdapter, require_host_module
from kur1ous.layout import IDENTITY

from .dataclass import HDA_CACHE_TYPE, HDA_LIVE_TYPE, HoudiniMeshHandle, LINEAR_UNITS, UNIT_ALIASES

# Path to `python/` (4 levels above `python/kur1ous/dcc/houdini/geometry.py`).
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_ROOT_FS = _ROOT.replace("\\", "/")

# Directory holding `kur1ous_krsgeo.hda` (`python/kur1ous/dcc/`).
_HDA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _require_hou():
    return require_host_module("hou", "Houdini")


class HoudiniGeometryAdapter(BaseGeometryAdapter):
    """Houdini geometry adapter inheriting shared utilities."""

    def require_runtime(self):
        return _require_hou()

    def scene_unit_scale(self, runtime) -> float:
        return _scene_unit_scale(runtime)


_GEOMETRY = HoudiniGeometryAdapter()


def _scene_unit_scale(hou) -> float:
    """Meters per Houdini unit length in the current hip file (1.0 for metres)."""
    try:
        out, _ = hou.hscript("unitlength")
    except Exception:
        return 1.0

    tokens = str(out).replace(":", " ").split()
    for position, token in enumerate(tokens):
        try:
            value = float(token)
        except ValueError:
            continue
        unit = tokens[position + 1].strip().lower() if position + 1 < len(tokens) else "m"
        factor = LINEAR_UNITS.get(UNIT_ALIASES.get(unit, unit), 1.0)
        scale = value * factor
        return scale if scale > 0.0 else 1.0
    return 1.0


def _parent_object(node):
    """Return the OBJ node carrying ``node``'s world transform, if any."""
    current = node
    while current is not None:
        if hasattr(current, "worldTransform"):
            return current
        try:
            current = current.parent()
        except Exception:
            return None
    return None


def _node_geometry(hou, node):
    """Return ``node``'s geometry, or None when it has none / cannot cook."""
    if not isinstance(node, hou.SopNode):
        return None
    try:
        return node.geometry()
    except Exception:
        return None


def _has_content(geo) -> bool:
    """True when a geometry has at least one point or primitive."""
    try:
        return len(geo.points()) > 0 or len(geo.prims()) > 0
    except Exception:
        return False


def _is_container(node) -> bool:
    """True when a node only proxies the geometry of its children."""
    try:
        return len(node.children()) > 0
    except Exception:
        return False


def _collect_geometries(hou, selection=None):
    """Return ``HoudiniMeshHandle(sop_node, parent_obj, hou.Geometry)`` for each geometry found."""
    if selection is None:
        selected = hou.selectedNodes()
        if not selected:
            raise ValueError("select a node with geometry first (or pass node=...)")
        selection = list(selected)
    elif isinstance(selection, (list, tuple, set)):
        selection = list(selection)
    else:
        selection = [selection]

    resolved = []
    for entry in selection:
        if entry is None:
            continue
        if isinstance(entry, str):
            node = hou.node(entry)
            if node is None:
                raise ValueError(f"node not found: {entry!r}")
            resolved.append(node)
        else:
            resolved.append(entry)
    if not resolved:
        raise ValueError("select a node with geometry first (or pass node=...)")

    ordered = []
    seen = set()

    def add(node, direct=False):
        if node is None:
            return
        try:
            key = node.path()
        except Exception:
            key = id(node)
        if key in seen or _is_container(node):
            return
        geo = _node_geometry(hou, node)
        if geo is None or (not direct and not _has_content(geo)):
            return
        seen.add(key)
        ordered.append(HoudiniMeshHandle(node, _parent_object(node), geo))

    for entry in resolved:
        add(entry, direct=True)
        try:
            children = entry.allSubChildren()
        except Exception:
            children = []
        for child in children:
            add(child)

    if not ordered:
        described = ", ".join(
            f"{node.path()!r} ({node.type().name()})" for node in resolved[:5]
        )
        raise ValueError(f"no geometry found under the selection: {described}")
    return ordered


def _world_matrix(obj):
    """Flat, row-major 4x4 world matrix of the SOP's parent OBJ, column-vector form."""
    if obj is None:
        return list(IDENTITY)
    try:
        matrix = obj.worldTransform()
    except Exception:
        return list(IDENTITY)
    if matrix is None:
        return list(IDENTITY)
    return [matrix.at(j, i) for i in range(4) for j in range(4)]


def _extract_geometry(hou, geo):
    """Pull point positions, polygons and vertex UVs via the ``hou`` API."""
    verts = array("f")
    for point in geo.points():
        pos = point.position()
        verts.extend((pos[0], pos[1], pos[2]))

    offsets = array("i", [0])
    indices = array("i")
    uv_attrib = geo.findVertexAttrib("uv")
    corner_uvs = array("f") if uv_attrib is not None else None
    total = 0
    for prim in geo.prims():
        if not isinstance(prim, hou.Polygon):
            continue
        poly_verts = prim.vertices()
        if not poly_verts:
            continue
        total += len(poly_verts)
        offsets.append(total)
        for vertex in poly_verts:
            indices.append(vertex.point().number())
            if corner_uvs is not None:
                uv = vertex.attribValue(uv_attrib)
                corner_uvs.extend((uv[0], uv[1]))
    return verts, offsets, indices, corner_uvs


def _layout_parent_name(obj):
    """The OBJ that parents ``obj`` in layout terms, if any."""
    if obj is None:
        return None
    try:
        above = obj.input(0)
    except Exception:
        above = None
    if above is None:
        above = obj.parent()
    if above is None or above.path() == "/obj":
        return None
    return above.name()


def _obj_node(hou, node):
    """Resolve a SOP path or node to its ``/obj`` container node for layout placement."""
    current = hou.node(node) if isinstance(node, str) else node
    if current is None:
        return None
    while current.parent() is not None and current.parent().path() != "/obj":
        current = current.parent()
    return current


_DECODE_CODE = (
    "import sys\n"
    f"sys.path.insert(0, {_ROOT_FS!r})\n"
    "import hou\n"
    "from kur1ous import _ensure_native\n"
    "from kur1ous.dcc.houdini import _scene_unit_scale as _krs_unit_scale\n"
    "\n"
    "node = hou.pwd()\n"
    "asset = node.parent()\n"
    "geo = node.geometry()\n"
    "geo.clear()\n"
    "\n"
    "path = asset.parm('file').eval()\n"
    "scene_up = asset.parm('sceneup').eval()\n"
    "scale = _krs_unit_scale(hou)\n"
    "\n"
    "with open(path, 'rb') as fh:\n"
    "    data = fh.read()\n"
    "\n"
    "verts, offsets, indices, corner_uvs = _ensure_native().decode_geometry_uv(data, scene_up, scale)\n"
    "\n"
    "# create points and set their positions\n"
    "points = [geo.createPoint() for _ in range(len(verts) // 3)]\n"
    "for i, point in enumerate(points):\n"
    "    point.setPosition(hou.Vector3(verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]))\n"
    "uv_attrib = geo.addAttrib(hou.attribType.Vertex, 'uv', (0.0, 0.0, 0.0)) if corner_uvs is not None else None\n"
    "\n"
    "# create one polygon per face, adding vertices one by one (Houdini 22 safe)\n"
    "for i in range(len(offsets) - 1):\n"
    "    start, end = offsets[i], offsets[i + 1]\n"
    "    poly = geo.createPolygon()\n"
    "    for j in range(start, end):\n"
    "        vertex = poly.addVertex(points[indices[j]])\n"
    "        if uv_attrib is not None:\n"
    "            vertex.setAttribValue(uv_attrib, (corner_uvs[2 * j], corner_uvs[2 * j + 1], 0.0))\n"
)

# Houdini 22 silently creates 0-vertex polygons for `geo.createPolygon([points])`,
# so the cache decode asset shares the exact same safe addVertex loop.
_DECODE_CODE_CACHE = _DECODE_CODE


def _install_hda(hou, cache):
    """Return the locked ``kur1ous::krsgeo`` node type for the given variant."""
    node_type_name = HDA_CACHE_TYPE if cache else HDA_LIVE_TYPE
    hda_file = os.path.join(
        _HDA_DIR, "kur1ous_krsgeo_cache.hda" if cache else "kur1ous_krsgeo.hda"
    )
    code = _DECODE_CODE_CACHE if cache else _DECODE_CODE

    category = hou.sopNodeTypeCategory()
    node_type = category.nodeType(node_type_name)
    if node_type is not None:
        return node_type

    container = hou.node("/obj").createNode("geo", "kur1ous_hda_build")
    try:
        subnet = container.createNode("subnet", "kur1ous_krsgeo")

        decode = subnet.createNode("python", "decode")
        decode.parm("python").set(code)
        ptg = decode.parmTemplateGroup()

        p = ptg.find("python")
        if p:
            p.hide(True)
            ptg.replace("python", p)
            decode.setParmTemplateGroup(ptg)
        decode.setSoftLocked(True)
        decode.setDisplayFlag(False)
        decode.setRenderFlag(True)
        decode.hide(True)

        subnet.createDigitalAsset(
            name=node_type_name,
            hda_file_name=hda_file,
            description="Kur1ous .krsgeo geometry import",
        )
    except Exception:
        return None
    finally:
        container.destroy()

    definition = category.nodeType(node_type_name).definition()
    if definition is not None:
        try:
            parms = hou.ParmTemplateGroup()
            parms.addParmTemplate(hou.StringParmTemplate("file", "KRS Geometry", 1))
            parms.addParmTemplate(hou.StringParmTemplate("sceneup", "Up Axis", 1))
            definition.setParmTemplateGroup(parms)
            definition.save(hda_file, black_box=True)
        except Exception:
            pass

    return category.nodeType(node_type_name)


def _joint_sop_code(entries):
    """The Python SOP source that builds these joints as points."""
    lines = [
        "import hou",
        "g = hou.pwd().geometry()",
        'name = g.addAttrib(hou.attribType.Point, "name", "")',
        'parent = g.addAttrib(hou.attribType.Point, "parent", "")',
        'transform = g.addAttrib(hou.attribType.Point, "transform", (0.0,) * 16)',
    ]
    for entry in entries:
        values = ", ".join(repr(float(value)) for value in entry["transform"])
        lines.append("point = g.createPoint()")
        lines.append("point.setAttribValue(name, %r)" % entry["name"])
        lines.append("point.setAttribValue(parent, %r)" % entry["parent"])
        lines.append("point.setAttribValue(transform, (%s,))" % values)
    return "\n".join(lines) + "\n"


def _capture_sop_code(influences, payload):
    """The Python SOP source that puts ``boneCapture`` on its input geometry."""
    width = influences * 2
    joined = " ".join(repr(value) for value in payload)
    return "\n".join(
        [
            "import hou",
            "out = hou.pwd().geometry()",
            "source = hou.pwd().inputGeometry(0)",
            "out.clear()",
            "out.merge(source)",
            'attribute = out.addAttrib(hou.attribType.Point, "boneCapture", (0.0,) * %d)' % width,
            "values = [float(value) for value in %r.split()]" % joined,
            "for index, point in enumerate(out.points()):",
            "    start = index * %d" % width,
            "    chunk = values[start:start + %d]" % width,
            "    if len(chunk) < %d:" % width,
            "        chunk = chunk + [0.0] * (%d - len(chunk))" % width,
            "    point.setAttribValue(attribute, tuple(chunk))",
        ]
    ) + "\n"
