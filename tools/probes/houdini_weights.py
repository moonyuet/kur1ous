"""Houdini skin capture: read `boneCapture`, write it back, and compare.

Run: python tools/probe.py houdini tools/probes/houdini_weights.py
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
from kur1ous.dcc.houdini import _PLUGIN, import_rig

created = import_rig(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr")))
joints = created["hip"]
container = joints.parent()
skeleton = container.createNode("kinefx::skeleton", "skel")
skeleton.setInput(0, joints)

box = container.createNode("box", "blob")
capture = container.createNode("kinefx::jointcaptureproximity", "capture")
capture.setInput(0, box)
capture.setInput(1, skeleton)

read = _PLUGIN.read_weights(capture, skeleton=skeleton)
print("PROBE joints:", read["joints"])
print("PROBE influences:", read["influences"], "| entries:", len(read["indices"]))
print("PROBE point 0 index/weight pairs:", list(zip(read["indices"][:read["influences"]],
                                                    read["weights"][:read["influences"]])))
assert read["joints"] == ["hip", "spine", "arm_l"], read["joints"]
assert read["influences"] == 2, read["influences"]
assert len(read["indices"]) == 8 * read["influences"], len(read["indices"])

# Out again: a new node carrying the same attribute, read back the same way.
written = _PLUGIN.write_weights(box, read, skeleton=skeleton)
again = _PLUGIN.read_weights(written, skeleton=skeleton)
print("PROBE round trip equal:", again["indices"] == read["indices"]
      and again["weights"] == read["weights"] and again["joints"] == read["joints"])
assert again["weights"] == read["weights"], "weights changed"
assert again["indices"] == read["indices"], "indices changed"

# And the skeleton's own points are what a deform expects: names on points, in order.
skel_geometry = skeleton.geometry()
print("PROBE skeleton attrs:", [a.name() for a in skel_geometry.pointAttribs()],
      "| names:", [p.attribValue("name") for p in skel_geometry.points()])
print("PROBE-OK")
