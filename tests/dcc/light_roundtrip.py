"""Light hand-off in any host: create a ``.krsx`` rig, then read it back.

    blender -b --factory-startup --python tests/dcc/light_roundtrip.py
    hython tests/dcc/light_roundtrip.py
    mayapy tests/dcc/light_roundtrip.py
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

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.light import Light, LightRig  # noqa: E402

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
    root = tempfile.mkdtemp(prefix=f"kur1ous_light_{name}_")
    try:
        key = Light("key_spot", kind="spot", intensity=3.0, color=(1.0, 0.5, 0.25), cone_angle=45.0, penumbra_angle=10.0)
        key.transform[3] = 2.0
        key.transform[7] = 1.5
        key.transform[11] = -3.0

        fill = Light("fill_dir", kind="directional", intensity=0.75, color=(0.5, 0.75, 1.0))

        source = os.path.join(root, "studio.krsx")
        LightRig("studio", lights=[key, fill]).save(source)

        created = module.import_light(source)
        check(
            f"{name} created both lights",
            sorted(created) == ["fill_dir", "key_spot"],
            f"{sorted(created)}",
        )

        select(created.values())
        read_back = os.path.join(root, "read_back.krsx")
        rig = module.export_light(read_back)
        by_name = {light.name: light for light in rig.lights}
        check(f"{name} exported both lights", sorted(by_name) == ["fill_dir", "key_spot"], f"{sorted(by_name)}")

        got_key = by_name["key_spot"]
        check(f"{name} key kind", got_key.kind == "spot", got_key.kind)
        check(f"{name} key intensity", abs(got_key.intensity - 3.0) <= 1e-3, f"{got_key.intensity}")
        check(f"{name} key color", close(got_key.color, (1.0, 0.5, 0.25), 1e-2), f"{got_key.color}")
        check(
            f"{name} key cone angle",
            got_key.cone_angle is not None and abs(got_key.cone_angle - 45.0) <= 0.1,
            f"{got_key.cone_angle}",
        )
        check(
            f"{name} key position in canonical space",
            close((got_key.transform[3], got_key.transform[7], got_key.transform[11]), (2.0, 1.5, -3.0), 1e-3),
            f"{(got_key.transform[3], got_key.transform[7], got_key.transform[11])}",
        )

        got_fill = by_name["fill_dir"]
        check(f"{name} fill kind", got_fill.kind == "directional", got_fill.kind)
        check(f"{name} fill intensity", abs(got_fill.intensity - 0.75) <= 1e-3, f"{got_fill.intensity}")

        print("LIGHT-ROUNDTRIP-OK")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if _FAILURES:
            raise SystemExit(f"FAILED ({len(_FAILURES)}): {', '.join(_FAILURES)}")


if __name__ == "__main__":
    main()
