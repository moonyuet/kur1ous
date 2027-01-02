"""Blender rigid-body simulation cache bridge for Hilbert-6th multi-scale FX exports.

Converts Blender Z-up rigid-body meshes and evaluated world transforms into canonical
right-handed Y-up metres/seconds/kg and delegates rest-geometry SHA-256 deduplication,
sleeping-island skipping, collision-impulse streams, and fine-debris aggregation to
:mod:`kur1ous.sim_cache`.

Pure helpers work without ``bpy`` so hostless unit tests run outside Blender.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from kur1ous.dcc._bake import column_length, quaternion_from_matrix
from kur1ous.dcc._layout import scene_matrix_to_canonical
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

from .geometry import _require_bpy, _scene_unit_scale

_EPS = 1e-12


def _q_normalize(q: Sequence[float]) -> Tuple[float, float, float, float]:
    w, x, y, z = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if n <= _EPS or not math.isfinite(n):
        return (1.0, 0.0, 0.0, 0.0)
    return (w / n, x / n, y / n, z / n)


def _q_mul(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float, float]:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _q_conj(q: Sequence[float]) -> Tuple[float, float, float, float]:
    return (float(q[0]), -float(q[1]), -float(q[2]), -float(q[3]))


def _angular_velocity_from_quats(
    q_prev: Sequence[float], q_curr: Sequence[float], dt: float
) -> List[float]:
    if dt <= _EPS:
        return [0.0, 0.0, 0.0]
    dq = _q_mul(_q_normalize(q_curr), _q_conj(_q_normalize(q_prev)))
    if dq[0] < 0.0:
        dq = (-dq[0], -dq[1], -dq[2], -dq[3])
    sin_half = math.sqrt(dq[1] * dq[1] + dq[2] * dq[2] + dq[3] * dq[3])
    if sin_half <= _EPS:
        return [0.0, 0.0, 0.0]
    theta = 2.0 * math.atan2(sin_half, max(-1.0, min(1.0, dq[0])))
    scale = (theta / dt) / sin_half
    return [dq[1] * scale, dq[2] * scale, dq[3] * scale]


def blender_rest_vertices_to_canonical(
    verts: Sequence[float],
    scale_xyz: Sequence[float] = (1.0, 1.0, 1.0),
    metres_per_unit: float = 1.0,
) -> Tuple[List[float], float]:
    """Convert flat Blender local vertices ``Z-up`` to canonical ``Y-up`` metres.

    Applies ``scale_xyz`` and ``metres_per_unit``, mapping ``(x, y, z) -> (x, z, -y)``.
    Returns ``(canonical_verts_flat, bounding_radius)`` measured from vertex centroid.
    """
    sx, sy, sz = float(scale_xyz[0]), float(scale_xyz[1]), float(scale_xyz[2])
    u = float(metres_per_unit)
    out: List[float] = []
    n = len(verts) // 3
    if n == 0:
        return out, 0.0

    cx = cy = cz = 0.0
    for i in range(n):
        bx = float(verts[3 * i]) * sx * u
        by = float(verts[3 * i + 1]) * sy * u
        bz = float(verts[3 * i + 2]) * sz * u
        # Z-up -> Y-up: (x, y, z) -> (x, z, -y)
        px, py, pz = bx, bz, -by
        out.extend((px, py, pz))
        cx += px
        cy += py
        cz += pz

    inv_n = 1.0 / n
    cx *= inv_n
    cy *= inv_n
    cz *= inv_n
    max_r2 = 0.0
    for i in range(n):
        dx = out[3 * i] - cx
        dy = out[3 * i + 1] - cy
        dz = out[3 * i + 2] - cz
        r2 = dx * dx + dy * dy + dz * dz
        if r2 > max_r2:
            max_r2 = r2
    return out, math.sqrt(max_r2)


def blender_world_matrix_to_canonical_pose(
    world_flat: Sequence[float],
    metres_per_unit: float = 1.0,
) -> Tuple[List[float], List[float]]:
    """Convert a flat row-major 4x4 Blender column-vector matrix to canonical ``(pos, quat)``.

    Returns ``([tx, ty, tz], [qw, qx, qy, qz])`` in right-handed Y-up metres.
    """
    canon = scene_matrix_to_canonical(world_flat, "Z", float(metres_per_unit), row_vector=False)
    pos = [float(canon[3]), float(canon[7]), float(canon[11])]
    scale = (
        column_length((canon[0], canon[4], canon[8])),
        column_length((canon[1], canon[5], canon[9])),
        column_length((canon[2], canon[6], canon[10])),
    )
    quat = list(_q_normalize(quaternion_from_matrix(canon, scale)))
    return pos, quat


def compute_rbd_velocities_and_impulses(
    times: Sequence[float],
    frame_poses: Sequence[Dict[str, Tuple[Sequence[float], Sequence[float]]]],
    masses: Dict[str, float],
    radii: Dict[str, float],
    active_flags: Optional[Sequence[Dict[str, bool]]] = None,
    gravity: Tuple[float, float, float] = (0.0, -9.81, 0.0),
    impulse_threshold: float = 0.5,
) -> List[RbdFrameInput]:
    """Derive finite-difference velocities and collision impulses from sampled RBD poses."""
    if len(times) != len(frame_poses):
        raise ValueError("times and frame_poses must have equal length")

    gx, gy, gz = float(gravity[0]), float(gravity[1]), float(gravity[2])
    frames: List[RbdFrameInput] = []
    prev_vel_map: Dict[str, List[float]] = {}

    for k, t_raw in enumerate(times):
        t = float(t_raw)
        poses_k = frame_poses[k]
        states: List[RbdPieceState] = []
        contacts: List[ContactImpulse] = []
        curr_vel_map: Dict[str, List[float]] = {}

        if k > 0:
            t_prev = float(times[k - 1])
            dt = max(t - t_prev, _EPS)
            poses_prev = frame_poses[k - 1]
        else:
            dt = 0.0
            poses_prev = {}

        for name in sorted(poses_k.keys()):
            pos_raw, quat_raw = poses_k[name]
            pos = [float(pos_raw[0]), float(pos_raw[1]), float(pos_raw[2])]
            quat = list(_q_normalize(quat_raw))
            mass = float(masses.get(name, 1.0))
            radius = float(radii.get(name, 1.0))
            is_active = True if active_flags is None else bool(active_flags[k].get(name, True))

            if k > 0 and name in poses_prev:
                p_prev, q_prev = poses_prev[name]
                lin_v = [
                    (pos[0] - float(p_prev[0])) / dt,
                    (pos[1] - float(p_prev[1])) / dt,
                    (pos[2] - float(p_prev[2])) / dt,
                ]
                ang_v = _angular_velocity_from_quats(q_prev, quat, dt)
            else:
                lin_v = [0.0, 0.0, 0.0]
                ang_v = [0.0, 0.0, 0.0]

            curr_vel_map[name] = lin_v

            if k >= 2 and name in prev_vel_map and name in poses_prev:
                v_prev = prev_vel_map[name]
                dvx = lin_v[0] - (v_prev[0] + gx * dt)
                dvy = lin_v[1] - (v_prev[1] + gy * dt)
                dvz = lin_v[2] - (v_prev[2] + gz * dt)
                dv_mag = math.sqrt(dvx * dvx + dvy * dvy + dvz * dvz)
                imp_mag = mass * dv_mag
                if imp_mag > impulse_threshold:
                    inv_dv = 1.0 / max(dv_mag, _EPS)
                    p_prev = poses_prev[name][0]
                    contacts.append(
                        ContactImpulse(
                            time=0.5 * (float(times[k - 1]) + t),
                            piece_a=name,
                            piece_b="collider",
                            point=[float(p_prev[0]), float(p_prev[1]), float(p_prev[2])],
                            normal=[dvx * inv_dv, dvy * inv_dv, dvz * inv_dv],
                            impulse_magnitude=imp_mag,
                        )
                    )

            states.append(
                RbdPieceState(
                    name=name,
                    position=pos,
                    quaternion=quat,
                    linear_velocity=lin_v,
                    angular_velocity=ang_v,
                    active=is_active,
                    sleeping=False,
                    mass=mass,
                    bounding_radius=radius,
                )
            )

        prev_vel_map = curr_vel_map
        frames.append(RbdFrameInput(time=t, states=states, contacts=contacts))

    return frames


def _collect_active_rbd_objects(bpy, objects=None):
    candidates = list(objects) if objects is not None else list(bpy.context.scene.objects)
    found = []
    for obj in candidates:
        if getattr(obj, "type", None) != "MESH":
            continue
        rb = getattr(obj, "rigid_body", None)
        if rb is not None and getattr(rb, "type", "") == "ACTIVE":
            found.append(obj)
    if not found:
        raise ValueError("no active rigid-body mesh objects found in Blender scene")
    return found


def export_rbd_cache(
    directory: str,
    objects=None,
    frame_range: Optional[Tuple[int, int]] = None,
    bake: bool = True,
    config: Optional[RbdMultiScaleConfig] = None,
    name: Optional[str] = None,
    encoding: str = "binary",
    impulse_threshold: float = 0.5,
) -> RbdExportResult:
    """Export active Blender rigid-body objects as a Hilbert-6th multi-scale RBD cache."""
    bpy = _require_bpy()
    scene = bpy.context.scene
    fps = float(scene.render.fps) / float(getattr(scene.render, "fps_base", 1.0) or 1.0)
    unit_scale = _scene_unit_scale(bpy)

    if frame_range is not None:
        first, last = int(frame_range[0]), int(frame_range[1])
    else:
        first, last = int(scene.frame_start), int(scene.frame_end)

    rbd_objects = _collect_active_rbd_objects(bpy, objects)

    rbw = getattr(scene, "rigidbody_world", None)
    if bake and rbw is not None:
        pc = getattr(rbw, "point_cache", None)
        if pc is not None:
            pc.frame_start = min(int(pc.frame_start), first)
            pc.frame_end = max(int(pc.frame_end), last)
        try:
            bpy.ops.ptcache.bake_all(bake=True)
        except Exception:
            # Headless contexts occasionally refuse ptcache operators; stepping frames
            # sequentially below evaluates Bullet live.
            pass

    # Capture rest-state meshes once before stepping simulation.
    scene.frame_set(first)
    rest_pieces: List[RbdPieceRest] = []
    masses: Dict[str, float] = {}
    radii: Dict[str, float] = {}
    for obj in rbd_objects:
        mesh = obj.data
        flat_local: List[float] = []
        for v in mesh.vertices:
            flat_local.extend((float(v.co[0]), float(v.co[1]), float(v.co[2])))
        canon_verts, radius = blender_rest_vertices_to_canonical(
            flat_local, scale_xyz=tuple(obj.scale), metres_per_unit=unit_scale
        )
        offsets: List[int] = [0]
        indices: List[int] = []
        for poly in mesh.polygons:
            verts_ids = list(poly.vertices)
            indices.extend(int(i) for i in verts_ids)
            offsets.append(len(indices))
        mass = float(obj.rigid_body.mass)
        slot_names = [slot.name or "default" for slot in obj.material_slots] or ["default"]
        masses[obj.name] = mass
        radii[obj.name] = radius
        rest_pieces.append(
            RbdPieceRest(
                name=obj.name,
                verts=canon_verts,
                offsets=offsets,
                indices=indices,
                mass=mass,
                bounding_radius=radius,
                material_slots=slot_names,
            )
        )

    # Step frames sequentially so Bullet evaluates smoothly even without pre-bake.
    times: List[float] = []
    frame_poses: List[Dict[str, Tuple[List[float], List[float]]]] = []
    active_flags: List[Dict[str, bool]] = []
    for frame in range(first, last + 1):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        poses_k: Dict[str, Tuple[List[float], List[float]]] = {}
        active_k: Dict[str, bool] = {}
        for obj in rbd_objects:
            ev_obj = obj.evaluated_get(depsgraph)
            mw = ev_obj.matrix_world
            flat_mw = [float(mw[r][c]) for r in range(4) for c in range(4)]
            poses_k[obj.name] = blender_world_matrix_to_canonical_pose(flat_mw, unit_scale)
            rb = getattr(ev_obj, "rigid_body", None)
            active_k[obj.name] = bool(getattr(rb, "enabled", True)) if rb is not None else True
        times.append((frame - first) / fps)
        frame_poses.append(poses_k)
        active_flags.append(active_k)

    raw_g = getattr(scene, "gravity", (0.0, 0.0, -9.81))
    # Z-up gravity -> canonical Y-up gravity: (x, y, z) -> (x, z, -y)
    gravity = (float(raw_g[0]), float(raw_g[2]), -float(raw_g[1]))

    rbd_frames = compute_rbd_velocities_and_impulses(
        times,
        frame_poses,
        masses=masses,
        radii=radii,
        active_flags=active_flags,
        gravity=gravity,
        impulse_threshold=impulse_threshold,
    )

    cfg = config or RbdMultiScaleConfig(fps=fps)
    return export_rbd_multiscale(
        directory,
        name or scene.name or "blender_rbd_fx",
        rest_pieces,
        rbd_frames,
        config=cfg,
        encoding=encoding,
    )


def _zup_vec_to_yup(vec: Sequence[float], scale: float) -> List[float]:
    return [float(vec[0]) * scale, float(vec[2]) * scale, -float(vec[1]) * scale]


def read_blender_particle_frame(
    source,
    time: float,
    metres_per_unit: float = 1.0,
    vdb_path: Optional[str] = None,
) -> FlipFrameInput:
    """Read one Blender particle-system or pointcloud/mesh frame into canonical :class:`FlipFrameInput`.

    Accepts either an object carrying a ``particles`` sequence (each with ``.location``,
    ``.velocity``, optional ``.size``, and ``.alive_state``) or a mesh/pointcloud carrying
    ``vertices`` (each with ``.co``) and an optional ``v``/``velocity`` point attribute.
    Converts Blender Z-up ``(x, y, z)`` into canonical Y-up metres ``(x, z, -y)``.
    """
    scale = float(metres_per_unit)
    positions: List[List[float]] = []
    velocities: List[List[float]] = []
    masses: List[float] = []

    particles = getattr(source, "particles", None)
    if particles is not None:
        for p in particles:
            alive = str(getattr(p, "alive_state", "ALIVE")).upper()
            if alive == "DEAD":
                continue
            loc = getattr(p, "location", (0.0, 0.0, 0.0))
            vel = getattr(p, "velocity", (0.0, 0.0, 0.0))
            size = float(getattr(p, "size", 0.0) or 0.0)
            positions.append(_zup_vec_to_yup(loc, scale))
            velocities.append(_zup_vec_to_yup(vel, scale))
            if size > 0.0:
                r = size * 0.5 * scale
                masses.append(max((4.0 / 3.0) * math.pi * r * r * r * 1000.0, 1e-6))
            else:
                masses.append(1.0)
        return FlipFrameInput(
            time=float(time),
            positions=positions,
            velocities=velocities,
            masses=masses,
            vdb_path=vdb_path,
        )

    mesh = getattr(source, "data", source)
    vertices = list(getattr(mesh, "vertices", ()))
    vel_attr = None
    attributes = getattr(mesh, "attributes", None)
    if attributes is not None:
        vel_attr = attributes.get("velocity") or attributes.get("v")
    vel_data = getattr(vel_attr, "data", None) if vel_attr is not None else None

    for idx, v in enumerate(vertices):
        co = getattr(v, "co", v)
        positions.append(_zup_vec_to_yup(co, scale))
        if vel_data is not None and idx < len(vel_data):
            raw_v = getattr(vel_data[idx], "vector", vel_data[idx])
            velocities.append(_zup_vec_to_yup(raw_v, scale))
        else:
            velocities.append([0.0, 0.0, 0.0])
        masses.append(1.0)

    return FlipFrameInput(
        time=float(time),
        positions=positions,
        velocities=velocities,
        masses=masses,
        vdb_path=vdb_path,
    )


def export_flip_cache(
    directory: str,
    obj=None,
    particle_system=None,
    frame_range: Optional[Tuple[int, int]] = None,
    config: Optional[FlipMultiScaleConfig] = None,
    vdb_paths: Optional[Sequence[Optional[str]]] = None,
    name: Optional[str] = None,
) -> FlipExportResult:
    """Export a Blender FLIP / fluid particle object across ``frame_range``."""
    bpy = _require_bpy()
    scene = bpy.context.scene
    fps = float(scene.render.fps) / float(getattr(scene.render, "fps_base", 1.0) or 1.0)
    unit_scale = _scene_unit_scale(bpy)

    if obj is None:
        obj = getattr(bpy.context, "active_object", None)
    if obj is None:
        raise ValueError("select a Blender fluid/particle object first (or pass obj=...)")
    if frame_range is not None:
        first, last = int(frame_range[0]), int(frame_range[1])
    else:
        first, last = int(scene.frame_start), int(scene.frame_end)

    frames: List[FlipFrameInput] = []
    for idx, frame in enumerate(range(first, last + 1)):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        ev_obj = obj.evaluated_get(depsgraph)
        source = ev_obj
        if particle_system is not None:
            ps_map = getattr(ev_obj, "particle_systems", None)
            if ps_map is not None:
                source = (
                    ps_map[particle_system]
                    if isinstance(particle_system, (str, int))
                    else particle_system
                )
        elif getattr(ev_obj, "particle_systems", None):
            if len(ev_obj.particle_systems) > 0:
                source = ev_obj.particle_systems[0]
        vdb = vdb_paths[idx] if vdb_paths is not None and idx < len(vdb_paths) else None
        frames.append(read_blender_particle_frame(source, (frame - first) / fps, unit_scale, vdb))

    return export_flip_multiscale(
        directory,
        name or getattr(obj, "name", None) or "blender_flip_fx",
        frames,
        config=config,
    )
