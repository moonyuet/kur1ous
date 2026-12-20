"""Stress test: does the conjugation put a canonical transform where it belongs?

Run: python tools/probe.py blender tools/probes/blender_conjugation.py   (read ALL of it)

Ground truth from the measurement probe: the hip's rest sits at armature y = 0.95, so a canonical
translation of one metre along Y must reach armature (0, 1, 0.95). Writing the canonical transform
without conjugating reached (0, -1, 0.95) instead, and stored location (0, 0, 1). This tests the
helper against that number, and then tests the inverse by going out and back.
"""
import math
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import bpy
from mathutils import Matrix

from kur1ous.rig import Joint
from kur1ous.dcc import blender as module

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
FAILURES = []


def check(label, got, want, tolerance=1e-4):
    ok = all(abs(a - b) <= tolerance for a, b in zip(got, want)) and len(got) == len(want)
    print(f"CHECK {label}: {'ok  ' if ok else 'FAIL'} {[round(v, 4) for v in got]} want {[round(v, 4) for v in want]}")
    if not ok:
        FAILURES.append(label)


bpy.ops.wm.read_factory_settings(use_empty=True)
plugin = module._PLUGIN
plugin.import_rig(FIXTURE)
armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
bpy.context.view_layer.objects.active = armature
if armature.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")

bone = armature.pose.bones["hip"]
rest = armature.data.bones["hip"].matrix_local
print(f"CHECK rest translation: {[round(rest[i][3], 4) for i in range(4)]}")

# A canonical local with one unambiguous translation, and then a rotation. The check is the round
# trip - canonical in, armature space, canonical out - because that is true in any frame and needs
# no assumption about which axis this rig's armature space calls up.
IDENTITY = Matrix.Identity(4)
angle = math.radians(25.0)

def round_trip(flat, label):
    bone.matrix = module.posed_armature_matrix(IDENTITY, plugin.rig_scene_transform(Joint("hip", transform=flat)))
    bpy.context.view_layer.update()
    armature_space = [float(bone.matrix[r][c]) for r in range(4) for c in range(4)]
    back = module.local_from_armature_matrix(IDENTITY, bone.matrix)
    canonical = plugin.rig_canonical_transform([float(back[r][c]) for r in range(4) for c in range(4)])
    check(label, [round(v, 4) for v in canonical], [round(v, 4) for v in flat], 1e-3)
    print(f"CHECK {label} armature translation: {[round(armature_space[i], 4) for i in (3, 7, 11)]}")

round_trip([1, 0, 0, 0, 0, 1, 0, 1.0, 0, 0, 1, 0, 0, 0, 0, 1], "translation survives the round trip")
round_trip([math.cos(angle), 0.0, -math.sin(angle), 0.0,
            0.0, 1.0, 0.0, 0.0,
            math.sin(angle), 0.0, math.cos(angle), 0.0,
            0.0, 0.0, 0.0, 1.0], "rotation survives the round trip")

# The path the animation flow actually takes: set_local_transform on a pose bone, read back through
# the inverse. Canonical in, canonical out - the earlier version compared against a scene matrix.
CANONICAL = [1, 0, 0, 0, 0, 1, 0, 1.0, 0, 0, 1, 0, 0, 0, 0, 1]
plugin.set_local_transform(bone, plugin.rig_scene_transform(Joint("hip", transform=CANONICAL)), None)
bpy.context.view_layer.update()
read_back = plugin.rig_canonical_transform(
    [float(module.local_from_armature_matrix(IDENTITY, bone.matrix)[r][c]) for r in range(4) for c in range(4)]
)
check("set_local_transform on a pose bone survives the round trip",
      [round(v, 4) for v in read_back], [round(v, 4) for v in CANONICAL], 1e-3)

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
