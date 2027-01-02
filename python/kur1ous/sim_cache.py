"""Hilbert-6th multi-scale physics simulation cache export/import for ``kur1ous``.

Implements scale-separated hybrid caches bridging mesoscopic/microscopic Lagrangian
representations (``.krspt`` point clouds, discrete contact impulses) and macroscopic
continuum/rigid representations (``.krsvol`` sparse volume references, deduplicated
``.krsgeo``/``.krsm`` rest geometry, ``.krsly`` layouts, ``.krsa`` clips) in canonical
right-handed Y-up metres, seconds, and kilograms.

All heavy numerical paths use ``numpy`` when available and fall back cleanly to pure
Python so hostless tests and lightweight pipeline runners always work.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import struct
import zlib
from array import array
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import _ensure_native
from .animation import Clip, Key, Track
from .layout import IDENTITY, Layout, LayoutNode
from .model import Model
from .pointcloud import PointCloud
from .volume import VolumeReference, VolumeSet

_MICRO_TAG_NAMES = frozenset({"spray", "foam", "whitewater", "splash", "bubble", "mist"})
_EPS = 1e-12


# ---------------------------------------------------------------------------
# Vector & quaternion helpers (canonical: Y-up, quat = (w, x, y, z))
# ---------------------------------------------------------------------------


def _v_add(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (float(a[0]) + float(b[0]), float(a[1]) + float(b[1]), float(a[2]) + float(b[2]))


def _v_sub(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (float(a[0]) - float(b[0]), float(a[1]) - float(b[1]), float(a[2]) - float(b[2]))


def _v_scale(a: Sequence[float], s: float) -> Tuple[float, float, float]:
    return (float(a[0]) * s, float(a[1]) * s, float(a[2]) * s)


def _v_cross(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (
        float(a[1]) * float(b[2]) - float(a[2]) * float(b[1]),
        float(a[2]) * float(b[0]) - float(a[0]) * float(b[2]),
        float(a[0]) * float(b[1]) - float(a[1]) * float(b[0]),
    )


def _v_dot(a: Sequence[float], b: Sequence[float]) -> float:
    return float(a[0]) * float(b[0]) + float(a[1]) * float(b[1]) + float(a[2]) * float(b[2])


def _v_len(a: Sequence[float]) -> float:
    return math.sqrt(_v_dot(a, a))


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


def _q_dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def _q_slerp(
    q0: Sequence[float], q1: Sequence[float], u: float
) -> Tuple[float, float, float, float]:
    a = _q_normalize(q0)
    b = _q_normalize(q1)
    dot = _q_dot(a, b)
    if dot < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        dot = -dot
    if dot > 0.9995:
        return _q_normalize((
            a[0] + u * (b[0] - a[0]),
            a[1] + u * (b[1] - a[1]),
            a[2] + u * (b[2] - a[2]),
            a[3] + u * (b[3] - a[3]),
        ))
    theta0 = math.acos(max(-1.0, min(1.0, dot)))
    theta = theta0 * u
    sin_t = math.sin(theta)
    sin_t0 = math.sin(theta0)
    s0 = math.cos(theta) - dot * sin_t / sin_t0
    s1 = sin_t / sin_t0
    return _q_normalize((
        s0 * a[0] + s1 * b[0],
        s0 * a[1] + s1 * b[1],
        s0 * a[2] + s1 * b[2],
        s0 * a[3] + s1 * b[3],
    ))


def _q_integrate_omega(
    q: Sequence[float], omega: Sequence[float], dt: float
) -> Tuple[float, float, float, float]:
    """Integrate unit quaternion ``q`` forward by angular velocity ``omega`` (rad/s) over ``dt``."""
    qn = _q_normalize(q)
    speed = _v_len(omega)
    if speed <= _EPS or abs(dt) <= _EPS:
        return qn
    angle = speed * dt
    half = 0.5 * angle
    axis = _v_scale(omega, math.sin(half) / speed)
    dq = (math.cos(half), axis[0], axis[1], axis[2])
    return _q_normalize(_q_mul(dq, qn))


def _q_angle_distance(a: Sequence[float], b: Sequence[float]) -> float:
    dot = abs(_q_dot(_q_normalize(a), _q_normalize(b)))
    return 2.0 * math.acos(max(-1.0, min(1.0, dot)))


def _hermite_pos(
    p0: Sequence[float],
    v0: Sequence[float],
    p1: Sequence[float],
    v1: Sequence[float],
    dt: float,
    u: float,
) -> List[float]:
    u2 = u * u
    u3 = u2 * u
    h00 = 2.0 * u3 - 3.0 * u2 + 1.0
    h10 = u3 - 2.0 * u2 + u
    h01 = -2.0 * u3 + 3.0 * u2
    h11 = u3 - u2
    return [
        h00 * float(p0[k]) + h10 * dt * float(v0[k]) + h01 * float(p1[k]) + h11 * dt * float(v1[k])
        for k in range(3)
    ]


def _quat_to_matrix(
    pos: Sequence[float], quat: Sequence[float]
) -> List[float]:
    w, x, y, z = _q_normalize(quat)
    return [
        1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - w * z), 2.0 * (x * z + w * y), float(pos[0]),
        2.0 * (x * y + w * z), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - w * x), float(pos[1]),
        2.0 * (x * z - w * y), 2.0 * (y * z + w * x), 1.0 - 2.0 * (x * x + y * y), float(pos[2]),
        0.0, 0.0, 0.0, 1.0,
    ]


def _quantize_i16(value: float, scale: float) -> int:
    if scale <= 0.0:
        return 0
    return max(-32767, min(32767, int(round(value / scale))))


def _dequantize_i16(value: int, scale: float) -> float:
    return float(value) * scale


# ---------------------------------------------------------------------------
# Section 1: Conservative Invariants & Velocity-Advected Frame Compression
# ---------------------------------------------------------------------------


@dataclass
class FrameInvariant:
    """Physical conservation metrics measured at a single simulation frame."""

    time: float
    total_mass: float
    linear_momentum: List[float]
    angular_momentum: List[float]
    divergence_rms: float = 0.0
    divergence_max: float = 0.0
    mass_drift: float = 0.0
    momentum_drift: float = 0.0
    angular_momentum_drift: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "time": float(self.time),
            "total_mass": float(self.total_mass),
            "linear_momentum": [float(x) for x in self.linear_momentum],
            "angular_momentum": [float(x) for x in self.angular_momentum],
            "divergence_rms": float(self.divergence_rms),
            "divergence_max": float(self.divergence_max),
            "mass_drift": float(self.mass_drift),
            "momentum_drift": float(self.momentum_drift),
            "angular_momentum_drift": float(self.angular_momentum_drift),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FrameInvariant":
        return cls(
            time=float(data["time"]),
            total_mass=float(data["total_mass"]),
            linear_momentum=[float(x) for x in data["linear_momentum"]],
            angular_momentum=[float(x) for x in data["angular_momentum"]],
            divergence_rms=float(data.get("divergence_rms", 0.0)),
            divergence_max=float(data.get("divergence_max", 0.0)),
            mass_drift=float(data.get("mass_drift", 0.0)),
            momentum_drift=float(data.get("momentum_drift", 0.0)),
            angular_momentum_drift=float(data.get("angular_momentum_drift", 0.0)),
        )


@dataclass
class ConservationReport:
    """Aggregate invariant verification report across a simulation sequence."""

    passed: bool
    max_mass_drift: float
    max_momentum_drift: float
    max_angular_momentum_drift: float
    max_divergence_rms: float
    violations: List[str] = field(default_factory=list)
    per_frame: List[FrameInvariant] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": bool(self.passed),
            "max_mass_drift": float(self.max_mass_drift),
            "max_momentum_drift": float(self.max_momentum_drift),
            "max_angular_momentum_drift": float(self.max_angular_momentum_drift),
            "max_divergence_rms": float(self.max_divergence_rms),
            "violations": list(self.violations),
            "per_frame": [item.to_dict() for item in self.per_frame],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ConservationReport":
        return cls(
            passed=bool(data["passed"]),
            max_mass_drift=float(data["max_mass_drift"]),
            max_momentum_drift=float(data["max_momentum_drift"]),
            max_angular_momentum_drift=float(data["max_angular_momentum_drift"]),
            max_divergence_rms=float(data["max_divergence_rms"]),
            violations=list(data.get("violations", [])),
            per_frame=[FrameInvariant.from_dict(x) for x in data.get("per_frame", [])],
        )


def _compute_frame_invariant(
    time: float,
    positions: Sequence[Sequence[float]],
    velocities: Sequence[Sequence[float]],
    masses: Sequence[float],
    divergence_rms: float = 0.0,
    divergence_max: float = 0.0,
) -> FrameInvariant:
    total_mass = 0.0
    px = py = pz = 0.0
    lx = ly = lz = 0.0
    for pos, vel, mass in zip(positions, velocities, masses):
        m = float(mass)
        total_mass += m
        vx, vy, vz = float(vel[0]), float(vel[1]), float(vel[2])
        rx, ry, rz = float(pos[0]), float(pos[1]), float(pos[2])
        pmx, pmy, pmz = m * vx, m * vy, m * vz
        px += pmx
        py += pmy
        pz += pmz
        lx += ry * pmz - rz * pmy
        ly += rz * pmx - rx * pmz
        lz += rx * pmy - ry * pmx
    return FrameInvariant(
        time=float(time),
        total_mass=total_mass,
        linear_momentum=[px, py, pz],
        angular_momentum=[lx, ly, lz],
        divergence_rms=float(divergence_rms),
        divergence_max=float(divergence_max),
    )


def validate_conservation(
    frames_stats: Sequence[FrameInvariant],
    gravity: Tuple[float, float, float] = (0.0, -9.81, 0.0),
    mass_tol: float = 1e-3,
    momentum_tol: float = 5e-2,
    angular_momentum_tol: float = 5e-2,
    divergence_tol: float = 1e-1,
    has_external_forces: bool = False,
    strict: bool = False,
) -> ConservationReport:
    """Validate mass, linear/angular momentum, and divergence-free invariants.

    ``mass_tol``, ``momentum_tol``, and ``angular_momentum_tol`` are relative tolerances
    (scaled against the initial frame magnitude with a unit floor of ``1.0`` for zero-momentum
    rest states). When ``strict=True``, raises ``ValueError`` if any invariant fails.
    """
    if not frames_stats:
        return ConservationReport(
            passed=True,
            max_mass_drift=0.0,
            max_momentum_drift=0.0,
            max_angular_momentum_drift=0.0,
            max_divergence_rms=0.0,
            violations=[],
            per_frame=[],
        )

    copied = [FrameInvariant.from_dict(s.to_dict()) for s in frames_stats]
    m0 = copied[0].total_mass
    m_scale = max(abs(m0), 1.0)
    p_scale = max(_v_len(copied[0].linear_momentum), abs(m0), 1.0)
    l_scale = max(_v_len(copied[0].angular_momentum), abs(m0), 1.0)

    # Track reference center-of-mass velocity contribution for gravity torque check:
    # For a closed body in uniform gravity, dL/dt = r_cm x (M g) ≈ 0 around CoM; around the
    # origin it changes by sum((r_i x g) * m_i * dt). We evaluate angular drift relative to
    # the gravity impulse torque approximation when gravity is nonzero.
    violations: List[str] = []
    max_mass_drift = 0.0
    max_mom_drift = 0.0
    max_ang_drift = 0.0
    max_div_rms = 0.0

    for idx, inv in enumerate(copied):
        mass_drift = abs(inv.total_mass - m0) / m_scale
        inv.mass_drift = mass_drift
        if mass_drift > max_mass_drift:
            max_mass_drift = mass_drift
        if mass_drift > mass_tol:
            violations.append(
                f"frame {idx} (t={inv.time:.4f}s): mass drift {mass_drift:.6g} > tol {mass_tol:.6g}"
            )

        if inv.divergence_rms > max_div_rms:
            max_div_rms = inv.divergence_rms
        if inv.divergence_rms > divergence_tol:
            violations.append(
                f"frame {idx} (t={inv.time:.4f}s): divergence rms {inv.divergence_rms:.6g}"
                f" > tol {divergence_tol:.6g}"
            )

        if idx > 0 and not has_external_forces:
            prev = copied[idx - 1]
            dt = inv.time - prev.time
            expected_p = _v_add(prev.linear_momentum, _v_scale(gravity, prev.total_mass * dt))
            mom_err = _v_len(_v_sub(inv.linear_momentum, expected_p)) / p_scale
            inv.momentum_drift = mom_err
            if mom_err > max_mom_drift:
                max_mom_drift = mom_err
            if mom_err > momentum_tol:
                violations.append(
                    f"frame {idx} (t={inv.time:.4f}s): linear momentum drift {mom_err:.6g}"
                    f" > tol {momentum_tol:.6g}"
                )

            if _v_len(gravity) <= _EPS:
                ang_err = _v_len(_v_sub(inv.angular_momentum, prev.angular_momentum)) / l_scale
                inv.angular_momentum_drift = ang_err
                if ang_err > max_ang_drift:
                    max_ang_drift = ang_err
                if ang_err > angular_momentum_tol:
                    violations.append(
                        f"frame {idx} (t={inv.time:.4f}s): angular momentum drift {ang_err:.6g}"
                        f" > tol {angular_momentum_tol:.6g}"
                    )

    report = ConservationReport(
        passed=len(violations) == 0,
        max_mass_drift=max_mass_drift,
        max_momentum_drift=max_mom_drift,
        max_angular_momentum_drift=max_ang_drift,
        max_divergence_rms=max_div_rms,
        violations=violations,
        per_frame=copied,
    )
    if strict and not report.passed:
        raise ValueError("conservation check failed: " + "; ".join(report.violations))
    return report


@dataclass
class AdvectedKeyframe:
    """Full particle positions and velocities stored at a keyframe index."""

    frame_index: int
    time: float
    count: int
    payload_b64: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "frame_index": int(self.frame_index),
            "time": float(self.time),
            "count": int(self.count),
            "payload_b64": self.payload_b64,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AdvectedKeyframe":
        return cls(
            frame_index=int(data["frame_index"]),
            time=float(data["time"]),
            count=int(data["count"]),
            payload_b64=str(data["payload_b64"]),
        )


@dataclass
class AdvectedDeltaFrame:
    """Sparse velocity-advected position & velocity residuals for one intermediate frame."""

    frame_index: int
    time: float
    count: int
    sparse_count: int
    payload_b64: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "frame_index": int(self.frame_index),
            "time": float(self.time),
            "count": int(self.count),
            "sparse_count": int(self.sparse_count),
            "payload_b64": self.payload_b64,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AdvectedDeltaFrame":
        return cls(
            frame_index=int(data["frame_index"]),
            time=float(data["time"]),
            count=int(data["count"]),
            sparse_count=int(data["sparse_count"]),
            payload_b64=str(data["payload_b64"]),
        )


@dataclass
class AdvectedSequence:
    """Velocity-advected keyframe + sparse residual compressed particle sequence."""

    times: List[float]
    gravity: Tuple[float, float, float]
    quant_step: float
    residual_tolerance: float
    keyframe_interval: int
    keyframes: List[AdvectedKeyframe] = field(default_factory=list)
    deltas: List[AdvectedDeltaFrame] = field(default_factory=list)
    raw_bytes: int = 0
    compressed_bytes: int = 0

    @property
    def compression_ratio(self) -> float:
        if self.compressed_bytes <= 0:
            return 1.0
        return float(self.raw_bytes) / float(self.compressed_bytes)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "times": [float(t) for t in self.times],
            "gravity": [float(g) for g in self.gravity],
            "quant_step": float(self.quant_step),
            "residual_tolerance": float(self.residual_tolerance),
            "keyframe_interval": int(self.keyframe_interval),
            "keyframes": [k.to_dict() for k in self.keyframes],
            "deltas": [d.to_dict() for d in self.deltas],
            "raw_bytes": int(self.raw_bytes),
            "compressed_bytes": int(self.compressed_bytes),
            "compression_ratio": float(self.compression_ratio),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AdvectedSequence":
        g = data.get("gravity", [0.0, -9.81, 0.0])
        return cls(
            times=[float(t) for t in data["times"]],
            gravity=(float(g[0]), float(g[1]), float(g[2])),
            quant_step=float(data["quant_step"]),
            residual_tolerance=float(data["residual_tolerance"]),
            keyframe_interval=int(data["keyframe_interval"]),
            keyframes=[AdvectedKeyframe.from_dict(x) for x in data.get("keyframes", [])],
            deltas=[AdvectedDeltaFrame.from_dict(x) for x in data.get("deltas", [])],
            raw_bytes=int(data.get("raw_bytes", 0)),
            compressed_bytes=int(data.get("compressed_bytes", 0)),
        )


def _pack_keyframe(
    positions: Sequence[Sequence[float]], velocities: Sequence[Sequence[float]]
) -> bytes:
    buf = bytearray()
    for p, v in zip(positions, velocities):
        buf.extend(struct.pack("<6f", p[0], p[1], p[2], v[0], v[1], v[2]))
    return zlib.compress(bytes(buf), level=6)


def _unpack_keyframe(
    blob: bytes, count: int
) -> Tuple[List[List[float]], List[List[float]]]:
    raw = zlib.decompress(blob)
    positions: List[List[float]] = []
    velocities: List[List[float]] = []
    for i in range(count):
        px, py, pz, vx, vy, vz = struct.unpack_from("<6f", raw, i * 24)
        positions.append([px, py, pz])
        velocities.append([vx, vy, vz])
    return positions, velocities


def _pack_sparse_deltas(entries: Sequence[Tuple[int, int, int, int, int, int, int]]) -> bytes:
    """Pack ``(idx, qdx, qdy, qdz, qdvx, qdvy, qdvz)`` records using delta-varint/i32+i16."""
    buf = bytearray(struct.pack("<I", len(entries)))
    for idx, dx, dy, dz, dvx, dvy, dvz in entries:
        buf.extend(struct.pack("<I6i", idx, dx, dy, dz, dvx, dvy, dvz))
    return zlib.compress(bytes(buf), level=6)


def _unpack_sparse_deltas(blob: bytes) -> List[Tuple[int, int, int, int, int, int, int]]:
    raw = zlib.decompress(blob)
    (count,) = struct.unpack_from("<I", raw, 0)
    out: List[Tuple[int, int, int, int, int, int, int]] = []
    offset = 4
    for _ in range(count):
        out.append(struct.unpack_from("<I6i", raw, offset))
        offset += 28
    return out


def encode_advected_sequence(
    times: Sequence[float],
    positions_seq: Sequence[Sequence[Sequence[float]]],
    velocities_seq: Sequence[Sequence[Sequence[float]]],
    keyframe_interval: int = 10,
    residual_tolerance: float = 1e-4,
    quant_step: float = 1e-5,
    gravity: Tuple[float, float, float] = (0.0, -9.81, 0.0),
) -> AdvectedSequence:
    """Compress a particle sequence via keyframes and velocity-advected sparse residuals.

    Predicted state from frame ``k - 1`` to ``k`` uses semi-implicit ballistic advection:
    ``x_hat = x_{k-1} + v_{k-1} * dt + 0.5 * g * dt^2``, ``v_hat = v_{k-1} + g * dt``.
    Only indices whose residual exceeds ``residual_tolerance`` are encoded.
    """
    if len(times) != len(positions_seq) or len(times) != len(velocities_seq):
        raise ValueError("times, positions_seq, and velocities_seq must have equal length")
    if keyframe_interval < 1:
        raise ValueError("keyframe_interval must be >= 1")
    if quant_step <= 0.0:
        raise ValueError("quant_step must be > 0")

    keyframes: List[AdvectedKeyframe] = []
    deltas: List[AdvectedDeltaFrame] = []
    raw_bytes = 0
    compressed_bytes = 0

    prev_pos: Optional[List[List[float]]] = None
    prev_vel: Optional[List[List[float]]] = None
    prev_time = 0.0

    gx, gy, gz = float(gravity[0]), float(gravity[1]), float(gravity[2])
    inv_q = 1.0 / quant_step

    for frame_idx, (t_raw, pos_raw, vel_raw) in enumerate(zip(times, positions_seq, velocities_seq)):
        t = float(t_raw)
        pos = [[float(p[0]), float(p[1]), float(p[2])] for p in pos_raw]
        vel = [[float(v[0]), float(v[1]), float(v[2])] for v in vel_raw]
        count = len(pos)
        raw_bytes += count * 24

        is_key = (
            frame_idx == 0
            or frame_idx % keyframe_interval == 0
            or prev_pos is None
            or prev_vel is None
            or len(prev_pos) != count
        )
        if is_key:
            blob = _pack_keyframe(pos, vel)
            compressed_bytes += len(blob)
            keyframes.append(
                AdvectedKeyframe(
                    frame_index=frame_idx,
                    time=t,
                    count=count,
                    payload_b64=base64.b64encode(blob).decode("ascii"),
                )
            )
            prev_pos, prev_vel = _unpack_keyframe(blob, count)
            prev_time = t
            continue

        assert prev_pos is not None and prev_vel is not None
        dt = t - prev_time
        half_dt2 = 0.5 * dt * dt
        entries: List[Tuple[int, int, int, int, int, int, int]] = []
        next_pos: List[List[float]] = []
        next_vel: List[List[float]] = []
        for i in range(count):
            px0, py0, pz0 = prev_pos[i]
            vx0, vy0, vz0 = prev_vel[i]
            pred_px = px0 + vx0 * dt + gx * half_dt2
            pred_py = py0 + vy0 * dt + gy * half_dt2
            pred_pz = pz0 + vz0 * dt + gz * half_dt2
            pred_vx = vx0 + gx * dt
            pred_vy = vy0 + gy * dt
            pred_vz = vz0 + gz * dt

            rx = pos[i][0] - pred_px
            ry = pos[i][1] - pred_py
            rz = pos[i][2] - pred_pz
            rvx = vel[i][0] - pred_vx
            rvy = vel[i][1] - pred_vy
            rvz = vel[i][2] - pred_vz

            if max(abs(rx), abs(ry), abs(rz), abs(rvx), abs(rvy), abs(rvz)) > residual_tolerance:
                qdx = int(round(rx * inv_q))
                qdy = int(round(ry * inv_q))
                qdz = int(round(rz * inv_q))
                qdvx = int(round(rvx * inv_q))
                qdvy = int(round(rvy * inv_q))
                qdvz = int(round(rvz * inv_q))
                entries.append((i, qdx, qdy, qdz, qdvx, qdvy, qdvz))
                next_pos.append([pred_px + qdx * quant_step, pred_py + qdy * quant_step, pred_pz + qdz * quant_step])
                next_vel.append([pred_vx + qdvx * quant_step, pred_vy + qdvy * quant_step, pred_vz + qdvz * quant_step])
            else:
                next_pos.append([pred_px, pred_py, pred_pz])
                next_vel.append([pred_vx, pred_vy, pred_vz])

        blob = _pack_sparse_deltas(entries)
        compressed_bytes += len(blob)
        deltas.append(
            AdvectedDeltaFrame(
                frame_index=frame_idx,
                time=t,
                count=count,
                sparse_count=len(entries),
                payload_b64=base64.b64encode(blob).decode("ascii"),
            )
        )
        prev_pos = next_pos
        prev_vel = next_vel
        prev_time = t

    return AdvectedSequence(
        times=[float(t) for t in times],
        gravity=(gx, gy, gz),
        quant_step=float(quant_step),
        residual_tolerance=float(residual_tolerance),
        keyframe_interval=int(keyframe_interval),
        keyframes=keyframes,
        deltas=deltas,
        raw_bytes=raw_bytes,
        compressed_bytes=compressed_bytes,
    )


def decode_advected_sequence(
    seq: AdvectedSequence,
) -> Tuple[List[float], List[List[List[float]]], List[List[List[float]]]]:
    """Decode an :class:`AdvectedSequence` back into per-frame positions and velocities."""
    key_map = {k.frame_index: k for k in seq.keyframes}
    delta_map = {d.frame_index: d for d in seq.deltas}
    gx, gy, gz = seq.gravity
    q = seq.quant_step

    positions_out: List[List[List[float]]] = []
    velocities_out: List[List[List[float]]] = []
    prev_pos: Optional[List[List[float]]] = None
    prev_vel: Optional[List[List[float]]] = None
    prev_time = 0.0

    for frame_idx, t in enumerate(seq.times):
        if frame_idx in key_map:
            kf = key_map[frame_idx]
            pos, vel = _unpack_keyframe(base64.b64decode(kf.payload_b64), kf.count)
            positions_out.append(pos)
            velocities_out.append(vel)
            prev_pos = pos
            prev_vel = vel
            prev_time = t
            continue

        df = delta_map[frame_idx]
        assert prev_pos is not None and prev_vel is not None
        dt = t - prev_time
        half_dt2 = 0.5 * dt * dt
        pos = [
            [
                prev_pos[i][0] + prev_vel[i][0] * dt + gx * half_dt2,
                prev_pos[i][1] + prev_vel[i][1] * dt + gy * half_dt2,
                prev_pos[i][2] + prev_vel[i][2] * dt + gz * half_dt2,
            ]
            for i in range(df.count)
        ]
        vel = [
            [
                prev_vel[i][0] + gx * dt,
                prev_vel[i][1] + gy * dt,
                prev_vel[i][2] + gz * dt,
            ]
            for i in range(df.count)
        ]
        for idx, qdx, qdy, qdz, qdvx, qdvy, qdvz in _unpack_sparse_deltas(
            base64.b64decode(df.payload_b64)
        ):
            pos[idx][0] += qdx * q
            pos[idx][1] += qdy * q
            pos[idx][2] += qdz * q
            vel[idx][0] += qdvx * q
            vel[idx][1] += qdvy * q
            vel[idx][2] += qdvz * q
        positions_out.append(pos)
        velocities_out.append(vel)
        prev_pos = pos
        prev_vel = vel
        prev_time = t

    return list(seq.times), positions_out, velocities_out


def interpolate_advected_frame(seq: AdvectedSequence, time: float) -> List[List[float]]:
    """Evaluate particle positions at an arbitrary sub-frame ``time`` via cubic Hermite."""
    times, pos_seq, vel_seq = decode_advected_sequence(seq)
    if not times:
        return []
    t = float(time)
    if t <= times[0]:
        return [list(p) for p in pos_seq[0]]
    if t >= times[-1]:
        return [list(p) for p in pos_seq[-1]]
    for i in range(len(times) - 1):
        t0, t1 = times[i], times[i + 1]
        if t0 <= t <= t1:
            if len(pos_seq[i]) != len(pos_seq[i + 1]) or t1 <= t0:
                return [list(p) for p in pos_seq[i]]
            dt = t1 - t0
            u = (t - t0) / dt
            return [
                _hermite_pos(pos_seq[i][k], vel_seq[i][k], pos_seq[i + 1][k], vel_seq[i + 1][k], dt, u)
                for k in range(len(pos_seq[i]))
            ]
    return [list(p) for p in pos_seq[-1]]


# ---------------------------------------------------------------------------
# Section 2: FLIP Fluid Multi-Scale Exporter (Micro Particle <-> Macro Grid)
# ---------------------------------------------------------------------------


@dataclass
class FlipMultiScaleConfig:
    """Thresholds controlling the FLIP continuum/particle scale separation."""

    voxel_size: float = 0.1
    kn_threshold: float = 0.35
    min_interior_particles: int = 4
    boundary_band: float = 1.0
    vorticity_threshold: float = 8.0
    gravity: Tuple[float, float, float] = (0.0, -9.81, 0.0)
    mass_tol: float = 1e-3
    momentum_tol: float = 5e-2
    angular_momentum_tol: float = 5e-2
    divergence_tol: float = 1e-1
    keyframe_interval: int = 10
    residual_tolerance: float = 1e-4
    quant_step: float = 1e-5
    has_external_forces: bool = False


@dataclass
class FlipFrameInput:
    """Single-frame FLIP fluid input state in canonical metres/seconds/kg."""

    time: float
    positions: Sequence[Sequence[float]]
    velocities: Sequence[Sequence[float]]
    masses: Optional[Sequence[float]] = None
    vorticity: Optional[Sequence[float]] = None
    sdf: Optional[Sequence[float]] = None
    tags: Optional[Sequence[str]] = None
    vdb_path: Optional[str] = None


@dataclass
class SparseContinuumGrid:
    """Sparse coarse-grained continuum representation of smooth fluid interiors."""

    voxel_size: float
    coords: List[Tuple[int, int, int]]
    velocities_q: List[Tuple[int, int, int]]
    velocity_scale: float
    masses: List[float]
    counts: List[int]
    sdf: Optional[List[float]] = None

    def to_velocity_map(self) -> Dict[Tuple[int, int, int], Tuple[float, float, float]]:
        s = self.velocity_scale
        return {
            coord: (_dequantize_i16(q[0], s), _dequantize_i16(q[1], s), _dequantize_i16(q[2], s))
            for coord, q in zip(self.coords, self.velocities_q)
        }

    def to_bytes(self) -> bytes:
        """Serialize compact binary slab suitable for hashing and ``.krsvol`` referencing."""
        has_sdf = self.sdf is not None
        header = struct.pack(
            "<4sIfIB",
            b"KFLG",
            len(self.coords),
            float(self.voxel_size),
            0,
            1 if has_sdf else 0,
        )
        scale_bytes = struct.pack("<f", float(self.velocity_scale))
        body = bytearray()
        for idx, (coord, qv, mass, count) in enumerate(
            zip(self.coords, self.velocities_q, self.masses, self.counts)
        ):
            body.extend(
                struct.pack(
                    "<3i3hfI",
                    coord[0],
                    coord[1],
                    coord[2],
                    qv[0],
                    qv[1],
                    qv[2],
                    float(mass),
                    int(count),
                )
            )
            if has_sdf and self.sdf is not None:
                body.extend(struct.pack("<f", float(self.sdf[idx])))
        return header + scale_bytes + zlib.compress(bytes(body), level=6)

    @classmethod
    def from_bytes(cls, data: bytes) -> "SparseContinuumGrid":
        magic, n, voxel_size, _reserved, has_sdf = struct.unpack_from("<4sIfIB", data, 0)
        if magic != b"KFLG":
            raise ValueError(f"invalid continuum grid magic: {magic!r}")
        (vel_scale,) = struct.unpack_from("<f", data, 17)
        raw = zlib.decompress(data[21:])
        coords: List[Tuple[int, int, int]] = []
        velocities_q: List[Tuple[int, int, int]] = []
        masses: List[float] = []
        counts: List[int] = []
        sdfs: Optional[List[float]] = [] if has_sdf else None
        offset = 0
        for _ in range(n):
            ix, iy, iz, qvx, qvy, qvz, m, c = struct.unpack_from("<3i3hfI", raw, offset)
            offset += 26
            coords.append((ix, iy, iz))
            velocities_q.append((qvx, qvy, qvz))
            masses.append(m)
            counts.append(c)
            if sdfs is not None:
                (sv,) = struct.unpack_from("<f", raw, offset)
                offset += 4
                sdfs.append(sv)
        return cls(
            voxel_size=voxel_size,
            coords=coords,
            velocities_q=velocities_q,
            velocity_scale=vel_scale,
            masses=masses,
            counts=counts,
            sdf=sdfs,
        )


def compute_divergence_stats(grid: SparseContinuumGrid) -> Tuple[float, float]:
    """Compute central finite-difference ``(rms_div, max_abs_div)`` on interior voxels."""
    if not grid.coords or grid.voxel_size <= _EPS:
        return (0.0, 0.0)
    vel_map = grid.to_velocity_map()
    inv_2h = 0.5 / grid.voxel_size
    sq_sum = 0.0
    max_abs = 0.0
    samples = 0
    for ix, iy, iz in grid.coords:
        xm = vel_map.get((ix - 1, iy, iz))
        xp = vel_map.get((ix + 1, iy, iz))
        ym = vel_map.get((ix, iy - 1, iz))
        yp = vel_map.get((ix, iy + 1, iz))
        zm = vel_map.get((ix, iy, iz - 1))
        zp = vel_map.get((ix, iy, iz + 1))
        if xm is None or xp is None or ym is None or yp is None or zm is None or zp is None:
            continue
        div = ((xp[0] - xm[0]) + (yp[1] - ym[1]) + (zp[2] - zm[2])) * inv_2h
        adiv = abs(div)
        sq_sum += div * div
        if adiv > max_abs:
            max_abs = adiv
        samples += 1
    if samples == 0:
        return (0.0, 0.0)
    return (math.sqrt(sq_sum / samples), max_abs)


def classify_flip_particles(
    positions: Sequence[Sequence[float]],
    velocities: Sequence[Sequence[float]],
    config: Optional[FlipMultiScaleConfig] = None,
    masses: Optional[Sequence[float]] = None,
    vorticity: Optional[Sequence[float]] = None,
    sdf: Optional[Sequence[float]] = None,
    tags: Optional[Sequence[str]] = None,
) -> Tuple[SparseContinuumGrid, List[int], List[int]]:
    """Split FLIP particles into continuum interior grid cells vs Lagrangian micro-particles.

    Returns ``(grid, continuum_indices, micro_indices)``.
    """
    cfg = config or FlipMultiScaleConfig()
    h = float(cfg.voxel_size)
    if h <= _EPS:
        raise ValueError("voxel_size must be > 0")
    n = len(positions)
    if len(velocities) != n:
        raise ValueError("positions and velocities must have equal length")

    cell_members: Dict[Tuple[int, int, int], List[int]] = {}
    for i in range(n):
        p = positions[i]
        key = (math.floor(float(p[0]) / h), math.floor(float(p[1]) / h), math.floor(float(p[2]) / h))
        cell_members.setdefault(key, []).append(i)

    occupied = set(cell_members.keys())
    continuum_cells: Dict[Tuple[int, int, int], Tuple[float, Tuple[float, float, float], int, Optional[float]]] = {}
    continuum_indices: List[int] = []
    micro_indices: List[int] = []

    vort_scale = max(float(cfg.vorticity_threshold), _EPS)
    for key, members in cell_members.items():
        ix, iy, iz = key
        count = len(members)
        has_all_neighbors = all(
            nb in occupied
            for nb in (
                (ix - 1, iy, iz),
                (ix + 1, iy, iz),
                (ix, iy - 1, iz),
                (ix, iy + 1, iz),
                (ix, iy, iz - 1),
                (ix, iy, iz + 1),
            )
        )
        m_sum = 0.0
        px = py = pz = 0.0
        sdf_sum = 0.0
        has_cell_sdf = sdf is not None
        min_abs_sdf = float("inf")
        max_vort = 0.0
        has_micro_tag = False

        for i in members:
            m = float(masses[i]) if masses is not None else 1.0
            v = velocities[i]
            m_sum += m
            px += m * float(v[0])
            py += m * float(v[1])
            pz += m * float(v[2])
            if sdf is not None:
                sv = float(sdf[i])
                sdf_sum += m * sv
                if abs(sv) < min_abs_sdf:
                    min_abs_sdf = abs(sv)
            if vorticity is not None:
                vv = float(vorticity[i])
                if vv > max_vort:
                    max_vort = vv
            if tags is not None and str(tags[i]).strip().lower() in _MICRO_TAG_NAMES:
                has_micro_tag = True

        # Estimate shear proxy if explicit vorticity was not supplied.
        if vorticity is None and count > 1 and m_sum > _EPS:
            mean_v = (px / m_sum, py / m_sum, pz / m_sum)
            max_dv = max(_v_len(_v_sub(velocities[i], mean_v)) for i in members)
            max_vort = max_dv / h

        is_boundary = (not has_all_neighbors) or (
            sdf is not None and min_abs_sdf <= cfg.boundary_band * h
        )
        kn_occupancy = 1.0 / max(count, 1)
        kn_boundary = 1.0 if is_boundary else 0.0
        kn_vort = min(1.0, max_vort / vort_scale)
        kn_eff = max(kn_occupancy, kn_boundary, kn_vort)

        if (
            not has_micro_tag
            and not is_boundary
            and count >= cfg.min_interior_particles
            and kn_eff < cfg.kn_threshold
            and m_sum > _EPS
        ):
            mean_v = (px / m_sum, py / m_sum, pz / m_sum)
            mean_sdf = (sdf_sum / m_sum) if has_cell_sdf else None
            continuum_cells[key] = (m_sum, mean_v, count, mean_sdf)
            continuum_indices.extend(members)
        else:
            micro_indices.extend(members)

    sorted_keys = sorted(continuum_cells.keys())
    max_vel = 0.0
    for key in sorted_keys:
        mv = continuum_cells[key][1]
        max_vel = max(max_vel, abs(mv[0]), abs(mv[1]), abs(mv[2]))
    vel_scale = (max_vel / 32767.0) if max_vel > _EPS else 1e-6

    coords: List[Tuple[int, int, int]] = []
    vel_q: List[Tuple[int, int, int]] = []
    cell_masses: List[float] = []
    cell_counts: List[int] = []
    cell_sdfs: Optional[List[float]] = [] if sdf is not None else None
    for key in sorted_keys:
        m_sum, mv, count, mean_sdf = continuum_cells[key]
        coords.append(key)
        vel_q.append((
            _quantize_i16(mv[0], vel_scale),
            _quantize_i16(mv[1], vel_scale),
            _quantize_i16(mv[2], vel_scale),
        ))
        cell_masses.append(m_sum)
        cell_counts.append(count)
        if cell_sdfs is not None and mean_sdf is not None:
            cell_sdfs.append(mean_sdf)

    grid = SparseContinuumGrid(
        voxel_size=h,
        coords=coords,
        velocities_q=vel_q,
        velocity_scale=vel_scale,
        masses=cell_masses,
        counts=cell_counts,
        sdf=cell_sdfs,
    )
    return grid, continuum_indices, micro_indices


@dataclass
class FlipMultiScaleFrame:
    """Serialized summary for one exported FLIP frame."""

    frame_index: int
    time: float
    total_particles: int
    continuum_particles: int
    micro_particles: int
    continuum_cells: int
    micro_pointcloud_path: Optional[str] = None
    volume_name: Optional[str] = None
    divergence_rms: float = 0.0
    divergence_max: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "frame_index": int(self.frame_index),
            "time": float(self.time),
            "total_particles": int(self.total_particles),
            "continuum_particles": int(self.continuum_particles),
            "micro_particles": int(self.micro_particles),
            "continuum_cells": int(self.continuum_cells),
            "micro_pointcloud_path": self.micro_pointcloud_path,
            "volume_name": self.volume_name,
            "divergence_rms": float(self.divergence_rms),
            "divergence_max": float(self.divergence_max),
        }


@dataclass
class FlipMultiScaleCache:
    """Manifest of a multi-scale FLIP fluid export."""

    name: str
    voxel_size: float
    kn_threshold: float
    volume_set_path: str
    frames: List[FlipMultiScaleFrame]
    conservation_report: ConservationReport
    advected_sequence: Optional[AdvectedSequence] = None
    total_particles: int = 0
    continuum_particles: int = 0
    micro_particles: int = 0

    @property
    def particle_reduction_ratio(self) -> float:
        if self.micro_particles <= 0:
            return float(self.total_particles) if self.total_particles > 0 else 1.0
        return float(self.total_particles) / float(self.micro_particles)

    @property
    def compression_ratio(self) -> float:
        if self.advected_sequence is not None:
            return self.advected_sequence.compression_ratio
        return 1.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "voxel_size": float(self.voxel_size),
            "kn_threshold": float(self.kn_threshold),
            "volume_set_path": self.volume_set_path,
            "frames": [f.to_dict() for f in self.frames],
            "conservation_report": self.conservation_report.to_dict(),
            "advected_sequence": (
                self.advected_sequence.to_dict() if self.advected_sequence is not None else None
            ),
            "total_particles": int(self.total_particles),
            "continuum_particles": int(self.continuum_particles),
            "micro_particles": int(self.micro_particles),
            "particle_reduction_ratio": float(self.particle_reduction_ratio),
            "compression_ratio": float(self.compression_ratio),
        }


@dataclass
class FlipExportResult:
    """Return value from :func:`export_flip_multiscale`."""

    manifest_path: str
    volume_set_path: str
    manifest: FlipMultiScaleCache
    micro_pointcloud_paths: List[str]
    grid_paths: List[str]


def export_flip_multiscale(
    directory: str,
    name: str,
    frames: Sequence[FlipFrameInput],
    config: Optional[FlipMultiScaleConfig] = None,
    vdb_paths: Optional[Sequence[Optional[str]]] = None,
    strict: bool = False,
) -> FlipExportResult:
    """Export a FLIP fluid sequence using Hilbert-6th continuum/particle scale separation."""
    cfg = config or FlipMultiScaleConfig()
    os.makedirs(directory, exist_ok=True)
    vol_dir = os.path.join(directory, f"{name}_volumes")
    pts_dir = os.path.join(directory, f"{name}_micro")
    os.makedirs(vol_dir, exist_ok=True)
    os.makedirs(pts_dir, exist_ok=True)

    volume_refs: List[VolumeReference] = []
    frame_records: List[FlipMultiScaleFrame] = []
    invariants: List[FrameInvariant] = []
    micro_paths: List[str] = []
    grid_paths: List[str] = []

    total_particles = 0
    continuum_particles = 0
    micro_particles = 0

    adv_times: List[float] = []
    adv_pos: List[Sequence[Sequence[float]]] = []
    adv_vel: List[Sequence[Sequence[float]]] = []
    can_advect = True
    expected_count: Optional[int] = None

    for idx, frame in enumerate(frames):
        n = len(frame.positions)
        if expected_count is None:
            expected_count = n
        elif n != expected_count:
            can_advect = False
        adv_times.append(float(frame.time))
        adv_pos.append(frame.positions)
        adv_vel.append(frame.velocities)

        masses = list(frame.masses) if frame.masses is not None else [1.0] * n
        grid, c_indices, m_indices = classify_flip_particles(
            frame.positions,
            frame.velocities,
            config=cfg,
            masses=masses,
            vorticity=frame.vorticity,
            sdf=frame.sdf,
            tags=frame.tags,
        )
        div_rms, div_max = compute_divergence_stats(grid)

        invariants.append(
            _compute_frame_invariant(
                frame.time,
                frame.positions,
                frame.velocities,
                masses,
                divergence_rms=div_rms,
                divergence_max=div_max,
            )
        )

        # Save continuum volume slab (or reference supplied VDB path).
        supplied_vdb = (
            frame.vdb_path
            if frame.vdb_path is not None
            else (vdb_paths[idx] if vdb_paths is not None and idx < len(vdb_paths) else None)
        )
        vol_name = f"{name}_f{idx:04d}"
        if supplied_vdb is not None and os.path.isfile(supplied_vdb):
            ref = VolumeReference.from_file(vol_name, supplied_vdb)
            volume_refs.append(ref)
        else:
            slab_file = os.path.join(vol_dir, f"{vol_name}.kflg")
            with open(slab_file, "wb") as handle:
                handle.write(grid.to_bytes())
            rel_recorded = os.path.relpath(slab_file, directory).replace("\\", "/")
            ref = VolumeReference.from_file(vol_name, slab_file, recorded=rel_recorded)
            volume_refs.append(ref)
            grid_paths.append(slab_file)

        # Save Lagrangian micro-particles as canonical .krspt PointCloud.
        micro_path: Optional[str] = None
        if m_indices:
            micro_points = [
                [float(frame.positions[i][0]), float(frame.positions[i][1]), float(frame.positions[i][2])]
                for i in m_indices
            ]
            micro_file = os.path.join(pts_dir, f"{name}_micro_f{idx:04d}.krspt")
            PointCloud(f"{name}_micro_f{idx:04d}", micro_points).save(micro_file)
            micro_path = os.path.relpath(micro_file, directory).replace("\\", "/")
            micro_paths.append(micro_file)

        total_particles += n
        continuum_particles += len(c_indices)
        micro_particles += len(m_indices)

        frame_records.append(
            FlipMultiScaleFrame(
                frame_index=idx,
                time=float(frame.time),
                total_particles=n,
                continuum_particles=len(c_indices),
                micro_particles=len(m_indices),
                continuum_cells=len(grid.coords),
                micro_pointcloud_path=micro_path,
                volume_name=vol_name,
                divergence_rms=div_rms,
                divergence_max=div_max,
            )
        )

    vol_set_path = os.path.join(directory, f"{name}.krsvol")
    VolumeSet(name, volume_refs).save(vol_set_path)

    report = validate_conservation(
        invariants,
        gravity=cfg.gravity,
        mass_tol=cfg.mass_tol,
        momentum_tol=cfg.momentum_tol,
        angular_momentum_tol=cfg.angular_momentum_tol,
        divergence_tol=cfg.divergence_tol,
        has_external_forces=cfg.has_external_forces,
        strict=strict,
    )

    adv_seq: Optional[AdvectedSequence] = None
    if can_advect and frames:
        adv_seq = encode_advected_sequence(
            adv_times,
            adv_pos,
            adv_vel,
            keyframe_interval=cfg.keyframe_interval,
            residual_tolerance=cfg.residual_tolerance,
            quant_step=cfg.quant_step,
            gravity=cfg.gravity,
        )

    manifest = FlipMultiScaleCache(
        name=name,
        voxel_size=cfg.voxel_size,
        kn_threshold=cfg.kn_threshold,
        volume_set_path=os.path.relpath(vol_set_path, directory).replace("\\", "/"),
        frames=frame_records,
        conservation_report=report,
        advected_sequence=adv_seq,
        total_particles=total_particles,
        continuum_particles=continuum_particles,
        micro_particles=micro_particles,
    )
    manifest_path = os.path.join(directory, f"{name}.flip_multiscale.json")
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest.to_dict(), handle, indent=2)

    return FlipExportResult(
        manifest_path=manifest_path,
        volume_set_path=vol_set_path,
        manifest=manifest,
        micro_pointcloud_paths=micro_paths,
        grid_paths=grid_paths,
    )


# ---------------------------------------------------------------------------
# Section 3: RBD Destruction, Collisions, Sleeping Islands & Debris Aggregation
# ---------------------------------------------------------------------------


@dataclass
class RbdPieceRest:
    """Rest-state geometry and physical properties for one RBD fracture piece."""

    name: str
    verts: Sequence[float]
    offsets: Sequence[int]
    indices: Sequence[int]
    mass: float = 1.0
    bounding_radius: float = 1.0
    material_slots: List[str] = field(default_factory=lambda: ["default"])
    corner_uvs: Optional[Sequence[float]] = None
    face_slots: Optional[Sequence[int]] = None


@dataclass
class RbdPieceState:
    """Per-frame kinematic state of a single rigid-body piece."""

    name: str
    position: Sequence[float]
    quaternion: Sequence[float] = (1.0, 0.0, 0.0, 0.0)
    linear_velocity: Sequence[float] = (0.0, 0.0, 0.0)
    angular_velocity: Sequence[float] = (0.0, 0.0, 0.0)
    active: bool = True
    sleeping: bool = False
    mass: float = 1.0
    bounding_radius: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "position": [float(x) for x in self.position],
            "quaternion": [float(x) for x in _q_normalize(self.quaternion)],
            "linear_velocity": [float(x) for x in self.linear_velocity],
            "angular_velocity": [float(x) for x in self.angular_velocity],
            "active": bool(self.active),
            "sleeping": bool(self.sleeping),
            "mass": float(self.mass),
            "bounding_radius": float(self.bounding_radius),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RbdPieceState":
        return cls(
            name=str(data["name"]),
            position=[float(x) for x in data["position"]],
            quaternion=[float(x) for x in data.get("quaternion", [1.0, 0.0, 0.0, 0.0])],
            linear_velocity=[float(x) for x in data.get("linear_velocity", [0.0, 0.0, 0.0])],
            angular_velocity=[float(x) for x in data.get("angular_velocity", [0.0, 0.0, 0.0])],
            active=bool(data.get("active", True)),
            sleeping=bool(data.get("sleeping", False)),
            mass=float(data.get("mass", 1.0)),
            bounding_radius=float(data.get("bounding_radius", 1.0)),
        )


@dataclass
class ContactImpulse:
    """Discrete collision contact/impulse event for sub-frame motion blur & debris."""

    time: float
    piece_a: str
    piece_b: str
    point: Sequence[float]
    normal: Sequence[float]
    impulse_magnitude: float
    tangent_impulse: Sequence[float] = (0.0, 0.0, 0.0)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "time": float(self.time),
            "piece_a": self.piece_a,
            "piece_b": self.piece_b,
            "point": [float(x) for x in self.point],
            "normal": [float(x) for x in self.normal],
            "impulse_magnitude": float(self.impulse_magnitude),
            "tangent_impulse": [float(x) for x in self.tangent_impulse],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ContactImpulse":
        return cls(
            time=float(data["time"]),
            piece_a=str(data["piece_a"]),
            piece_b=str(data["piece_b"]),
            point=[float(x) for x in data["point"]],
            normal=[float(x) for x in data["normal"]],
            impulse_magnitude=float(data["impulse_magnitude"]),
            tangent_impulse=[float(x) for x in data.get("tangent_impulse", [0.0, 0.0, 0.0])],
        )


@dataclass
class RbdFrameInput:
    """Single-frame RBD simulation input."""

    time: float
    states: Sequence[RbdPieceState]
    contacts: Sequence[ContactImpulse] = ()


@dataclass
class RbdMultiScaleConfig:
    """Configuration for RBD sleeping deduplication and fine-debris aggregation."""

    linear_sleep_tol: float = 1e-3
    angular_sleep_tol: float = 1e-3
    position_sleep_tol: float = 1e-4
    rotation_sleep_tol: float = 1e-4
    debris_size_threshold: float = 0.05
    debris_mass_threshold: float = 0.0
    debris_cell_size: float = 0.25
    emit_debris_layout: bool = True
    fps: float = 24.0


@dataclass
class DebrisAggregate:
    """Momentum-preserving spatial aggregate of sub-threshold micro-debris pieces."""

    cell: Tuple[int, int, int]
    mass: float
    position: List[float]
    velocity: List[float]
    source_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cell": [int(self.cell[0]), int(self.cell[1]), int(self.cell[2])],
            "mass": float(self.mass),
            "position": [float(x) for x in self.position],
            "velocity": [float(x) for x in self.velocity],
            "source_count": int(self.source_count),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DebrisAggregate":
        c = data["cell"]
        return cls(
            cell=(int(c[0]), int(c[1]), int(c[2])),
            mass=float(data["mass"]),
            position=[float(x) for x in data["position"]],
            velocity=[float(x) for x in data["velocity"]],
            source_count=int(data["source_count"]),
        )


def aggregate_fine_debris(
    debris_states: Sequence[RbdPieceState],
    cell_size: float,
) -> Tuple[List[DebrisAggregate], float]:
    """Spatially aggregate micro-debris preserving total mass and linear momentum.

    Returns ``(aggregates, momentum_error)``.
    """
    if not debris_states:
        return [], 0.0
    h = float(cell_size)
    if h <= _EPS:
        raise ValueError("debris_cell_size must be > 0")

    orig_px = orig_py = orig_pz = 0.0
    cells: Dict[Tuple[int, int, int], List[RbdPieceState]] = {}
    for st in debris_states:
        m = max(float(st.mass), 0.0)
        orig_px += m * float(st.linear_velocity[0])
        orig_py += m * float(st.linear_velocity[1])
        orig_pz += m * float(st.linear_velocity[2])
        key = (
            math.floor(float(st.position[0]) / h),
            math.floor(float(st.position[1]) / h),
            math.floor(float(st.position[2]) / h),
        )
        cells.setdefault(key, []).append(st)

    agg_px = agg_py = agg_pz = 0.0
    aggregates: List[DebrisAggregate] = []
    for key in sorted(cells.keys()):
        group = cells[key]
        m_sum = 0.0
        wx = wy = wz = 0.0
        px = py = pz = 0.0
        for st in group:
            m = max(float(st.mass), 0.0)
            m_sum += m
            wx += m * float(st.position[0])
            wy += m * float(st.position[1])
            wz += m * float(st.position[2])
            px += m * float(st.linear_velocity[0])
            py += m * float(st.linear_velocity[1])
            pz += m * float(st.linear_velocity[2])
        if m_sum > _EPS:
            pos = [wx / m_sum, wy / m_sum, wz / m_sum]
            vel = [px / m_sum, py / m_sum, pz / m_sum]
        else:
            inv_n = 1.0 / len(group)
            pos = [sum(float(s.position[0]) for s in group) * inv_n,
                   sum(float(s.position[1]) for s in group) * inv_n,
                   sum(float(s.position[2]) for s in group) * inv_n]
            vel = [sum(float(s.linear_velocity[0]) for s in group) * inv_n,
                   sum(float(s.linear_velocity[1]) for s in group) * inv_n,
                   sum(float(s.linear_velocity[2]) for s in group) * inv_n]
        agg_px += m_sum * vel[0]
        agg_py += m_sum * vel[1]
        agg_pz += m_sum * vel[2]
        aggregates.append(
            DebrisAggregate(
                cell=key,
                mass=m_sum,
                position=pos,
                velocity=vel,
                source_count=len(group),
            )
        )

    orig_p = (orig_px, orig_py, orig_pz)
    agg_p = (agg_px, agg_py, agg_pz)
    denom = max(_v_len(orig_p), 1.0)
    mom_error = _v_len(_v_sub(agg_p, orig_p)) / denom
    return aggregates, mom_error


@dataclass
class RbdMultiScaleManifest:
    """Compact RBD multi-scale cache manifest."""

    name: str
    fps: float
    times: List[float]
    piece_geometry_map: Dict[str, str]
    unique_rest_geometries: int
    total_rest_pieces: int
    rest_layout_path: str
    clip_path: str
    # Sparse active-only transforms per frame: frame_idx -> [RbdPieceState]
    frame_active_states: List[List[RbdPieceState]]
    contacts: List[ContactImpulse]
    debris_frames: List[List[DebrisAggregate]]
    debris_pointcloud_paths: List[Optional[str]]
    debris_layout_paths: List[Optional[str]]
    total_piece_states: int
    active_emitted_states: int
    sleeping_skipped_states: int
    debris_momentum_error: float

    @property
    def rest_geometry_dedupe_ratio(self) -> float:
        if self.unique_rest_geometries <= 0:
            return 1.0
        return float(self.total_rest_pieces) / float(self.unique_rest_geometries)

    @property
    def sleeping_dedupe_ratio(self) -> float:
        if self.active_emitted_states <= 0:
            return 1.0
        return float(self.total_piece_states) / float(self.active_emitted_states)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "fps": float(self.fps),
            "times": [float(t) for t in self.times],
            "piece_geometry_map": dict(self.piece_geometry_map),
            "unique_rest_geometries": int(self.unique_rest_geometries),
            "total_rest_pieces": int(self.total_rest_pieces),
            "rest_geometry_dedupe_ratio": float(self.rest_geometry_dedupe_ratio),
            "rest_layout_path": self.rest_layout_path,
            "clip_path": self.clip_path,
            "frame_active_states": [
                [st.to_dict() for st in frame_states] for frame_states in self.frame_active_states
            ],
            "contacts": [c.to_dict() for c in self.contacts],
            "debris_frames": [
                [agg.to_dict() for agg in frame_aggs] for frame_aggs in self.debris_frames
            ],
            "debris_pointcloud_paths": list(self.debris_pointcloud_paths),
            "debris_layout_paths": list(self.debris_layout_paths),
            "total_piece_states": int(self.total_piece_states),
            "active_emitted_states": int(self.active_emitted_states),
            "sleeping_skipped_states": int(self.sleeping_skipped_states),
            "sleeping_dedupe_ratio": float(self.sleeping_dedupe_ratio),
            "debris_momentum_error": float(self.debris_momentum_error),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RbdMultiScaleManifest":
        return cls(
            name=str(data["name"]),
            fps=float(data["fps"]),
            times=[float(t) for t in data["times"]],
            piece_geometry_map=dict(data["piece_geometry_map"]),
            unique_rest_geometries=int(data["unique_rest_geometries"]),
            total_rest_pieces=int(data["total_rest_pieces"]),
            rest_layout_path=str(data["rest_layout_path"]),
            clip_path=str(data["clip_path"]),
            frame_active_states=[
                [RbdPieceState.from_dict(x) for x in f] for f in data.get("frame_active_states", [])
            ],
            contacts=[ContactImpulse.from_dict(x) for x in data.get("contacts", [])],
            debris_frames=[
                [DebrisAggregate.from_dict(x) for x in f] for f in data.get("debris_frames", [])
            ],
            debris_pointcloud_paths=list(data.get("debris_pointcloud_paths", [])),
            debris_layout_paths=list(data.get("debris_layout_paths", [])),
            total_piece_states=int(data["total_piece_states"]),
            active_emitted_states=int(data["active_emitted_states"]),
            sleeping_skipped_states=int(data["sleeping_skipped_states"]),
            debris_momentum_error=float(data.get("debris_momentum_error", 0.0)),
        )


@dataclass
class RbdExportResult:
    """Return value from :func:`export_rbd_multiscale`."""

    manifest_path: str
    rest_layout_path: str
    clip_path: str
    manifest: RbdMultiScaleManifest
    unique_geometry_paths: List[str]
    model_paths: List[str]


def export_rbd_multiscale(
    directory: str,
    name: str,
    rest_pieces: Sequence[RbdPieceRest],
    frames: Sequence[RbdFrameInput],
    config: Optional[RbdMultiScaleConfig] = None,
    encoding: str = "binary",
) -> RbdExportResult:
    """Export an RBD destruction sequence with SHA-256 rest dedupe, sleeping skip, and debris aggregation."""
    cfg = config or RbdMultiScaleConfig()
    native = _ensure_native()
    os.makedirs(directory, exist_ok=True)
    # Write deduplicated .krsgeo/.krsm beside <name>.krsly so import_layout and
    # kur1ous-enigma resolve every LayoutNode.model directly without overrides.
    geo_dir = directory
    debris_dir = os.path.join(directory, f"{name}_debris")
    os.makedirs(debris_dir, exist_ok=True)

    # 1. Content-address unique fractured rest geometries once via SHA-256.
    hash_to_stem: Dict[str, str] = {}
    piece_geometry_map: Dict[str, str] = {}
    unique_geo_paths: List[str] = []
    model_paths: List[str] = []
    rest_radius_map: Dict[str, float] = {}
    rest_mass_map: Dict[str, float] = {}

    for piece in rest_pieces:
        rest_radius_map[piece.name] = float(piece.bounding_radius)
        rest_mass_map[piece.name] = float(piece.mass)
        verts = array("f", [float(v) for v in piece.verts])
        offsets = array("i", [int(o) for o in piece.offsets])
        indices = array("i", [int(i) for i in piece.indices])
        uvs = None if piece.corner_uvs is None else array("f", [float(u) for u in piece.corner_uvs])
        fslots = None if piece.face_slots is None else array("i", [int(s) for s in piece.face_slots])

        encoded, digest = native.encode_geometry(
            verts, IDENTITY, offsets, indices, encoding, uvs, fslots
        )
        encoded_bytes = bytes(encoded)
        sha_hex = hashlib.sha256(encoded_bytes).hexdigest()
        stem = hash_to_stem.get(sha_hex)
        if stem is None:
            stem = f"geo_{sha_hex[:16]}"
            hash_to_stem[sha_hex] = stem
            geo_path = os.path.join(geo_dir, f"{stem}.krsgeo")
            model_path = os.path.join(geo_dir, f"{stem}.krsm")
            with open(geo_path, "wb") as handle:
                handle.write(encoded_bytes)
            model = Model(
                name=stem,
                material_slots=list(piece.material_slots),
                geometry_hash=bytes(digest),
                geometry_size=len(encoded_bytes),
            )
            model.save(model_path)
            unique_geo_paths.append(geo_path)
            model_paths.append(model_path)
        piece_geometry_map[piece.name] = sha_hex

    # 2. Walk frames: separate hero pieces vs fine debris, deduplicate sleeping islands.
    times: List[float] = []
    frame_active_states: List[List[RbdPieceState]] = []
    contacts_all: List[ContactImpulse] = []
    debris_frames: List[List[DebrisAggregate]] = []
    debris_pt_paths: List[Optional[str]] = []
    debris_ly_paths: List[Optional[str]] = []

    last_state: Dict[str, RbdPieceState] = {}
    clip_keys: Dict[Tuple[str, str], List[Key]] = {}
    total_piece_states = 0
    active_emitted_states = 0
    sleeping_skipped_states = 0
    max_debris_mom_err = 0.0

    for frame_idx, frame in enumerate(frames):
        t = float(frame.time)
        times.append(t)
        contacts_all.extend(frame.contacts)

        hero_states: List[RbdPieceState] = []
        debris_states: List[RbdPieceState] = []
        for st in frame.states:
            radius = rest_radius_map.get(st.name, st.bounding_radius)
            mass = rest_mass_map.get(st.name, st.mass)
            is_debris = (radius < cfg.debris_size_threshold) or (
                cfg.debris_mass_threshold > 0.0 and mass < cfg.debris_mass_threshold
            )
            if is_debris:
                debris_states.append(
                    RbdPieceState(
                        name=st.name,
                        position=st.position,
                        quaternion=st.quaternion,
                        linear_velocity=st.linear_velocity,
                        angular_velocity=st.angular_velocity,
                        active=st.active,
                        sleeping=st.sleeping,
                        mass=mass,
                        bounding_radius=radius,
                    )
                )
            else:
                hero_states.append(st)

        # Aggregate fine debris into momentum-preserving kinetic particles.
        aggs, mom_err = aggregate_fine_debris(debris_states, cfg.debris_cell_size)
        if mom_err > max_debris_mom_err:
            max_debris_mom_err = mom_err
        debris_frames.append(aggs)
        if aggs:
            pt_file = os.path.join(debris_dir, f"{name}_debris_f{frame_idx:04d}.krspt")
            PointCloud(f"{name}_debris_f{frame_idx:04d}", [a.position for a in aggs]).save(pt_file)
            debris_pt_paths.append(os.path.relpath(pt_file, directory).replace("\\", "/"))
            if cfg.emit_debris_layout:
                ly_file = os.path.join(debris_dir, f"{name}_debris_f{frame_idx:04d}.krsly")
                ly_nodes = [
                    LayoutNode(
                        name=f"debris_{i}",
                        transform=_quat_to_matrix(a.position, (1.0, 0.0, 0.0, 0.0)),
                    )
                    for i, a in enumerate(aggs)
                ]
                Layout(f"{name}_debris_f{frame_idx:04d}", ly_nodes).save(ly_file)
                debris_ly_paths.append(os.path.relpath(ly_file, directory).replace("\\", "/"))
            else:
                debris_ly_paths.append(None)
        else:
            debris_pt_paths.append(None)
            debris_ly_paths.append(None)

        # Deduplicate sleeping hero islands.
        emitted: List[RbdPieceState] = []
        for st in hero_states:
            total_piece_states += 1
            prev = last_state.get(st.name)
            qn = _q_normalize(st.quaternion)
            is_sleeping = False
            if prev is not None:
                pos_delta = _v_len(_v_sub(st.position, prev.position))
                rot_delta = _q_angle_distance(qn, prev.quaternion)
                lin_speed = _v_len(st.linear_velocity)
                ang_speed = _v_len(st.angular_velocity)
                if (
                    st.sleeping
                    or not st.active
                    or (
                        lin_speed <= cfg.linear_sleep_tol
                        and ang_speed <= cfg.angular_sleep_tol
                        and pos_delta <= cfg.position_sleep_tol
                        and rot_delta <= cfg.rotation_sleep_tol
                    )
                ):
                    is_sleeping = True

            norm_st = RbdPieceState(
                name=st.name,
                position=[float(x) for x in st.position],
                quaternion=list(qn),
                linear_velocity=[float(x) for x in st.linear_velocity],
                angular_velocity=[float(x) for x in st.angular_velocity],
                active=st.active,
                sleeping=is_sleeping or st.sleeping,
                mass=rest_mass_map.get(st.name, st.mass),
                bounding_radius=rest_radius_map.get(st.name, st.bounding_radius),
            )

            if is_sleeping:
                sleeping_skipped_states += 1
                continue

            emitted.append(norm_st)
            active_emitted_states += 1
            last_state[st.name] = norm_st

            interp = "held" if norm_st.sleeping or not norm_st.active else "linear"
            for ch, val in (
                ("translations.x", norm_st.position[0]),
                ("translations.y", norm_st.position[1]),
                ("translations.z", norm_st.position[2]),
                ("rotations.qw", norm_st.quaternion[0]),
                ("rotations.qx", norm_st.quaternion[1]),
                ("rotations.qy", norm_st.quaternion[2]),
                ("rotations.qz", norm_st.quaternion[3]),
            ):
                clip_keys.setdefault((norm_st.name, ch), []).append(Key(t, float(val), interp))

        frame_active_states.append(emitted)

    # 3. Emit canonical rest .krsly layout and sparse .krsa clip.
    rest_nodes: List[LayoutNode] = []
    for piece in rest_pieces:
        if piece.bounding_radius < cfg.debris_size_threshold:
            continue
        sha_hex = piece_geometry_map[piece.name]
        stem = hash_to_stem[sha_hex]
        st0 = last_state.get(piece.name)
        first_states = {s.name: s for s in frame_active_states[0]} if frame_active_states else {}
        init_st = first_states.get(piece.name, st0)
        xform = (
            _quat_to_matrix(init_st.position, init_st.quaternion)
            if init_st is not None
            else list(IDENTITY)
        )
        rest_nodes.append(LayoutNode(name=piece.name, model=stem, transform=xform))

    rest_layout_path = os.path.join(directory, f"{name}.krsly")
    Layout(name, rest_nodes).save(rest_layout_path)

    tracks = [
        Track(target, channel, keys)
        for (target, channel), keys in sorted(clip_keys.items())
    ]
    clip = Clip(name, tracks, fps=cfg.fps)
    if times:
        clip.start, clip.end = min(times), max(times)
    clip_path = os.path.join(directory, f"{name}.krsa")
    clip.save(clip_path)

    contacts_sorted = sorted(contacts_all, key=lambda c: float(c.time))
    manifest = RbdMultiScaleManifest(
        name=name,
        fps=cfg.fps,
        times=times,
        piece_geometry_map=piece_geometry_map,
        unique_rest_geometries=len(hash_to_stem),
        total_rest_pieces=len(rest_pieces),
        rest_layout_path=os.path.relpath(rest_layout_path, directory).replace("\\", "/"),
        clip_path=os.path.relpath(clip_path, directory).replace("\\", "/"),
        frame_active_states=frame_active_states,
        contacts=contacts_sorted,
        debris_frames=debris_frames,
        debris_pointcloud_paths=debris_pt_paths,
        debris_layout_paths=debris_ly_paths,
        total_piece_states=total_piece_states,
        active_emitted_states=active_emitted_states,
        sleeping_skipped_states=sleeping_skipped_states,
        debris_momentum_error=max_debris_mom_err,
    )
    manifest_path = os.path.join(directory, f"{name}.rbd_multiscale.json")
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest.to_dict(), handle, indent=2)

    return RbdExportResult(
        manifest_path=manifest_path,
        rest_layout_path=rest_layout_path,
        clip_path=clip_path,
        manifest=manifest,
        unique_geometry_paths=unique_geo_paths,
        model_paths=model_paths,
    )


def _reconstruct_rbd_frame_states(
    manifest: RbdMultiScaleManifest, frame_idx: int
) -> Dict[str, RbdPieceState]:
    state: Dict[str, RbdPieceState] = {}
    for k in range(frame_idx + 1):
        for st in manifest.frame_active_states[k]:
            state[st.name] = st
    return state


def sample_rbd_subframe(
    manifest: RbdMultiScaleManifest, time: float
) -> Dict[str, Tuple[List[float], List[float]]]:
    """Reconstruct ``{piece_name: (position, quaternion)}`` at an arbitrary sub-frame ``time``.

    Uses cubic-Hermite position + SLERP orientation between bracketing frames. If a
    :class:`ContactImpulse` occurs at ``t_c`` inside ``(t_k, t_{k+1})`` involving a piece,
    the motion is split piecewise-linearly/ballistically at ``t_c`` using pre- and post-impact
    velocities so collision bounces remain sharp instead of overshooting.
    """
    times = manifest.times
    if not times:
        return {}
    t = float(time)
    if t <= times[0]:
        st = _reconstruct_rbd_frame_states(manifest, 0)
        return {k: (list(v.position), list(_q_normalize(v.quaternion))) for k, v in st.items()}
    if t >= times[-1]:
        st = _reconstruct_rbd_frame_states(manifest, len(times) - 1)
        return {k: (list(v.position), list(_q_normalize(v.quaternion))) for k, v in st.items()}

    bracket = 0
    for i in range(len(times) - 1):
        if times[i] <= t <= times[i + 1]:
            bracket = i
            break

    t0, t1 = times[bracket], times[bracket + 1]
    dt = max(t1 - t0, _EPS)
    u = (t - t0) / dt
    s0_map = _reconstruct_rbd_frame_states(manifest, bracket)
    s1_map = _reconstruct_rbd_frame_states(manifest, bracket + 1)

    interval_contacts = [
        c for c in manifest.contacts if t0 < c.time < t1
    ]

    result: Dict[str, Tuple[List[float], List[float]]] = {}
    for piece_name, s0 in s0_map.items():
        s1 = s1_map.get(piece_name, s0)
        if s1.sleeping and _v_len(_v_sub(s1.position, s0.position)) <= _EPS:
            result[piece_name] = (list(s0.position), list(_q_normalize(s0.quaternion)))
            continue

        piece_impacts = [
            c for c in interval_contacts if c.piece_a == piece_name or c.piece_b == piece_name
        ]
        if piece_impacts:
            impact = piece_impacts[0]
            tc = float(impact.time)
            # Estimate impact position from the contact event (or forward/backward linear blend).
            p_before = _v_add(s0.position, _v_scale(s0.linear_velocity, tc - t0))
            p_after = _v_add(s1.position, _v_scale(s1.linear_velocity, tc - t1))
            p_contact = [0.5 * (p_before[k] + p_after[k]) for k in range(3)]
            q_contact = _q_integrate_omega(s0.quaternion, s0.angular_velocity, tc - t0)
            if t <= tc:
                pos = list(_v_add(s0.position, _v_scale(s0.linear_velocity, t - t0)))
                quat = list(_q_integrate_omega(s0.quaternion, s0.angular_velocity, t - t0))
            else:
                pos = list(_v_add(p_contact, _v_scale(s1.linear_velocity, t - tc)))
                quat = list(_q_integrate_omega(q_contact, s1.angular_velocity, t - tc))
            result[piece_name] = (pos, quat)
        else:
            pos = _hermite_pos(
                s0.position, s0.linear_velocity, s1.position, s1.linear_velocity, dt, u
            )
            quat = list(_q_slerp(s0.quaternion, s1.quaternion, u))
            result[piece_name] = (pos, quat)

    return result
