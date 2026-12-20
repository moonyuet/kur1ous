"""3ds Max's export side: capture materials back into a look plus payloads.

    3dsmaxbatch.exe tests/dcc/max_look_export.py -v 1 -listenerlog <log>

Like Maya's suite, this builds its scene with the real writer (`_apply_material_def`) and then
assigns the material to an object, because `sceneMaterials` is the scene's library: a material
nothing uses is out of scope by definition.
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

import pymxs  # noqa: E402

rt = pymxs.runtime

from kur1ous.dcc._look import MaterialDef  # noqa: E402
from kur1ous.dcc.max import _apply_material_def, export_look  # noqa: E402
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


def close(actual, expected, tolerance=0.02):
    return len(actual) == len(expected) and all(
        abs(a - b) <= tolerance for a, b in zip(actual, expected)
    )


def main():
    root = tempfile.mkdtemp(prefix="kur1ous_max_look_export_")
    try:
        image = os.path.join(root, "skin_albedo.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)

        skin, skin_notes = _apply_material_def(
            rt,
            "skin",
            MaterialDef(
                values={"color": [0.8, 0.55, 0.4], "roughness": 0.35, "metallic": 0.1},
                textures={"color": image, "normal": image, "bump": image, "displacement": image},
            ),
        )
        cloth, cloth_notes = _apply_material_def(
            rt, "cloth", MaterialDef(values={"color": [0.2, 0.4, 0.6], "metallic": 0.0})
        )
        check("the writer produced both materials", skin is not None and cloth is not None,
              f"{skin_notes} {cloth_notes}")

        # In the scene, so `sceneMaterials` sees them.
        box = rt.Box()
        box.material = skin
        sphere = rt.Sphere()
        sphere.material = cloth

        # A MultiMaterial's sub-materials are the real materials; the container itself is not one.

        sub_a, _ = _apply_material_def(rt, "sub_a", MaterialDef(values={"color": [1.0, 0.0, 0.0]}))

        sub_b, _ = _apply_material_def(rt, "sub_b", MaterialDef(values={"color": [0.0, 1.0, 0.0]}))

        multi = rt.multiMaterial(numsubs=2)

        multi.name = "multi"

        multi.materialList[1] = sub_a

        multi.materialList[2] = sub_b

        multi_box = rt.Box()

        multi_box.material = multi


        captured = os.path.join(root, "captured.krsz")
        store = export_look(captured)
        check(
            "export_look captures the scene's materials",
            {"skin", "cloth"}.issubset(set(store.names())),
            f"{store.names()}",
        )

        payload = store.by_name("skin")
        check(
            "a map comes back from the map property's filename",
            payload is not None and payload.textures.get("color", "").lower().endswith("skin_albedo.png"),
            f"{payload.textures if payload else None}",
        )
        # On `cloth`, not `skin`: skin's colour *is* the map, so the reader rightly puts it in
        # textures and leaves no colour value for that channel.
        cloth_payload = store.by_name("cloth")
        check(
            "a colour with no map over it comes back as three components, normalised off 0..255",
            cloth_payload is not None
            and close([float(v) for v in cloth_payload.values.get("color", [])], [0.2, 0.4, 0.6]),
            f"color={cloth_payload.values.get('color') if cloth_payload else None}",
        )
        check(
            "the channel a map drives is not also reported as a value",
            payload is not None and "color" not in payload.values and "color" in payload.textures,
            f"values={sorted(payload.values) if payload else None} "
            f"textures={sorted(payload.textures) if payload else None}",
        )
        check(
            "scalar properties come back as scalars",
            payload is not None
            and abs(float(payload.values["roughness"]) - 0.35) < 0.02
            and abs(float(payload.values["metallic"]) - 0.1) < 0.02,
            f"roughness={payload.values.get('roughness')} metallic={payload.values.get('metallic')}"
            if payload
            else None,
        )
        check(
            "the hint names the material class this build gave us",
            payload is not None and "Material" in payload.shader,
            f"{payload.shader if payload else None}",
        )

        check(

            "normal, bump and displacement maps come back",

            payload is not None

            and {"normal", "bump", "displacement"}.issubset(payload.textures),

            f"{sorted(payload.textures) if payload else None}",

        )

        check(

            "MultiMaterial sub-materials are captured",

            {"sub_a", "sub_b"}.issubset(set(store.names())),

            f"{store.names()}",

        )

        check(

            "the MultiMaterial container is not captured as a material",

            "multi" not in set(store.names()),

            f"{store.names()}",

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
    print("3ds Max look export: all checks passed")
    sys.exit(0)


main()
