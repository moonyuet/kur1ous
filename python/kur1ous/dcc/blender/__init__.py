"""Blender integration.

Importing this module does not require ``bpy`` — the DCC package is only
imported inside the functions that need it. Loaded as a Blender add-on it
registers operators and a sidebar panel for models, looks, lights, cameras,
rigs, animation, layouts and MaterialX.
"""

from __future__ import annotations

from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._look import DEFAULT_POLICY, LookApplication
from kur1ous.host import bind_host_api
from kur1ous.look import Look

from . import ui as _ui
from .controller import BlenderPlugin
from .dataclass import (
    BLENDER_CHANNELS as _BLENDER_CHANNELS,
    BLENDER_CONFIG,
    BLENDER_LIGHT_KINDS as _BLENDER_LIGHT_KINDS,
    BLENDER_LIGHT_TYPES as _BLENDER_LIGHT_TYPES,
    BLENDER_OPENPBR_DEFAULTS as _BLENDER_OPENPBR_DEFAULTS,
    BLENDER_OPENPBR_SOCKETS as _BLENDER_OPENPBR_SOCKETS,
    UNITS,
    UP_AXIS,
    bl_info,
)
from .geometry import (
    BlenderGeometryAdapter,
    _descendant_objects,
    _extract_geometry,
    _extract_mesh_geometry,
    _gather_meshes,
    _is_collection,
    _is_exportable_mesh,
    _iter_collection_meshes,
    _numpy,
    _require_bpy,
    _scene_basis,
    _scene_unit_scale,
    local_from_armature_matrix,
    posed_armature_matrix,
)
from .materials import (
    BlenderMaterialAdapter,
    _apply_material_def,
    _blender_light_color_map,
    _blender_openpbr_notes,
    _blender_wire_light_color_map,
    _find_socket,
    _set_blender_colorspace,
)

from .simulation import (
    blender_rest_vertices_to_canonical,
    blender_world_matrix_to_canonical_pose,
    compute_rbd_velocities_and_impulses,
    export_flip_cache,
    export_rbd_cache,
    read_blender_particle_frame,
)

#: The plugin the module-level functions delegate to.
_PLUGIN = BlenderPlugin()
bind_host_api(_PLUGIN, globals())


def export_model(obj, path: str, encoding: str = "ascii", layout=None, bake=None, optics=None):
    """Export one mesh, or every mesh under ``obj``, as ``.krsm`` model(s)."""
    return _PLUGIN.export_model(path, encoding, obj, layout, bake, optics=optics)


def import_model(path: str, up_axis: str = "Z", optics=None):
    """Import a ``.krsm`` + ``.krsgeo`` pair."""
    return _PLUGIN.import_model(path, up_axis=up_axis, optics=optics)


def plan_look(look: Look, obj=None, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to ``obj``, or to the selection, would assign."""
    return _PLUGIN.plan_look(look, policy, obj)


def import_look(
    look: Look,
    resolver=None,
    obj=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
    optics=None,
) -> LookApplication:
    """Apply ``look`` to ``obj`` (or the selection)."""
    return _PLUGIN.import_look(
        look, resolver, selection=obj, policy=policy, strict=strict, optics=optics
    )


def register():
    """Register the add-on (called by Blender when enabled)."""
    return _ui.register(export_model, import_model)


def unregister():
    """Unregister the add-on (called when Blender disables it)."""
    return _ui.unregister()
