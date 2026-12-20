"""Does keying a Max pose produce a curve that varies?

Run: python tools/probe.py max tools/probes/max_key_transform.py   (read ALL of it)

This host cost the most to key: a PRS holds no keys itself, addNewKey on one creates nothing, and
assigning a value inside `animate on` is a no-op if the node already holds it - which collapsed every
key to the final pose until the flow started handing the matrix to key_transform instead of posing
first. So the check is the curve, not the key count: three poses must evaluate as three heights.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import pymxs

rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN
from kur1ous.rig import Joint

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
FAILURES = []


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


def height_at(frame):
    rt.execute("at time {} (global __kx = $.transform.row4.z)".format(frame))
    return round(float(rt.execute("__kx as float")), 4)


rt.execute("delete objects")
created = _PLUGIN.import_rig(FIXTURE)
hip = created["hip"]
rt.select(hip)

for frame, value in ((0, 0.0), (8, 0.1), (15, 0.2)):
    canonical = [1, 0, 0, 0, 0, 1, 0, value, 0, 0, 1, 0, 0, 0, 0, 1]
    scene = _PLUGIN.rig_scene_transform(Joint("hip", transform=canonical))
    _PLUGIN.set_frame(frame / 30.0)
    _PLUGIN.key_transform(hip, frame / 30.0, scene, None)

heights = [height_at(frame) for frame in (0, 8, 15)]
print(f"CHECK heights at frames 0/8/15: {heights}", flush=True)
check("the keyed curve varies", len(set(heights)) > 1, str(heights))
check("the curve holds the keyed heights", heights == [0.0, 0.1, 0.2], str(heights))
check("the keys are on the timeline", int(rt.execute("$.pos.controller.keys.count")) >= 3,
      str(rt.execute("$.pos.controller.keys.count")))
print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
