"""Camera hand-off in any host: create a `.krscam` rig, then read it back.

    blender -b --factory-startup --python tests/dcc/camera_roundtrip.py
    hython tests/dcc/camera_roundtrip.py
    mayapy tests/dcc/camera_roundtrip.py

Host-agnostic on purpose: one file proves the same thing everywhere — a rig written by one
host's `export_camera` can be created by another's `import_camera` — so a new host is covered
by adding its plugin rather than a suite. Per-host parm units are checked in the host's own
suite (`maya_camera.py` does that in depth for the inches/centimetres conversions).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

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

from kur1ous.camera import Camera, CameraRig  # noqa: E402
from kur1ous.layout import Layout, LayoutNode  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def close(actual, expected, tolerance=1e-4):
    return len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    )


def host():
    """The running host, and the plugin plus select/selection helpers for it."""
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from maya import cmds

        from kur1ous.dcc import maya as module

        return "maya", module, lambda nodes: cmds.select(list(nodes), replace=True)
    except ImportError:
        pass
    try:
        import bpy

        from kur1ous.dcc import blender as module

        def select_blender(nodes):
            # Clear first: a stale selection makes export_camera return cameras nobody asked for.
            for obj in bpy.context.selected_objects:
                obj.select_set(False)
            for obj in nodes:
                obj.select_set(True)

        return "blender", module, select_blender
    except ImportError:
        pass

    try:
        import hou

        from kur1ous.dcc import houdini as module

        def select_houdini(nodes):
            for node in hou.selectedNodes():
                node.setSelected(False)
            for node in nodes:
                node.setSelected(True)

        return "houdini", module, select_houdini
    except ImportError:
        pass

    import pymxs

    rt = pymxs.runtime

    from kur1ous.dcc import max as module

    return "max", module, lambda nodes: rt.select(list(nodes))


def main():
    name, module, select = host()
    root = tempfile.mkdtemp(prefix=f"kur1ous_camera_{name}_")
    try:
        hero = Camera(
            "hero_shot", focal_length=35.0, sensor_width=36.0, near_clip=0.05, far_clip=1000.0
        )
        hero.transform[3] = 2.0  # +2 m on canonical X
        hero.transform[11] = -3.5  # -3.5 m on canonical Z
        source = os.path.join(root, "hero_cams.krscam")
        CameraRig("hero_cams", [hero, Camera("insert_shot", kind="orthographic")]).save(source)

        created = module.import_camera(source)
        check(f"{name} created both cameras", sorted(created) == ["hero_shot", "insert_shot"],
              f"{sorted(created)}")

        select(created.values())
        read_back = os.path.join(root, "read_back.krscam")
        rig = module.export_camera(read_back)
        by_stem = {
            "".join(ch for ch in camera.name if not ch.isdigit()): camera for camera in rig.cameras
        }
        check("both cameras read back", sorted(by_stem) == ["hero_shot", "insert_shot"],
              f"{sorted(by_stem)}")

        back = by_stem.get("hero_shot")
        check(
            "the shot parameters survive",
            back is not None
            and abs(back.focal_length - 35.0) < 1e-3
            and abs(back.sensor_width - 36.0) < 1e-3
            and abs(back.near_clip - 0.05) < 1e-4
            and abs(back.far_clip - 1000.0) < 1e-2,
            f"{back.focal_length} mm, {back.sensor_width} mm back, "
            f"{back.near_clip}..{back.far_clip} m" if back else "no hero_shot",
        )
        check(
            "the placement survives, in canonical metres",
            back is not None
            and close([back.transform[3], back.transform[7], back.transform[11]], [2.0, 0.0, -3.5]),
            f"{[round(back.transform[i], 3) for i in (3, 7, 11)]}" if back else "no hero_shot",
        )
        ortho = by_stem.get("insert_shot")
        check(
            "the orthographic camera stays orthographic",
            ortho is not None and ortho.kind == "orthographic",
            f"{ortho.kind if ortho else None}",
        )
        # By name, not by index: a host is free to return its cameras in any order, and Max
        # does not match the order the rig was written in.
        reloaded = CameraRig.load(read_back)
        reloaded_by_stem = {
            "".join(ch for ch in camera.name if not ch.isdigit()): camera
            for camera in reloaded.cameras
        }
        # A layout can place a camera: the node names one and the rig sits beside the layout.
        # The created node is named after the *layout node*, not the rig's camera.
        shot_dir = os.path.join(root, "shot")
        os.makedirs(shot_dir, exist_ok=True)
        CameraRig("shot_cams", [hero]).save(os.path.join(shot_dir, "shot_cams.krscam"))
        Layout(
            "shot_set",
            [LayoutNode(name="shot_cam", camera="hero_shot", transform=list(hero.transform))],
        ).save(os.path.join(shot_dir, "shot_set.krsly"))
        placed = module.import_layout(os.path.join(shot_dir, "shot_set.krsly"))
        placed_node = placed.get("shot_cam")
        check("a layout node can place a camera", placed_node is not None, f"{sorted(placed)}")
        if placed_node is not None:
            select([placed_node])
            from_layout = module.export_camera(os.path.join(root, "from_layout.krscam"))
            shot = from_layout.cameras[0] if len(from_layout.cameras) == 1 else None
            check(
                "exactly the placed camera exports, with the rig's shot parameters",
                shot is not None
                and abs(shot.focal_length - 35.0) < 1e-3
                and abs(shot.sensor_width - 36.0) < 1e-3,
                f"{[(c.name, round(c.focal_length, 3)) for c in from_layout.cameras]}",
            )
            check(
                "the placed camera sits at the layout's transform",
                shot is not None and close([shot.transform[3], shot.transform[11]], [2.0, -3.5]),
                f"{[round(shot.transform[i], 3) for i in (3, 11)]}" if shot else "no camera",
            )

        check(
            "the written rig loads again",
            reloaded_by_stem.get("hero_shot") is not None
            and abs(reloaded_by_stem["hero_shot"].focal_length - 35.0) < 1e-3,
            f"{[round(c.focal_length, 3) for c in reloaded.cameras]}",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"{name} camera round trip: all checks passed")
    sys.exit(0)


main()
