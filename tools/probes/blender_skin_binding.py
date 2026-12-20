"""Does Blender's bind put each weight on the joint the payload names?

Run: python tools/probe.py blender tools/probes/blender_skin_binding.py   (read ALL of it)

The pose is right (probe blender_pose_matrix): the stored spine matrix equals hip @ scene-local. Rest
positions agree across hosts and the weights read back as written. So if the deformed corners still
differ, the remaining suspect is which vertex group each weight landed in - the read-back would pass
even if write and read were consistently wrong. Expected: even vertices weighted to hip alone, odd
vertices 0.1 hip / 0.6 spine / 0.3 arm_l.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import bpy

from kur1ous.dcc import blender as module

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
WEIGHTS = {
    "joints": ["hip", "spine", "arm_l"],
    "influences": 3,
    "indices": [0, 1, 2] * 8,
    "weights": [w for index in range(8) for w in ([1.0, 0.0, 0.0] if index % 2 else [0.1, 0.6, 0.3])],
}

bpy.ops.wm.read_factory_settings(use_empty=True)
plugin = module._PLUGIN
module.import_rig(FIXTURE)
bpy.ops.mesh.primitive_cube_add(size=2.0)
mesh = bpy.context.active_object
mesh.name = "blob"
plugin.write_weights(mesh, WEIGHTS)
armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
modifier.object = armature

print(f"GROUPS order in the mesh: {[group.name for group in mesh.vertex_groups]}")
for index in range(8):
    pairs = sorted(
        (mesh.vertex_groups[group.group].name, round(group.weight, 4))
        for group in mesh.data.vertices[index].groups
    )
    expected = (
        [("hip", 1.0)] if index % 2 == 0 else [("arm_l", 0.3), ("hip", 0.1), ("spine", 0.6)]
    )
    ok = pairs == expected
    print(f"VERTEX {index}: {pairs} expected {expected} {'ok' if ok else 'MISMATCH'}")

read = plugin.read_weights(mesh)
print(f"READ joints: {read.get('joints')}")
print(f"READ weights: {[round(v, 4) for v in read.get('weights', [])]}")
print("PROBE-OK")
