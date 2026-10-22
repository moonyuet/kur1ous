"""How does pymxs hand back key times? Asked rather than guessed.

Run: python tools/probe.py max tools/probes/max_key_times.py   (read ALL of it)
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import pymxs

rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN
from kur1ous.rig import Joint


def attempt(label, thunk):
    try:
        value = thunk()
        print(f"TRY {label}: ok -> {value!r} (type {type(value).__name__})", flush=True)
        return value
    except Exception as exc:
        print(f"TRY {label}: {type(exc).__name__} {str(exc)[:90]}", flush=True)
        return None


created = _PLUGIN.import_rig(r"D:\kur1ous\tests\fixtures\hero_rig.krsr")
hip = created["hip"]
rt.select(hip)
for frame in (0, 5, 10):
    for sub in ("pos", "rotation", "scale"):
        rt.execute("addNewKey $.{}.controller {}".format(sub, frame))

attempt("keys.count", lambda: int(rt.execute("$.pos.controller.keys.count")))
raw = attempt("keys object", lambda: rt.execute("$.pos.controller.keys"))
attempt("keys repr", lambda: str(raw))
attempt("iterate keys and float each",
        lambda: [float(value) for value in raw])
if raw is not None:
    attempt("first element type", lambda: type(list(raw)[0]).__name__ if len(list(raw)) else "empty")
### the alternatives ###
attempt("getKeyTime by index", lambda: rt.execute("getKeyTime $.pos.controller 1"))
attempt("all times via collect (getKeyTime)",
        lambda: rt.execute("for i = 1 to $.pos.controller.keys.count collect (getKeyTime $.pos.controller i)"))
attempt("all times as a string",
        lambda: rt.execute('(local s = ""; for i = 1 to $.pos.controller.keys.count do s += ((getKeyTime $.pos.controller i) as string) + ","; s)'))
attempt("keys[i].time via index",
        lambda: rt.execute("for i = 1 to $.pos.controller.keys.count collect ($.pos.controller.keys[i].time)"))
print("PROBE-OK")
