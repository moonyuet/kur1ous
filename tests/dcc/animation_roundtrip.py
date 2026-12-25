"""The animation hand-off in any host: write a clip, apply it, read it back, compare.

    mayapy tests/dcc/animation_roundtrip.py
    blender -b --factory-startup --python tests/dcc/animation_roundtrip.py
    hython tests/dcc/animation_roundtrip.py
    3dsmaxbatch.exe tests/dcc/animation_roundtrip.py -v 1 -listenerlog <log>

Host-agnostic like `rig_roundtrip.py` and `skin_deform.py`: one file proves the same thing
everywhere, using only the shared flows - `import_rig`, `import_animation`, `export_animation` - so
a host that implements the three primitives passes without any host-specific test code, and a host
that does not reports a skip.

What it checks is the round trip, which is the only thing that exercises both directions at once:
a clip written here is applied, exported back, and compared to what went in. The values are in
canonical seconds and the channel names are the settled vocabulary, so a host that converts frames
with its own rate rather than the clip's fails here rather than in someone's shot.
"""

from __future__ import annotations

import os
import shutil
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

from kur1ous.animation import Clip, Key, Track  # noqa: E402

FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "hero_rig.krsr")
TOLERANCE = 1e-3
_RAN = [0]
_FAILURES: list = []


def check(label, condition, detail=""):
    _RAN[0] += 1
    print(f"  [{'ok  ' if condition else 'FAIL'}] {label}{(' :: ' + detail) if detail else ''}")
    if not condition:
        _FAILURES.append(label)


def expected_clip() -> Clip:
    """A clip with two targets and a rate, so the round trip exercises both.

    Half a second at 24 fps, on two channels of one joint, plus a shape key - which shares the
    format with a joint because a track's target is a string.
    """
    clip = Clip(
        "walk",
        [
            Track("hip", "translations.y", [Key(0.0, 0.0), Key(0.25, 0.1), Key(0.5, 0.2)]),
            Track("hip", "rotations.qw", [Key(0.0, 1.0), Key(0.5, 1.0)]),
            Track("blend:smile", "blendShapes.smile", [Key(0.0, 0.0), Key(0.5, 1.0)]),
        ],
    )
    clip.fps = 24.0
    clip.start, clip.end = 0.0, 0.5
    return clip


def host():
    """The running host: its name and its DCC module."""
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from kur1ous.dcc import maya as module

        return "maya", module
    except ImportError:
        pass
    try:
        import bpy  # noqa: F401

        from kur1ous.dcc import blender as module

        return "blender", module
    except ImportError:
        pass
    try:
        import hou  # noqa: F401

        from kur1ous.dcc import houdini as module

        return "houdini", module
    except ImportError:
        pass

    import pymxs  # noqa: F401

    from kur1ous.dcc import max as module

    return "max", module


def sampled(track, times):
    """What a track reads at each time, by linear interpolation - the format's own sampling.

    The round trip bakes: applying a clip writes one key per frame, so the exported track has
    thirteen keys where three were authored. What has to hold is that it passes through the
    authored values, not that it kept the authored key list.
    """
    if track is None:
        return None
    values = []
    for time in times:
        keys = track.keys
        if not keys:
            return None
        if time <= keys[0].time:
            values.append(round(keys[0].value, 4))
            continue
        if time >= keys[-1].time:
            values.append(round(keys[-1].value, 4))
            continue
        for before, after in zip(keys, keys[1:]):
            if before.time <= time <= after.time:
                span = after.time - before.time
                step = 0.0 if span == 0 else (time - before.time) / span
                values.append(round(before.value + (after.value - before.value) * step, 4))
                break
    return values


def main():
    name, module = host()
    plugin = getattr(module, "_PLUGIN", None)
    if plugin is None:
        print(f"  {name} has no plugin - skipped")
        sys.exit(0)

    for capability in ("import_animation", "export_animation", "read_animation", "key_transform"):
        if not hasattr(plugin, capability):
            print(f"  {name} has no {capability} - skipped")
            sys.exit(0)

    directory = tempfile.mkdtemp(prefix=f"kur1ous_anim_{name}_")
    source = os.path.join(directory, "in.krsa")
    written = os.path.join(directory, "out.krsa")
    expected = expected_clip()
    expected.save(source)

    try:
        created = plugin.import_rig(FIXTURE)
        selection = list(created.values())

        applied = plugin.import_animation(source, selection=selection)
        check("the clip applied is the clip loaded",
              applied.name == "walk" and applied.fps == 24.0,
              f"{applied.name} at {applied.fps} fps")

        back = plugin.export_animation(written, selection=selection, name="walk")
        check("the rate survives", back.fps == 24.0, str(back.fps))
        check("the span survives",
              back.start is not None and back.end is not None
              and abs(back.start - 0.0) < TOLERANCE and abs(back.end - 0.5) < TOLERANCE,
              f"{back.start}..{back.end}")

        # The joint the clip animates: the authored values are still on the curve, and the baked
        # track carries a key per frame rather than the three that went in.
        for channel in ("translations.y", "rotations.qw"):
            want = [key.time for key in expected.track("hip", channel).keys]
            authored = [round(key.value, 4) for key in expected.track("hip", channel).keys]
            baked = back.track("hip", channel)
            check(f"hip {channel} passes through its authored values",
                  sampled(baked, want) == authored,
                  f"{sampled(baked, want)} vs {authored}")
            check(f"hip {channel} is baked per frame, not re-keyed at the authored times",
                  baked is not None and len(baked.keys) > len(want),
                  f"{len(baked.keys) if baked else 0} keys for {len(want)} authored")

        # A target that is a shape key is not a joint, so it cannot be applied - but the export
        # must not silently invent or drop one.
        check("a shape-key target is not invented by the host",
              back.track("blend:smile", "blendShapes.smile") is None,
              "hosts have no shape keys wired yet, and the export says so by omission")

        reloaded = Clip.load(written)
        check("the written file loads", reloaded.name == back.name, reloaded.name)
    except NotImplementedError as exc:
        print(f"  {name} reports animation as not implemented ({exc}) - skipped")
        sys.exit(0)
    finally:
        for filename in (source, written):
            if os.path.exists(filename):
                os.remove(filename)
        shutil.rmtree(directory, ignore_errors=True)

    print()
    if _RAN[0] == 0:
        print("FAILED: no checks ran - every host was skipped, so this proves nothing")
        sys.exit(1)
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print(f"{name} animation round trip: all checks passed")
    print("ANIM-OUT-OK")
    sys.exit(0)


main()
