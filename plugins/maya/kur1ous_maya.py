"""Kur1ous Maya Python plug-in.

Install this file in a directory on ``MAYA_PLUG_IN_PATH`` (usually the user
plug-ins directory) and load it from Window > Settings/Preferences > Plug-in
Manager. Loading adds a **Kur1ous** menu covering the import/export operations
listed in ``kur1ous.dcc.plugin_actions.ACTIONS``.
"""

from functools import partial

_MENU = "kur1ousMenu"


def _build_menu():
    from maya import cmds, mel

    from kur1ous.dcc.plugin_actions import ACTIONS, maya_run

    if cmds.about(batch=True) or cmds.menu(_MENU, exists=True):
        return
    window = mel.eval("$kur1ousMainWindow = $gMainWindow;")
    if not window:
        return
    cmds.menu(_MENU, parent=window, label="Kur1ous", tearOff=True)
    group = None
    for spec in ACTIONS:
        if group is not None and spec.group != group:
            cmds.menuItem(divider=True)
        cmds.menuItem(label=spec.label, command=partial(maya_run, spec.key))
        group = spec.group


def _remove_menu():
    from maya import cmds

    if cmds.menu(_MENU, exists=True):
        cmds.deleteUI(_MENU)


def initializePlugin(plugin):
    try:
        _build_menu()
    except Exception as exc:  # noqa: BLE001 - a plug-in must still load in batch
        from maya import cmds

        cmds.warning("Kur1ous: " + str(exc))


def uninitializePlugin(plugin):
    try:
        _remove_menu()
    except Exception as exc:  # noqa: BLE001 - unload should not fail on a missing menu
        from maya import cmds

        cmds.warning("Kur1ous: " + str(exc))
