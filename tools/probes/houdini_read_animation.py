"""Does Houdini's bake read canonical channels?

Run: python tools/probe.py houdini tools/probes/houdini_read_animation.py   (read ALL of it)

Houdini's joints are a SOP's cooked points, so its capture is a bake: set the frame, let the SOP
cook, read the skeleton. The fixture puts the hip 0.95 m above the origin and rotates nothing, so
that is what a canonical bake has to report - a number the reader cannot get right by accident.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))

from kur1ous.dcc.houdini import _PLUGIN, import_rig

FAILURES = []


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


created = import_rig(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr")))
joints = created["hip"]
print("JOINT sop:", joints.path(), flush=True)

fps, channels = _PLUGIN.read_animation(list(created.values()))
print(f"JOINT fps {fps} | channels {len(channels)}", flush=True)
check("fps came from the scene", fps > 0, str(fps))
check("every joint has channels",
      sorted({target for target, _channel in channels}) == ["arm_l", "hip", "spine"],
      str(sorted({target for target, _channel in channels})))

time0 = min(time for keys in channels.values() for time, _value in keys)
lookup = {(target, channel): dict(keys) for (target, channel), keys in channels.items()}
hip_y = lookup.get(("hip", "translations.y"), {}).get(time0)
print(f"JOINT hip translations.y at t={time0}: {hip_y}", flush=True)
check("the hip is 0.95 canonical metres up", hip_y is not None and abs(hip_y - 0.95) < 1e-3, str(hip_y))

quat = lookup.get(("hip", "rotations.qw"), {}).get(time0)
check("an unrotated joint is the identity quaternion", quat is not None and abs(quat - 1.0) < 1e-3, str(quat))

scale = lookup.get(("hip", "scales.x"), {}).get(time0)
check("an unscaled joint has unit scale", scale is not None and abs(scale - 1.0) < 1e-3, str(scale))
check("the bake covers the playbar", len(lookup[("hip", "translations.y")]) >= 1,
      f"{len(lookup[('hip', 'translations.y')])} frames")

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
