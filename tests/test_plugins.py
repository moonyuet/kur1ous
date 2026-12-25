"""DCC-free checks for the installable Blender, Maya, Houdini and 3ds Max plugins.

The host APIs only exist inside their DCCs, so these tests guard the artifacts
the installers copy and the shared action catalogue they all use: Blender
add-on metadata and version, Maya plug-in entry points, Houdini shelf XML and
Python tool bodies, and 3ds Max MacroScript definitions. The host-side smoke
runs are the ``tests/dcc`` suites.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kur1ous  # noqa: E402
from kur1ous.dcc import plugin_actions  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ROOT, "plugins")


def load_module(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_action_catalogue() -> None:
    actions = plugin_actions.ACTIONS
    keys = [action.key for action in actions]
    assert len(keys) == len(set(keys)), "action keys must be unique"
    assert len(actions) >= 15, "the UI should cover the host operations"
    assert {action.kind for action in actions} <= {"open", "save", "directory"}
    for action in actions:
        assert action.group in {"Import", "Export"}, action
        assert action.label.endswith("..."), action
        if action.kind == "directory":
            assert action.extension is None, action
        else:
            assert action.extension and action.extension.startswith("."), action
    assert plugin_actions.pattern(plugin_actions.action_by_key("export_look")) == "*.krsz"
    assert "Look" in plugin_actions.file_filter(plugin_actions.action_by_key("import_look"))
    save = plugin_actions.action_by_key("export_model")
    assert plugin_actions.prepare_path(save, "/tmp/out") == "/tmp/out.krsm"
    assert plugin_actions.prepare_path(save, "/tmp/out.krsm") == "/tmp/out.krsm"
    open_action = plugin_actions.action_by_key("import_model")
    assert plugin_actions.prepare_path(open_action, "/tmp/out") == "/tmp/out"
    assert plugin_actions.material_directory("/tmp/set.krsz") == os.path.join(
        os.path.abspath("/tmp"), "set_materials"
    )
    try:
        plugin_actions.action_by_key("not_an_action")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown actions must be refused")


def test_action_dispatch() -> None:
    calls = []
    fake = types.ModuleType("kur1ous.dcc.fakehost")

    def export_model(path):
        calls.append(("export_model", path))
        return "exported"

    def export_look(path):
        calls.append(("export_look", path))
        return "look"

    fake.export_model = export_model
    fake.export_look = export_look
    name = "kur1ous.dcc.fakehost"
    sys.modules[name] = fake
    try:
        assert plugin_actions.run_action("fakehost", "export_model", "/tmp/model") == "exported"
        assert calls[-1] == ("export_model", "/tmp/model.krsm")
        assert plugin_actions.run_action("fakehost", "export_look", "/tmp/look.krsz") == "look"
        assert calls[-1] == ("export_look", "/tmp/look.krsz")
    finally:
        sys.modules.pop(name, None)


def test_blender_addon() -> None:
    addon = load_module(os.path.join(PLUGINS, "blender", "kur1ous_blender.py"), "kur1ous_blender")
    info = addon.bl_info
    assert info["name"] == "Kur1ous", info
    expected = tuple(int(part) for part in kur1ous.__version__.split("."))
    assert info["version"] == expected, (info["version"], expected)
    assert callable(addon.register) and callable(addon.unregister)
    assert "Kur1ous" in info["location"]
    with open(os.path.join(PLUGINS, "blender", "kur1ous_blender.py"), encoding="utf-8") as handle:
        assert "kur1ous.dcc.blender" in handle.read()


def test_maya_plugin() -> None:
    maya_path = os.path.join(PLUGINS, "maya", "kur1ous_maya.py")
    if not os.path.isfile(maya_path):
        return
    plugin = load_module(maya_path, "kur1ous_maya_plugin_test")
    assert callable(plugin.initializePlugin)
    assert callable(plugin.uninitializePlugin)
    assert callable(plugin._build_menu)
    assert callable(plugin._remove_menu)
    with open(maya_path, encoding="utf-8") as handle:
        source = handle.read()
    assert "plugin_actions" in source and "maya_run" in source
    assert "import maya" not in source.split("def _build_menu", 1)[0]


def test_houdini_shelf() -> None:
    path = os.path.join(PLUGINS, "houdini", "Kur1ous.shelf")
    root = ET.parse(path).getroot()
    assert root.tag == "shelfDocument"
    expected = {f"kur1ous_{action.key}" for action in plugin_actions.ACTIONS}
    tools = {tool.get("name"): tool for tool in root.findall("tool")}
    assert set(tools) == expected
    shelf = root.find("toolshelf")
    assert shelf is not None and shelf.get("name") == "Kur1ous"
    assert {item.get("name") for item in shelf.findall("memberTool")} == expected
    shelf_set = root.find("shelfSet")
    assert shelf_set is not None and shelf_set.get("name") == "Kur1ous"
    assert [item.get("name") for item in shelf_set.findall("memberToolshelf")] == ["Kur1ous"]
    for action in plugin_actions.ACTIONS:
        tool = tools[f"kur1ous_{action.key}"]
        body = tool.find("script")
        assert body is not None and body.get("scriptType") == "python"
        text = body.text or ""
        compile(text, action.key, "exec")
        assert "plugin_actions" in text and "houdini_run" in text
        assert repr(action.key) in text


def test_max_macroscripts() -> None:
    path = os.path.join(PLUGINS, "max", "kur1ous_max.ms")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    assert text.count("macroScript Kur1ous") == len(plugin_actions.ACTIONS)
    assert text.count('category:"Kur1ous"') == len(plugin_actions.ACTIONS)
    for action in plugin_actions.ACTIONS:
        name = "".join(part.capitalize() for part in action.key.split("_"))
        assert f"macroScript Kur1ous{name}" in text
        assert f"run_action('max', '{action.key}'" in text
    assert "python.execute" in text
    assert "substituteString" in text
    assert "FolderBrowserDialog" in text
    assert "k.import_model" not in text and "k.export_model" not in text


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
        test_action_catalogue,
        test_action_dispatch,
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
