import os, sys

SRC = r"D:\kur1ous\python"

# Remove SRC wherever it sits (even at the end), then put it first.
sys.path[:] = [
    p for p in sys.path
    if os.path.normcase(os.path.abspath(p)) != os.path.normcase(SRC)
]
sys.path.insert(0, SRC)

# Drop any kur1ous already resolved from the stale location.
for name in [n for n in sys.modules if n == "kur1ous" or n.startswith("kur1ous.")]:
    del sys.modules[name]

import kur1ous
from kur1ous import _ensure_native

assert kur1ous.__file__.lower().startswith(SRC.lower()), kur1ous.__file__
assert hasattr(_ensure_native(), "decode_geometry_uv"), "stale _native.pyd — rebuild"
print("OK:", kur1ous.__file__)

import bpy
from kur1ous.dcc.blender import export_model, import_model

obj = bpy.context.active_object or bpy.context.view_layer.objects.active
assert obj is not None and obj.type == "MESH", f"no mesh active: {obj!r}"


path = r"D:\kur1ous\tmp\hero_blender_uv.krsm"   # one path for both calls
export_model(obj, path)
obj2 = import_model(path)
print("uv layers after import:", [l.name for l in obj2.data.uv_layers])