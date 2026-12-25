"""Shared module-level wrapper binding for DCC host packages."""

from __future__ import annotations

from typing import Any, Dict, Iterable

from kur1ous.dcc._look import DEFAULT_POLICY


def bind_host_api(
    plugin: Any, namespace: Dict[str, Any], *, skip: Iterable[str] = ()
) -> None:
    """Bind the standard 14 plugin-delegating wrapper functions into ``namespace``."""
    excluded = set(skip)
    module_name = namespace.get("__name__", __name__)

    def _export(name: str, fn: Any) -> None:
        if name in excluded:
            return
        fn.__name__ = name
        fn.__module__ = module_name
        namespace[name] = fn

    def import_layout(path, models=None):
        """Place a ``.krsly`` layout's models into the scene, parents first."""
        return plugin.import_layout(path, models)

    def plan_look_for_layout(look, layout, models=None, policy=DEFAULT_POLICY):
        """Plan one look across a whole ``.krsly``, without importing it first."""
        return plugin.plan_look_for_layout(look, layout, models, policy)

    def import_camera(path):
        """Create every camera a ``.krscam`` describes."""
        return plugin.import_camera(path)

    def export_camera(path, selection=None, name=None):
        """Write the selected cameras as a ``.krscam``."""
        return plugin.export_camera(path, selection, name)

    def import_light(path):
        """Create every light a ``.krsx`` describes."""
        return plugin.import_light(path)

    def export_light(path, selection=None, name=None):
        """Write the selected lights as a ``.krsx``."""
        return plugin.export_light(path, selection, name)

    def import_mtlx(path, texture_directory=None, notes=None):
        """Build this host's materials from a MaterialX ``.mtlx``."""
        return plugin.import_mtlx(path, texture_directory, notes=notes)

    def export_mtlx(
        directory, selection=None, texture_directory=None, notes=None, surface="open_pbr_surface"
    ):
        """Write the scene's materials as MaterialX ``.mtlx`` files."""
        return plugin.export_mtlx(
            directory, selection, texture_directory, notes=notes, surface=surface
        )

    def export_look(path, selection=None, name=None, texture_directory=None, notes=None):
        """Capture the scene's materials as a ``.krsz`` plus payloads."""
        return plugin.export_look(path, selection, name, texture_directory, notes=notes)

    def import_rig(path):
        """Create every joint a ``.krsr`` describes."""
        return plugin.import_rig(path)

    def export_rig(path, selection=None, name=None):
        """Write the selected skeleton as a ``.krsr``."""
        return plugin.export_rig(path, selection, name)

    def export_combo(
        path, name=None, selection=None, model_path=None, look_path=None, light_path=None
    ):
        """Bundle a model, a look and optionally a light as one ``.krsc``."""
        return plugin.export_combo(path, name, selection, model_path, look_path, light_path)

    def export_cache(
        path,
        name=None,
        selection=None,
        start=0.0,
        end=None,
        rate=24.0,
        animate=None,
        encoding="binary",
    ):
        """Capture geometry over time as a ``.krsf`` cache."""
        return plugin.export_cache(path, name, selection, start, end, rate, animate, encoding)

    def export_library(path, name=None, selection=None):
        """Write a ``.krsl`` palette from this scene's materials."""
        return plugin.export_library(path, name, selection)

    for fn in (
        import_layout,
        plan_look_for_layout,
        import_camera,
        export_camera,
        import_light,
        export_light,
        import_mtlx,
        export_mtlx,
        export_look,
        import_rig,
        export_rig,
        export_combo,
        export_cache,
        export_library,
    ):
        _export(fn.__name__, fn)
