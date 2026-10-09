import sys
sys.path.insert(0, r"D:\kur1ous\python")   # if not installed into 3ds Max's site-packages

import importlib
import kur1ous.dcc.max as _max
importlib.reload(_max)   # 3ds Max caches modules across ExecuteFile; force fresh code

from pymxs import runtime as rt
from kur1ous.dcc.max import export_model, import_model

out = r"D:\kur1ous\tmp\testbox.krsm"
test = r"D:\kur1ous\tests\fixtures\hero_max_teapot.krsm"


def map_stats(node):
    """UV channel 1 of a scene node as a readable string."""
    try:
        if not bool(rt.meshop.getMapSupport(node, 1)):
            return "support=False (no UVs)"
        return "support=True verts=%d faces=%d" % (
            int(rt.meshop.getNumMapVerts(node, 1)),
            int(rt.meshop.getNumMapFaces(node, 1)),
        )
    except Exception as exc:  # pragma: no cover - only inside 3ds Max
        return f"<meshop unavailable: {exc}>"


rt.resetMaxFile(rt.name("noPrompt"))
box = rt.teapot(name="testBox", length=100, width=100, height=100)   # 100 inches

# Primitives ship without UVs, so add an explicit UVW Map modifier: it is what
# puts real TVerts/TVFaces on map channel 1, which export_model reads.
uvw = rt.UVWMap()
try:
    uvw.maptype = 4   # 4 = Box projection (6 is XYZ to UVW, 0 planar)
except Exception:
    pass                           # older releases: keep the default planar map

rt.addModifier(box, uvw)

# The UVs live on the modifier stack, so they are not on the base mesh — read
# them from the node, and separately confirm the snapshot the exporter walks.
print("source   :", map_stats(box))
snapshot = rt.snapshotAsMesh(box)
print("snapshot : TVerts=%d" % int(rt.getNumTVerts(snapshot)))
rt.delete(snapshot)

rt.select(box)
models = export_model(out)
for model in models:
    print("exported :", model.name, model.geometry_size, "bytes")

# Round-trip: pull the file we just wrote back in, stacking an Unwrap UVW
# modifier so the imported UVs are inspectable in the Edit UVWs window.
rt.resetMaxFile(rt.name("noPrompt"))
obj = import_model(out, uv_modifier="uvwmap")
print("re-import:", obj.name,
      "verts:", int(rt.getNumVerts(obj)),
      "faces:", int(rt.getNumFaces(obj)),
      "| uv:", map_stats(obj))
print("modifier :", rt.classOf(obj.modifiers[1]))


# The imported mesh lands exactly on top of the source (same name, same
# position), so refresh the viewport to make it visible.
rt.redrawViews()
rt.execute("max zoomext sel")