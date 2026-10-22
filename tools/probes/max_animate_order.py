"""animate on (at time t (...)) - the documented order - with literals, then with captured poses.

Run: python tools/probe.py max tools/probes/max_animate_order.py   (read ALL of it)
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


def read_z_at(frame):
    rt.execute("at time {} (global __z2 = $.pos.z)".format(frame))
    return round(float(rt.execute("__z2 as float")), 4)


print("A: literals, animate on outside at time", flush=True)
rt.execute("delete objects")
point = rt.Point()
rt.select(point)
for frame, value in ((0, 0.0), (8, 0.1), (15, 0.2)):
    rt.execute("animate on (at time {} ($.pos = [0, 0, {}]))".format(frame, value))
print(f"  keys {rt.execute('$.pos.controller.keys.count')}", flush=True)
values = [read_z_at(frame) for frame in (0, 8, 15)]
check("literals animate with the documented order", values == [0.0, 0.1, 0.2], str(values))

print("B: captured pose, animate on outside at time", flush=True)
rt.execute("delete objects")
node = rt.BoneSys.createBone(rt.Point3(0, 0, 0), rt.Point3(0, 0, 1), rt.Point3(1, 0, 0))
rt.select(node)
for frame, value in ((0, 0.0), (8, 0.1), (15, 0.2)):
    rt.execute("sliderTime = {}".format(frame))
    rt.execute("$.pos.z = {}".format(value))
    # The components are copied into fresh values: `local p = $.pos` is a live reference that
    # re-evaluates inside `at time`, which is how the captured pose became the curve value again.
    rt.execute(
        "(local p = [$.pos.x, $.pos.y, $.pos.z]; "
        "local r = quat $.rotation.x $.rotation.y $.rotation.z $.rotation.w; "
        "local s = [$.scale.x, $.scale.y, $.scale.z]; "
        "animate on (at time {} ($.pos = p; $.rotation = r; $.scale = s)))".format(frame)
    )
values = [read_z_at(frame) for frame in (0, 8, 15)]
print(f"  keys {rt.execute('$.pos.controller.keys.count')} heights {values}", flush=True)
check("captured poses animate with the documented order", values == [0.0, 0.1, 0.2], str(values))

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
