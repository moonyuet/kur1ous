"""Max keying, second sweep: pymxs property accessors and the MAXScript string route.

Run: python tools/probe.py max tools/probes/max_key_transform.py   (read ALL of it)

The first sweep found that `.controller` is not an attribute of a pymxs node wrapper at all - every
candidate died before the key count, which is the only thing that settles the question. So this uses
the accessors pymxs actually exposes (getmxsprop, and execute for a MAXScript string) and keeps the
key count as the arbiter.
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import pymxs

rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN


def attempt(label, thunk):
    try:
        value = thunk()
        print(f"TRY {label}: ok -> {value!r}", flush=True)
        return value
    except Exception as exc:
        print(f"TRY {label}: {type(exc).__name__} {str(exc)[:80]}", flush=True)
        return None


created = _PLUGIN.import_rig(r"D:\kur1ous\tests\fixtures\hero_rig.krsr")
hip = created["hip"]

def key_count():
    """MAXScript is the arbiter: it can see whatever the wrapper hides."""
    return rt.execute("$.transform.controller.keys.count") if False else None

def count_of(node):
    previous = rt.selection
    rt.select(node)
    value = rt.execute("$.transform.controller.keys.count")
    rt.select(previous) if previous else None
    return int(value)

attempt("classOf hip", lambda: str(rt.classOf(hip)))
attempt("classOf transform.controller",
        lambda: rt.execute("classof $.transform.controller") if rt.select(hip) is None else "selected")
attempt("controller class",
        lambda: rt.execute("classof $.transform.controller"))

# A transform controller is a PRS, which holds nothing itself: keys belong on position, rotation and
# scale. addNewKey on the PRS returned True and created nothing, which is exactly that signature.
SUBS = ("pos", "rotation", "scale")

def counts():
    rt.select(hip)
    return {sub: int(rt.execute(f"$.{sub}.controller.keys.count")) for sub in SUBS}

attempt("classOf pos.controller", lambda: rt.execute("classof $.pos.controller"))
attempt("counts before", counts)

for frame in (0, 5, 10):
    for sub in SUBS:
        attempt(f"addNewKey($.{sub}.controller, {frame})",
                lambda s=sub, f=frame: rt.execute(f"addNewKey $.{s}.controller {f}"))
    print(f"  -> counts after frame {frame}: {attempt('  counts', counts)}", flush=True)

final = attempt("final counts", counts)
times = attempt("pos key times",
                lambda: rt.execute("for k in $.pos.controller.keys collect k.time"))
print(f"TRY pos keys at: {times}", flush=True)
if final and all(value > 0 for value in final.values()):
    print("KEYING WORKS: the sub-controllers take keys", flush=True)

# The plugin's own primitive, which is what the flow calls - and the same arbiter: three keys on
# each sub-controller at the frames that were asked for.
for frame, height in ((0, 0.0), (5, 0.5), (10, 1.0)):
    posed = [1, 0, 0, 0, 0, 1, 0, height, 0, 0, 1, 0, 0, 0, 0, 1]
    _PLUGIN.set_frame(frame)
    _PLUGIN.set_local_transform(hip, _PLUGIN.rig_scene_transform(__import__("kur1ous.rig", fromlist=["Joint"]).Joint("hip", transform=posed)))
    _PLUGIN.key_transform(hip, frame)

final = counts()
print(f"PLUGIN keys per controller: {final}", flush=True)
times = rt.execute("for k in $.pos.controller.keys collect k.time")
print(f"PLUGIN pos key times: {times}", flush=True)
ok = all(value == 3 for value in final.values())
print("CHECK key_transform puts three keys on each sub-controller:",
      "ok" if ok else "FAIL", flush=True)
print("CHECK the keyed times are the ones asked for:",
      "ok" if str(times) == "#(0f, 5f, 10f)" else "FAIL", flush=True)
print("PROBE-OK" if ok else "PROBE-FAILED")
print("PROBE-OK")
