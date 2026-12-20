"""Max skin capture against three bones - the multi-bone case that raised before.

Run: python tools/probe.py max tools/probes/max_weights_live.py   (read ALL of it)
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import pymxs
rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN

# Bones with the call a Skin accepts, named after the fixture's joints.
made = []
for index, (name, travel) in enumerate((("hip", 0.95), ("spine", 0.18), ("arm_l", 0.42))):
    bone = rt.BoneSys.createBone(rt.Point3(index * 0.3, 0, 0),
                                 rt.Point3(index * 0.3, 0, travel), rt.Point3(1, 0, 0))
    bone.name = name
    made.append(bone)
print("PROBE bones made:", [str(b.name) for b in made])

box = rt.Box()
mesh = rt.convertToMesh(box)
mesh.name = "blob"
weights = {
    "joints": ["hip", "spine", "arm_l"],
    "influences": 3,
    "indices": [0, 1, 2] * 8,
    "weights": [0.5, 0.3, 0.2] * 8,
}
_PLUGIN.write_weights(mesh, weights)
print("PROBE bound:", rt.isKindOf(mesh.modifiers[0], rt.Skin) if mesh.modifiers.count else False)
print("PROBE sidecar:", [b for b in _PLUGIN.read_weights(mesh).get("joints", [])] if False else
      _PLUGIN.read_weights(mesh).get("joints"))
read = _PLUGIN.read_weights(mesh)
print("PROBE joints:", read["joints"], "| influences:", read["influences"])
print("PROBE vertex 1 pairs:", list(zip(read["indices"][:3], [round(v, 3) for v in read["weights"][:3]])))
print("PROBE round trip equal:", read["joints"] == weights["joints"]
      and read["indices"] == weights["indices"]
      and all(abs(a - b) < 1e-4 for a, b in zip(read["weights"], weights["weights"])))
print("PROBE-OK")
