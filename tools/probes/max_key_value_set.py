"""addNewKey returns a key: can its value be set from the pose, and does a plain object animate?

Run: python tools/probe.py max tools/probes/max_key_value_set.py   (read ALL of it)
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import pymxs

rt = pymxs.runtime
FAILURES = []


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


def read_z(nodesel):
    return round(float(rt.execute("(local p = $.pos; p.z as float)")), 4)


def read_z_at(frame):
    rt.execute("at time {} (global __z = $.pos.z)".format(frame))
    return round(float(rt.execute("__z as float")), 4)


def trial(label, factory):
    rt.execute("delete objects")
    node = factory()
    rt.select(node)
    heights = {0: 0.0, 8: 0.1, 15: 0.2}
    for frame, value in heights.items():
        rt.execute("sliderTime = {}".format(frame))
        rt.execute("$.pos.z = {}".format(value))
        # The key is created first, then its value is set from the pose: addNewKey initializes from
        # the curve, which is why every key came back holding the final pose.
        try:
            rt.execute("(local k = addNewKey $.pos.controller {}; k.value.z = {})".format(frame, value))
            form = "addNewKey + k.value.z"
        except Exception as exc:
            print(f"  {label}: addNewKey form failed {type(exc).__name__}", flush=True)
            rt.execute("addNewKey $.pos.controller {}".format(frame))
            form = "addNewKey only"
    values = [read_z_at(frame) for frame in (0, 8, 15)]
    print(f"  {label} [{form}]: heights {values}", flush=True)
    check(f"{label} animates", len(set(values)) > 1, str(values))


trial("dummy", lambda: rt.Point())
trial("bone", lambda: rt.BoneSys.createBone(rt.Point3(0, 0, 0), rt.Point3(0, 0, 1), rt.Point3(1, 0, 0)))
print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
