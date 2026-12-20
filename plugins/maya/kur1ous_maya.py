"""Kur1ous Maya Python plug-in.

Install this file in a directory on ``MAYA_PLUG_IN_PATH`` (usually the user
plug-ins directory) and load it from Window > Settings/Preferences > Plug-in
Manager. Loading adds a **Kur1ous** menu with model import and export actions.
"""

_MENU = "kur1ousMenu"
_IMPORT_ITEM = "kur1ousImportModelItem"
_EXPORT_ITEM = "kur1ousExportModelItem"


def _warn(message):
    from maya import cmds

    cmds.warning("Kur1ous: " + str(message))


def _chosen_path(result):
    if isinstance(result, (list, tuple)):
        return result[0] if result else None
    return result


def _import_model(*_args):
    from maya import cmds

    from kur1ous.dcc import maya as host

    path = _chosen_path(
        cmds.fileDialog2(
            fileMode=1,
            caption="Import Kur1ous Model",
            fileFilter="Kur1ous model (*.krsm);;All files (*.*)",
            okCaption="Import",
        )
    )
    if not path:
        return
    try:
        host.import_model(path)
    except Exception as exc:  # noqa: BLE001 - report host failures in Maya's UI
        _warn(exc)


def _export_model(*_args):
    from maya import cmds

    from kur1ous.dcc import maya as host

    path = _chosen_path(
        cmds.fileDialog2(
            fileMode=2,
            dialogStyle=2,
            caption="Export Kur1ous Model",
            fileFilter="Kur1ous model (*.krsm);;All files (*.*)",
            okCaption="Export",
        )
    )
    if not path:
        return
    if not path.lower().endswith(".krsm"):
        path += ".krsm"
    try:
        host.export_model(path)
    except Exception as exc:  # noqa: BLE001 - report host failures in Maya's UI
        _warn(exc)


def _build_menu():
    from maya import cmds, mel

    if cmds.about(batch=True) or cmds.menu(_MENU, exists=True):
        return
    window = mel.eval("$kur1ousMainWindow = $gMainWindow;")
    if not window:
        return
    cmds.menu(_MENU, parent=window, label="Kur1ous", tearOff=True)
    cmds.menuItem(_IMPORT_ITEM, label="Import Model...", command=_import_model)
    cmds.menuItem(_EXPORT_ITEM, label="Export Model...", command=_export_model)


def _remove_menu():
    from maya import cmds

    if cmds.menu(_MENU, exists=True):
        cmds.deleteUI(_MENU)


def initializePlugin(plugin):
    try:
        _build_menu()
    except Exception as exc:  # noqa: BLE001 - a plug-in must still load in batch
        _warn(exc)


def uninitializePlugin(plugin):
    try:
        _remove_menu()
    except Exception as exc:  # noqa: BLE001 - unload should not fail on a missing menu
        _warn(exc)
