"""A Max probe that deliberately omits the sentinel - the negative control for the listener log.

Run: python tools/probe.py max tools/probes/_selftest_max_no_sentinel.py
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "python")))
print("PROBE max did some work and stopped early")
