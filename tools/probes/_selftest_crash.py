"""A probe that deliberately fails, to show what the harness does about it.

Run: python tools/probe.py houdini tools/probes/_selftest_crash.py
"""
import sys
import os

print("PROBE this probe is fine up to here")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import hou

# The shape of failure that started this: an exception whose text does not say "Error" and would
# slip past a Select-String filter looking for one.
node = hou.node("/obj").createNode("does_not_exist_type", "nope")
print("PROBE-OK")
