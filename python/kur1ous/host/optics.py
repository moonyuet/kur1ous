"""Shared DCC-host helpers for optional ``kur1ous-optics`` decryption, sealing & fallbacks."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._export import geometry_path_for
from kur1ous.dcc._layout import (
    canonical_matrix_to_scene,
    order_layout_nodes,
    resolve_layout_cameras,
    resolve_layout_models,
)
from kur1ous.dcc._look import DEFAULT_POLICY, LookApplication, resolve_material
from kur1ous.optics import (
    LockedLayer,
    OpticsContext,
    is_sealed,
    locked_material_def,
    resolve_context,
)


@dataclass
class ComboImportResult:
    """Outcome of importing a ``.krsc`` combo bundle with optional optics layer fallbacks."""

    model: Any = None
    look_application: Optional[LookApplication] = None
    lights: Tuple[Any, ...] = ()
    placeholders: Dict[str, Any] = field(default_factory=dict)
    opened_layers: List[str] = field(default_factory=list)
    fallback_layers: List[str] = field(default_factory=list)
    locked: List[LockedLayer] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True when no layers were left locked."""
        return not self.locked


class OpticsTempCache:
    """Session-scoped temp directory holding decrypted payloads needed after import returns.

    Used by hosts such as Houdini whose SOP ``file`` parameter reads ``.krsgeo`` lazily
    at cook time instead of copying vertex buffers into memory immediately.
    """

    def __init__(self, prefix: str = "kur1ous_optics_") -> None:
        self._prefix = prefix
        self._root: Optional[str] = None
        atexit.register(self.cleanup)

    @property
    def root(self) -> str:
        if self._root is None or not os.path.isdir(self._root):
            self._root = tempfile.mkdtemp(prefix=self._prefix)
        return self._root

    def write_pair(self, stem: str, model_bytes: bytes, geometry_bytes: bytes) -> Tuple[str, str]:
        """Write a decrypted ``.krsm`` + ``.krsgeo`` pair inside a unique subdirectory."""
        subdir = tempfile.mkdtemp(dir=self.root)
        krsm_path = os.path.join(subdir, f"{stem}.krsm")
        krsgeo_path = os.path.join(subdir, f"{stem}.krsgeo")
        Path(krsm_path).write_bytes(model_bytes)
        Path(krsgeo_path).write_bytes(geometry_bytes)
        return krsm_path, krsgeo_path

    def write_file(self, filename: str, data: bytes) -> str:
        """Write a single decrypted file inside a unique subdirectory."""
        subdir = tempfile.mkdtemp(dir=self.root)
        path = os.path.join(subdir, filename)
        Path(path).write_bytes(data)
        return path

    def cleanup(self) -> None:
        """Remove all temporary decrypted files created during this session."""
        if self._root and os.path.isdir(self._root):
            shutil.rmtree(self._root, ignore_errors=True)
        self._root = None


class OpticsFallbackResolver:
    """Wrap any material resolver so missing/locked hashes fall back to a neutral matte."""

    def __init__(
        self,
        inner: Any,
        locked_hashes: Optional[Dict[str, LockedLayer]] = None,
        fallback_policy: str = "fallback",
    ) -> None:
        self.inner = inner
        self.locked_hashes: Dict[str, LockedLayer] = {
            k.lower(): v for k, v in (locked_hashes or {}).items()
        }
        self.fallback_policy = fallback_policy
        self.used_fallbacks: List[Tuple[str, LockedLayer]] = []

    def __call__(self, material_hex: str):
        return self.resolve(material_hex)

    def resolve(self, material_hex: str):
        key = str(material_hex).lower()
        if self.inner is not None:
            found = resolve_material(self.inner, key)
            if found is not None:
                return found
        locked = self.locked_hashes.get(key)
        if locked is not None and self.fallback_policy == "fallback":
            locked.fallback_action = "fallback_material"
            self.used_fallbacks.append((key, locked))
            return locked_material_def(key[:8], locked)
        return None


def record_locked(plugin: Any, items: Sequence[LockedLayer]) -> None:
    """Append locked layer entries to ``plugin.last_optics_report``."""
    report = getattr(plugin, "_last_optics_report", None)
    if report is None:
        report = []
        plugin._last_optics_report = report
    report.extend(items)


def _normalize_material_result(result: Any) -> Tuple[Any, List[str]]:
    if isinstance(result, tuple) and len(result) == 2:
        return result[0], list(result[1] or ())
    return result, []


