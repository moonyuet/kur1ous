"""Does key_transform actually put keys on a joint?

Run: python tools/probe.py maya tools/probes/maya_key_transform.py

A primitive committed without being exercised is the failure this project keeps meeting - a thing
that compiles and is invisible. So this keys one joint at three frames and reads the keys back.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds
from kur1ous.rig import IDENTITY, Joint, Rig
from kur1ous.dcc.maya import _PLUGIN

cmds.file(new=True, force=True)
# Joint requires its transform: "hip" alone is not a joint, and the probe said so.
rig = Rig(
    "keys",
    [
        Joint("hip", transform=list(IDENTITY)),
        Joint("spine", parent="hip", transform=list(IDENTITY)),
    ],
)
created = {}
for joint in rig.order():
    created[joint.name] = _PLUGIN.create_joint(joint, created.get(joint.parent))

# Three poses, each positioned then keyed - which is what applying a clip does.
for frame, height in ((1.0, 0.0), (5.0, 0.5), (10.0, 1.0)):
    posed = Joint("hip", transform=[1, 0, 0, 0, 0, 1, 0, height, 0, 0, 1, 0, 0, 0, 0, 1])
    _PLUGIN.set_local_transform(created["hip"], _PLUGIN.rig_scene_transform(posed))
    _PLUGIN.key_transform(created["hip"], frame)

count = cmds.keyframe(created["hip"], query=True, attribute="translateY", keyframeCount=True)
values = cmds.keyframe(created["hip"], query=True, attribute="translateY", valueChange=True)
times = cmds.keyframe(created["hip"], query=True, attribute="translateY", timeChange=True)
print("PROBE keys on translateY:", count, "at", [round(t, 1) for t in times or []])
print("PROBE values:", [round(v, 3) for v in values or []])
assert count == 3, f"expected three keys, found {count}"
# Maya works in centimetres, so 0.5 m and 1.0 m are 50 and 100 - the rig's own conversion,
# not something key_transform does. The keys are what this probe is about.
assert [round(v, 3) for v in values] == [0.0, 50.0, 100.0], values
assert [round(t, 1) for t in times] == [1.0, 5.0, 10.0], times

# And the rotation channel group is keyed too, not just translation.
rotations = cmds.keyframe(created["hip"], query=True, attribute="rotate", keyframeCount=True)
print("PROBE keys on rotate:", rotations)
assert (rotations or 0) > 0, "rotate was not keyed"
print("PROBE-OK")
