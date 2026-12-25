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
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.light import Light, LightRig  # noqa: E402

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)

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
        image = os.path.join(root, "light_color.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)

        key = Light("key_spot", kind="spot", intensity=3.0, color=(1.0, 0.5, 0.25), cone_angle=45.0, penumbra_angle=10.0)
        key.transform[3] = 2.0
        key.transform[7] = 1.5
        key.transform[11] = -3.0

        fill = Light("fill_dir", kind="directional", intensity=0.75, color=(0.5, 0.75, 1.0))
        point = Light("rim_point", kind="point", intensity=1.25, color=(0.2, 0.4, 1.0))
        mapped = Light(
            "mapped_point",
            kind="point",
            intensity=1.0,
            color=(1.0, 1.0, 1.0),
            color_map=image,
        )
        area = Light(
            "area_soft",
            kind="area",
            intensity=2.0,
            color=(1.0, 0.9, 0.8),
            width=1.2,
            height=0.8,
            color_temperature=4200.0,
        )
        dome = Light("dome_env", kind="dome", intensity=0.5, color=(0.3, 0.4, 0.6))
        lights = [key, fill, point, mapped, area, dome]

        source = os.path.join(root, "studio.krsx")
        LightRig("studio", lights=lights).save(source)

        created = module.import_light(source)
        check(
            f"{name} created every light",
            sorted(created) == sorted(light.name for light in lights),
            f"{sorted(created)}",
        )

        select(created.values())
        read_back = os.path.join(root, "read_back.krsx")
        rig = module.export_light(read_back)
        by_name = {light.name: light for light in rig.lights}
        check(
            f"{name} exported every light",
            sorted(by_name) == sorted(light.name for light in lights),
            f"{sorted(by_name)}",
        )

        got_key = by_name["key_spot"]
        check(f"{name} spot kind", got_key.kind == "spot", got_key.kind)
        check(f"{name} spot intensity", abs(got_key.intensity - 3.0) <= 1e-3, f"{got_key.intensity}")
        check(f"{name} spot color", close(got_key.color, (1.0, 0.5, 0.25), 1e-2), f"{got_key.color}")
        check(
            f"{name} spot cone angle",
            got_key.cone_angle is not None and abs(got_key.cone_angle - 45.0) <= 0.1,
            f"{got_key.cone_angle}",
        )
        check(
            f"{name} spot position in canonical space",
            close((got_key.transform[3], got_key.transform[7], got_key.transform[11]), (2.0, 1.5, -3.0), 1e-3),
            f"{(got_key.transform[3], got_key.transform[7], got_key.transform[11])}",
        )

        got_fill = by_name["fill_dir"]
        check(f"{name} directional kind", got_fill.kind == "directional", got_fill.kind)
        check(f"{name} directional intensity", abs(got_fill.intensity - 0.75) <= 1e-3, f"{got_fill.intensity}")
        check(f"{name} directional color", close(got_fill.color, (0.5, 0.75, 1.0), 1e-2), f"{got_fill.color}")

        got_point = by_name["rim_point"]
        check(f"{name} point kind", got_point.kind == "point", got_point.kind)
        check(f"{name} point intensity", abs(got_point.intensity - 1.25) <= 1e-3, f"{got_point.intensity}")
        check(f"{name} point color", close(got_point.color, (0.2, 0.4, 1.0), 1e-2), f"{got_point.color}")

        got_mapped = by_name["mapped_point"]
        check(f"{name} mapped point kind", got_mapped.kind == "point", got_mapped.kind)
        check(f"{name} mapped point color", close(got_mapped.color, (1.0, 1.0, 1.0), 1e-2), f"{got_mapped.color}")
        check(
            f"{name} mapped point color map",
            got_mapped.color_map is not None
            and os.path.normcase(os.path.normpath(got_mapped.color_map))
            == os.path.normcase(os.path.normpath(image)),
            f"{got_mapped.color_map}",
        )

        got_area = by_name["area_soft"]
        check(f"{name} area kind", got_area.kind == "area", got_area.kind)
        check(f"{name} area intensity", abs(got_area.intensity - 2.0) <= 1e-3, f"{got_area.intensity}")
        check(f"{name} area color", close(got_area.color, (1.0, 0.9, 0.8), 1e-2), f"{got_area.color}")
        check(
            f"{name} area width",
            got_area.width is not None and abs(got_area.width - 1.2) <= 1e-2,
            f"{got_area.width}",
        )
        check(
            f"{name} area height",
            got_area.height is not None and abs(got_area.height - 0.8) <= 1e-2,
            f"{got_area.height}",
        )
        expected_temperature = 4200.0 if name in ("blender", "max") else None
        if expected_temperature is None:
            check(
                f"{name} area color temperature is not carried (no host light property)",
                got_area.color_temperature is None,
                f"{got_area.color_temperature}",
            )
        else:
            check(
                f"{name} area color temperature",
                got_area.color_temperature is not None and abs(got_area.color_temperature - 4200.0) <= 1.0,
                f"{got_area.color_temperature}",
            )

        got_dome = by_name["dome_env"]
        # Blender has no dome light object: its adapter builds the dome as an AREA light, and it
        # reads back as an area. Every other host has a native ambient/dome light.
        expected_dome_kind = "area" if name == "blender" else "dome"
        check(f"{name} dome kind", got_dome.kind == expected_dome_kind, got_dome.kind)
        check(f"{name} dome intensity", abs(got_dome.intensity - 0.5) <= 1e-3, f"{got_dome.intensity}")
        check(f"{name} dome color", close(got_dome.color, (0.3, 0.4, 0.6), 1e-2), f"{got_dome.color}")

        if name == "maya":

            from maya import cmds


            # A parented light must read its world transform, not its local one.

            parent = cmds.group(empty=True, name="light_parent")

            cmds.setAttr(parent + ".translate", 500.0, 0.0, 0.0)

            cmds.parent(created["key_spot"], parent)

            cmds.xform(created["key_spot"], translation=(200.0, 0.0, -350.0), worldSpace=True)

            cmds.select(created["key_spot"], replace=True)

            parented = module.export_light(os.path.join(root, "parented.krsx"))

            got = next(light for light in parented.lights if "key_spot" in light.name)

            check(

                f"{name} a parented light reads its world transform",

                close(

                    (got.transform[3], got.transform[7], got.transform[11]),

                    (2.0, 0.0, -3.5),

                    1e-3,

                ),

                f"{(got.transform[3], got.transform[7], got.transform[11])}",

            )


        print("LIGHT-ROUNDTRIP-OK")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if _FAILURES:
            raise SystemExit(f"FAILED ({len(_FAILURES)}): {', '.join(_FAILURES)}")


if __name__ == "__main__":
    main()
