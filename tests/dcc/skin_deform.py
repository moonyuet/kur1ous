"""The acceptance test for skinning: do the same weights deform the same way in every host?

    mayapy tests/dcc/skin_deform.py
    blender -b --factory-startup --python tests/dcc/skin_deform.py
    3dsmaxbatch.exe tests/dcc/skin_deform.py -v 1 -listenerlog <log>

Everything before this proves the *formats* are self-consistent. Only this proves skinning works:
bind a mesh to the same skeleton with the same weights in each host, pose one joint, and compare
where the vertices end up. A weights bug that round-trips perfectly and deforms wrongly is exactly
what this catches and nothing else does.

Compatibility rather than parity: each host prints canonical-space vertex positions, which is why
`canonical()` exists below. Maya, Blender and Houdini are Y-up, so their coordinates are already
canonical; Max is Z-up, so Y and Z swap with a sign. Getting that conversion wrong is the likeliest
way for this test to fail, so it is written out rather than hidden in a helper.

Houdini's joints are a node's own code, so posing one means re-authoring that code - more than this
test should carry. It reports a skip for the pose step and still checks the weights round trip.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for path in (os.path.join(_ROOT, "python"), _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(os.path.join(_ROOT, "python"))):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "hero_rig.krsr")

#: The pose every host must apply: 25 degrees about canonical Y, row-major with the translation in
#: the fourth column. Written out here so the pose is one thing, not a per-host angle.
_ANGLE = math.radians(25.0)
ROTATION = [
    math.cos(_ANGLE), 0.0, -math.sin(_ANGLE), 0.0,
    0.0, 1.0, 0.0, 0.0,
    math.sin(_ANGLE), 0.0, math.cos(_ANGLE), 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def pose_local(rest):
    # A joint's canonical local transform with the pose applied in the joint's own space.
    from kur1ous.dcc._layout import _matmul_4x4

    return _matmul_4x4(ROTATION, list(rest))
TOLERANCE = 1e-3

from kur1ous.rig import Joint, Rig  # noqa: E402
_FAILURES: list = []

#: One vertex per corner of a box. Half are weighted to **hip alone**, and hip is the spine's
#: parent, so posing the spine must leave them exactly where they are - which is what makes the
#: "left alone" check mean something. Weighting them [hip, 0, arm] would not: the fixture's
#: skeleton is hip -> spine -> arm_l, so arm_l moves with the spine and those vertices would move
#: too. With every vertex weighted to every joint, all eight are expected to move and the check
#: tests nothing at all.
WEIGHTS = {
    "joints": ["hip", "spine", "arm_l"],
    "influences": 3,
    "indices": [0, 1, 2] * 8,
}


def weights_payload(points):
    """One payload per host, weighted by where each vertex is - not by its index.

    The three primitives order cube vertices differently, so an index-based payload weights a
    different corner in each host while every host's own read-back passes: the comparison then
    measures vertex ordering labelled as deformation. Weighting by position makes the payload mean
    the same eight corners everywhere - the top four rigid to the hip (which the spine must not
    move) and the bottom four mostly to the spine.
    """
    weights = []
    for point in points:
        weights.extend([1.0, 0.0, 0.0] if point[1] > 0.0 else [0.1, 0.6, 0.3])
    return dict(WEIGHTS, weights=weights)


#: How many checks actually ran. A test that covers nothing must not report success - which is
#: exactly what happened when this asked the module for a method only the plugin has.
_RAN = [0]


def check(label, condition, detail=""):
    _RAN[0] += 1
    print(f"  [{'ok  ' if condition else 'FAIL'}] {label}{(' :: ' + detail) if detail else ''}")
    if not condition:
        _FAILURES.append(label)


#: Where the fixture puts the hip, in canonical metres: a host's own hip position divided by this
#: is that host's unit factor. Derived rather than tabulated, which is how a 1 cm mesh once ended up
#: beside a 95 cm skeleton.
HIP_HEIGHT = 0.95


def canonical(host: str, point, scale: float = 1.0):
    """A host's world point in canonical space: Y-up, right-handed, metres."""
    x, y, z = (float(value) / scale for value in point)
    if host in ("max", "blender"):
        # Z-up to Y-up, the standard rotation about X: canonical Y is the host's Z and canonical Z is
        # negative its Y. Max needed this; Blender is Z-up too, and leaving only Max here meant
        # Blender's posed corners were compared in its own frame against everyone else's - which is
        # exactly the 2.30 m difference the cross-host compare was reporting.
        return (x, z, -y)
    return (x, y, z)


