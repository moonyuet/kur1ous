"""Stress test: which Blender pose route produces Maya's numbers?

Run: blender -b --factory-startup --python tools/probes/blender_pose_routes.py

create_joint (the only bone placement that passes its tests) sets an *edit* bone's matrix to
`parent_matrix @ Matrix(flat rows)`, no transpose, where the parent's matrix is armature-space.
A *pose* bone's `matrix` is a different quantity again - bone-space, including the bone's own
orientation. So rather than reason further, this runs four routes against the same rig and prints
what each produces, next to Maya's emitted corners.
"""
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import bpy
from mathutils import Matrix

from kur1ous.rig import Joint, Rig
from kur1ous.dcc import blender as module
from kur1ous.dcc._layout import _matmul_4x4

FIXTURE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tests", "fixtures", "hero_rig.krsr"))
ANGLE = 0.4363323129985824  # 25 degrees
ROTATION = [
    __import__("math").cos(ANGLE), 0.0, -__import__("math").sin(ANGLE), 0.0,
    0.0, 1.0, 0.0, 0.0,
    __import__("math").sin(ANGLE), 0.0, __import__("math").cos(ANGLE), 0.0,
    0.0, 0.0, 0.0, 1.0,
]

MAYA = [(-1.296, -1.0, 0.5353), (-1.296, 1.0, 0.5353), (-0.5353, -1.0, -1.296),
        (-0.5353, 1.0, -1.296), (1.0, -1.0, -1.0), (1.0, -1.0, 1.0), (1.0, 1.0, -1.0), (1.0, 1.0, 1.0)]


def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    mesh = bpy.context.active_object
    plugin = module._PLUGIN
    module.import_rig(FIXTURE)
    plugin.write_weights(mesh, {
        "joints": ["hip", "spine", "arm_l"],
        "influences": 3,
        "indices": [0, 1, 2] * 8,
        "weights": [w for i in range(8) for w in ([1.0, 0.0, 0.0] if i % 2 else [0.1, 0.6, 0.3])],
    })
    armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
    modifier.object = armature
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    return mesh, armature, plugin


def corners(mesh):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = mesh.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    points = sorted(tuple(round(v, 4) for v in data.vertices[i].co) for i in range(8))
    evaluated.to_mesh_clear()
    return points


def flat_of(joint, rotation):
    return _matmul_4x4(rotation, list(joint.transform))


def matrix_of(flat):
    return Matrix([flat[0:4], flat[4:8], flat[8:12], flat[12:16]])


def check_write(variant):
    """Does the assignment survive, and does the mode switch destroy it?

    Five variants were tried against a number before anyone asked whether Blender kept the value:
    the write is the thing to verify first, because a pose that never took makes every downstream
    comparison measure the rest pose instead.
    """
    mesh, armature, plugin = scene()
    joint = Rig.load(FIXTURE).joint("spine")
    posed = Joint(name=joint.name, parent=joint.parent, transform=flat_of(joint, ROTATION))
    flat = plugin.rig_scene_transform(posed)
    target = matrix_of(flat).transposed()

    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="POSE")
    bone = armature.pose.bones["spine"]
    bone.matrix = armature.pose.bones["hip"].matrix @ target
    assigned = bone.matrix.copy()
    worst_assigned = max(abs(assigned[i][j] - (armature.pose.bones["hip"].matrix @ target)[i][j])
                         for i in range(4) for j in range(4))
    print(f"CHECK {variant} assigned vs read back after assign: {worst_assigned:.6f}")

    in_pose = corners(mesh)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    after = corners(mesh)
    same = in_pose == after
    print(f"CHECK {variant} corners identical in pose mode and after: {same}")
    if not same:
        print(f"CHECK   in pose mode: {in_pose[:2]}")
        print(f"CHECK   after switch: {after[:2]}")
    print(f"CHECK   basis after assign: {[round(v, 4) for v in bone.matrix_basis.to_quaternion()]}")


def run(variant):
    mesh, armature, plugin = scene()
    joint = Rig.load(FIXTURE).joint("spine")
    posed = Joint(name=joint.name, parent=joint.parent, transform=flat_of(joint, ROTATION))
    flat = plugin.rig_scene_transform(posed)

    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="POSE")
    bone = armature.pose.bones["spine"]
    parent = armature.pose.bones["hip"].matrix
    if variant == "matrix_parent":
        bone.matrix = parent @ matrix_of(flat)
    elif variant == "matrix_parent_T":
        bone.matrix = parent @ matrix_of(flat).transposed()
    elif variant == "basis":
        bone.matrix_basis = matrix_of(flat)
    elif variant == "basis_T":
        bone.matrix_basis = matrix_of(flat).transposed()
    elif variant == "basis_rest_inv":
        rest = armature.data.bones["spine"].matrix_local
        bone.matrix_basis = rest.inverted() @ parent @ matrix_of(flat)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return corners(mesh)


check_write("matrix_parent_T")

for variant in ("matrix_parent", "matrix_parent_T", "basis", "basis_T", "basis_rest_inv"):
    got = run(variant)
    worst = max(max(abs(x - y) for x, y in zip(a, b)) for a, b in zip(got, MAYA))
    print(f"ROUTE {variant:16} worst vs maya {worst:8.4f}  {got[:2]}")
print("ROUTE maya            ", [tuple(v) for v in MAYA[:2]])
print("ROUTE-OK")
