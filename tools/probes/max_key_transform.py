"""Which call puts keys on a Max bone? Swept, with the key count as the arbiter.

Run: python tools/probe.py max tools/probes/max_key_transform.py   (read ALL of it)

Max's API has cost the most on this host, and every answer has come from calling rather than reading
a signature - the class-name wrappers, the Skin binding, the vertex weight lists. So this tries each
plausible keying call and checks the only thing that settles it: did the node's key count grow?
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
        print(f"TRY {label}: {type(exc).__name__} {str(exc)[:90]}", flush=True)
        return None


created = _PLUGIN.import_rig(r"D:\kur1ous\tests\fixtures\hero_rig.krsr")
hip = created["hip"]

print("TRY node and controller:", flush=True)
attempt("classOf", lambda: str(rt.classOf(hip)))
attempt("transform.controller", lambda: str(rt.classOf(hip.transform.controller)))
attempt("node.transform.controller keys", lambda: rt.getPropNames(hip.transform.controller)[:12])

def key_count():
    controller = hip.transform.controller
    keys = getattr(controller, "keys", None)
    return 0 if keys is None else int(keys.count)

before = attempt("keys before", key_count)

# The candidates, each followed by the only check that settles it.
for label, thunk in (
    ("addNewKey(node.transform.controller, 0)",
     lambda: rt.addNewKey(hip.transform.controller, 0)),
    ("addNewKey(node.transform.controller, 5)",
     lambda: rt.addNewKey(hip.transform.controller, 5)),
    ("setKey(node, 10)",
     lambda: rt.setKey(hip, 10)),
    ("addNewKey(node.pos.controller, 15)",
     lambda: rt.addNewKey(hip.pos.controller, 15)),
):
    attempt(label, thunk)
    after = attempt("  keys after", key_count)
    if after is not None and before is not None and after > before:
        print(f"KEYING WORKS: {label} took the count from {before} to {after}", flush=True)
        before = after

print(f"TRY final key count: {attempt('final count', key_count)}", flush=True)
frames = attempt("key times", lambda: [round(float(rt.getKeyTime(hip.transform.controller, i)), 2)
                                       for i in range(1, key_count() + 1)])
print(f"TRY key times: {frames}", flush=True)
print("PROBE-OK")
