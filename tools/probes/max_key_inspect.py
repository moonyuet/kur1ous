"""What do the keys actually hold, and what are the controller\'s properties called?

Run: python tools/probe.py max tools/probes/max_key_inspect.py   (read ALL of it)
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import pymxs

rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN
from kur1ous.rig import Joint

FIXTURE = r"D:\kur1ous\tests\fixtures\hero_rig.krsr"


def pose(hip, frame, value):
    canonical = [1, 0, 0, 0, 0, 1, 0, value, 0, 0, 1, 0, 0, 0, 0, 1]
    _PLUGIN.set_frame(frame / 30.0)
    _PLUGIN.set_local_transform(hip, _PLUGIN.rig_scene_transform(Joint("hip", transform=canonical)), None)


def report(label, hip):
    rt.select(hip)
    rt.execute("showProperties $.pos.controller")
    print(f"INSPECT {label} pos.controller.count: {rt.execute('$.pos.controller.count')}", flush=True)
    print(f"INSPECT {label} transform.controller class: {rt.execute('classof $.transform.controller')}", flush=True)
    rt.execute("showProperties $.transform.controller")
    # try each axis controller by index
    for axis in (1, 2, 3):
        try:
            count = int(rt.execute("$.pos.controller[{}].keys.count".format(axis)))
            values = rt.execute(
                "(local c = $.pos.controller[{}]; local s = \"\"; "
                "for i = 1 to c.keys.count do s += ((getKey c i).value as string) + \"|\"; s)".format(axis)
            )
            print(f"INSPECT axis {axis}: {count} keys, values {values}", flush=True)
        except Exception as exc:
            print(f"INSPECT axis {axis}: {type(exc).__name__} {str(exc)[:70]}", flush=True)


rt.execute("delete objects")
created = _PLUGIN.import_rig(FIXTURE)
hip = created["hip"]
pos(hip, 0, 0.0) if False else None
for frame, value in ((0, 0.0), (8, 0.1), (15, 0.2)):
    pose(hip, frame, value)
    rt.execute("animate on (at time {} ($.transform = {}))".format(frame, str(rt.execute("$.transform"))))
report("after pose+animate", hip)
print("PROBE-OK")
sys.exit(0)
