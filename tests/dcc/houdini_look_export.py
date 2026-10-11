"""Houdini's export side: capture /mat back into a look plus material payloads.

    hython tests/dcc/houdini_look_export.py

Materials are read back through the same profile table that writes them, so this checks the pair
against each other rather than against a fixture: create a Principled node by hand, capture it,
and assert the payload carries the channels and the profile name a store can hand to any host.
The scene needs no geometry — `export_look` reads `/mat`, which is where a Houdini material lives.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
for path in (_PYTHON, _HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.look import Look  # noqa: E402
from kur1ous.store import MaterialStore  # noqa: E402
from kur1ous.dcc.houdini import export_look  # noqa: E402

import hou  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_hou_look_export_")
    try:
        folder = hou.node("/mat")
        skin = folder.createNode("principledshader::2.0", "skin")
        skin.parm("basecolorr").set(0.8)
        skin.parm("basecolorg").set(0.55)
        skin.parm("basecolorb").set(0.4)
        skin.parm("rough").set(0.35)
        skin.parm("metallic").set(0.1)
        skin.parm("basecolor_texture").set("skin_albedo.png")
        skin.parm("basecolor_useTexture").set(1)
        eyes = folder.createNode("mtlxstandard_surface", "eyes")
        eyes.parm("specular_roughness").set(0.15)

        captured = os.path.join(root, "captured.krsz")
        store = export_look(captured)
        check("export_look captures both materials", sorted(store.names()) == ["eyes", "skin"],
              f"{store.names()}")

        payload = store.by_name("skin")
        check(
            "a colour channel comes back as three components",
            payload is not None and [round(float(v), 3) for v in payload.values["color"]]
            == [0.8, 0.55, 0.4],
            f"{payload.values.get('color') if payload else None}",
        )
        check(
            "scalar channels come back as scalars",
            payload is not None
            and abs(float(payload.values["roughness"]) - 0.35) < 1e-4
            and abs(float(payload.values["metallic"]) - 0.1) < 1e-4,
            f"roughness={payload.values.get('roughness')} metallic={payload.values.get('metallic')}"
            if payload
            else None,
        )
        check(
            "a texture comes back from the texture parm",
            payload is not None and payload.textures.get("color") == "skin_albedo.png",
            f"{payload.textures if payload else None}",
        )
        check(
            "the payload names the profile it was built as, so the hint round-trips",
            payload is not None and payload.shader == "principled",
            f"{payload.shader if payload else None}",
        )
        named = [material for material in store.names() if material == "eyes"]
        materialx = MaterialStore(os.path.join(root, "captured_materials")).by_name("eyes")
        check(
            "a MaterialX material captures through its own profile",
            materialx is not None
            and materialx.shader == "materialx"
            and abs(float(materialx.values["roughness"]) - 0.15) < 1e-4,
            f"{materialx.shader if materialx else None} {materialx.values if materialx else None}",
        )

        look = Look.load(captured)
        bound = [binding.material_hash.hex() for binding in look.bindings]
        reopened = MaterialStore(os.path.join(root, "captured_materials"))
        check(
            "the captured look resolves against a fresh store with nothing missing",
            sorted(binding.slot for binding in look.bindings) == ["eyes", "skin"]
            and reopened.missing(bound) == [],
            f"{[binding.slot for binding in look.bindings]}",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("houdini look export: all checks passed")
    sys.exit(0)


main()
