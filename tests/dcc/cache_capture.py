"""FX cache capture in any host: geometry over time, stored once per distinct shape.

    mayapy tests/dcc/cache_capture.py
    blender -b --factory-startup --python tests/dcc/cache_capture.py

Host-agnostic like the rig and combo suites. It captures a cube twice: once still, where every frame
must name the same payload - the dedupe the format exists for - and once moved per frame through the
`animate` hook, where every frame must name its own. Then it decodes a frame's blob and writes the
canonical positions it found beside a summary, so the gate can check the same cube came out of every
host.

The cache is a manifest plus a `_frames/` store keyed by content address, which is the shape content
addressing was always heading for: the still cache's store holds exactly one file.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
for path in (_PYTHON, _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.rig import Joint  # noqa: E402

_FAILURES: list = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def host():
    """The running host: its name, module, a one-metre cube and a selection."""
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from maya import cmds

        from kur1ous.dcc import maya as module

        def scene():
            mesh = cmds.polyCube(name="cache_mesh", width=100, height=100, depth=100)[0]
            cmds.select(mesh, replace=True)
            return [mesh]

        return "maya", module, scene
    except ImportError:
        pass
    try:
        import bpy

        from kur1ous.dcc import blender as module

        def scene():
            bpy.ops.object.select_all(action="DESELECT")
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            mesh = bpy.context.object
            mesh.name = "cache_mesh"
            mesh.select_set(True)
            bpy.context.view_layer.objects.active = mesh
            return [mesh]

        return "blender", module, scene
    except ImportError:
        pass
    try:
        import hou

        from kur1ous.dcc import houdini as module

        def scene():
            # A geo node holding one box: the SOP carries the polygons, the geo carries the
            # transform the cache bakes. Destroying the geo's default children leaves the box as the
            # only geometry under /obj, so iter_meshes yields exactly one mesh.
            obj = hou.node("/obj")
            geo = obj.createNode("geo", "cache_geo")
            for child in geo.children():
                child.destroy()
            box = geo.createNode("box", "cache_box")
            box.parmTuple("size").set((1.0, 1.0, 1.0))
            # The export flow walks the selection itself, so it wants the node, not descriptors.
            return [geo]

        return "houdini", module, scene
    except ImportError:
        pass
    return None, None, None


def translate(height: float):
    """A canonical translation matrix, `height` metres up."""
    return [1, 0, 0, 0, 0, 1, 0, height, 0, 0, 1, 0, 0, 0, 0, 1]


def main():
    name, module, scene = host()
    print(f"=== {name or 'unknown host'} ===")
    if module is None or not hasattr(module, "export_cache"):
        print("  no cache capture for this host - skipped")
        sys.exit(0)

    native = _ensure_native()
    plugin = module._PLUGIN
    root = tempfile.mkdtemp(prefix="kur1ous_cache_capture_")
    try:
        selection = scene()

        # 1. A still object: every frame captures the same geometry, so the store holds one blob.
        still_path = os.path.join(root, "still.krsf")
        still = module.export_cache(still_path, selection=selection, start=0.0, end=0.5, rate=24.0)[0]
        check("a still capture covers the range", len(still.frames) == 13 and still.span() == (0.0, 0.5),
              f"{len(still.frames)} frames, span {still.span()}")
        check("every frame names the same payload", still.unique_geometry() == 1,
              f"{still.unique_geometry()} unique")
        store = os.path.splitext(still_path)[0] + "_frames"
        blobs = [entry for entry in os.listdir(store) if entry.endswith(".krsgeo")]
        check("and the store holds exactly one blob", len(blobs) == 1, f"{len(blobs)} blobs")
        check(
            "the frames' addresses are the blob's name",
            [frame.geometry.hex() + ".krsgeo" for frame in still.frames] == [blobs[0]] * len(still.frames),
            blobs[0] if blobs else "no blob",
        )
        with open(os.path.join(store, blobs[0]), "rb") as handle:
            payload = handle.read()
        check("the blob is the size the frames record", still.frames[0].size == len(payload))

        verts, _offsets, _indices = native.decode_geometry(payload, plugin.up_axis, 1.0)
        positions = sorted(
            tuple(round(value, 4) for value in (verts[i * 3], verts[i * 3 + 1], verts[i * 3 + 2]))
            for i in range(len(verts) // 3)
        )
        check("the captured geometry decodes to the cube", len(positions) == 8, f"{len(positions)} verts")
        check("and it is a one-metre cube around the origin",
              positions[0] == (-0.5, -0.5, -0.5) and positions[-1] == (0.5, 0.5, 0.5),
              f"{positions[0]} .. {positions[-1]}")

        # 2. A object moved per frame through the hook: every frame is its own payload.
        moving_path = os.path.join(root, "moving.krsf")
        moving_store = None

        def animate(time):
            plugin.set_local_transform(
                selection[0],
                plugin.rig_scene_transform(Joint("cache_mesh", transform=translate(time * 2.0))),
                None,
            )
            if name == "blender":
                import bpy

                bpy.context.view_layer.update()

        moving = module.export_cache(
            moving_path, selection=selection, start=0.0, end=0.5, rate=24.0, animate=animate
        )[0]
        check("a moving capture has one payload per frame", moving.unique_geometry() == len(moving.frames),
              f"{moving.unique_geometry()} of {len(moving.frames)}")
        check("and no dedupe to claim", moving.dedupe_factor() == 1.0, str(moving.dedupe_factor()))
        moving_store = os.path.splitext(moving_path)[0] + "_frames"
        moving_blobs = [entry for entry in os.listdir(moving_store) if entry.endswith(".krsgeo")]
        check("the moving store holds one blob per frame", len(moving_blobs) == len(moving.frames),
              f"{len(moving_blobs)} blobs")

        # Frame 0 of the moving cache is where the object started, so it matches the still cache.
        first = moving.frames[0].geometry.hex() + ".krsgeo"
        with open(os.path.join(moving_store, first), "rb") as handle:
            first_payload = handle.read()
        first_verts, _o, _i = native.decode_geometry(first_payload, plugin.up_axis, 1.0)
        first_positions = sorted(
            tuple(round(value, 4) for value in (first_verts[i * 3], first_verts[i * 3 + 1], first_verts[i * 3 + 2]))
            for i in range(len(first_verts) // 3)
        )
        check("the moving cache starts where the still one sits", first_positions == positions)

        if name == "blender":

            import bpy


            for obj in bpy.context.selected_objects:

                obj.select_set(False)

            bpy.ops.mesh.primitive_cube_add(size=1.0)

            deform = bpy.context.object

            deform.name = "deform_mesh"

            deform.select_set(True)

            bpy.context.view_layer.objects.active = deform

            deform.shape_key_add(name="Basis")

            key = deform.shape_key_add(name="Tall")

            for point in key.data:

                point.co.z += 0.25

            key.value = 0.0

            key.keyframe_insert(data_path="value", frame=0)

            key.value = 1.0

            key.keyframe_insert(data_path="value", frame=12)

            deform_path = os.path.join(root, "deform.krsf")

            deform_cache = module.export_cache(

                deform_path, selection=[deform], start=0.0, end=0.5, rate=24.0

            )[0]

            check(

                "a shape-key deformation is evaluated per frame",

                deform_cache.unique_geometry() > 1,

                f"{deform_cache.unique_geometry()} unique of {len(deform_cache.frames)}",

            )


        # A summary for the cross-host gate: the same cube must come out of every host.
        summary = {
            "host": name,
            "frames": len(still.frames),
            "vertices": len(positions),
            "still_unique": still.unique_geometry(),
            "still_blobs": len(blobs),
            "moving_unique": moving.unique_geometry(),
            "moving_blobs": len(moving_blobs),
            "positions": positions,
            "moving_first": first_positions,
        }
        summary_path = os.path.join(
            tempfile.gettempdir(), f"kur1ous_cache_{name}.json"
        )
        with open(summary_path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle)
        print(f"  summary: {summary_path}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"{name} cache capture: all checks passed")
    print("CACHE-CAPTURE-OK")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - a crash is a failure, and the traceback is the detail
        traceback.print_exc()
        sys.exit(1)
