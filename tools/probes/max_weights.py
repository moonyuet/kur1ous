"""Max skin: does the mesh have to be evaluated before the bind, and an Editable Poly?

Run: python tools/probe.py max tools/probes/max_weights.py   (read ALL of it)

"Exceeded the vertex count" means the Skin has no vertices, so every vertex-indexed call fails.
One earlier run succeeded at exactly those calls, and its difference was touching the mesh before
binding. So: a control that binds straight away, one that forces evaluation first, and one that
binds an Editable Poly instead of an Editable Mesh.
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import pymxs
rt = pymxs.runtime


def attempt(label, thunk):
    try:
        value = thunk()
        print(f"PROBE {label}: ok -> {value!r}")
        return value
    except Exception as exc:
        print(f"PROBE {label}: {type(exc).__name__} {str(exc)[:100]}")
        return None


def bind(name, kind, force):
    box = rt.Box()
    mesh = rt.convertToMesh(box) if kind == "mesh" else rt.convertToPoly(box)
    mesh.name = name
    if force:
        # The hypothesis: the Skin captures the vertex count at bind time, so the mesh must have
        # been evaluated first. This is the one difference from the run where reads worked.
        attempt(f"{name} force verts", lambda: rt.getNumVerts(mesh))
        attempt(f"{name} redraw", lambda: rt.redrawViews())
    modifier = rt.Skin()
    rt.addModifier(mesh, modifier)
    live = mesh.modifiers[0]
    bone = rt.BoneSys.createBone(rt.Point3(0, 0, 0), rt.Point3(0, 0, 0.5), rt.Point3(1, 0, 0))
    bone.name = f"{name}_bone"
    attempt(f"{name} addBone", lambda: rt.skinOps.addBone(live, bone, 0))
    print(f"PROBE --- {name} ({kind}, force={force})")
    print("PROBE   bones:", attempt("  bones", lambda: rt.skinOps.getNumberBones(live)))
    print("PROBE   getNumVerts:", attempt("  verts", lambda: rt.getNumVerts(mesh)))
    print("PROBE   weightCount(v1):", attempt("  count", lambda: rt.skinOps.getVertexWeightCount(live, 1)))
    print("PROBE   weight(v1,b1):", attempt("  weight", lambda: rt.skinOps.getVertexWeight(live, 1, 1)))
    print("PROBE   getBoneName(1,True):", attempt("  name", lambda: rt.skinOps.getBoneName(live, 1, True)))
    print("PROBE   getBoneName(1,False):", attempt("  name2", lambda: rt.skinOps.getBoneName(live, 1, False)))
    return mesh, live


bind("control", "mesh", False)
mesh, live = bind("forced", "mesh", True)
bind("polypoly", "poly", False)

# The write forms now, in whichever scene got a usable vertex array.
print("PROBE --- write forms")
for label, thunk in (
    ("setVertexWeights(Array(1),Array(1.0))",
     lambda: rt.skinOps.setVertexWeights(live, 1, rt.Array(1), rt.Array(1.0))),
    ("replaceVertexWeights(Array(1),Array(1.0))",
     lambda: rt.skinOps.replaceVertexWeights(live, 1, rt.Array(1), rt.Array(1.0))),
    ("setVertexWeights(list,list)",
     lambda: rt.skinOps.setVertexWeights(live, 1, [1], [1.0])),
):
    print("PROBE  ", label, "->", attempt(label, thunk))
    print("PROBE    read back:", attempt("    read", lambda: rt.skinOps.getVertexWeight(live, 1, 1)))
print("PROBE-OK")
