
import sys
sys.path.insert(0, r"D:\kur1ous\python")
import maya.cmds as cmds
from kur1ous.dcc.maya import export_model, import_model

out = r"D:\kur1ous\tmp\testcube.krsm"

cmds.file(new=True, force=True)
cmds.polyCube(name="testCube", w=2, h=2, d=2)
cmds.select("testCube", replace=True)
models = export_model(out)
for model in models:
    print("exported:", model.name, model.geometry_size, "bytes")

cmds.file(new=True, force=True)
name = import_model(out)
print("imported:", name,
      "verts:", cmds.polyEvaluate(name, vertex=True),
      "faces:", cmds.polyEvaluate(name, face=True))

import sys

SRC = r"D:\kur1ous\python"
sys.path[:] = [p for p in sys.path if p.lower() != SRC.lower()]
sys.path.insert(0, SRC)
for name in [n for n in sys.modules if n.startswith("kur1ous")]:
    del sys.modules[name]          # must run BEFORE any kur1ous import

from maya import cmds
from maya.api import OpenMaya as api
from kur1ous.dcc.maya import export_model, import_model


def uv_pairs(node):
    """Face-vertex UVs in polygon-corner order."""
    shape = node
    if cmds.objectType(node) == "transform":
        shape = cmds.listRelatives(node, shapes=True, fullPath=True, type="mesh")[0]
    sel = api.MSelectionList()
    sel.add(shape)
    fn = api.MFnMesh(sel.getDagPath(0))
    u, v = fn.getUVs()
    _, ids = fn.getAssignedUVs()
    return [(u[i], v[i]) for i in ids]


path = r"D:\kur1ous\tmp\testcube_uv.krsm"

# --- export ---------------------------------------------------------------
cmds.file(new=True, force=True)
cmds.polyCube(name="testCube", w=2, h=2, d=2)
cmds.select("testCube", replace=True)

uv_sets = cmds.polyUVSet("testCube", query=True, allUVSets=True)
source_uvs = uv_pairs("testCube")        # capture before the scene is wiped
print("uv sets:", uv_sets, "| corners:", len(source_uvs))

models = export_model(path)
for model in models:
    print("exported:", model.name, model.geometry_size, "bytes")

# --- import ---------------------------------------------------------------
cmds.file(new=True, force=True)
name = import_model(path)

imported_uvs = uv_pairs(name)
print("imported:", name)
print("uv sets:", cmds.polyUVSet(name, query=True, allUVSets=True))
print("corners:", len(imported_uvs))

assert len(source_uvs) == len(imported_uvs), "corner count changed"
delta = max(
    abs(a - b)
    for pair_a, pair_b in zip(source_uvs, imported_uvs)
    for a, b in zip(pair_a, pair_b)
)
print("max uv delta:", delta)