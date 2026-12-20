"""Applying a clip: does import_animation put the clip's keys on the joints?

Run: python tools/probe.py maya tools/probes/maya_import_animation.py
"""
import os, sys, tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds
from kur1ous.animation import Clip, Key, Track
from kur1ous.rig import IDENTITY, Joint, Rig
from kur1ous.dcc.maya import _PLUGIN

cmds.file(new=True, force=True)
rig = Rig(
    "walk",
    [
        Joint("hip", transform=list(IDENTITY)),
        Joint("spine", parent="hip", transform=list(IDENTITY)),
    ],
)
created = {}
for joint in rig.order():
    created[joint.name] = _PLUGIN.create_joint(joint, created.get(joint.parent))

# A clip that animates only the hip's height: 0 m, 0.5 m, 1 m across one second at 24 fps.
clip = Clip(
    "walk",
    [Track("hip", "translations.y", [Key(0.0, 0.0), Key(0.5, 0.5), Key(1.0, 1.0)])],
)
clip.fps, clip.start, clip.end = 24.0, 0.0, 1.0
path = os.path.join(tempfile.mkdtemp(), "walk.krsa")
clip.save(path)

applied = _PLUGIN.import_animation(path, selection=[created["hip"], created["spine"]])
print("PROBE applied clip:", applied.name, "at", applied.fps, "fps")

count = cmds.keyframe(created["hip"], query=True, attribute="translateY", keyframeCount=True)
values = cmds.keyframe(created["hip"], query=True, attribute="translateY", valueChange=True)
times = cmds.keyframe(created["hip"], query=True, attribute="translateY", timeChange=True)
print("PROBE hip translateY keys:", count, "at", [round(t, 1) for t in times or []])
print("PROBE hip translateY values:", [round(v, 2) for v in values or []])
assert count == 25, f"one key per frame of a 24 fps second, plus the first: found {count}"
assert times[0] == 0.0 and times[-1] == 24.0, (times[0], times[-1])
assert values[0] == 0.0 and abs(values[-1] - 100.0) < 1e-3, (values[0], values[-1])  # Maya is cm

# The joint the clip does not name must not be dragged to the origin by an unkeyed channel.
spine_keys = cmds.keyframe(created["spine"], query=True, keyframeCount=True)
print("PROBE spine keys:", spine_keys, "| spine translateY keys:",
      cmds.keyframe(created["spine"], query=True, attribute="translateY", keyframeCount=True))
# The clip names only the hip, so the spine must have no keys: a clip is a statement about specific
# targets, and keying what it does not name would write "this joint does not move" as animation.
unkeyed = cmds.keyframe(created["spine"], query=True, keyframeCount=True) or 0
print("PROBE spine keys (must be 0):", unkeyed)
assert unkeyed == 0, f"the clip names only hip, but spine got {unkeyed} keys"
print("PROBE-OK")
