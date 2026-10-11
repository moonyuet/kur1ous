"""What does Blender store when the apply path writes a canonical transform?

Run: python tools/probe.py blender tools/probes/blender_bone_space.py   (read ALL of it)

A pose bone's location is rest-relative, in the bone's own space, while a clip holds canonical
metres. Five variants of this were guessed at for the skin pose; this measures instead. It writes a
known canonical translation through the plugin's own set_local_transform and prints what lands in
`location`, in `matrix` (armature space) and in `matrix_local` (the rest), so the conversion can be
read off the numbers rather than argued about.
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import bpy

from kur1ous.rig import Joint, Rig
from kur1ous.dcc import blender as module
from kur1ous.dcc._layout import _matmul_4x4

FIXTURE = r"D:\kur1ous\tests\fixtures\hero_rig.krsr"


def show(label, values):
    print(f"BONE {label}: {[round(float(v), 5) for v in values]}")


bpy.ops.wm.read_factory_settings(use_empty=True)
plugin = module._PLUGIN
plugin.import_rig(FIXTURE)
armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
bpy.context.view_layer.objects.active = armature
if armature.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")

bone = armature.pose.bones["hip"]
rest = armature.data.bones["hip"].matrix_local
show("rest matrix_local row 3 (translation)", [rest[i][3] for i in range(4)])
show("rest matrix_local rows flattened", [rest[r][c] for r in range(4) for c in range(4)])

# A canonical local transform with a single unambiguous translation: one metre along canonical Y.
posed = Joint("hip", transform=[1, 0, 0, 0, 0, 1, 0, 1.0, 0, 0, 1, 0, 0, 0, 0, 1])
plugin.set_local_transform(bone, plugin.rig_scene_transform(posed))
bpy.context.view_layer.update()

show("pose bone.location after the write", list(bone.location))
show("pose bone.rotation_quaternion", list(bone.rotation_quaternion))
show("pose bone.matrix row 3 (armature space translation)", [bone.matrix[i][3] for i in range(4)])
show("pose bone.matrix_basis rows flattened",
     [bone.matrix_basis[r][c] for r in range(4) for c in range(4)])

# What armature-space position the canonical transform meant: canonical Y one metre.
print("BONE canonical Y of one metre should appear as armature-space y = 1.0 if no bone rotation")
print("BONE bone-space is what location holds, so the rest's own rotation is the difference")
print("BONE-OK")