def maya_host():
    import maya.standalone

    maya.standalone.initialize(name="python")
    from maya import cmds

    from kur1ous.dcc import maya as module

    def make_mesh():
        # Two metres, in centimetres: Maya's working unit is cm, so the imported skeleton stands
        # 95 cm tall and a default polyCube (1 cm across) is a speck beside it. Matching scales is
        # what makes any deformed position comparable rather than a rounding error amplified.
        mesh = cmds.polyCube(name="blob", width=200, height=200, depth=200)[0]
        return mesh

    def bind(mesh):
        # The skeleton comes from the fixture, so the joints are the ones every host shares.
        created = module.import_rig(FIXTURE)
        # Position-based weights: the primitives order cube vertices differently.
        payload = weights_payload(
            [canonical("maya", point, scale_of(created)) for point in positions(mesh)]
        )
        module._PLUGIN.write_weights(mesh, payload)
        return created

    def pose(created):
        plugin = module._PLUGIN
        # The same route create_joint uses, with the same canonical rotation Max applies - so both
        # hosts pose the same world rotation and their numbers describe the same thing.
        # rig_scene_transform takes a Joint, not a bare matrix: it reads the joint's canonical
        # transform itself.
        rest = plugin.read_skeleton([created["hip"], created["spine"]], name="spine").joint("spine")
        posed = Joint(name=rest.name, parent=rest.parent, transform=pose_local(rest.transform))
        plugin.set_local_transform(
            created["spine"], plugin.rig_scene_transform(posed), created["hip"]
        )
        cmds.dgdirty(allPlugs=True)

    def positions(mesh):
        return [cmds.xform(f"{mesh}.vtx[{i}]", query=True, translation=True, worldSpace=True)
                for i in range(8)]

    def scale_of(created):
        hip = cmds.xform(created["hip"], query=True, translation=True, worldSpace=True)
        return sum(value * value for value in hip) ** 0.5 / HIP_HEIGHT

    return "maya", module, make_mesh, bind, pose, positions, scale_of


def blender_host():
    import bpy

    from kur1ous.dcc import blender as module

    def make_mesh():
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        return bpy.context.active_object

    def bind(mesh):
        created = module.import_rig(FIXTURE)
        payload = weights_payload(
            [canonical("blender", point, scale_of(created)) for point in positions(mesh)]
        )
        module._PLUGIN.write_weights(mesh, payload)
        # Blender needs the armature modifier; the groups alone do not deform.
        armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
        modifier = mesh.modifiers.new(name="Armature", type="ARMATURE")
        modifier.object = armature
        # The armature rather than import_rig's edit bones: read_skeleton takes the object, and
        # nothing here uses the bones directly - pose and scale_of each find the armature.
        return armature

    def pose(created):
        """Pose the spine through the placement arithmetic create_joint uses.

        A pose bone's `matrix` is armature-space, the same quantity an edit bone's is, so the
        expression that places a joint is the expression that poses one. The euler assignment this
        replaces rotated about the bone's own axis, which is why Blender's posed corners differed
        from Maya's and Max's by about two metres while the rest positions agreed exactly.
        """
        armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
        bpy.context.view_layer.objects.active = armature
        # pose.bones exists only outside edit mode, and import_rig leaves the armature in it.
        if armature.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        from kur1ous.dcc._layout import _invert_4x4, _matmul_4x4

        joint = Rig.load(FIXTURE).joint("spine")
        # The skin transform is the world-frame delta between posed and rest, converted for the
        # host - not the posed local matrix composed onto the parent's pose. Composing the local
        # matrix puts the rotation in the bone's rest frame (B*Rz*B^-1), which deforms about the
        # bone's Y where the canonical rotation is about world Z: the 2.30 m difference.
        delta = _matmul_4x4(pose_local(joint.transform), _invert_4x4(list(joint.transform)))
        axis = [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]  # canonical Y-up -> Blender Z-up
        axis_inverse = [1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1]
        delta_scene = _matmul_4x4(_matmul_4x4(axis, delta), axis_inverse)
        bone = armature.pose.bones["spine"]
        rest = [float(bone.bone.matrix_local[r][c]) for r in range(4) for c in range(4)]
        posed_abs = _matmul_4x4(delta_scene, rest)
        from mathutils import Matrix

        bone.matrix = Matrix(
            [posed_abs[0:4], posed_abs[4:8], posed_abs[8:12], posed_abs[12:16]]
        )
        bpy.context.view_layer.update()

    def positions(mesh):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = mesh.evaluated_get(depsgraph)
        data = evaluated.to_mesh()
        points = [tuple(data.vertices[i].co) for i in range(8)]
        evaluated.to_mesh_clear()
        return points

    def scale_of(created):
        armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
        # data.bones is empty until the armature leaves edit mode - the same trap the pose hit.
        bpy.context.view_layer.objects.active = armature
        if armature.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        head = armature.matrix_world @ armature.data.bones["hip"].head_local
        return sum(value * value for value in head) ** 0.5 / HIP_HEIGHT

    return "blender", module, make_mesh, bind, pose, positions, scale_of


