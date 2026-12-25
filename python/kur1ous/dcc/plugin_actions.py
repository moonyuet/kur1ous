"""Shared action catalogue and dispatch for the installable DCC UIs.

The Blender add-on, Maya plug-in, Houdini shelf and 3ds Max MacroScripts are
thin shells over the same host-module API. This module is the one place that
names the operations, checks the file extension on a save, and dispatches to
``kur1ous.dcc.<host>``. Host-specific dialog helpers stay beside it so a host
plug-in only has to build its menu or shelf.
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Action:
    """One user-facing operation, shared by every host's menu/shelf."""

    key: str
    label: str
    group: str
    kind: str  # "open", "save" or "directory"
    extension: str | None = None
    description: str = ""


ACTIONS = (
    Action("import_model", "Import Model...", "Import", "open", ".krsm",
           "Import a content-addressed .krsm model and its geometry"),
    Action("import_layout", "Import Layout...", "Import", "open", ".krsly",
           "Apply a captured layout to the scenes/models it names"),
    Action("import_look", "Import Look...", "Import", "open", ".krsz",
           "Apply a .krsz look using the material store beside it"),
    Action("import_light", "Import Light Rig...", "Import", "open", ".krsx",
           "Import a light rig"),
    Action("import_camera", "Import Camera...", "Import", "open", ".krscam",
           "Import a camera"),
    Action("import_rig", "Import Rig...", "Import", "open", ".krsr",
           "Import a skeleton"),
    Action("import_animation", "Import Animation...", "Import", "open", ".krsa",
           "Bake a canonical animation clip onto the matching joints"),
    Action("import_mtlx", "Import MaterialX...", "Import", "open", ".mtlx",
           "Import a MaterialX document as host materials"),
    Action("import_combo", "Import Combo...", "Import", "open", ".krsc",
           "Import a .krsc combo bundle (with optics layer fallbacks when sealed)"),
    Action("export_model", "Export Model...", "Export", "save", ".krsm",
           "Export the selection to content-addressed .krsm models"),
    Action("export_look", "Export Look...", "Export", "save", ".krsz",
           "Capture scene materials as a .krsz look and its material store"),
    Action("export_light", "Export Light Rig...", "Export", "save", ".krsx",
           "Capture the selected light rig"),
    Action("export_camera", "Export Camera...", "Export", "save", ".krscam",
           "Capture the selected camera"),
    Action("export_rig", "Export Rig...", "Export", "save", ".krsr",
           "Capture the selected skeleton"),
    Action("export_animation", "Export Animation...", "Export", "save", ".krsa",
           "Capture the scene's joint animation"),
    Action("export_mtlx", "Export MaterialX...", "Export", "directory", None,
           "Write the selected materials as MaterialX documents in a directory"),
    Action("export_combo", "Export Combo...", "Export", "save", ".krsc",
           "Bundle a model, look and light as one .krsc combo"),
    Action("export_library", "Export Library...", "Export", "save", ".krsl",
           "Write the scene's materials as a .krsl palette and store"),
)

ACTIONS_BY_KEY = {action.key: action for action in ACTIONS}


def action_by_key(key: str) -> Action:
    """Return the action named ``key``, or fail with the valid names."""
    try:
        return ACTIONS_BY_KEY[key]
    except KeyError as exc:
        raise KeyError(
            f"unknown Kur1ous action {key!r}; expected one of {sorted(ACTIONS_BY_KEY)}"
        ) from exc


def pattern(action: Action) -> str:
    """The glob pattern for an action's file type."""
    return f"*{action.extension}" if action.extension else "*"


def file_filter(action: Action, all_files: str = "All files (*.*)") -> str:
    """A Maya-style file dialog filter for an action."""
    if not action.extension:
        return all_files
    label = action.label.rstrip(".")
    return f"{label} (*{action.extension});;{all_files}"


def prepare_path(action: Action, path: str) -> str:
    """Append the action's extension to a save path that omitted it."""
    path = os.path.expanduser(os.fspath(path))
    if action.kind == "save" and action.extension and not path.lower().endswith(action.extension):
        path += action.extension
    return path


