"""A layout captured in one DCC and applied in another — §3.1's acceptance test.

    $env:KUR1OUS_LAYOUT_DIR = <some directory>
    mayapy  tests/dcc/cross_layout_roundtrip.py     # capture
    blender -b --factory-startup --python tests/dcc/cross_layout_roundtrip.py   # apply

Maya builds ``hero`` two metres up with ``crate`` parented one metre along X, captures the
hierarchy with ``export_model(..., layout=True)`` — geometry left in object space, local
transforms recorded — and Blender applies that layout and checks where things landed.

Canonical Y-up metres cross into Blender's Z-up scene and centimetres into metres, so this
is the axis and unit conversion exercised in both directions by two different hosts. The
same script serves both, picking its half from which host module is importable.
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)

#: Where the capture lands and the apply reads from.
DIRECTORY = os.environ.get("KUR1OUS_LAYOUT_DIR")

#: What the layout must say, in canonical metres.
HERO_WORLD = (0.0, 2.0, 0.0)
CRATE_WORLD = (1.0, 2.0, 0.0)


def _host() -> str:
    try:
        import maya.standalone  # noqa: F401
    except ImportError:
        return "blender"
    return "maya"


def _close(actual, expected, tolerance=1e-4) -> bool:
    return len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    )


def capture_in_maya() -> int:
    """Build the nested scene and capture it as a ``.krsly``."""
    import maya.standalone

    maya.standalone.initialize(name="python")

    from maya import cmds

    import kur1ous

    if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
        raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

    from kur1ous.dcc.maya import export_model

    cmds.file(new=True, force=True)
    hero = cmds.polyCube(name="hero")[0]
    crate = cmds.polyCube(name="crate")[0]
    cmds.parent(crate, hero)
    cmds.xform(hero, translation=(0, 200, 0))  # 2 m up, in centimetres
    cmds.xform(crate, translation=(100, 0, 0))  # 1 m along X, local to hero
    cmds.select(hero, replace=True)

    models = export_model(os.path.join(DIRECTORY, "set.krsm"), layout=True)
    layout_path = os.path.join(DIRECTORY, "set.krsly")
    print(
        f"  [ok  ] maya captured {len(models)} model(s) and "
        f"{'a layout' if os.path.exists(layout_path) else 'NO layout'}"
    )
    return 0 if os.path.exists(layout_path) else 1


def apply_in_blender() -> int:
    """Apply the captured layout and check the result."""
    import bpy

    import kur1ous

    if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
        raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

    from kur1ous.dcc.blender import import_layout

    created = import_layout(os.path.join(DIRECTORY, "set.krsly"))
    view_layer = getattr(bpy.context, "view_layer", None)
    if view_layer is not None:
        view_layer.update()

    def canonical(vector):
        """Blender's Z-up scene position back to canonical Y-up metres."""
        return (vector[0], vector[2], -vector[1])

    hero = canonical(list(created["hero"].matrix_world.translation))
    crate = canonical(list(created["crate"].matrix_world.translation))
    parent = created["crate"].parent

    checks = [
        ("both layout nodes exist", sorted(created) == ["crate", "hero"]),
        (
            "the root landed 2 m up",
            _close(hero, HERO_WORLD),
            f"{[round(v, 4) for v in hero]} m",
        ),
        (
            "the child kept its local offset through the parent",
            _close(crate, CRATE_WORLD),
            f"{[round(v, 4) for v in crate]} m",
        ),
        (
            "the child is parented to the node named as its parent",
            parent is created["hero"],
            parent.name if parent else None,
        ),
    ]

    failures = []
    for label, condition, *detail in checks:
        print(f"  [{'ok  ' if condition else 'FAIL'}] {label}"
              + (f" :: {detail[0]}" if detail else ""))
        if not condition:
            failures.append(label)
    if failures:
        print(f"  cross-DCC layout round trip FAILED ({len(failures)}): " + "; ".join(failures))
        return 1
    print("  cross-DCC layout round trip: all checks passed")
    return 0


def main() -> int:
    if not DIRECTORY:
        raise SystemExit("set KUR1OUS_LAYOUT_DIR to a directory first")
    os.makedirs(DIRECTORY, exist_ok=True)
    return capture_in_maya() if _host() == "maya" else apply_in_blender()


sys.exit(main())