def max_host():
    import pymxs

    rt = pymxs.runtime

    from kur1ous.dcc import max as module

    def make_mesh():
        mesh = rt.convertToMesh(rt.Box(length=2, width=2, height=2))
        # Max's Box sits on the ground plane where every other host's cube is centred on the
        # origin, so it is lifted by half its height. Leaving it was a whole unit of the
        # cross-host difference - with identical posed spines on both sides.
        mesh.pos = rt.Point3(0, 0, -1)
        mesh.name = "blob"
        return mesh

    def bind(mesh):
        # The fixture's skeleton, with bones a Skin accepts: rt.Bone() produces objects addBone
        # reports success for and binds nothing, so import_rig's own cannot be used here. Placement
        # goes through the route import_rig and create_joint use, which is what makes the host's
        # joint positions - and the unit factor derived from them - mean the fixture rather than a
        # skeleton this test invented.
        plugin = module._PLUGIN
        bones = {}
        for joint in Rig.load(FIXTURE).order():
            bone = rt.BoneSys.createBone(
                rt.Point3(0, 0, 0), rt.Point3(0, 0, 1), rt.Point3(1, 0, 0)
            )
            bone.name = joint.name
            parent = bones.get(joint.parent)
            if parent is not None:
                bone.parent = parent
            plugin.set_local_transform(bone, plugin.rig_scene_transform(joint), parent)
            bones[joint.name] = bone
        payload = weights_payload(
            [canonical("max", point, scale_of(bones)) for point in positions(mesh)]
        )
        plugin.write_weights(mesh, payload)
        return bones

    def pose(created):
        plugin = module._PLUGIN
        bone = created["spine"]
        # The route create_joint uses to place a joint, with the canonical rotation composed in.
        # rt.rotate is not it: its angle is in radians, so asking for 25 sent a box to -10, and the
        # malformed second attempt raised about the skin's weight list rather than about the pose.
        rest = plugin.read_skeleton([created["hip"], bone], name="spine").joint("spine")
        posed = Joint(name=rest.name, parent=rest.parent, transform=pose_local(rest.transform))
        plugin.set_local_transform(bone, plugin.rig_scene_transform(posed), created["hip"])

    def positions(mesh):
        live = mesh if rt.isKindOf(mesh, rt.Editable_mesh) else rt.convertToMesh(mesh)
        return [tuple(rt.getVert(live, index + 1)) for index in range(8)]

    def scale_of(created):
        hip = created["hip"].transform.row4
        return (hip.x ** 2 + hip.y ** 2 + hip.z ** 2) ** 0.5 / HIP_HEIGHT

    return "max", module, make_mesh, bind, pose, positions, scale_of


def houdini_host():

    from kur1ous.dcc import houdini as module

    return "houdini", module, None, None, None, None


def check_houdini_weights():
    """Houdini's joints are node code, so check the weights round trip and skip the pose step."""
    import hou  # noqa: F401

    from kur1ous.dcc import houdini as module

    plugin = module._PLUGIN
    created = module.import_rig(FIXTURE)
    container = created["hip"].parent()
    skeleton = container.createNode("kinefx::skeleton", "skel")
    skeleton.setInput(0, created["hip"])
    box = container.createNode("box", "blob")

    payload = {
        "joints": list(WEIGHTS["joints"]),
        "influences": WEIGHTS["influences"],
        "indices": list(WEIGHTS["indices"]),
        "weights": [1.0, 0.0, 0.0] * 4 + [0.1, 0.6, 0.3] * 4,
    }
    written = plugin.write_weights(box, payload, skeleton=skeleton)
    read = plugin.read_weights(written, skeleton=skeleton)
    check("the joints travelled by name", read.get("joints") == WEIGHTS["joints"],
          f"{read.get('joints')}")
    check("every vertex carries every influence",
          read.get("influences") == WEIGHTS["influences"]
          and len(read.get("weights", [])) == 8 * WEIGHTS["influences"],
          f"influences={read.get('influences')} entries={len(read.get('weights', []))}")
    values = read.get("weights", [])
    per_vertex = [
        [values[index * WEIGHTS["influences"] + slot] for slot in range(WEIGHTS["influences"])]
        for index in range(8)
    ]
    rigid = sum(1 for row in per_vertex if (row[0], row[1], row[2]) == (1.0, 0.0, 0.0))
    blended = sum(1 for row in per_vertex if all(abs(v) > TOLERANCE for v in row[:3]))
    check("four corners ride the hip alone and four blend three joints",
          rigid == 4 and blended == 4, f"rigid={rigid} blended={blended}")
    print("  Houdini pose step skipped: joints are the node's own code; weights round-trip checked")


