# Kur1ous DCC plugins

These are the installable host entry points. They are deliberately thin: each one
registers the host's own **Kur1ous** UI and calls the functions in
`kur1ous.dcc.<host>`, so the Python API and the plugins cannot drift apart.

All four plugins expose the same catalogue of **17** import/export actions:
models, layouts, looks, lights, cameras, rigs, animation, MaterialX, combos and
libraries. The catalogue lives in `kur1ous.dcc.plugin_actions.ACTIONS`; each
host UI is a thin menu/shelf/panel over that list, and the action dispatcher calls
the host module directly. Cache export remains in the Python API for now; look at
`export_cache` when you need a time range.

The `kur1ous` wheel must be importable in that DCC's Python first. The normal
deploy command does that (`scripts/build_wheel.ps1` or
`scripts/build_wheel.sh`; see `scripts/README.md`), or install the wheel with
the DCC's own pip. Installing the UI plugin file does not install the wheel.

| Host | Artifact | Install and enable |
| --- | --- | --- |
| Blender | `blender/kur1ous_blender.py` | Preferences > Add-ons > Install from Disk, select the file, enable **Kur1ous**. The panel is in the 3D Viewport sidebar under **Kur1ous**. |
| Maya | `maya/kur1ous_maya.py` | Put the file in the user plug-ins directory, i.e. a directory on `MAYA_PLUG_IN_PATH` (usually `Documents/maya/<version>/plug-ins`). Load `kur1ous_maya.py` in Window > Settings/Preferences > Plug-in Manager. A **Kur1ous** menu appears. |
| Houdini | `houdini/Kur1ous.shelf` | Copy the `.shelf` file into `$HOUDINI_USER_PREF_DIR/toolbar/` and restart Houdini (or load it from the shelf menu). A **Kur1ous** shelf appears with the action tools. |
| 3ds Max | `max/kur1ous_max.ms` | Copy the file into the user macroScripts directory (run `rt.getDir(rt.name("userMacros"))` in the Max Python listener) and restart 3ds Max. In Customize User Interface, the actions are under the **Kur1ous** category. Running the file from Scripting > Run Script defines them immediately. |

## Notes

- **Blender:** the add-on file is only the entry point; the operators and panel
  live in `kur1ous.dcc.blender`. The existing add-on installer (Install from
  Disk) works with the plain `.py` file.
- **Maya:** the plug-in relies on Maya's Python plug-in loader and registers its
  menu in `initializePlugin`; it does not need an `MFnPlugin` metadata call. A
  plug-in load in `-batch` mode skips menu construction but still loads and
  unloads cleanly.
- **Houdini:** the shelf is a normal `shelfDocument` XML file; Houdini scans
  `.shelf` files in the user toolbar directory at startup.
- **3ds Max:** the file defines one MacroScript per catalogue action in category
  `Kur1ous`. They call `python.execute` with forward-slash paths, so a Windows
  path selected in the file dialog reaches Python without escaping issues.
  Directory actions use a .NET folder picker.
- **Look import** uses the material store written beside the `.krsz`:
  `<look stem>_materials/` must sit next to the look, exactly where
  `export_look` writes it.
- **MaterialX export** prompts for a directory; the other file actions prompt
  for a file and save actions append the catalogue extension when omitted.

The deploy scripts also install these files after the wheel when the host is
detected; use a dry run to see the planned destinations.
