"""A probe that fails without a non-zero exit: the case the sentinel exists for.

It catches its own exception, so the host reports success and any harness that only reads the
exit code calls this a pass. Prints no PROBE-OK.

Run: python tools/probe.py houdini tools/probes/_selftest_quiet_failure.py
"""
import sys, traceback
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import hou

print("PROBE about to fail quietly")
try:
    hou.node("/obj").createNode("still_not_a_type", "nope")
except Exception:
    traceback.print_exc()
print("PROBE reached the end without saying ok")
sys.exit(0)
