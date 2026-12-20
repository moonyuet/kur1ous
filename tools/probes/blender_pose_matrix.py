"""What does Blender's armature-space spine matrix become after the pose?

Run: python tools/probe.py blender tools/probes/blender_pose_matrix.py   (read ALL of it)

Maya and Max agree on the deformed corner (1e-16), and both read the posed spine's canonical local
translation as (0.1631, 0, 0.0761). Blender's read_skeleton still reports the rest (0.18, 0, 0), so the
diagnostic is blind to the pose. This prints the matrices Blender actually holds and the ones the
canonical pose implies, so the difference is visible instead of inferred.
"""
import math
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import bpy
from mathutils import Matrix

from kur1ous.rig import Joint, Rig
from kur1ous.dcc import blender as module

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
_ANGLE = math.radians(25.0)
ROTATION = [
    math.cos(_ANGLE), 0.0, -math.sin(_ANGLE), 0.0,
    0.0, 1.0, 0.0, 0.0,
    math.sin(_ANGLE), 0.0, math.cos(_ANGLE), 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def show(label, rows):
    print(f"MATRIX {label}: {[round(float(v), 5) for v in rows]}")


def flat(matrix):
    return [float(matrix[r][c]) for r in range(4) for c in range(4)]


def pose_local(rest):
    from kur1ous.dcc._layout import _matmul_4x4

    return _matmul_4x4(ROTATION, list(rest))


bpy.ops.wm.read_factory_settings(use_empty=True)
plugin = module._PLUGIN
plugin.import_rig(FIXTURE)
armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
bpy.context.view_layer.objects.active = armature
if armature.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")

print(f"ARM matrix_world: {flat(armature.matrix_world)}")
print(f"ARM hip rest matrix_local: {flat(armature.data.bones['hip'].matrix_local)}")
print(f"ARM spine rest matrix_local: {flat(armature.data.bones['spine'].matrix_local)}")

joint = Rig.load(FIXTURE).joint("spine")
posed = Joint(name=joint.name, parent=joint.parent, transform=pose_local(joint.transform))
local = plugin.rig_scene_transform(posed)
show("scene local handed to the pose (canonical->Blender)", local)

hip = armature.pose.bones["hip"]
spine = armature.pose.bones["spine"]
show("hip pose matrix BEFORE (armature space)", flat(hip.matrix))
spine.matrix = module.posed_armature_matrix(hip.matrix, local)
bpy.context.view_layer.update()
show("hip pose matrix AFTER", flat(hip.matrix))
show("spine pose matrix AFTER (armature space)", flat(spine.matrix))
show("expected spine = hip @ scene local", flat(hip.matrix @ Matrix([local[0:4], local[4:8], local[8:12], local[12:16]])))

read = plugin.read_skeleton([armature], name="spine").joint("spine")
print(f"READ spine canonical local: {[round(read.transform[i], 5) for i in (3, 7, 11)]}")
print(f"READ spine canonical rows: {[round(v, 5) for v in read.transform]}")
print("EXPECT spine canonical local translation: [0.16307, 0.0, 0.07613]")
print("PROBE-OK")