def main():
    try:
        import hou  # noqa: F401
    except ImportError:
        pass
    else:
        check_houdini_weights()

    for build in (maya_host, blender_host, max_host):
        try:
            name, module, make_mesh, bind, pose, positions, scale_of = build()
        except ImportError:
            continue

        plugin = getattr(module, "_PLUGIN", None)
        if plugin is None or not hasattr(plugin, "read_weights"):
            print(f"  {name} has no skin integration - skipped")
            continue

        print(f"=== {name} ===")
        # Clear only this host's file. Clearing every host's made each run delete the others', so
        # the comparison was left with nothing; leaving a stale one let it read a failed run's
        # numbers, which is how it once reported a difference belonging to a different pose.
        stale = os.path.join(tempfile.gettempdir(), f"kur1ous_skin_{name}.json")
        if os.path.exists(stale):
            os.remove(stale)
        try:
            mesh = make_mesh()
            created = bind(mesh)

            read = plugin.read_weights(mesh)
            check("the joints travelled by name",
                  read.get("joints") == WEIGHTS["joints"], f"{read.get('joints')}")
            check("every vertex carries every influence",
                  read.get("influences") == WEIGHTS["influences"]
                  and len(read.get("weights", [])) == 8 * WEIGHTS["influences"],
                  f"influences={read.get('influences')} entries={len(read.get('weights', []))}")
            written = read.get("weights", [])
            per_vertex = [
                [written[index * WEIGHTS["influences"] + slot] for slot in range(WEIGHTS["influences"])]
                for index in range(8)
            ]
            rigid = sum(1 for row in per_vertex if (row[0], row[1], row[2]) == (1.0, 0.0, 0.0))
            blended = sum(1 for row in per_vertex if all(abs(v) > TOLERANCE for v in row[:3]))
            check("four corners ride the hip alone and four blend three joints",
                  rigid == 4 and blended == 4, f"rigid={rigid} blended={blended}")

            factor = scale_of(created)
            print(f"  diag scale: 1 canonical metre is {factor:.6g} host units")
            rest = [canonical(name, point, factor) for point in positions(mesh)]
            print(f"  diag rest: {[tuple(round(v, 4) for v in point) for point in rest]}")
            pose(created)
            # What the pose actually set, in canonical space and independent of the mesh: if three
            # hosts agree here and their vertices differ, the fault is in the bind rather than the
            # pose, and those are different fixes.
            try:
                posed_joint = plugin.read_skeleton(
                    list(created.values()), name="spine"
                ).joint("spine")
                print(f"  diag posed spine local: "
                      f"{[round(posed_joint.transform[i], 4) for i in (3, 7, 11)]}")
            except Exception as exc:
                print(f"  diag posed spine local: unreadable ({type(exc).__name__})")
            posed = [canonical(name, point, factor) for point in positions(mesh)]

            moved = [index for index in range(8)
                     if any(abs(a - b) > TOLERANCE for a, b in zip(rest[index], posed[index]))]
            check("posing the spine moved the vertices weighted to it", bool(moved),
                  f"moved {len(moved)} of 8")
            check("and left the hip-only vertices exactly where they were", len(moved) == 4,
                  f"moved {len(moved)} of 8; expected the four weighted to hip alone")

            # The number the cross-host comparison needs: every vertex's posed position, in
            # canonical space, as one rounded tuple.
            # Sorted, because the three hosts' primitives order their vertices differently: an
            # index-by-index comparison measures that ordering rather than the deformation. Sorted
            # positions are the same statement - where the eight corners ended up.
            rounded = sorted(tuple(round(v, 4) for v in point) for point in posed)
            print(f"  posed: {rounded}")
            # Written out so the cross-host comparison is a diff of files, not a reading of four
            # separate transcripts.
            emitted = os.path.join(tempfile.gettempdir(), f"kur1ous_skin_{name}.json")
            with open(emitted, "w", encoding="utf-8") as handle:
                json.dump({"host": name, "posed": rounded, "moved": moved}, handle)
            print(f"  emitted: {emitted}")
        except NotImplementedError as exc:
            print(f"  {name} reports skinning as not implemented ({exc}) - skipped")
        print()

    print()
    if _RAN[0] == 0:
        print("FAILED: no checks ran - every host was skipped, so this proves nothing")
        sys.exit(1)
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("skin deform: all checks passed")
    # A sentinel, because a host can swallow an exception and return success: Blender printed a
    # traceback, exited 0, and never reached this line. A runner that only reads the exit code
    # would call that a pass.
    print("SKIN-DEFORM-OK")
    sys.exit(0)


try:
    main()
except SystemExit:
    raise
except Exception:
    import traceback

    traceback.print_exc()
    print("\nskin deform: FAILED with an exception, and did not reach SKIN-DEFORM-OK")
    sys.exit(1)
