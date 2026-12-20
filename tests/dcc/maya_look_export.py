"""Maya's export side: capture materials back into a look plus payloads.

    mayapy tests/dcc/maya_look_export.py

Unlike the Houdini and Blender suites, this one builds its scene with the *real writer* —
`_apply_material_def` — so the reader is checked against the exact material the write path
produces, not against a hand-built approximation of it.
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

import maya.standalone  # noqa: E402

maya.standalone.initialize(name="python")

from maya import cmds  # noqa: E402

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.maya import _apply_material_def, export_look  # noqa: E402
from kur1ous.look import Look  # noqa: E402
from kur1ous.store import MaterialStore  # noqa: E402

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)

_FAILURES = []


def check(label, condition, detail=""):
    status = "ok  " if condition else "FAIL"
    if not condition:
        _FAILURES.append(label)
    print(f"  [{status}] {label}{(' :: ' + detail) if detail else ''}")


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_maya_look_export_")
    try:
        image = os.path.join(root, "skin_albedo.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)

        _apply_material_def(
            cmds,
            "skin",
            MaterialDef(
                values={"color": [0.8, 0.55, 0.4], "roughness": 0.35, "metallic": 0.1},
                textures={"color": image, "normal": image, "displacement": image},
            ),
        )
        # A colour with no texture over it, so the value itself is what comes back.
        _apply_material_def(
            cmds,
            "cloth",
            MaterialDef(
                values={"color": [0.2, 0.4, 0.6], "metallic": 0.0},
                textures={"bump": image},
            ),
        )

        captured = os.path.join(root, "captured.krsz")
        store = export_look(captured)
        check(
            "export_look captures the materials the writer made",
            {"skin", "cloth"}.issubset(set(store.names())),
            f"{store.names()}",
        )

        payload = store.by_name("skin")
        check(
            "a texture comes back from the file node's name, not the attribute's value",
            payload is not None and payload.textures.get("color", "").endswith("skin_albedo.png"),
            f"{payload.textures if payload else None}",
        )
        cloth = store.by_name("cloth")
        check(
            "a colour attribute comes back as three components, with the values that went in",
            cloth is not None
            and [round(float(v), 3) for v in cloth.values.get("color", [])] == [0.2, 0.4, 0.6],
            f"color={cloth.values.get('color') if cloth else None}",
        )
        check(
            "scalar attributes come back as scalars",
            payload is not None
            and abs(float(payload.values["roughness"]) - 0.35) < 1e-4
            and abs(float(payload.values["metallic"]) - 0.1) < 1e-4,
            f"roughness={payload.values.get('roughness')} metallic={payload.values.get('metallic')}"
            if payload
            else None,
        )
        check(
            "the hint is the shader type the writer chose, which maps back on the way in",
            payload is not None and payload.shader == "standardSurface",
            f"{payload.shader if payload else None}",
        )

        check(

            "the normal map comes back",

            payload is not None and payload.textures.get("normal", "").endswith("skin_albedo.png"),

            f"{payload.textures if payload else None}",

        )

        check(

            "the displacement map comes back",

            payload is not None

            and payload.textures.get("displacement", "").endswith("skin_albedo.png"),

            f"{payload.textures if payload else None}",

        )

        check(

            "the bump map comes back",

            cloth is not None and cloth.textures.get("bump", "").endswith("skin_albedo.png"),

            f"{cloth.textures if cloth else None}",

        )


        look = Look.load(captured)
        bound = [binding.material_hash.hex() for binding in look.bindings]
        reopened = MaterialStore(os.path.join(root, "captured_materials"))
        check(
            "the captured look resolves against a fresh store with nothing missing",
            {"skin", "cloth"}.issubset({binding.slot for binding in look.bindings})
            and reopened.missing(bound) == [],
            f"{[binding.slot for binding in look.bindings]}",
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    if _FAILURES:
        print(f"FAILED ({len(_FAILURES)}): " + "; ".join(_FAILURES))
        sys.exit(1)
    print("maya look export: all checks passed")
    sys.exit(0)


main()
