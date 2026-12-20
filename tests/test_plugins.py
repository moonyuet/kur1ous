"""DCC-free checks for the installable Blender, Maya, Houdini and 3ds Max plugins.

The host APIs only exist inside their DCCs, so these tests guard the artifacts
the installers copy: the Blender add-on metadata and version, the Maya plug-in's
entry points, the Houdini shelf XML and Python tool bodies, and the 3ds Max
MacroScript definitions. The host-side smoke runs are the ``tests/dcc`` suites.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kur1ous  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ROOT, "plugins")


def load_module(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_blender_addon() -> None:
    addon = load_module(os.path.join(PLUGINS, "blender", "kur1ous_blender.py"), "kur1ous_blender")
    info = addon.bl_info
    assert info["name"] == "Kur1ous", info
    expected = tuple(int(part) for part in kur1ous.__version__.split("."))
    assert info["version"] == expected, (info["version"], expected)
    assert callable(addon.register) and callable(addon.unregister)
    assert "Kur1ous" in info["location"]


def test_maya_plugin() -> None:
    assert os.path.isfile(os.path.join(PLUGINS, "maya", "kur1ous_maya.py"))
    plugin = load_module(
        os.path.join(PLUGINS, "maya", "kur1ous_maya.py"), "kur1ous_maya_plugin_test"
    )
    assert callable(plugin.initializePlugin)
    assert callable(plugin.uninitializePlugin)
    assert plugin._chosen_path(["model.krsm"]) == "model.krsm"
    assert plugin._chosen_path("model.krsm") == "model.krsm"
    assert plugin._chosen_path(None) is None
    assert plugin._chosen_path([]) is None


def test_houdini_shelf() -> None:
    path = os.path.join(PLUGINS, "houdini", "Kur1ous.shelf")
    root = ET.parse(path).getroot()
    assert root.tag == "shelfDocument"
    tools = {tool.get("name"): tool for tool in root.findall("tool")}
    assert set(tools) == {"kur1ous_import_model", "kur1ous_export_model"}
    shelf = root.find("toolshelf")
    assert shelf is not None and shelf.get("name") == "Kur1ous"
    assert [item.get("name") for item in shelf.findall("memberTool")] == [
        "kur1ous_import_model",
        "kur1ous_export_model",
    ]
    shelf_set = root.find("shelfSet")
    assert shelf_set is not None and shelf_set.get("name") == "Kur1ous"
    assert [item.get("name") for item in shelf_set.findall("memberToolshelf")] == ["Kur1ous"]
    for name, tool in tools.items():
        body = tool.find("script")
        assert body is not None and body.get("scriptType") == "python"
        compile(body.text or "", name, "exec")
        text = body.text or ""
        assert "kur1ous.dcc import houdini" in text
        assert ("host.import_model" if "import_model" in name else "host.export_model") in text


def test_max_macroscripts() -> None:
    path = os.path.join(PLUGINS, "max", "kur1ous_max.ms")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    assert "macroScript Kur1ousImportModel" in text
    assert "macroScript Kur1ousExportModel" in text
    assert 'category:"Kur1ous"' in text
    assert text.count('category:"Kur1ous"') == 2
    assert "python.execute" in text
    assert "substituteString" in text
    assert "k.import_model" in text and "k.export_model" in text


def test_plugin_readme() -> None:
    path = os.path.join(PLUGINS, "README.md")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    for host, artifact in (
        ("Blender", "blender/kur1ous_blender.py"),
        ("Maya", "maya/kur1ous_maya.py"),
        ("Houdini", "houdini/Kur1ous.shelf"),
        ("3ds Max", "max/kur1ous_max.ms"),
    ):
        assert artifact in text, f"{host} artifact missing from the plugin README"


def main() -> None:
    tests = [
        test_blender_addon,
        test_maya_plugin,
        test_houdini_shelf,
        test_max_macroscripts,
        test_plugin_readme,
    ]
    for test in tests:
        test()
    print(f"plugins: {len(tests)} checks passed")


if __name__ == "__main__":
    main()
