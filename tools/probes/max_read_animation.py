"""Does Max's bake read canonical channels?

Run: python tools/probe.py max tools/probes/max_read_animation.py   (read ALL of it)

The fixture puts the hip 0.95 m above the origin, so a canonical bake must say 0.95 whatever Max's
own units are - the conversion read_skeleton already does.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))

from kur1ous.dcc.max import _PLUGIN
FAILURES = []


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


from kur1ous.rig import Rig

created = _PLUGIN.import_rig(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr")))
# A bake needs something keyed to bake over: the reader reports an empty read for an unkeyed scene,
# which is right, and the earlier version of this probe assumed a full-timeline bake instead.
from kur1ous.rig import Joint

rig = Rig.load(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr")))
hip_joint = rig.joint("hip")
# Two poses, because a key is written when the assigned value *differs*: one call at the rest pose
# creates nothing, the same no-op rule that made the apply path need keys_transform.
for frame, height in ((0, 0.0), (12, 0.1)):
    raised = [value for value in hip_joint.transform]
    raised[7] = raised[7] + height
    _PLUGIN.set_frame(frame / 30.0)
    _PLUGIN.key_transform(
        created["hip"], frame / 30.0, _PLUGIN.rig_scene_transform(Joint("hip", transform=raised)), None
    )
fps, channels = _PLUGIN.read_animation(list(created.values()))
print(f"MAX fps {fps} | channels {len(channels)}", flush=True)
check("fps came from the scene", fps > 0, str(fps))
targets = sorted({target for target, _c in channels})
check("every joint has channels", targets == ["arm_l", "hip", "spine"], str(targets))

time0 = min(time for keys in channels.values() for time, _v in keys)
lookup = {key: dict(keys) for key, keys in channels.items()}
hip_y = lookup.get(("hip", "translations.y"), {}).get(time0)
print(f"MAX hip translations.y at t={time0}: {hip_y}", flush=True)
check("the hip is 0.95 canonical metres up", hip_y is not None and abs(hip_y - 0.95) < 1e-3, str(hip_y))
quat = lookup.get(("hip", "rotations.qw"), {}).get(time0)
check("an unrotated joint is the identity quaternion", quat is not None and abs(quat - 1.0) < 1e-3, str(quat))
scale = lookup.get(("hip", "scales.x"), {}).get(time0)
check("an unscaled joint has unit scale", scale is not None and abs(scale - 1.0) < 1e-3, str(scale))

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
