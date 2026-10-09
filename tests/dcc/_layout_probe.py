"""Shared fixture for the per-DCC layout tests.

The layout used everywhere:

* ``hero`` (model ``hero``) at canonical (0, 0, 2) m;
* ``prop`` (model ``crate``) parented to ``hero`` and translated (1, 0, 0.5) m *locally*.

Because the parent is itself translated, a local-vs-world mix-up shows up immediately: the
prop's world position must be (1, 0, 2.5) m against the hero's (0, 0, 2) m, while the
offset between them stays the local (1, 0, 0.5) m.
"""

from __future__ import annotations

import os

#: Canonical-space translations in metres.
PARENT = (0.0, 0.0, 2.0)
LOCAL = (1.0, 0.0, 0.5)
#: Where the child must end up in canonical metres.
PROP_WORLD = (1.0, 0.0, 2.5)


def build_layout(path, models=("hero", "crate")):
    """Write the fixture layout, referencing ``models`` by name."""
    from kur1ous.layout import IDENTITY, Layout, LayoutNode

    def moved(x, y, z):
        matrix = list(IDENTITY)
        matrix[3], matrix[7], matrix[11] = x, y, z
        return matrix

    hero, crate = models
    layout = Layout(
        name="set",
        nodes=[
            LayoutNode(name="hero", model=hero, transform=moved(*PARENT)),
            LayoutNode(name="prop", model=crate, parent="hero", transform=moved(*LOCAL)),
        ],
    )
    layout.save(path)
    return path


def scene_delta_to_canonical(delta, metres_per_unit, scene_up):
    """A world-space offset measured in a DCC, converted back to canonical metres.

    Written here rather than reusing ``kur1ous.dcc._layout`` so the test does not check the
    converter with the converter. Canonical -> scene is ``(x, y, z) -> (x, -z, y)`` for a
    Z-up scene, so the inverse is ``(a, b, c) -> (a, c, -b)``.
    """
    metres = [value * metres_per_unit for value in delta]
    if scene_up == "Y":
        return tuple(metres)
    return (metres[0], metres[2], -metres[1])


def build_empty_parent_layout(path, model="crate"):
    """A layout whose parent is a *pure transform* — no model at all.

    This is the empty a layout hangs children on (report §3.1 proposal 2): the parent sits
    at +2 m on Y and the child, 1 m along X locally, must therefore end at (1, 0, 2) m.
    """
    from kur1ous.layout import IDENTITY, Layout, LayoutNode

    parent = list(IDENTITY)
    parent[7] = 2.0
    child = list(IDENTITY)
    child[3] = 1.0

    layout = Layout(
        name="rig_set",
        nodes=[
            LayoutNode(name="rig", model=None, transform=parent),
            LayoutNode(name="crate_01", model=model, parent="rig", transform=child),
        ],
    )
    layout.save(path)
    return path


#: Where the child of ``build_empty_parent_layout`` must end up, in canonical metres.
#: The parent is translated on **Y** (``matrix[7]`` is the column-vector Y component), so
#: the child lands 1 m out and 2 m up.
EMPTY_PARENT_CHILD_WORLD = (1.0, 2.0, 0.0)


def close(actual, expected, tolerance=1e-4):
    return len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    )


def make_models(directory, export_one, names=("hero", "crate")):
    """Export one file per model name; ``export_one(name, path)`` builds the scene."""
    written = {}
    for name in names:
        path = os.path.join(directory, f"{name}.krsm")
        export_one(name, path)
        written[name] = path
    return written
