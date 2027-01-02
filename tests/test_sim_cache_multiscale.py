"""Hostless tests for Hilbert-6th multi-scale simulation cache export (Track C9).

Run: python tests/test_sim_cache_multiscale.py
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.animation import Clip  # noqa: E402
from kur1ous.dcc._layout import resolve_layout_models  # noqa: E402
from kur1ous.dcc.blender import (  # noqa: E402
    blender_rest_vertices_to_canonical,
    blender_world_matrix_to_canonical_pose,
    compute_rbd_velocities_and_impulses,
    read_blender_particle_frame,
)
from kur1ous.dcc.houdini import read_houdini_flip_frame, read_houdini_rbd_frame  # noqa: E402
from kur1ous.layout import Layout  # noqa: E402
from kur1ous.model import Model  # noqa: E402
from kur1ous.pointcloud import PointCloud  # noqa: E402
from kur1ous.sim_cache import (  # noqa: E402
    ContactImpulse,
    FlipFrameInput,
    FlipMultiScaleConfig,
    RbdFrameInput,
    RbdMultiScaleConfig,
    RbdPieceRest,
    RbdPieceState,
    SparseContinuumGrid,
    compute_divergence_stats,
    decode_advected_sequence,
    encode_advected_sequence,
    export_flip_multiscale,
    export_rbd_multiscale,
    interpolate_advected_frame,
    sample_rbd_subframe,
    validate_conservation,
)
from kur1ous.volume import VolumeSet  # noqa: E402


def _make_cube_mesh(half: float = 0.5):
    s = half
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
    return verts, offsets, indices


def _make_flip_cube_frame(time: float, gravity=(0.0, -9.81, 0.0), v0=(0.5, 0.0, 0.0)):
    """Build a 5x5x5 cell fluid cube with 8 particles per cell plus 6 spray particles."""
    h = 0.2
    positions = []
    velocities = []
    masses = []
    tags = []
    vx = v0[0] + gravity[0] * time
    vy = v0[1] + gravity[1] * time
    vz = v0[2] + gravity[2] * time
    dx = v0[0] * time + 0.5 * gravity[0] * time * time
    dy = v0[1] * time + 0.5 * gravity[1] * time * time
    dz = v0[2] * time + 0.5 * gravity[2] * time * time

    # 2x2x2 sub-cell lattice inside each 5x5x5 voxel -> 1000 fluid particles.
    sub_offsets = (0.25 * h, 0.75 * h)
    for ix in range(5):
        for iy in range(5):
            for iz in range(5):
                for ox in sub_offsets:
                    for oy in sub_offsets:
                        for oz in sub_offsets:
                            positions.append([ix * h + ox + dx, iy * h + oy + dy, iz * h + oz + dz])
                            velocities.append([vx, vy, vz])
                            masses.append(1.0)
                            tags.append("")

    # Explicit spray particles well outside the fluid cube.
    for k in range(6):
        positions.append([3.0 + k * 0.4 + dx, 1.5 + dy, 0.2 + dz])
        velocities.append([vx, vy, vz])
        masses.append(1.0)
        tags.append("spray")

    return FlipFrameInput(time=time, positions=positions, velocities=velocities, masses=masses, tags=tags)


def test_flip_knudsen_scale_separation_and_artifacts():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = FlipMultiScaleConfig(
            voxel_size=0.2,
            kn_threshold=0.35,
            min_interior_particles=4,
            gravity=(0.0, -9.81, 0.0),
        )
        frames = [_make_flip_cube_frame(i / 24.0) for i in range(6)]
        result = export_flip_multiscale(tmp, "splash_flip", frames, config=cfg)

        assert os.path.isfile(result.manifest_path)
        assert os.path.isfile(result.volume_set_path)
        m = result.manifest
        assert m.total_particles == 6 * 1006
        # Frame 0 inner 3x3x3 cells (27 cells * 8 particles = 216) move to continuum grid;
        # as the cube advects across voxel faces, sub-cell particles may split across extra
        # 6-connected interior cells that still hold >= min_interior_particles.
        assert m.frames[0].continuum_cells == 27, m.frames[0].continuum_cells
        assert m.frames[0].continuum_particles == 27 * 8, m.frames[0].continuum_particles
        assert m.frames[0].micro_particles == 1006 - 27 * 8, m.frames[0].micro_particles
        assert m.continuum_particles >= 6 * 27 * 8, m.continuum_particles
        assert m.micro_particles == m.total_particles - m.continuum_particles
        assert m.particle_reduction_ratio > 1.2, m.particle_reduction_ratio
        assert m.conservation_report.passed, m.conservation_report.violations
        assert m.compression_ratio > 1.5, m.compression_ratio

        # Verify canonical .krsvol VolumeSet resolves all slabs.
        vset = VolumeSet.load(result.volume_set_path)
        assert len(vset.volumes) == 6
        resolutions = vset.resolve(tmp)
        assert all(r.status == "ok" for r in resolutions), resolutions

        # Verify serialized continuum grid round-trips.
        with open(result.grid_paths[0], "rb") as fh:
            grid = SparseContinuumGrid.from_bytes(fh.read())
        assert len(grid.coords) == 27
        assert sum(grid.counts) == 27 * 8

        # Verify canonical .krspt micro-particle PointCloud loads cleanly.
        assert len(result.micro_pointcloud_paths) == 6
        pc = PointCloud.load(result.micro_pointcloud_paths[0])
        assert len(pc) == 1006 - 27 * 8

        with open(result.manifest_path, encoding="utf-8") as fh:
            parsed = json.load(fh)
        assert parsed["name"] == "splash_flip"
        assert parsed["conservation_report"]["passed"] is True


def test_flip_conservation_invariants_pass_and_detect_violations():
    # 1. Divergence-free translating flow passes all invariants.
    f0 = _make_flip_cube_frame(0.0, gravity=(0.0, -9.81, 0.0))
    f1 = _make_flip_cube_frame(1.0 / 24.0, gravity=(0.0, -9.81, 0.0))
    with tempfile.TemporaryDirectory() as tmp:
        res_ok = export_flip_multiscale(tmp, "ok_flip", [f0, f1], strict=True)
        assert res_ok.manifest.conservation_report.passed
        assert res_ok.manifest.conservation_report.max_mass_drift < 1e-6
        assert res_ok.manifest.conservation_report.max_divergence_rms < 1e-3

    # 2. Artificial mass loss triggers failure and raises under strict=True.
    bad_f1 = FlipFrameInput(
        time=1.0 / 24.0,
        positions=f1.positions[:-10],
        velocities=f1.velocities[:-10],
        masses=f1.masses[:-10],
    )
    with tempfile.TemporaryDirectory() as tmp:
        res_bad = export_flip_multiscale(tmp, "bad_mass", [f0, bad_f1], strict=False)
        assert not res_bad.manifest.conservation_report.passed
        assert any("mass drift" in v for v in res_bad.manifest.conservation_report.violations)
        try:
            export_flip_multiscale(tmp, "bad_mass_strict", [f0, bad_f1], strict=True)
        except ValueError as exc:
            assert "conservation check failed" in str(exc)
        else:
            raise AssertionError("strict=True must raise on mass drift violation")

    # 3. Radial expanding flow v = (x, y, z) has divergence = 3.0 != 0.
    expanding_pos = []
    expanding_vel = []
    h = 0.2
    sub_offsets = (0.25 * h, 0.75 * h)
    for ix in range(5):
        for iy in range(5):
            for iz in range(5):
                for ox in sub_offsets:
                    for oy in sub_offsets:
                        for oz in sub_offsets:
                            px, py, pz = ix * h + ox, iy * h + oy, iz * h + oz
                            expanding_pos.append([px, py, pz])
                            expanding_vel.append([px, py, pz])
    exp_frame = FlipFrameInput(time=0.0, positions=expanding_pos, velocities=expanding_vel)
    with tempfile.TemporaryDirectory() as tmp:
        res_div = export_flip_multiscale(tmp, "div_flow", [exp_frame], FlipMultiScaleConfig(voxel_size=h))
        assert not res_div.manifest.conservation_report.passed
        assert res_div.manifest.conservation_report.max_divergence_rms > 2.5
        assert any("divergence" in v for v in res_div.manifest.conservation_report.violations)

    # Also validate compute_divergence_stats directly on uniform grid.
    uniform_grid = SparseContinuumGrid(
        voxel_size=0.5,
        coords=[(x, y, z) for x in range(3) for y in range(3) for z in range(3)],
        velocities_q=[(100, -50, 25)] * 27,
        velocity_scale=0.01,
        masses=[1.0] * 27,
        counts=[1] * 27,
    )
    rms_div, max_div = compute_divergence_stats(uniform_grid)
    assert rms_div == 0.0 and max_div == 0.0

    # Zero-gravity angular momentum conservation check.
    from kur1ous.sim_cache import FrameInvariant

    invs = [
        FrameInvariant(0.0, 10.0, [1.0, 0.0, 0.0], [0.0, 5.0, 0.0]),
        FrameInvariant(0.1, 10.0, [1.0, 0.0, 0.0], [0.0, 8.0, 0.0]),
    ]
    rep = validate_conservation(invs, gravity=(0.0, 0.0, 0.0), angular_momentum_tol=0.05)
    assert not rep.passed
    assert any("angular momentum drift" in v for v in rep.violations)


def test_advected_sequence_compression_roundtrip_and_subframe():
    n = 120
    g = (0.0, -9.81, 0.0)
    fps = 24.0
    times = [i / fps for i in range(25)]
    pos_seq = []
    vel_seq = []
    for f_idx, t in enumerate(times):
        f_pos = []
        f_vel = []
        for i in range(n):
            x0 = (i % 10) * 0.2
            y0 = 5.0 + (i // 10) * 0.1
            z0 = 0.0
            vx0 = 1.2
            vy0 = 0.4
            vz0 = -0.3
            # Perturb 2 particles slightly mid-sequence so sparse deltas are exercised.
            pert = 0.05 * math.sin(f_idx * 0.4) if i in (3, 17) else 0.0
            f_pos.append([
                x0 + vx0 * t + 0.5 * g[0] * t * t + pert,
                y0 + vy0 * t + 0.5 * g[1] * t * t,
                z0 + vz0 * t + 0.5 * g[2] * t * t,
            ])
            f_vel.append([
                vx0 + g[0] * t,
                vy0 + g[1] * t,
                vz0 + g[2] * t,
            ])
        pos_seq.append(f_pos)
        vel_seq.append(f_vel)

    seq = encode_advected_sequence(
        times, pos_seq, vel_seq, keyframe_interval=10, residual_tolerance=1e-4, quant_step=1e-5, gravity=g
    )
    assert seq.compression_ratio > 1.5, seq.compression_ratio
    assert len(seq.keyframes) == 3  # frames 0, 10, 20
    assert any(d.sparse_count == 2 for d in seq.deltas)

    dec_times, dec_pos, dec_vel = decode_advected_sequence(seq)
    assert len(dec_times) == len(times)
    max_err = 0.0
    for f in range(len(times)):
        for i in range(n):
            for k in range(3):
                max_err = max(max_err, abs(dec_pos[f][i][k] - pos_seq[f][i][k]))
                max_err = max(max_err, abs(dec_vel[f][i][k] - vel_seq[f][i][k]))
    assert max_err <= 2e-4, max_err

    # Sub-frame Hermite interpolation on unperturbed ballistic particle i=0 matches analytic parabola.
    t_mid = 0.5 * (times[2] + times[3])
    interp = interpolate_advected_frame(seq, t_mid)
    expected_y = 5.0 + 0.4 * t_mid + 0.5 * g[1] * t_mid * t_mid
    assert abs(interp[0][1] - expected_y) < 1e-4, (interp[0][1], expected_y)


def test_rbd_rest_dedupe_sleeping_islands_impulses_and_subframe():
    verts, offsets, indices = _make_cube_mesh(0.5)
    # Three pieces sharing identical rest geometry, plus one distinct piece.
    other_verts, other_offsets, other_indices = _make_cube_mesh(0.8)
    rest_pieces = [
        RbdPieceRest("chunk_a", verts, offsets, indices, mass=5.0, bounding_radius=0.8),
        RbdPieceRest("chunk_b", verts, offsets, indices, mass=5.0, bounding_radius=0.8),
        RbdPieceRest("chunk_c", verts, offsets, indices, mass=5.0, bounding_radius=0.8),
        RbdPieceRest("chunk_hero", other_verts, other_offsets, other_indices, mass=12.0, bounding_radius=1.2),
    ]

    dt = 1.0 / 24.0
    frames = []
    # chunk_a drops straight down, bounces sharply at mid-frame t = 1.5*dt, then settles.
    # chunk_b & chunk_c sleep after frame 0.
    # chunk_hero rotates smoothly.
    for i in range(6):
        t = i * dt
        if i == 0:
            a_st = RbdPieceState("chunk_a", [0.0, 1.0, 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, -4.0, 0.0], [0.0, 0.0, 0.0])
            contacts = []
        elif i == 1:
            a_st = RbdPieceState("chunk_a", [0.0, 1.0 - 4.0 * dt, 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, -4.0, 0.0], [0.0, 0.0, 0.0])
            contacts = []
        elif i == 2:
            # Impact occurs at t = 1.5 * dt, reversing vy from -4.0 to +2.0!
            a_st = RbdPieceState("chunk_a", [0.0, 1.0 - 6.0 * dt + 2.0 * (0.5 * dt), 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, 2.0, 0.0], [0.0, 0.0, 0.0])
            contacts = [
                ContactImpulse(
                    time=1.5 * dt,
                    piece_a="chunk_a",
                    piece_b="ground",
                    point=[0.0, 1.0 - 6.0 * dt, 0.0],
                    normal=[0.0, 1.0, 0.0],
                    impulse_magnitude=30.0,
                )
            ]
        else:
            a_st = RbdPieceState("chunk_a", [0.0, 0.8, 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], sleeping=True)
            contacts = []

        b_st = RbdPieceState("chunk_b", [2.0, 0.0, 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], sleeping=(i > 0))
        c_st = RbdPieceState("chunk_c", [4.0, 0.0, 0.0], (1.0, 0.0, 0.0, 0.0), [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], sleeping=(i > 0))
        angle = 0.2 * i
        hero_st = RbdPieceState(
            "chunk_hero",
            [0.0, 0.0, 2.0 + 0.1 * i],
            (math.cos(0.5 * angle), 0.0, math.sin(0.5 * angle), 0.0),
            [0.0, 0.0, 2.4],
            [0.0, 4.8, 0.0],
        )
        frames.append(RbdFrameInput(time=t, states=[a_st, b_st, c_st, hero_st], contacts=contacts))

    with tempfile.TemporaryDirectory() as tmp:
        result = export_rbd_multiscale(tmp, "wall_break", rest_pieces, frames, RbdMultiScaleConfig(fps=24.0))
        m = result.manifest
        assert m.total_rest_pieces == 4
        assert m.unique_rest_geometries == 2, m.unique_rest_geometries
        assert m.rest_geometry_dedupe_ratio == 2.0
        assert len(result.unique_geometry_paths) == 2
        assert m.sleeping_skipped_states > 10, m.sleeping_skipped_states
        assert m.sleeping_dedupe_ratio > 2.0, m.sleeping_dedupe_ratio

        # Verify canonical files load cleanly.
        model = Model.load(result.model_paths[0])
        assert model.geometry_size > 0
        layout = Layout.load(result.rest_layout_path)
        assert len(layout.nodes) == 4
        clip = Clip.load(result.clip_path)
        assert clip.fps == 24.0
        assert len(clip.tracks) > 0

        # Verify sharp piecewise collision bounce at impact time t = 1.5*dt.
        pre = sample_rbd_subframe(m, 1.5 * dt)
        expected_impact_y = 1.0 - 6.0 * dt
        assert abs(pre["chunk_a"][0][1] - expected_impact_y) < 1e-4, (pre["chunk_a"][0][1], expected_impact_y)
        post = sample_rbd_subframe(m, 1.75 * dt)
        assert post["chunk_a"][0][1] > expected_impact_y  # bouncing back upward!
        assert abs(post["chunk_b"][0][0] - 2.0) < 1e-6  # sleeping chunk stays fixed.


def test_rbd_fine_debris_aggregation_preserves_momentum():
    verts, offsets, indices = _make_cube_mesh(0.2)
    rest_pieces = [
        RbdPieceRest("hero", verts, offsets, indices, mass=10.0, bounding_radius=0.5),
    ]
    states = [
        RbdPieceState("hero", [0.0, 1.0, 0.0], (1.0, 0.0, 0.0, 0.0), [0.5, 0.0, 0.0], mass=10.0, bounding_radius=0.5),
    ]
    # 20 micro-fragments clustered in two spatial cells with varying masses & velocities.
    expected_mass = 0.0
    expected_p = [0.0, 0.0, 0.0]
    for i in range(20):
        name = f"debris_{i}"
        mass = 0.05 + 0.01 * (i % 5)
        cell_x = 0.05 if i < 12 else 0.85
        pos = [cell_x + 0.01 * (i % 4), 0.1 + 0.01 * (i % 3), 0.05]
        vel = [1.0 + 0.2 * (i % 3), -0.5 + 0.1 * (i % 4), 0.3 * ((i % 2) - 0.5)]
        rest_pieces.append(RbdPieceRest(name, verts, offsets, indices, mass=mass, bounding_radius=0.01))
        states.append(RbdPieceState(name, pos, (1.0, 0.0, 0.0, 0.0), vel, mass=mass, bounding_radius=0.01))
        expected_mass += mass
        for k in range(3):
            expected_p[k] += mass * vel[k]

    with tempfile.TemporaryDirectory() as tmp:
        cfg = RbdMultiScaleConfig(debris_size_threshold=0.05, debris_cell_size=0.25)
        result = export_rbd_multiscale(
            tmp, "debris_test", rest_pieces, [RbdFrameInput(0.0, states)], config=cfg
        )
        m = result.manifest
        assert m.debris_momentum_error < 1e-6, m.debris_momentum_error
        aggs = m.debris_frames[0]
        assert len(aggs) == 2, f"expected 2 spatial cells, got {len(aggs)}"
        total_agg_mass = sum(a.mass for a in aggs)
        assert abs(total_agg_mass - expected_mass) < 1e-9
        total_agg_p = [sum(a.mass * a.velocity[k] for a in aggs) for k in range(3)]
        for k in range(3):
            assert abs(total_agg_p[k] - expected_p[k]) < 1e-9
        # Verify debris .krspt & .krsly artifacts were emitted and load cleanly.
        assert m.debris_pointcloud_paths[0] is not None
        pc = PointCloud.load(os.path.join(tmp, m.debris_pointcloud_paths[0]))
        assert len(pc) == 2
        assert m.debris_layout_paths[0] is not None
        ly = Layout.load(os.path.join(tmp, m.debris_layout_paths[0]))
        assert len(ly.nodes) == 2


class _FakePoint:
    def __init__(self, pos, attribs):
        self._pos = pos
        self._attribs = attribs

    def position(self):
        return self._pos

    def attribValue(self, name):
        return self._attribs[name]


class _FakeGeo:
    def __init__(self, points, attribs):
        self._points = points
        self._attribs = set(attribs)

    def points(self):
        return self._points

    def prims(self):
        return []

    def findPointAttrib(self, name):
        return name if name in self._attribs else None

    def findPrimAttrib(self, name):
        return None


def test_houdini_simulation_adapters_hostless():
    # Centimetres -> metres (0.01) scaling and Houdini orient (x, y, z, w) -> (w, x, y, z).
    flip_geo = _FakeGeo(
        [
            _FakePoint((100.0, 200.0, 300.0), {"v": (10.0, 0.0, -5.0), "mass": 2.0, "spray": 1}),
            _FakePoint((110.0, 200.0, 300.0), {"v": (10.0, 0.0, -5.0), "mass": 2.0, "spray": 0}),
        ],
        {"v", "mass", "spray"},
    )
    flip_frame = read_houdini_flip_frame(flip_geo, time=0.25, metres_per_unit=0.01)
    assert flip_frame.positions[0] == [1.0, 2.0, 3.0]
    assert flip_frame.velocities[0] == [0.1, 0.0, -0.05]
    assert flip_frame.tags == ["spray", ""]

    rbd_geo = _FakeGeo(
        [
            _FakePoint(
                (200.0, 100.0, 0.0),
                {
                    "name": "wall_01",
                    "v": (0.0, -100.0, 0.0),
                    "w": (0.0, 1.0, 0.0),
                    "orient": (0.0, 0.70710678, 0.0, 0.70710678),  # (x, y, z, w)
                    "mass": 8.0,
                    "active": 1,
                    "bullet_sleeping": 0,
                    "pscale": 50.0,
                },
            )
        ],
        {"name", "v", "w", "orient", "mass", "active", "bullet_sleeping", "pscale"},
    )
    impact_geo = _FakeGeo(
        [
            _FakePoint(
                (200.0, 50.0, 0.0),
                {
                    "position": (200.0, 50.0, 0.0),
                    "normal": (0.0, 1.0, 0.0),
                    "impulse": 500.0,
                    "objname": "wall_01",
                    "otherobjname": "ground",
                    "time": 0.125,
                },
            )
        ],
        {"position", "normal", "impulse", "objname", "otherobjname", "time"},
    )
    rests, rbd_frame = read_houdini_rbd_frame(rbd_geo, time=0.1, metres_per_unit=0.01, impact_geo=impact_geo)
    assert len(rests) == 1 and rests[0].name == "wall_01"
    assert abs(rests[0].bounding_radius - 0.5) < 1e-9
    st = rbd_frame.states[0]
    assert st.position == [2.0, 1.0, 0.0]
    assert st.linear_velocity == [0.0, -1.0, 0.0]
    # Canonical quaternion is (w, x, y, z).
    assert abs(st.quaternion[0] - 0.70710678) < 1e-6
    assert abs(st.quaternion[2] - 0.70710678) < 1e-6
    assert len(rbd_frame.contacts) == 1
    assert rbd_frame.contacts[0].piece_a == "wall_01"
    assert abs(rbd_frame.contacts[0].impulse_magnitude - 5.0) < 1e-9

    with tempfile.TemporaryDirectory() as tmp:
        res_f = export_flip_multiscale(tmp, "hou_flip", [flip_frame])
        res_r = export_rbd_multiscale(tmp, "hou_rbd", rests, [rbd_frame])
        assert os.path.isfile(res_f.manifest_path)
        assert os.path.isfile(res_r.manifest_path)


def test_blender_rbd_simulation_adapters_hostless():
    verts, offsets, indices = _make_cube_mesh(0.5)
    # Blender Z-up (x, y, z) = (1, 2, 3) with scale (2, 1, 0.5) and cm units (0.01)
    # -> canonical Y-up (x*2*0.01, z*0.5*0.01, -y*1*0.01) = (0.02, 0.015, -0.02).
    canon_verts, radius = blender_rest_vertices_to_canonical(
        [1.0, 2.0, 3.0, -1.0, -2.0, -3.0],
        scale_xyz=(2.0, 1.0, 0.5),
        metres_per_unit=0.01,
    )
    assert abs(canon_verts[0] - 0.02) < 1e-9
    assert abs(canon_verts[1] - 0.015) < 1e-9
    assert abs(canon_verts[2] + 0.02) < 1e-9
    assert abs(radius - math.sqrt(0.02**2 + 0.015**2 + 0.02**2)) < 1e-9

    # 90 deg rotation around Blender +Z axis -> 90 deg rotation around canonical +Y axis.
    # Blender matrix_world (row-major, col-vector) with translation (1, 2, 3).
    mw_z90 = [
        0.0, -1.0, 0.0, 1.0,
        1.0, 0.0, 0.0, 2.0,
        0.0, 0.0, 1.0, 3.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    pos, quat = blender_world_matrix_to_canonical_pose(mw_z90, metres_per_unit=1.0)
    assert [round(c, 6) for c in pos] == [1.0, 3.0, -2.0], pos
    assert abs(quat[0] - math.sqrt(0.5)) < 1e-6, quat
    assert abs(quat[2] - math.sqrt(0.5)) < 1e-6, quat

    # Finite-difference velocities + bounce impulse detection.
    dt = 1.0 / 24.0
    times = [0.0, dt, 2.0 * dt, 3.0 * dt]
    poses = [
        {"brick": ([0.0, 1.0, 0.0], (1.0, 0.0, 0.0, 0.0))},
        {"brick": ([0.0, 1.0 - 4.0 * dt, 0.0], (1.0, 0.0, 0.0, 0.0))},
        {"brick": ([0.0, 1.0 - 8.0 * dt, 0.0], (math.cos(0.1), 0.0, math.sin(0.1), 0.0))},
        {"brick": ([0.0, 1.0 - 5.0 * dt, 0.0], (math.cos(0.2), 0.0, math.sin(0.2), 0.0))},
    ]
    frames = compute_rbd_velocities_and_impulses(
        times,
        poses,
        masses={"brick": 2.0},
        radii={"brick": 0.5},
        impulse_threshold=0.5,
    )
    assert abs(frames[1].states[0].linear_velocity[1] + 4.0) < 1e-6
    assert abs(frames[2].states[0].angular_velocity[1] - 0.2 / dt) < 1e-5
    assert len(frames[3].contacts) == 1
    assert frames[3].contacts[0].piece_a == "brick"
    assert frames[3].contacts[0].impulse_magnitude > 10.0

    # Verify export_rbd_multiscale writes .krsm/.krsgeo beside .krsly for self-resolution.
    with tempfile.TemporaryDirectory() as tmp:
        rest = [RbdPieceRest("brick", verts, offsets, indices, mass=2.0, bounding_radius=0.5)]
        res = export_rbd_multiscale(tmp, "self_resolve", rest, frames)
        layout = Layout.load(res.rest_layout_path)
        found, missing = resolve_layout_models(layout, tmp)
        assert not missing, missing
        assert len(found) == 1


def test_blender_flip_simulation_adapter_hostless():
    class _FakeParticle:
        def __init__(self, loc, vel, size=0.0, alive_state="ALIVE"):
            self.location = loc
            self.velocity = vel
            self.size = size
            self.alive_state = alive_state

    class _FakeParticleSystem:
        def __init__(self, particles):
            self.particles = particles

    ps = _FakeParticleSystem([
        _FakeParticle((100.0, 200.0, 300.0), (10.0, -20.0, 50.0), size=20.0, alive_state="ALIVE"),
        _FakeParticle((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), size=10.0, alive_state="DEAD"),
        _FakeParticle((110.0, 200.0, 300.0), (10.0, -20.0, 50.0), size=0.0, alive_state="ALIVE"),
    ])
    frame = read_blender_particle_frame(ps, time=0.25, metres_per_unit=0.01)
    # Dead particle filtered out; Z-up -> Y-up with cm->m scale (0.01).
    assert len(frame.positions) == 2
    assert [round(c, 6) for c in frame.positions[0]] == [1.0, 3.0, -2.0]
    assert [round(c, 6) for c in frame.velocities[0]] == [0.1, 0.5, 0.2]
    assert frame.masses[0] > 0.0 and frame.masses[1] == 1.0

    with tempfile.TemporaryDirectory() as tmp:
        res = export_flip_multiscale(tmp, "blender_flip_test", [frame])
        assert os.path.isfile(res.manifest_path)
        assert os.path.isfile(res.volume_set_path)
        assert res.manifest.total_particles == 2


if __name__ == "__main__":
    test_flip_knudsen_scale_separation_and_artifacts()
    test_flip_conservation_invariants_pass_and_detect_violations()
    test_advected_sequence_compression_roundtrip_and_subframe()
    test_rbd_rest_dedupe_sleeping_islands_impulses_and_subframe()
    test_rbd_fine_debris_aggregation_preserves_momentum()
    test_houdini_simulation_adapters_hostless()
    test_blender_rbd_simulation_adapters_hostless()
    test_blender_flip_simulation_adapter_hostless()
    print("sim cache multiscale tests: ok")
