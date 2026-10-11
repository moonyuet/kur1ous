"""Stress test: does Max's animation_targets find every joint, including the children?

Run: python tools/probe.py max tools/probes/max_animation_targets.py   (read ALL of it)

animation_targets reads each node on its own to learn its name, and Max's read_skeleton composes a
parent - so the case worth testing is a child read without its parent in the list. A version that
silently skipped those would return roots only and look perfectly healthy.
"""
import sys

sys.path.insert(0, r"D:\kur1ous\python")
import pymxs

rt = pymxs.runtime
from kur1ous.dcc.max import _PLUGIN

FAILURES = []


def check(label, condition, detail=""):
    print(f"CHECK {label}: {'ok  ' if condition else 'FAIL'} {detail}", flush=True)
    if not condition:
        FAILURES.append(label)


created = _PLUGIN.import_rig(r"D:\kur1ous\tests\fixtures\hero_rig.krsr")
print(f"TARGETS created {sorted(created)}", flush=True)

step = "all three, from the imported handles"
targets = _PLUGIN.animation_targets(list(created.values()))
print(f"TARGETS {step}: {sorted(targets)}", flush=True)
check("every joint is found, children included", sorted(targets) == ["arm_l", "hip", "spine"], str(sorted(targets)))
check("each name maps to its own node",
      len({rt.classOf(node).__hash__() if hasattr(rt.classOf(node), "__hash__") else id(node) for node in targets.values()}) == 3
      or len(set(targets.values())) == 3, "three distinct handles")

# The stress case: a child with its parent missing from the list. Max composes a parent to read a
# joint's local transform, so this is where a version that skips what it cannot read shows up.
child_only = _PLUGIN.animation_targets([created["arm_l"]])
print(f"TARGETS child alone: {sorted(child_only)}", flush=True)
check("a child read without its parent is still found", sorted(child_only) == ["arm_l"], str(sorted(child_only)))

grandchild_only = _PLUGIN.animation_targets([created["spine"]])
check("the middle joint alone is still found", sorted(grandchild_only) == ["spine"], str(sorted(grandchild_only)))

# An empty selection is not a crash, and neither is something that is not a joint.
check("an empty selection returns nothing", _PLUGIN.animation_targets([]) == {}, "empty")
check("a non-joint selection returns nothing",
      _PLUGIN.animation_targets([rt.Box()]) == {}, "a box is not a bone")

print("CHECK-OK" if not FAILURES else "CHECK-FAILED: " + "; ".join(FAILURES))
print("PROBE-OK" if not FAILURES else "PROBE-FAILED")
sys.exit(0 if not FAILURES else 1)
