"""MaterialX host hand-off in any host: import `.mtlx`, capture it back, export `.mtlx`.

    blender -b --factory-startup --python tests/dcc/materialx_look.py
    hython tests/dcc/materialx_look.py
    mayapy tests/dcc/materialx_look.py
    3dsmaxbatch tests/dcc/materialx_look.py -v 1 -listenerlog <log>

The host-side flow is `module.import_mtlx(...)` (build host materials from the document through the
OpenPBR profile, with `notes` for anything the host or canonical model cannot carry) and
`module.export_mtlx(directory, ...)` (write the scene's materials as `.mtlx` documents).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_PYTHON = os.path.join(_ROOT, "python")
for path in (_PYTHON, _HERE):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

import kur1ous  # noqa: E402

if not os.path.abspath(kur1ous.__file__).startswith(os.path.abspath(_PYTHON)):
    raise SystemExit(f"loading kur1ous from {kur1ous.__file__}, not the checkout")

from kur1ous import materialx  # noqa: E402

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
    print(f"  [{status}] {label}{(' :: ' + str(detail)) if detail else ''}")


def close(actual, expected, tolerance=0.02):
    return (
        actual is not None
        and len(actual) == len(expected)
        and all(abs(float(a) - float(b)) <= tolerance for a, b in zip(actual, expected))
    )


def value_close(actual, expected, tolerance=0.02):
    return actual is not None and abs(float(actual) - expected) <= tolerance


def host():
    try:
        import maya.standalone

        maya.standalone.initialize(name="python")
        from maya import cmds

        from kur1ous.dcc import maya as module

        return "maya", module, cmds
    except ImportError:
        pass
    try:
        import bpy

        from kur1ous.dcc import blender as module

        return "blender", module, bpy
    except ImportError:
        pass
    try:
        import hou

        from kur1ous.dcc import houdini as module

        return "houdini", module, hou
    except ImportError:
        pass
    import pymxs

    rt = pymxs.runtime
    from kur1ous.dcc import max as module

    return "max", module, rt


def document(image):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<materialx version="1.39">
  <image type="filename" name="skin_color">
    <input name="file" type="filename" value="{image}"/>
  </image>
  <open_pbr_surface type="surfaceshader" name="mtlx_surface">
    <input name="base_color" type="color3" nodename="skin_color"/>
    <input name="specular_roughness" type="float" value="0.35"/>
    <input name="base_metalness" type="float" value="0.2"/>
    <input name="specular_weight" type="float" value="0.6"/>
    <input name="emission_color" type="color3" value="1.0, 0.25, 0.1"/>
    <input name="emission_luminance" type="float" value="1.0"/>
    <input name="geometry_opacity" type="float" value="0.9"/>
    <input name="coat_weight" type="float" value="0.4"/>
  </open_pbr_surface>
  <surfacematerial name="mtlx_skin" type="material">
    <input name="surfaceshader" type="surfaceshader" nodename="mtlx_surface"/>
  </surfacematerial>
</materialx>
"""


def main():
    name, module, runtime = host()
    root = tempfile.mkdtemp(prefix=f"kur1ous_materialx_{name}_")
    try:
        image = os.path.join(root, "skin_albedo.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)
        digest = hashlib.sha256(TINY_PNG).hexdigest()
        source = os.path.join(root, "skin.mtlx")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(document(image))

        import_notes = []
        textures = os.path.join(root, "textures")
        created = module.import_mtlx(source, texture_directory=textures, notes=import_notes)
        check(f"{name} imported the MaterialX material", list(created) == ["mtlx_skin"], list(created))
        check(
            f"{name} import reported the unmapped OpenPBR input",
            any("coat_weight" in note for _slot, note in import_notes),
            import_notes,
        )
        if name == "max":
            box = runtime.Box()
            box.material = created["mtlx_skin"]

        capture_notes = []
        captured = module._PLUGIN.read_materials(notes=capture_notes)
        slot, material = (None, None)
        for candidate_slot, candidate in captured:
            roughness = candidate.values.get("roughness")
            if isinstance(roughness, (int, float)) and abs(float(roughness) - 0.35) < 0.02:
                slot, material = candidate_slot, candidate
                break
        check(f"{name} captured the host material back", material is not None, [item[0] for item in captured])
        if material is None:
            raise SystemExit("the imported material was not captured")

        expected_hint = "principled" if name == "blender" else "openpbr"
        check(f"{name} captured shader hint", material.shader == expected_hint, material.shader)
        check(
            f"{name} captured the canonical values",
            value_close(material.values.get("roughness"), 0.35)
            and value_close(material.values.get("metallic"), 0.2)
            and value_close(material.values.get("specular"), 0.6)
            and close(material.values.get("emission"), [1.0, 0.25, 0.1]),
            material.values,
        )
        if name != "max":
            check(f"{name} captured opacity", value_close(material.values.get("opacity"), 0.9), material.values.get("opacity"))
        else:
            check(
                f"{name} reported the unsupported opacity scalar",
                any("opacity" in note for _slot, note in import_notes),
                import_notes,
            )
        texture = material.textures.get("color")
        check(
            f"{name} captured the texture path",
            texture is not None
            and os.path.isfile(texture)
            and hashlib.sha256(open(texture, "rb").read()).hexdigest() == digest,
            texture,
        )
        check(
            f"{name} texture was resolved into the store directory",
            texture is not None
            and os.path.dirname(os.path.abspath(texture)) == os.path.abspath(textures),
            texture,
        )

        outdir = os.path.join(root, "exported")
        export_notes = []
        exports = module.export_mtlx(outdir, notes=export_notes)
        export = next((item for item in exports if item.name == slot), None)
        check(f"{name} exported the captured material as .mtlx", export is not None, [item.name for item in exports])
        if export is not None:
            check(f"{name} .mtlx file was written", export.path is not None and os.path.isfile(export.path), export.path)
            check(f"{name} .mtlx names open_pbr_surface", "open_pbr_surface" in export.text)
            with open(export.path, encoding="utf-8") as handle:
                text = handle.read()
            reimported = materialx.import_mtlx(
                text, texture_store=os.path.join(root, "reimported_textures")
            )
            reimport_material = reimported.material
            check(
                f"{name} .mtlx re-imports to the captured values",
                reimport_material is not None
                and value_close(reimport_material.values.get("roughness"), 0.35)
                and value_close(reimport_material.values.get("metallic"), 0.2)
                and value_close(reimport_material.values.get("specular"), 0.6),
                reimport_material.values if reimport_material is not None else None,
            )
            check(
                f"{name} .mtlx re-imports the texture address",
                reimport_material is not None
                and reimport_material.textures.get("color") == digest,
                reimport_material.textures if reimport_material is not None else None,
            )

        print("MATERIALX-LOOK-OK")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if _FAILURES:
            raise SystemExit(f"FAILED ({len(_FAILURES)}): {', '.join(_FAILURES)}")


if __name__ == "__main__":
    main()
