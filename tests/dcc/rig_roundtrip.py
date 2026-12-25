"""Skeleton hand-off in any host: create the `.krsr` fixture, then read it back.

    mayapy tests/dcc/rig_roundtrip.py
    blender -b --factory-startup --python tests/dcc/rig_roundtrip.py
    hython tests/dcc/rig_roundtrip.py
    3dsmaxbatch.exe tests/dcc/rig_roundtrip.py -v 1 -listenerlog <log>

Host-agnostic like `camera_roundtrip.py`: one file proves the same thing everywhere - the
committed fixture can be created with its hierarchy and its local transforms intact, and read
back into the same rig. A host without skeleton support reports a skip, not a failure.

The transform comparison is on canonical `[3]`, `[7]`, `[11]` - the fourth column, where the family
puts a translation. Reading the wrong three elements is exactly how the rig arc's first placement
bug hid: the fixture had its translations in the last row, and every format test passed because
bytes are self-consistent either way.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
_FIXTURES = os.path.join(_ROOT, "tests", "fixtures")
for path in (_PYTHON, _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.rig import Rig  # noqa: E402

_TRANSLATION = (3, 7, 11)
_FAILURES: list = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def host():
    """The running host: its name, module and a select helper."""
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

        # Exercise the non-metre path: child bone translations must come back in canonical metres.
        bpy.context.scene.unit_settings.scale_length = 0.01

        def select_blender(nodes):
            for obj in bpy.context.selected_objects:
                obj.select_set(False)
            for obj in nodes:
                if hasattr(obj, "select_set"):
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


def close(actual, expected, tolerance=1e-3):
    return len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    )


def main():
    name, module, select = host()
    fixture = os.path.join(_FIXTURES, "hero_rig.krsr")
    expected = Rig.load(fixture)

    if not hasattr(module, "import_rig"):
        print(f"  {name} has no skeleton integration - skipped")
        sys.exit(0)
    try:
        created = module.import_rig(fixture)
    except NotImplementedError as exc:
        print(f"  {name} reports skeletons as not implemented ({exc}) - skipped")
        sys.exit(0)

    root = tempfile.mkdtemp(prefix=f"kur1ous_rig_{name}_")
    try:
        check(
            "every joint in the fixture was created",
            sorted(created) == sorted(joint.name for joint in expected.joints),
            f"{sorted(created)}",
        )
        select(created.values())
        written = os.path.join(root, "read_back.krsr")
        rig = module.export_rig(written, name="hero_rig")
        if not rig.joints:
            # Blender's joints are edit bones until the armature leaves edit mode, so a
            # selection of them is not a selection of skeletons; fall back to the scene.
            rig = module.export_rig(written, name="hero_rig", selection=[])

        check(
            "the hierarchy survives, parents intact",
            [(joint.name, joint.parent) for joint in rig.order()]
            == [(joint.name, joint.parent) for joint in expected.order()],
            f"{[(j.name, j.parent) for j in rig.order()]}",
        )
        by_name = {joint.name: joint for joint in rig.joints}
        for joint in expected.joints:
            read = by_name.get(joint.name)
            check(
                f"joint {joint.name!r} kept its local transform",
                read is not None
                and close(
                    [read.transform[i] for i in _TRANSLATION],
                    [joint.transform[i] for i in _TRANSLATION],
                ),
                f"{[round(read.transform[i], 4) for i in _TRANSLATION]} vs "
                f"{[round(joint.transform[i], 4) for i in _TRANSLATION]}"
                if read
                else "missing",
            )
        reloaded = Rig.load(written)
        check(
            "the written rig loads again",
            reloaded.name == "hero_rig" and len(reloaded.joints) == len(expected.joints),
            f"{len(reloaded.joints)} of {len(expected.joints)} joints",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"{name} rig round trip: all checks passed")
    sys.exit(0)


main()
