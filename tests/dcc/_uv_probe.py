"""Shared fixtures and UV mathematics for the per-DCC UV round-trip suites.

Two quads share an edge. That edge either carries matching UVs on both sides (a
continuous layout, **one** shell) or different ones (a genuine seam, **two**
shells) — the same pair of cases the Maya suite uses, so every DCC is held to one
standard.
"""

from __future__ import annotations

# Object-space vertices of the two-quad strip (1x1 quad plus a second one to its
# right, sharing the edge between vertices 1 and 2).
VERTS = [
    (0.0, 0.0, 0.0),
    (1.0, 0.0, 0.0),
    (1.0, 1.0, 0.0),
    (0.0, 1.0, 0.0),
    (2.0, 1.0, 0.0),
    (2.0, 0.0, 0.0),
]
FACES = [(0, 1, 2, 3), (1, 5, 4, 2)]

# Corner UVs in polygon-corner order: face A then face B.
CONTINUOUS_UVS = [
    (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
    (1.0, 0.0), (2.0, 0.0), (2.0, 1.0), (1.0, 1.0),
]
SEAMED_UVS = [
    (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
    (1.5, 0.0), (2.5, 0.0), (2.5, 1.0), (1.5, 1.0),
]

CASES = (
    ("continuous", CONTINUOUS_UVS, 1),
    ("seamed", SEAMED_UVS, 2),
)


def offsets_for(faces=None):
    faces = FACES if faces is None else faces
    out = [0]
    total = 0
    for face in faces:
        total += len(face)
        out.append(total)
    return out


def flat(uvs):
    """[(u, v), ...] -> [u, v, u, v, ...]"""
    out = []
    for u, v in uvs:
        out.extend((u, v))
    return out


def uv_shell_count(offsets, indices, corner_uvs, tolerance=1e-6):
    """Number of UV shells in a corner-UV layout.

    Corners inside one polygon are joined along its edges, and corners in
    different polygons are joined when they reference the same mesh vertex *and*
    carry the same UV value — so a continuous layout is one shell while a genuine
    seam (same vertex, different UV) stays split. This is coordinate-based, which
    is what Blender and Houdini store, rather than Maya's UV-id connectivity.
    """
    if corner_uvs is None:
        return None
    corners = len(indices)
    parent = list(range(corners))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    for polygon in range(len(offsets) - 1):
        start, end = offsets[polygon], offsets[polygon + 1]
        for corner in range(start, end - 1):
            union(corner, corner + 1)

    scale = 1.0 / tolerance
    seen = {}
    for corner in range(corners):
        key = (
            int(indices[corner]),
            round(corner_uvs[2 * corner] * scale),
            round(corner_uvs[2 * corner + 1] * scale),
        )
        if key in seen:
            union(seen[key], corner)
        else:
            seen[key] = corner
    return len({find(corner) for corner in range(corners)})


def max_uv_delta(left, right):
    """Largest absolute difference between two flat UV buffers."""
    if left is None or right is None or len(left) != len(right):
        return float("inf")
    return max(abs(a - b) for a, b in zip(left, right))


def map_shell_count(offsets, corner_map_ids):
    """Number of UV shells from explicit map-vertex ids (Maya/Max style).

    Corners inside one polygon are joined along its edges, and corners in
    different polygons are joined when they reference the **same map vertex id**.
    This is what a UV editor shows: two corners can hold identical coordinates and
    still be separate islands if nothing welded them, which is exactly the symptom
    a per-corner writer produces.
    """
    corners = len(corner_map_ids)
    parent = list(range(corners))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    for polygon in range(len(offsets) - 1):
        start, end = offsets[polygon], offsets[polygon + 1]
        for corner in range(start, end - 1):
            union(corner, corner + 1)

    first = {}
    for corner in range(corners):
        key = int(corner_map_ids[corner])
        if key in first:
            union(first[key], corner)
        else:
            first[key] = corner
    return len({find(corner) for corner in range(corners)})
