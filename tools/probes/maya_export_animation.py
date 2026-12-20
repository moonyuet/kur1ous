"""Does export_animation write what was keyed?

Run: python tools/probe.py maya tools/probes/maya_export_animation.py
"""
import os, sys, tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds
from kur1ous.rig import IDENTITY, Joint, Rig
from kur1ous.dcc.maya import _PLUGIN

cmds.file(new=True, force=True)
cmds.currentUnit(time="film")  # 24 fps, so the conversion is checkable
rig = Rig("walk", [Joint("hip", transform=list(IDENTITY))])
hip = _PLUGIN.create_joint(rig.order()[0])

for frame, height in ((0.0, 0.0), (12.0, 0.5), (24.0, 1.0)):
    posed = Joint("hip", transform=[1, 0, 0, 0, 0, 1, 0, height, 0, 0, 1, 0, 0, 0, 0, 1])
    _PLUGIN.set_local_transform(hip, _PLUGIN.rig_scene_transform(posed))
    _PLUGIN.key_transform(hip, frame)

path = os.path.join(tempfile.mkdtemp(), "walk.krsa")
clip = _PLUGIN.export_animation(path, selection=[hip], name="walk")
print("PROBE clip:", clip.name, "| fps:", clip.fps, "| span:", clip.start, clip.end)
print("PROBE targets:", sorted(clip.targets()))
track = clip.track("hip", "translations.y")
print("PROBE translations.y keys:", [(round(k.time, 3), round(k.value, 2)) for k in track.keys])
assert clip.fps == 24.0, clip.fps
assert (clip.start, clip.end) == (0.0, 1.0), (clip.start, clip.end)
assert [round(k.time, 3) for k in track.keys] == [0.0, 0.5, 1.0], track.keys
# Canonical metres: the scene holds 50 and 100 centimetres, and the export converts back through
# the same conversion the apply side uses, so the clip is comparable with any other host's.
assert [round(k.value, 2) for k in track.keys] == [0.0, 0.5, 1.0], track.keys
assert clip.track("hip", "rotations.qw") is not None, "the rotation channels were not written"
reloaded = type(clip).load(path)
print("PROBE reloaded targets:", sorted(reloaded.targets()))
assert sorted(reloaded.targets()) == sorted(clip.targets())
print("PROBE-OK")
