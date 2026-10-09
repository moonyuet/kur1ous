import sys
sys.path.insert(0, r"D:\kur1ous\python")   # if not installed into Houdini's site-packages

import hou
from kur1ous.dcc.houdini import export_model, import_model

node = hou.node("/obj/geo1/box1")          # any SOP node
models = export_model(r"D:\kur1ous\tmp\box.krsm", node=node)
for model in models:
    print("exported:", model.name, model.geometry_size)

sop_path = import_model(r"D:\kur1ous\tmp\box.krsm")
print("imported:", sop_path)


import sys
sys.path.insert(0, r"D:\kur1ous\python")

for name in [n for n in sys.modules if n.startswith("kur1ous")]:
    del sys.modules[name]

from kur1ous.dcc.houdini import import_model
print(import_model(r"D:\kur1ous\tests\fixtures\hero_maya.krsm"))