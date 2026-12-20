"""A probe that succeeds, so the harness has something to call ok.

Run: python tools/probe.py houdini tools/probes/_selftest_ok.py
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
import hou
print("PROBE houdini version:", hou.applicationVersion())
print("PROBE-OK")
