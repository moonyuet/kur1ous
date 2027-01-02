"""Houdini integration.

Importing this module does not require ``hou`` — the DCC package is only
imported inside the functions that need it. It mirrors the Blender and Maya
integrations: ``export_model`` writes a ``.krsm`` + ``.krsgeo`` pair from the
selected SOP geometry, and ``import_model`` rebuilds geometry from such a pair.

Export walks the selection recursively: picking a subnet or a geo object exports
every SOP inside it, one ``.krsm`` per SOP.

Houdini is (by default) Y-up and meter-based; canonical ``.krs*`` space is
right-handed, Y-up, meters, so only unit conversion is required.
"""

from __future__ import annotations

from kur1ous.assigner import AssignmentReport, MatchPolicy
from kur1ous.dcc._look import DEFAULT_POLICY, LookApplication
from kur1ous.host import bind_host_api
from kur1ous.look import Look

from .controller import HoudiniPlugin
from .dataclass import (
    DEFAULT_PROFILE,
    HDA_CACHE_TYPE as _HDA_CACHE_TYPE,
    HDA_LIVE_TYPE as _HDA_LIVE_TYPE,
    HOUDINI_CONFIG,
    HOUDINI_LIGHT_TYPES as _HOUDINI_LIGHT_TYPES,
    HOUDINI_OPENPBR_PARMS as _HOUDINI_OPENPBR_PARMS,
    HoudiniMeshHandle,
    LINEAR_UNITS as _LINEAR_UNITS,
    MATERIALX,
    MATERIAL_ATTR as _MATERIAL_ATTR,
    OPENPBR,
    PRINCIPLED,
    PROFILES,
    PROFILES_BY_TYPE,
    ShaderProfile,
    UNIT_ALIASES as _UNIT_ALIASES,
    UNITS,
    UP_AXIS,
)
from .geometry import (
    HoudiniGeometryAdapter,
    _DECODE_CODE,
    _DECODE_CODE_CACHE,
    _HDA_DIR,
    _capture_sop_code,
    _collect_geometries,
    _extract_geometry,
    _has_content,
    _install_hda,
    _is_container,
    _joint_sop_code,
    _layout_parent_name,
    _node_geometry,
    _obj_node,
    _parent_object,
    _require_hou,
    _scene_unit_scale,
    _world_matrix,
)
from .materials import (
    HoudiniMaterialAdapter,
    _apply_material_def,
    _assign_materials,
    _ensure_image_node,
    _ensure_material_node,
    _material_network,
    _material_paths,
    _material_slot_map,
    _prim_group,
    _read_openpbr_node,
    profile_for_material,
    shader_profile,
)

from .simulation import (
    export_flip_cache,
    export_rbd_cache,
    read_houdini_flip_frame,
    read_houdini_rbd_frame,
)

#: The plugin the module-level functions delegate to.
_PLUGIN = HoudiniPlugin()
bind_host_api(_PLUGIN, globals())


def export_model(path, encoding="ascii", node=None, layout=None, bake=None, optics=None):
    """Export the selected SOP geometry — and everything under it — as ``.krsm``."""
    return _PLUGIN.export_model(path, encoding, node, layout, bake, optics=optics)


def import_model(path, node=None, cache=False, optics=None):
    """Import a ``.krsm`` + ``.krsgeo`` pair."""
    return _PLUGIN.import_model(path, node=node, cache=cache, optics=optics)


def plan_look(look: Look, node=None, policy: MatchPolicy = DEFAULT_POLICY) -> AssignmentReport:
    """Report what applying ``look`` to the selection would assign."""
    return _PLUGIN.plan_look(look, policy, node)


def import_look(
    look: Look,
    resolver=None,
    node=None,
    policy: MatchPolicy = DEFAULT_POLICY,
    strict: bool = False,
    shader=None,
    reuse_existing: bool = True,
    optics=None,
) -> LookApplication:
    """Apply ``look`` to ``node`` (or the selection)."""
    shader_profile(shader)
    return _PLUGIN.import_look(
        look,
        resolver,
        selection=node,
        policy=policy,
        strict=strict,
        shader=shader,
        reuse_existing=reuse_existing,
        optics=optics,
    )
