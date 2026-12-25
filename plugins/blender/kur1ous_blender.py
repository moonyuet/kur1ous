"""Kur1ous Blender add-on entry point.

This thin module is what Blender's add-on installer registers. It delegates to
``kur1ous.dcc.blender``, which contains the operators and the 3D Viewport panel.
Install the kur1ous wheel into Blender's user add-on modules first, then install
this file through Preferences > Add-ons > Install from Disk and enable Kur1ous.
"""

bl_info = {
    "name": "Kur1ous",
    "author": "Kayla Man",
    "version": (0, 1, 1),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar > Kur1ous",
    "description": "Import/export models, looks, lights, cameras, rigs, animation and MaterialX",
    "category": "Import-Export",
}


def register():
    """Register the operators and panel when Blender enables the add-on."""
    from kur1ous.dcc.blender import register as _register

    _register()


def unregister():
    """Unregister the operators and panel when Blender disables the add-on."""
    from kur1ous.dcc.blender import unregister as _unregister

    _unregister()


if __name__ == "__main__":
    register()