def fallback_look_application(
    plugin: Any,
    locked: LockedLayer,
    selection: Any = None,
    policy: Optional[str] = None,
    **options: Any,
) -> LookApplication:
    """Apply neutral fallback materials to every target slot when a look/material layer is locked."""
    empty_report = AssignmentReport(look=locked.path or locked.layer)
    notes: List[Tuple[str, str, str]] = []
    skipped: List[Tuple[str, str, str]] = []
    applied: List[Tuple[str, str, str]] = []

    if policy == "skip":
        locked.fallback_action = "skipped"
        skipped.append(("", "look", locked.format()))
        return LookApplication(report=empty_report, applied=applied, skipped=skipped, notes=notes)

    locked.fallback_action = "fallback_material"
    targets = []
    if hasattr(plugin, "iter_targets"):
        try:
            targets = plugin.iter_targets(selection)
        except ValueError:
            # No mesh selected (e.g. geometry layer was also locked in a combo import).
            targets = []
    for target_name, slots in targets:
        for slot in slots:
            material_result = plugin.create_locked_material(slot, locked, **options)
            _material, mat_notes = _normalize_material_result(material_result)
            applied.append((str(target_name), str(slot), "locked"))
            notes.append((str(target_name), str(slot), locked.format()))
            for note in mat_notes:
                notes.append((str(target_name), str(slot), note))

    if not targets:
        notes.append(("", "look", locked.format()))
    return LookApplication(report=empty_report, applied=applied, skipped=skipped, notes=notes)


def import_layout_with_optics(
    plugin: Any,
    path: str,
    models: Optional[Dict[str, str]] = None,
    optics: Optional[OpticsContext] = None,
    super_import_layout: Any = None,
) -> Dict[str, Any]:
    """Import a ``.krsly`` layout, handling sealed layouts, models and cameras with fallbacks."""
    from kur1ous.layout import Layout

    ctx = resolve_context(optics)
    layout_result = ctx.open_file(path)
    if layout_result.has_locked:
        locked = layout_result.locked[0]
        record_locked(plugin, layout_result.locked)
        if ctx.policy == "skip":
            locked.fallback_action = "skipped"
            return {}
        stem = os.path.splitext(os.path.basename(path))[0]
        placeholder = plugin.create_locked_placeholder("layout", f"locked_layout_{stem}", locked)
        locked.fallback_action = "placeholder"
        locked.fallback_node = placeholder
        return {"_locked_layout": placeholder}

    layout = Layout.decode(layout_result.data) if layout_result.was_sealed else Layout.load(path)
    directory = os.path.dirname(os.path.abspath(path))
    model_paths, _missing_models = resolve_layout_models(layout, directory, models)
    any_sealed = layout_result.was_sealed or any(
        is_sealed(p) or is_sealed(geometry_path_for(p)) for p in model_paths.values()
    )
    if not any_sealed and super_import_layout is not None:
        # Check if sibling camera rig is sealed too.
        camera_rig_path = None
        for entry in sorted(os.listdir(directory)) if os.path.isdir(directory) else ():
            if entry.lower().endswith(".krscam"):
                camera_rig_path = os.path.join(directory, entry)
                break
        if camera_rig_path is None or not is_sealed(camera_rig_path):
            return super_import_layout(path, models)

    scale = plugin.metres_per_unit()
    cameras, _missing_cams = _resolve_layout_cameras_optics(layout, directory, ctx, plugin)

    placed: Dict[str, Any] = {}
    for node in order_layout_nodes(layout):
        scene_node = None
        if node.model and node.model in model_paths:
            scene_node = plugin.import_model(model_paths[node.model], optics=ctx)
        elif node.camera and node.camera in cameras:
            cam_entry = cameras[node.camera]
            if isinstance(cam_entry, LockedLayer):
                if ctx.policy == "skip":
                    cam_entry.fallback_action = "skipped"
                    continue
                scene_node = plugin.create_locked_placeholder(
                    "cameras", node.name, cam_entry
                )
                cam_entry.fallback_action = "placeholder"
                cam_entry.fallback_node = scene_node
            else:
                scene_node = plugin.create_camera(cam_entry, name=node.name)
        else:
            scene_node = plugin.create_empty(node.name)

        if scene_node is None:
            continue
        parent = placed.get(node.parent) if node.parent else None
        if parent is not None:
            plugin.set_parent(scene_node, parent)
        matrix = canonical_matrix_to_scene(
            node.transform, plugin.up_axis, scale, row_vector=plugin.row_vector
        )
        plugin.set_local_transform(scene_node, matrix, parent=parent)
        placed[node.name] = scene_node
    return placed


def _resolve_layout_cameras_optics(layout, directory: str, ctx: OpticsContext, plugin: Any):
    """Resolve cameras referenced by a layout, returning ``LockedLayer`` entries when sealed."""
    from kur1ous.camera import CameraRig

    wanted = [node.camera for node in layout.nodes if node.camera]
    if not wanted or not directory or not os.path.isdir(directory):
        return {}, wanted
    rigs = sorted(name for name in os.listdir(directory) if name.lower().endswith(".krscam"))
    if len(rigs) != 1:
        return resolve_layout_cameras(layout, directory)
    rig_path = os.path.join(directory, rigs[0])
    if not is_sealed(rig_path):
        return resolve_layout_cameras(layout, directory)
    result = ctx.open_file(rig_path)
    if result.has_locked:
        locked = result.locked[0]
        record_locked(plugin, result.locked)
        return {name: locked for name in wanted}, []
    rig = CameraRig.decode(result.data)
    return resolve_layout_cameras(layout, directory, rig=rig)


