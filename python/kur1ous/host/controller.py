"""Base host controller extending ``DccPlugin`` with ``HostConfig`` and optional optics."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, List, Optional

from kur1ous.dcc._export import geometry_path_for, plan_output_paths
from kur1ous.dcc._look import DEFAULT_POLICY
from kur1ous.dcc._plugin import DccPlugin, axis_matrix, plugin_for, register as register_plugin
from kur1ous.dcc.plugin_actions import material_directory
from kur1ous.optics import (
    LockedLayer,
    is_sealed,
    locked_material_def,
    resolve_context,
    status as optics_status_info,
)

from .dataclass import HostConfig
from .optics import (
    OpticsFallbackResolver,
    OpticsTempCache,
    fallback_look_application,
    import_combo_with_optics,
    import_layout_with_optics,
    record_locked,
    seal_written_paths,
)

__all__ = [
    "BaseHostController",
    "axis_matrix",
    "plugin_for",
    "register_plugin",
]


class BaseHostController(DccPlugin):
    """Shared base controller for DCC host plugins.

    Subclasses may declare ``config = HostConfig(...)`` to populate ``name``,
    ``up_axis`` and ``row_vector`` in one place while keeping full compatibility
    with :class:`kur1ous.dcc._plugin.DccPlugin` and its registry.

    Optional ``kur1ous-optics`` integration lives here so every host automatically
    supports ``0x10`` sealed envelopes, partial combo imports, seal-on-export, and
    per-layer fallbacks (overriding :meth:`create_locked_placeholder`,
    :meth:`tag_locked_node`, and :meth:`tag_locked_material` for native host nodes).
    """

    config: Optional[HostConfig] = None
    persist_decrypted_geometry: bool = False

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        config = cls.__dict__.get("config")
        if config is not None:
            cls.name = config.name
            cls.up_axis = config.up_axis
            cls.row_vector = config.row_vector

    # ------------------------------------------------------------------ optics state & hooks

    @property
    def last_optics_report(self) -> List[LockedLayer]:
        """Locked layers encountered during the most recent optics-aware import."""
        report = getattr(self, "_last_optics_report", None)
        if report is None:
            report = []
            self._last_optics_report = report
        return report

    def clear_optics_report(self) -> None:
        """Clear :attr:`last_optics_report`."""
        self._last_optics_report = []

    def optics_status(self, optics=None):
        """Return status metadata for ``optics`` or the active optics session."""
        return optics_status_info(optics)

    def _optics_temp_cache(self) -> OpticsTempCache:
        cache = getattr(self, "_optics_cache_obj", None)
        if cache is None:
            cache = OpticsTempCache(prefix=f"kur1ous_{self.name}_")
            self._optics_cache_obj = cache
        return cache

    def tag_locked_node(self, node: Any, locked: LockedLayer) -> Any:
        """Attach locked-layer metadata to a host placeholder node (override per DCC)."""
        del locked
        return node

    def tag_locked_material(self, material: Any, locked: LockedLayer) -> Any:
        """Attach locked-layer metadata to a host fallback material (override per DCC)."""
        del locked
        return material

    def create_locked_placeholder(
        self, layer: str, name: str, locked: LockedLayer, **options: Any
    ) -> Any:
        """Create a native placeholder node for a locked layer (override per DCC)."""
        del options
        if layer == "cameras":
            from kur1ous.camera import Camera

            node = self.create_camera(Camera(name=name), name=name)
        else:
            node = self.create_empty(name)
        return self.tag_locked_node(node, locked)

    def create_locked_material(
        self, slot: str, locked: LockedLayer, **options: Any
    ) -> Any:
        """Build a neutral matte fallback material for a locked look/material layer."""
        definition = locked_material_def(slot, locked)
        result = self.look_material(slot, definition, **options)
        if isinstance(result, tuple) and len(result) == 2:
            material, notes = result
            return self.tag_locked_material(material, locked), list(notes or ())
        return self.tag_locked_material(result, locked), []

    # ------------------------------------------------------------------ optics-aware imports

    def _open_single_or_fallback(self, path: str, layer: str, optics=None):
        """Open a single-layer file; return ``(effective_path, temp_dir, locked_or_None)``."""
        if not is_sealed(path):
            return path, None, None
        ctx = resolve_context(optics)
        result = ctx.open_file(path)
        if result.has_locked:
            record_locked(self, result.locked)
            locked = result.locked[0]
            if ctx.policy == "skip":
                locked.fallback_action = "skipped"
                return None, None, locked
            stem = os.path.splitext(os.path.basename(path))[0]
            node = self.create_locked_placeholder(layer, f"locked_{layer}_{stem}", locked)
            locked.fallback_action = "placeholder"
            locked.fallback_node = node
            return None, None, locked
        tmpdir = tempfile.TemporaryDirectory(prefix="kur1ous_optics_")
        out_path = os.path.join(tmpdir.name, os.path.basename(path))
        Path(out_path).write_bytes(result.data)
        return out_path, tmpdir, None

    def import_model(self, path, *args, optics=None, **kwargs):
        geo_path = geometry_path_for(path)
        model_sealed = is_sealed(path)
        geo_sealed = os.path.isfile(geo_path) and is_sealed(geo_path)
        if not model_sealed and not geo_sealed:
            return super().import_model(path, *args, **kwargs)

        ctx = resolve_context(optics)
        stem = os.path.splitext(os.path.basename(path))[0]

        if model_sealed:
            model_res = ctx.open_file(path)
            if model_res.has_locked:
                record_locked(self, model_res.locked)
                locked = model_res.locked[0]
                if ctx.policy == "skip":
                    locked.fallback_action = "skipped"
                    return None
                node = self.create_locked_placeholder("geometry", f"locked_geometry_{stem}", locked)
                locked.fallback_action = "placeholder"
                locked.fallback_node = node
                return node
            model_bytes = model_res.data
        else:
            model_bytes = Path(path).read_bytes()

        if geo_sealed:
            geo_res = ctx.open_geometry_file(geo_path)
            if geo_res.has_locked:
                record_locked(self, geo_res.locked)
                locked = geo_res.locked[0]
                if ctx.policy == "skip":
                    locked.fallback_action = "skipped"
                    return None
                node = self.create_locked_placeholder("geometry", f"locked_geometry_{stem}", locked)
                locked.fallback_action = "placeholder"
                locked.fallback_node = node
                return node
            geo_bytes = geo_res.data
        elif os.path.isfile(geo_path):
            geo_bytes = Path(geo_path).read_bytes()
        else:
            geo_bytes = b""

        if self.persist_decrypted_geometry:
            krsm_path, _tmp_geo = self._optics_temp_cache().write_pair(stem, model_bytes, geo_bytes)
            return super().import_model(krsm_path, *args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="kur1ous_optics_") as tmpdir:
            krsm_path = os.path.join(tmpdir, f"{stem}.krsm")
            krsgeo_path = os.path.join(tmpdir, f"{stem}.krsgeo")
            Path(krsm_path).write_bytes(model_bytes)
            if geo_bytes or os.path.isfile(geo_path):
                Path(krsgeo_path).write_bytes(geo_bytes)
            return super().import_model(krsm_path, *args, **kwargs)

    def import_layout(self, path, models=None, *args, optics=None, **kwargs):
        return import_layout_with_optics(
            self,
            path,
            models=models,
            optics=optics,
            super_import_layout=lambda p, m=None: super(BaseHostController, self).import_layout(
                p, m, *args, **kwargs
            ),
        )

    def import_look(self, look, resolver=None, *args, optics=None, **kwargs):
        if look is None:
            return super().import_look(look, resolver, *args, **kwargs)

        ctx = resolve_context(optics)
        if isinstance(look, (str, os.PathLike)):
            look_path = os.fspath(look)
            if is_sealed(look_path):
                res = ctx.open_file(look_path)
                if res.has_locked:
                    record_locked(self, res.locked)
                    selection = kwargs.get("selection")
                    return fallback_look_application(
                        self,
                        res.locked[0],
                        selection=selection,
                        policy=ctx.policy,
                    )
                from kur1ous.look import Look

                look = Look.decode(res.data)
            else:
                from kur1ous.look import Look

                look = Look.load(look_path)

        locked_materials = getattr(resolver, "locked_materials", None)
        if locked_materials and not isinstance(resolver, OpticsFallbackResolver):
            resolver = OpticsFallbackResolver(
                resolver, locked_hashes=locked_materials, fallback_policy=ctx.policy
            )
        return super().import_look(look, resolver, *args, **kwargs)

    def import_light(self, path, *args, optics=None, **kwargs):
        open_path, tmpdir, locked = self._open_single_or_fallback(path, "light", optics=optics)
        if locked is not None:
            return locked.fallback_node
        try:
            return super().import_light(open_path, *args, **kwargs)
        finally:
            if tmpdir is not None:
                tmpdir.cleanup()

    def import_camera(self, path, *args, optics=None, **kwargs):
        open_path, tmpdir, locked = self._open_single_or_fallback(path, "cameras", optics=optics)
        if locked is not None:
            return locked.fallback_node
        try:
            return super().import_camera(open_path, *args, **kwargs)
        finally:
            if tmpdir is not None:
                tmpdir.cleanup()

    def import_rig(self, path, *args, optics=None, **kwargs):
        open_path, tmpdir, locked = self._open_single_or_fallback(path, "rig", optics=optics)
        if locked is not None:
            return locked.fallback_node
        try:
            return super().import_rig(open_path, *args, **kwargs)
        finally:
            if tmpdir is not None:
                tmpdir.cleanup()

    def import_animation(self, path, *args, optics=None, **kwargs):
        open_path, tmpdir, locked = self._open_single_or_fallback(path, "animation", optics=optics)
        if locked is not None:
            return locked.fallback_node
        try:
            return super().import_animation(open_path, *args, **kwargs)
        finally:
            if tmpdir is not None:
                tmpdir.cleanup()

    def import_combo(
        self,
        path,
        *,
        name=None,
        selection=None,
        policy=DEFAULT_POLICY,
        optics=None,
        **options,
    ):
        """Import a ``.krsc`` combo bundle with optional optics decryption and layer fallbacks."""
        return import_combo_with_optics(
            self,
            path,
            name=name,
            selection=selection,
            policy=policy,
            optics=optics,
            **options,
        )

    # ------------------------------------------------------------------ optics-aware exports

    def export_model(self, path, *args, optics=None, **kwargs):
        result = super().export_model(path, *args, **kwargs)
        ctx = resolve_context(optics)
        if ctx.can_seal:
            names = [getattr(m, "name", "") for m in result] if isinstance(result, (list, tuple)) else []
            out_paths = plan_output_paths(path, names) if names else [path]
            seal_written_paths(
                ctx,
                out_paths,
                geometry_paths=[geometry_path_for(p) for p in out_paths],
            )
        return result

    def export_look(self, path, *args, optics=None, **kwargs):
        result = super().export_look(path, *args, **kwargs)
        ctx = resolve_context(optics)
        if ctx.can_seal:
            targets = [path]
            mat_dir = material_directory(path)
            if os.path.isdir(mat_dir):
                for entry in sorted(os.listdir(mat_dir)):
                    if entry.endswith(".krsmt"):
                        targets.append(os.path.join(mat_dir, entry))
            seal_written_paths(ctx, targets)
        return result

    def export_light(self, path, *args, optics=None, **kwargs):
        result = super().export_light(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_camera(self, path, *args, optics=None, **kwargs):
        result = super().export_camera(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_rig(self, path, *args, optics=None, **kwargs):
        result = super().export_rig(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_animation(self, path, *args, optics=None, **kwargs):
        result = super().export_animation(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_combo(self, path, *args, optics=None, **kwargs):
        result = super().export_combo(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_cache(self, path, *args, optics=None, **kwargs):
        result = super().export_cache(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result

    def export_library(self, path, *args, optics=None, **kwargs):
        result = super().export_library(path, *args, **kwargs)
        seal_written_paths(resolve_context(optics), [path])
        return result
