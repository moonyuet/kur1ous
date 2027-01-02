"""Houdini simulation cache bridge for Hilbert-6th multi-scale physics exports.

Reads FLIP fluid particle/VDB frames and RBD packed-primitive/DOP impact frames from
Houdini SOP geometries (or duck-typed hostless stand-ins in unit tests) and delegates
scale separation, conservation validation, compression, and serialization to
:mod:`kur1ous.sim_cache`.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from kur1ous.sim_cache import (
    ContactImpulse,
    FlipExportResult,
    FlipFrameInput,
    FlipMultiScaleConfig,
    RbdExportResult,
    RbdFrameInput,
    RbdMultiScaleConfig,
    RbdPieceRest,
    RbdPieceState,
    export_flip_multiscale,
    export_rbd_multiscale,
)

from .geometry import _require_hou, _scene_unit_scale


def _has_point_attrib(geo, name: str) -> bool:
    finder = getattr(geo, "findPointAttrib", None)
    if callable(finder):
        return finder(name) is not None
    return False


def _has_prim_attrib(geo, name: str) -> bool:
    finder = getattr(geo, "findPrimAttrib", None)
    if callable(finder):
        return finder(name) is not None
    return False


def _point_attrib_or(point, geo, name: str, default=None):
    if _has_point_attrib(geo, name):
        try:
            return point.attribValue(name)
        except Exception:
            return default
    return default


def _prim_attrib_or(prim, geo, name: str, default=None):
    if _has_prim_attrib(geo, name):
        try:
            return prim.attribValue(name)
        except Exception:
            return default
    return default


def _houdini_orient_to_canonical_quat(orient: Sequence[float]) -> Tuple[float, float, float, float]:
    """Convert Houdini ``orient`` ``(x, y, z, w)`` to canonical ``(w, x, y, z)``."""
    return (float(orient[3]), float(orient[0]), float(orient[1]), float(orient[2]))


def _point_micro_tag(point, geo) -> str:
    if _has_point_attrib(geo, "sim_tag"):
        val = str(point.attribValue("sim_tag") or "").strip().lower()
        if val:
            return val
    for group_name in ("spray", "foam", "whitewater", "splash", "mist", "bubble"):
        if _has_point_attrib(geo, group_name):
            try:
                if bool(point.attribValue(group_name)):
                    return group_name
            except Exception:
                pass
    return ""


def read_houdini_flip_frame(
    geo,
    time: float,
    metres_per_unit: float = 1.0,
    vdb_path: Optional[str] = None,
) -> FlipFrameInput:
    """Read one FLIP fluid SOP geometry frame into canonical :class:`FlipFrameInput`."""
    scale = float(metres_per_unit)
    positions: List[List[float]] = []
    velocities: List[List[float]] = []
    masses: List[float] = []
    vorticities: Optional[List[float]] = [] if _has_point_attrib(geo, "vorticity") else None
    sdfs: Optional[List[float]] = (
        []
        if (_has_point_attrib(geo, "sdf") or _has_point_attrib(geo, "surface"))
        else None
    )
    sdf_attr = "sdf" if _has_point_attrib(geo, "sdf") else "surface"
    tags: List[str] = []
    any_tag = False

    has_v = _has_point_attrib(geo, "v")
    has_mass = _has_point_attrib(geo, "mass")
    has_density = _has_point_attrib(geo, "density")
    has_pscale = _has_point_attrib(geo, "pscale")

    for point in geo.points():
        pos = point.position()
        positions.append([float(pos[0]) * scale, float(pos[1]) * scale, float(pos[2]) * scale])
        if has_v:
            v = point.attribValue("v")
            velocities.append([float(v[0]) * scale, float(v[1]) * scale, float(v[2]) * scale])
        else:
            velocities.append([0.0, 0.0, 0.0])

        if has_mass:
            masses.append(float(point.attribValue("mass")))
        elif has_density and has_pscale:
            r = float(point.attribValue("pscale")) * scale
            dens = float(point.attribValue("density"))
            masses.append(max(dens * (4.0 / 3.0) * math.pi * r * r * r, 0.0))
        else:
            masses.append(1.0)

        if vorticities is not None:
            raw_vort = point.attribValue("vorticity")
            if isinstance(raw_vort, (list, tuple)):
                vorticities.append(
                    math.sqrt(
                        float(raw_vort[0]) ** 2
                        + float(raw_vort[1]) ** 2
                        + float(raw_vort[2]) ** 2
                    )
                )
            else:
                vorticities.append(float(raw_vort))

        if sdfs is not None:
            sdfs.append(float(point.attribValue(sdf_attr)) * scale)

        tag = _point_micro_tag(point, geo)
        if tag:
            any_tag = True
        tags.append(tag)

    return FlipFrameInput(
        time=float(time),
        positions=positions,
        velocities=velocities,
        masses=masses,
        vorticity=vorticities,
        sdf=sdfs,
        tags=tags if any_tag else None,
        vdb_path=vdb_path,
    )


def _read_impact_records(impact_geo, time: float, scale: float) -> List[ContactImpulse]:
    if impact_geo is None:
        return []
    contacts: List[ContactImpulse] = []
    for point in impact_geo.points():
        pos_raw = _point_attrib_or(point, impact_geo, "position", None)
        if pos_raw is None:
            pos_raw = point.position()
        normal_raw = _point_attrib_or(point, impact_geo, "normal", (0.0, 1.0, 0.0))
        impulse = float(_point_attrib_or(point, impact_geo, "impulse", 0.0))
        tangent_raw = _point_attrib_or(
            point, impact_geo, "tangent_impulse", (0.0, 0.0, 0.0)
        )
        t = float(_point_attrib_or(point, impact_geo, "time", time))
        piece_a = str(_point_attrib_or(point, impact_geo, "objname", ""))
        piece_b = str(_point_attrib_or(point, impact_geo, "otherobjname", ""))
        contacts.append(
            ContactImpulse(
                time=t,
                piece_a=piece_a,
                piece_b=piece_b,
                point=[float(pos_raw[0]) * scale, float(pos_raw[1]) * scale, float(pos_raw[2]) * scale],
                normal=[float(normal_raw[0]), float(normal_raw[1]), float(normal_raw[2])],
                impulse_magnitude=impulse * scale,
                tangent_impulse=[
                    float(tangent_raw[0]) * scale,
                    float(tangent_raw[1]) * scale,
                    float(tangent_raw[2]) * scale,
                ],
            )
        )
    return contacts


def _unit_cube_rest(name: str, radius: float, mass: float) -> RbdPieceRest:
    s = max(float(radius), 1e-4) / math.sqrt(3.0)
    verts = [
        -s, -s, -s, s, -s, -s, s, s, -s, -s, s, -s,
        -s, -s, s, s, -s, s, s, s, s, -s, s, s,
    ]
    offsets = [0, 4, 8, 12, 16, 20, 24]
    indices = [
        0, 3, 2, 1,
        4, 5, 6, 7,
        0, 1, 5, 4,
        2, 3, 7, 6,
        0, 4, 7, 3,
        1, 2, 6, 5,
    ]
    return RbdPieceRest(
        name=name,
        verts=verts,
        offsets=offsets,
        indices=indices,
        mass=mass,
        bounding_radius=radius,
    )


def read_houdini_rbd_frame(
    geo,
    time: float,
    metres_per_unit: float = 1.0,
    impact_geo=None,
) -> Tuple[List[RbdPieceRest], RbdFrameInput]:
    """Read one Houdini packed-RBD SOP frame and optional DOP impact geometry.

    Converts Houdini ``orient`` ``(x, y, z, w)`` into canonical ``(w, x, y, z)`` and
    scales positions/velocities/radii by ``metres_per_unit``.
    """
    scale = float(metres_per_unit)
    rest_pieces: List[RbdPieceRest] = []
    states: List[RbdPieceState] = []

    points = list(geo.points())
    for idx, point in enumerate(points):
        name = str(_point_attrib_or(point, geo, "name", f"piece_{idx}"))
        pos_raw = point.position()
        pos = [float(pos_raw[0]) * scale, float(pos_raw[1]) * scale, float(pos_raw[2]) * scale]
        v_raw = _point_attrib_or(point, geo, "v", (0.0, 0.0, 0.0))
        lin_v = [float(v_raw[0]) * scale, float(v_raw[1]) * scale, float(v_raw[2]) * scale]
        w_raw = _point_attrib_or(point, geo, "w", (0.0, 0.0, 0.0))
        ang_v = [float(w_raw[0]), float(w_raw[1]), float(w_raw[2])]
        orient_raw = _point_attrib_or(point, geo, "orient", (0.0, 0.0, 0.0, 1.0))
        quat = _houdini_orient_to_canonical_quat(orient_raw)
        mass = float(_point_attrib_or(point, geo, "mass", 1.0))
        active = bool(_point_attrib_or(point, geo, "active", 1))
        sleeping = bool(
            _point_attrib_or(
                point,
                geo,
                "sleeping",
                _point_attrib_or(point, geo, "bullet_sleeping", 0),
            )
        )
        radius = float(_point_attrib_or(point, geo, "pscale", 1.0)) * scale

        states.append(
            RbdPieceState(
                name=name,
                position=pos,
                quaternion=quat,
                linear_velocity=lin_v,
                angular_velocity=ang_v,
                active=active,
                sleeping=sleeping,
                mass=mass,
                bounding_radius=radius,
            )
        )
        rest_pieces.append(_unit_cube_rest(name, radius, mass))

    # Fall back to prim attributes if RBD metadata lives on packed primitives.
    if not states:
        for idx, prim in enumerate(geo.prims()):
            name = str(_prim_attrib_or(prim, geo, "name", f"piece_{idx}"))
            pos_raw = _prim_attrib_or(prim, geo, "P", (0.0, 0.0, 0.0))
            pos = [float(pos_raw[0]) * scale, float(pos_raw[1]) * scale, float(pos_raw[2]) * scale]
            v_raw = _prim_attrib_or(prim, geo, "v", (0.0, 0.0, 0.0))
            lin_v = [float(v_raw[0]) * scale, float(v_raw[1]) * scale, float(v_raw[2]) * scale]
            w_raw = _prim_attrib_or(prim, geo, "w", (0.0, 0.0, 0.0))
            ang_v = [float(w_raw[0]), float(w_raw[1]), float(w_raw[2])]
            orient_raw = _prim_attrib_or(prim, geo, "orient", (0.0, 0.0, 0.0, 1.0))
            quat = _houdini_orient_to_canonical_quat(orient_raw)
            mass = float(_prim_attrib_or(prim, geo, "mass", 1.0))
            active = bool(_prim_attrib_or(prim, geo, "active", 1))
            sleeping = bool(_prim_attrib_or(prim, geo, "sleeping", 0))
            radius = float(_prim_attrib_or(prim, geo, "pscale", 1.0)) * scale
            states.append(
                RbdPieceState(
                    name=name,
                    position=pos,
                    quaternion=quat,
                    linear_velocity=lin_v,
                    angular_velocity=ang_v,
                    active=active,
                    sleeping=sleeping,
                    mass=mass,
                    bounding_radius=radius,
                )
            )
            rest_pieces.append(_unit_cube_rest(name, radius, mass))

    contacts = _read_impact_records(impact_geo, float(time), scale)
    return rest_pieces, RbdFrameInput(time=float(time), states=states, contacts=contacts)


def _resolve_sop_node(hou, node):
    if node is None:
        selected = hou.selectedNodes()
        if not selected:
            raise ValueError("select a Houdini SOP node first (or pass node=...)")
        return selected[0]
    if isinstance(node, str):
        found = hou.node(node)
        if found is None:
            raise ValueError(f"node not found: {node!r}")
        return found
    return node


def _resolve_frame_range(hou, frame_range: Optional[Tuple[int, int]]) -> Tuple[int, int]:
    if frame_range is not None:
        return int(frame_range[0]), int(frame_range[1])
    first, last = hou.playbar.frameRange()
    return int(round(first)), int(round(last))


def export_flip_cache(
    directory: str,
    node=None,
    frame_range: Optional[Tuple[int, int]] = None,
    config: Optional[FlipMultiScaleConfig] = None,
    vdb_paths: Optional[Sequence[Optional[str]]] = None,
    name: Optional[str] = None,
) -> FlipExportResult:
    """Export a Houdini FLIP SOP node across ``frame_range`` using multi-scale physics."""
    hou = _require_hou()
    sop = _resolve_sop_node(hou, node)
    first, last = _resolve_frame_range(hou, frame_range)
    fps = float(hou.fps())
    scale = _scene_unit_scale(hou)
    frames: List[FlipFrameInput] = []
    for idx, frame in enumerate(range(first, last + 1)):
        hou.setFrame(frame)
        vdb = vdb_paths[idx] if vdb_paths is not None and idx < len(vdb_paths) else None
        frames.append(read_houdini_flip_frame(sop.geometry(), frame / fps, scale, vdb_path=vdb))
    return export_flip_multiscale(directory, name or sop.name(), frames, config=config)


def export_rbd_cache(
    directory: str,
    node=None,
    frame_range: Optional[Tuple[int, int]] = None,
    impact_node=None,
    config: Optional[RbdMultiScaleConfig] = None,
    name: Optional[str] = None,
    encoding: str = "binary",
) -> RbdExportResult:
    """Export a Houdini packed-RBD SOP node across ``frame_range`` using multi-scale physics."""
    hou = _require_hou()
    sop = _resolve_sop_node(hou, node)
    impact_sop = _resolve_sop_node(hou, impact_node) if impact_node is not None else None
    first, last = _resolve_frame_range(hou, frame_range)
    fps = float(hou.fps())
    scale = _scene_unit_scale(hou)

    rest_map: Dict[str, RbdPieceRest] = {}
    frames: List[RbdFrameInput] = []
    for frame in range(first, last + 1):
        hou.setFrame(frame)
        impact_geo = impact_sop.geometry() if impact_sop is not None else None
        rests, frame_input = read_houdini_rbd_frame(
            sop.geometry(), frame / fps, scale, impact_geo=impact_geo
        )
        for piece in rests:
            rest_map.setdefault(piece.name, piece)
        frames.append(frame_input)

    cfg = config or RbdMultiScaleConfig(fps=fps)
    return export_rbd_multiscale(
        directory,
        name or sop.name(),
        list(rest_map.values()),
        frames,
        config=cfg,
        encoding=encoding,
    )