def import_combo_with_optics(
    plugin: Any,
    path: str,
    *,
    name: Optional[str] = None,
    selection: Any = None,
    policy: MatchPolicy = DEFAULT_POLICY,
    optics: Optional[OpticsContext] = None,
    **options: Any,
) -> ComboImportResult:
    """Import a ``.krsc`` combo bundle, applying per-layer fallbacks for sealed layers."""
    from kur1ous.combo import Combo

    ctx = resolve_context(optics)
    raw = Path(path).read_bytes()
    combo, model, look, light_rig, geometry, materials, _textures, locked = Combo.unpack_with_optics(
        raw, optics=ctx
    )
    record_locked(plugin, locked)

    outcome = ComboImportResult(locked=list(locked))
    locked_by_layer: Dict[str, LockedLayer] = {item.layer: item for item in locked}
    stem = name or (combo.name if combo is not None else os.path.splitext(os.path.basename(path))[0])

    # 1. Geometry / Model
    if model is not None and geometry is not None:
        outcome.opened_layers.append("geometry")
        if getattr(plugin, "persist_decrypted_geometry", False):
            cache = plugin._optics_temp_cache()
            krsm_path, _krsgeo_path = cache.write_pair(stem, model.encode(), geometry)
            outcome.model = plugin.import_model(krsm_path, optics=ctx, **options)
        else:
            with tempfile.TemporaryDirectory(prefix="kur1ous_combo_") as tmpdir:
                krsm_path = os.path.join(tmpdir, f"{stem}.krsm")
                krsgeo_path = os.path.join(tmpdir, f"{stem}.krsgeo")
                Path(krsm_path).write_bytes(model.encode())
                Path(krsgeo_path).write_bytes(geometry)
                outcome.model = plugin.import_model(krsm_path, optics=ctx, **options)
    elif "geometry" in locked_by_layer:
        geo_locked = locked_by_layer["geometry"]
        if ctx.policy == "skip":
            geo_locked.fallback_action = "skipped"
        else:
            placeholder = plugin.create_locked_placeholder(
                "geometry", f"locked_geometry_{stem}", geo_locked, **options
            )
            geo_locked.fallback_action = "placeholder"
            geo_locked.fallback_node = placeholder
            outcome.placeholders["geometry"] = placeholder
            outcome.fallback_layers.append("geometry")

    # 2. Look / Materials
    mat_map = {mat.address.lower(): mat for mat in (materials or ())}
    look_locked = locked_by_layer.get("look")
    mat_locked = locked_by_layer.get("materials")
    target_sel = selection if selection is not None else ([outcome.model] if outcome.model is not None else None)

    if look is not None:
        outcome.opened_layers.append("look")
        if mat_map:
            outcome.opened_layers.append("materials")
        locked_hashes: Dict[str, LockedLayer] = {}
        if mat_locked is not None:
            for binding in getattr(look, "bindings", ()):
                addr_hex = binding.material_hash.hex().lower()
                if addr_hex not in mat_map:
                    locked_hashes[addr_hex] = mat_locked
            outcome.fallback_layers.append("materials")
        resolver = OpticsFallbackResolver(
            mat_map, locked_hashes=locked_hashes, fallback_policy=ctx.policy
        )
        outcome.look_application = plugin.import_look(
            look,
            resolver,
            selection=target_sel,
            policy=policy,
            strict=False,
            optics=ctx,
            **options,
        )
    elif look_locked is not None:
        outcome.look_application = fallback_look_application(
            plugin, look_locked, selection=target_sel, policy=ctx.policy, **options
        )
        if ctx.policy == "fallback":
            outcome.fallback_layers.append("look")

    # 3. Lights
    if light_rig is not None:
        outcome.opened_layers.append("light")
        created_lights = []
        for light in getattr(light_rig, "lights", ()):
            created_lights.append(plugin.create_light(light))
        outcome.lights = tuple(created_lights)
    elif "light" in locked_by_layer:
        light_locked = locked_by_layer["light"]
        if ctx.policy == "skip":
            light_locked.fallback_action = "skipped"
        else:
            placeholder = plugin.create_locked_placeholder(
                "light", f"locked_light_{stem}", light_locked, **options
            )
            light_locked.fallback_action = "placeholder"
            light_locked.fallback_node = placeholder
            outcome.placeholders["light"] = placeholder
            outcome.fallback_layers.append("light")

    return outcome


def seal_written_paths(
    ctx: OpticsContext,
    paths: Sequence[str],
    *,
    geometry_paths: Sequence[str] = (),
) -> List[str]:
    """Seal exported container and ``.krsgeo`` files in place when ``ctx.can_seal`` is True."""
    if not ctx.can_seal:
        return []
    sealed: List[str] = []
    for path in paths:
        if path and os.path.isfile(path) and ctx.seal_file(path):
            sealed.append(path)
    for geo_path in geometry_paths:
        if geo_path and os.path.isfile(geo_path) and ctx.seal_geometry_file(geo_path):
            sealed.append(geo_path)
    return sealed


__all__ = [
    "ComboImportResult",
    "OpticsFallbackResolver",
    "OpticsTempCache",
    "fallback_look_application",
    "import_combo_with_optics",
    "import_layout_with_optics",
    "record_locked",
    "seal_written_paths",
]
