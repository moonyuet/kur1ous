"""Standalone Nuke smoke test for the kur1ous DCC bridge.

Run from Nuke's Script Editor, or headless with ``nuke -t import_nuke.py``.
It imports a ``.krsm`` + ``.krsgeo`` pair as a ReadGeo node, then exports that
node back out to a second ``.krsm`` to prove the round-trip.
"""

import sys

SRC = r"D:\kur1ous\python"
sys.path[:] = [p for p in sys.path if p.lower() != SRC.lower()]
sys.path.insert(0, SRC)
for _name in [n for n in sys.modules if n.startswith("kur1ous")]:
    del sys.modules[_name]              # must run BEFORE any kur1ous import

from kur1ous.dcc.nuke import export_model, import_model

path = r"D:\kur1ous\tmp\testcube.krsm"

node = import_model(path)
print("imported:", node.name(), "| file:", node["file"].value())

out = r"D:\kur1ous\tmp\testcube_from_nuke.krsm"
model = export_model(out, node=node)
print("exported:", model.name, model.geometry_size, "bytes")