def material_directory(path: str) -> str:
    """The material store directory written beside a look/palette export."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(os.path.dirname(os.path.abspath(path)), f"{stem}_materials")


def _host_plugin(host_name: str, host):
    plugin = getattr(host, "_PLUGIN", None)
    if plugin is None:
        raise RuntimeError(f"{host_name} has no registered Kur1ous plugin")
    return plugin


def run_action(host_name: str, key: str, path: str):
    """Run one catalogue action against ``kur1ous.dcc.<host_name>``.

    Every host's UI calls this, so a menu label, a save-extension check and a
    dispatch cannot disagree between Blender, Maya, Houdini and 3ds Max.
    """
    action = action_by_key(key)
    path = prepare_path(action, path)
    host = importlib.import_module(f"kur1ous.dcc.{host_name}")

    if key == "import_model":
        return host.import_model(path)
    if key == "export_model":
        if host_name == "blender":
            # Blender's wrapper takes the objects first; None means the selection.
            return host.export_model(None, path)
        return host.export_model(path)
    if key == "import_layout":
        return host.import_layout(path)
    if key == "import_look":
        from kur1ous.look import Look
        from kur1ous.optics import is_sealed
        from kur1ous.store import MaterialStore

        directory = material_directory(path)
        if is_sealed(path):
            resolver = MaterialStore(directory) if os.path.isdir(directory) else None
            return host.import_look(path, resolver)
        if not os.path.isdir(directory):
            raise ValueError(
                f"no material store beside {os.path.basename(path)}: "
                f"expected {os.path.basename(directory)}/"
            )
        return host.import_look(Look.load(path), MaterialStore(directory))
    if key == "export_look":
        return host.export_look(path)
    if key == "import_light":
        return host.import_light(path)
    if key == "export_light":
        return host.export_light(path)
    if key == "import_camera":
        return host.import_camera(path)
    if key == "export_camera":
        return host.export_camera(path)
    if key == "import_rig":
        return host.import_rig(path)
    if key == "export_rig":
        return host.export_rig(path)
    if key == "import_animation":
        return _host_plugin(host_name, host).import_animation(path)
    if key == "export_animation":
        return _host_plugin(host_name, host).export_animation(path)
    if key == "import_mtlx":
        return host.import_mtlx(path)
    if key == "export_mtlx":
        os.makedirs(path, exist_ok=True)
        return host.export_mtlx(path)
    if key == "import_combo":
        return host.import_combo(path)
    if key == "export_combo":
        return host.export_combo(path)
    if key == "export_library":
        return host.export_library(path)
    raise KeyError(f"no dispatcher for Kur1ous action {key!r}")


def maya_run(key: str, *_args):
    """Prompt for one action's path in Maya and run it."""
    from maya import cmds

    action = action_by_key(key)
    if action.kind == "directory":
        result = cmds.fileDialog2(
            fileMode=3,
            caption=action.label.rstrip("."),
            okCaption=action.group,
        )
    else:
        result = cmds.fileDialog2(
            fileMode=1 if action.kind == "open" else 2,
            dialogStyle=2,
            caption=action.label.rstrip("."),
            fileFilter=file_filter(action),
            okCaption=action.group,
        )
    path = result[0] if isinstance(result, (list, tuple)) and result else result
    if not path:
        return
    try:
        run_action("maya", key, path)
    except Exception as exc:  # noqa: BLE001 - a plug-in reports host failures in its UI
        cmds.warning("Kur1ous: " + str(exc))


def houdini_run(hou, key: str):
    """Prompt for one action's path in Houdini and run it."""
    action = action_by_key(key)
    kwargs = {
        "title": action.label.rstrip("."),
        "file_type": hou.fileType.Directory if action.kind == "directory" else hou.fileType.Any,
        "chooser_mode": (
            hou.fileChooserMode.Write if action.kind == "save" else hou.fileChooserMode.Read
        ),
    }
    if action.kind != "directory":
        kwargs["pattern"] = pattern(action)
    path = hou.ui.selectFile(**kwargs)
    if not path:
        return
    try:
        run_action("houdini", key, hou.expandString(path))
    except Exception as exc:  # noqa: BLE001 - a shelf tool reports host failures in its UI
        hou.ui.displayMessage(str(exc), title="Kur1ous")
