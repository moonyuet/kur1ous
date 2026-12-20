"""Maya camera hand-off: create a ``.krscam`` camera and read one back.

    mayapy tests/dcc/maya_camera.py

The conversions worth watching are the units: Maya states a film back in **inches** while
canonical `sensor_width` is millimetres, and clip planes are in Maya's internal **centimetres**
while canonical clipping is metres. The suite asserts those numbers directly, so a converter
that drifts shows up as a wrong parm rather than a plausible-looking camera.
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
    if path not in sys.path:
        sys.path.insert(0, path)

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

from maya import cmds  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.camera import Camera, CameraRig  # noqa: E402
from kur1ous.dcc.camera import mm_to_inches  # noqa: E402
from kur1ous.dcc.maya import (  # noqa: E402
    _INTERNAL_METERS_PER_UNIT,
    export_camera,
    import_camera,
)

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def close(actual, expected, tolerance=1e-5):
    return all(abs(a - b) <= tolerance for a, b in zip(actual, expected))


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_maya_camera_")
    try:
        hero = Camera(
            "hero_shot",
            focal_length=35.0,
            sensor_width=36.0,
            near_clip=0.05,
            far_clip=1000.0,
        )
        # Placed +2 m on X and -3.5 m on Z, canonical.
        hero.transform[3] = 2.0
        hero.transform[11] = -3.5
        insert = Camera("insert_shot", kind="orthographic")
        rig = CameraRig("hero_cams", [hero, insert])
        source = os.path.join(root, "hero_cams.krscam")
        rig.save(source)

        created = import_camera(source)
        check("both cameras were created", sorted(created) == ["hero_shot", "insert_shot"],
              f"{sorted(created)}")

        shape = (cmds.listRelatives(created["hero_shot"], shapes=True, type="camera") or [None])[0]
        check("a camera shape exists under the created transform", shape is not None, f"{shape}")
        check(
            "focal length is millimetres on both sides",
            round(float(cmds.getAttr(shape + ".focalLength")), 3) == 35.0,
            f"{cmds.getAttr(shape + '.focalLength')}",
        )
        check(
            "the film back went in as inches",
            abs(float(cmds.getAttr(shape + ".horizontalFilmAperture")) - mm_to_inches(36.0)) < 1e-5,
            f"{cmds.getAttr(shape + '.horizontalFilmAperture')} in",
        )
        check(
            "clip planes are in Maya's centimetres",
            close(
                [float(cmds.getAttr(shape + ".nearClipPlane")),
                 float(cmds.getAttr(shape + ".farClipPlane"))],
                [0.05 / _INTERNAL_METERS_PER_UNIT, 1000.0 / _INTERNAL_METERS_PER_UNIT],
                tolerance=1e-4,
            ),
            f"{cmds.getAttr(shape + '.nearClipPlane')} .. {cmds.getAttr(shape + '.farClipPlane')} cm",
        )
        placed = cmds.xform(created["hero_shot"], query=True, worldSpace=True, translation=True)
        check(
            "the camera sits where the rig said, in canonical metres",
            close([value * _INTERNAL_METERS_PER_UNIT for value in placed], [2.0, 0.0, -3.5], 1e-4),
            f"{[round(value * _INTERNAL_METERS_PER_UNIT, 4) for value in placed]} m",
        )
        check(
            "an orthographic camera comes back orthographic",
            bool(cmds.getAttr(
                (cmds.listRelatives(created["insert_shot"], shapes=True, type="camera") or [None])[0]
                + ".orthographic"
            )),
            "orthographic flag set",
        )

        # Now the other direction: read the scene's cameras back into a rig.
        cmds.select(created["hero_shot"], created["insert_shot"], replace=True)
        target = os.path.join(root, "read_back.krscam")
        back = export_camera(target)
        # Maya suffixes a name it has already used in the session, which the scene's default
        # cameras make likely — so compare the stem, and report the names as they came back.
        stems = ["".join(ch for ch in camera.name if not ch.isdigit()) for camera in back.cameras]
        check("both cameras read back", stems == ["hero_shot", "insert_shot"],
              f"{[c.name for c in back.cameras]}")

        hero_back = back.cameras[0]
        check(
            "the shot parameters survive the round trip",
            abs(hero_back.focal_length - 35.0) < 1e-5
            and abs(hero_back.sensor_width - 36.0) < 1e-5
            and abs(hero_back.near_clip - 0.05) < 1e-5
            and abs(hero_back.far_clip - 1000.0) < 1e-4,
            f"{hero_back.focal_length} mm, {hero_back.sensor_width} mm, "
            f"{hero_back.near_clip}..{hero_back.far_clip} m",
        )
        check(
            "the placement survives the round trip",
            close([hero_back.transform[3], hero_back.transform[11]], [2.0, -3.5], 1e-4),
            f"x={round(hero_back.transform[3], 4)} z={round(hero_back.transform[11], 4)}",
        )
        check(
            "the reloaded rig matches what was written",
            CameraRig.load(target).cameras[0].focal_length == hero_back.focal_length,
            "a .krscam written by Maya loads again",
        )
        # A parented camera must read its world transform, not its local one.
        parent = cmds.group(empty=True, name="camera_parent")
        cmds.setAttr(parent + ".translate", 500.0, 0.0, 0.0)
        cmds.parent(created["hero_shot"], parent)
        cmds.xform(created["hero_shot"], translation=(200.0, 0.0, -350.0), worldSpace=True)
        cmds.select(created["hero_shot"], replace=True)
        parented = export_camera(os.path.join(root, "parented.krscam"))
        parented_hero = next(camera for camera in parented.cameras if "hero_shot" in camera.name)
        check(
            "a parented camera reads its world transform",
            close(
                [parented_hero.transform[3], parented_hero.transform[11]],
                [2.0, -3.5],
                1e-4,
            ),
            f"x={round(parented_hero.transform[3], 4)} z={round(parented_hero.transform[11], 4)}",
        )

    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("maya camera: all checks passed")
    sys.exit(0)


main()
