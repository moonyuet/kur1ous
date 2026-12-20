"""Stress test: walk read_animation\'s steps, printing before each.

Run: python tools/probe.py blender tools/probes/blender_read_animation.py   (read ALL of it)

read_animation segfaulted twice, and a segfault prints no traceback - so the only way to find where
is to print before every step and see which line never prints. This is also the test the animation
suite would run: import the fixture, key a bone canonically, read the channels back, and check that
what comes out is canonical rather than a pose bone\'s rest-relative location.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import bpy

from kur1ous.rig import Joint
from kur1ous.dcc import blender as module

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
FAILURES = []


def step(label):
    print(f"STEP {label}", flush=True)


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


bpy.ops.wm.read_factory_settings(use_empty=True)
plugin = module._PLUGIN

step("import_rig")
created = plugin.import_rig(FIXTURE)
print(f"  created {sorted(created)} (edit bones)", flush=True)

step("iter_skeletons with edit bones as the selection")
armatures = plugin.iter_skeletons(list(created.values()))
check("edit bones resolve to one armature", len(armatures) == 1, f"{len(armatures)}")

step("animation_targets")
targets = plugin.animation_targets(list(created.values()))
check("every joint has a handle", sorted(targets) == ["arm_l", "hip", "spine"], f"{sorted(targets)}")

step("key the hip at three frames through set_local_transform")
hip = targets.get("hip")
if hip is None:
    print("PROBE-FAILED: no hip handle", flush=True)
    sys.exit(1)
# The flow's order: the timeline moves first, then the pose, then the key. Without the first step a
# host that animates re-evaluates and overwrites the pose, which is why every height came back zero.
for frame, height in ((1.0, 0.0), (5.0, 0.5), (10.0, 1.0)):
    canonical = [1, 0, 0, 0, 0, 1, 0, height, 0, 0, 1, 0, 0, 0, 0, 1]
    plugin.set_frame(frame)
    plugin.set_local_transform(hip, plugin.rig_scene_transform(Joint("hip", transform=canonical)), None)
    plugin.key_transform(hip, frame)
check("keys were written", len(bpy.data.actions) >= 1, f"{len(bpy.data.actions)} actions")

step("read_animation")
fps, channels = plugin.read_animation(list(created.values()))
print(f"  fps {fps} | channels {len(channels)}", flush=True)
hip_channels = sorted(name for (target, name) in channels if target == "hip")
check("the hip's channels came back", len(hip_channels) >= 9, f"{len(hip_channels)}: {hip_channels[:4]}")

step("the values must be canonical metres, at the frames that were keyed")
keys = channels.get(("hip", "translations.y")) or []
by_time = {round(time, 4): round(value, 4) for time, value in keys}
print(f"  baked {len(keys)} keys for 3 authored", flush=True)
check("the track was baked, not re-keyed at the authored times", len(keys) > 3, f"{len(keys)} keys")
for frame, height in ((1.0, 0.0), (5.0, 0.5), (10.0, 1.0)):
    got = by_time.get(round(frame / fps, 4))
    check(f"frame {frame:g} reads {height} canonical metres", got == height, f"{got}")

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
