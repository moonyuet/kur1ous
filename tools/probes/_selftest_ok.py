"""A probe that succeeds, so the harness has something to call ok.

Run: python tools/probe.py houdini tools/probes/_selftest_ok.py
"""
import sys
sys.path.insert(0, r"D:\kur1ous\python")
import hou
print("PROBE houdini version:", hou.applicationVersion())
print("PROBE-OK")
