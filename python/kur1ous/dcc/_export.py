"""Shared export plumbing for the DCC integrations.

A ``.krsm`` model references exactly one ``.krsgeo`` geometry blob, so a
selection that resolves to several meshes — a Maya group / locator / set, a
Blender collection empty, a 3ds Max group or container, a Houdini subnet — is
exported as one model *per mesh*. The helpers here keep that fan-out identical
across DCCs:

* one target keeps the caller's path verbatim, so existing single-mesh callers
  write exactly the same files as before;
* several targets share the directory and stem of that path and gain a
  ``_<mesh name>`` suffix, so a group export lands next to the single-mesh
  output and stays readable.

Importing this module never touches a DCC package: it is plain ``os``/``re``,
so it is safe to import from inside Maya, Blender, 3ds Max and Houdini alike.
"""

from __future__ import annotations

import os
import re

# Characters that are unsafe in file names across Windows/macOS/Linux, plus
# namespace separators (`:`) and path separators. Runs of them collapse to one
# underscore so `pCube:Shape|v` becomes `pCube_Shape_v`.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_name(name: str) -> str:
    """Return ``name`` as a safe, non-empty file-name fragment."""
    cleaned = _UNSAFE.sub("_", str(name).strip()).strip("._-")
    return cleaned or "mesh"


def geometry_path_for(path: str) -> str:
    """Return the ``.krsgeo`` path that sits beside a ``.krsm`` path."""
    return os.path.splitext(path)[0] + ".krsgeo"


def layout_path_for(path: str, layout) -> str:
    """Where a captured ``.krsly`` goes.

    ``layout`` may be an explicit path, or ``True`` to sit beside the fan-out with the same
    stem — which is also where :func:`kur1ous.dcc._layout.resolve_layout_models` looks for
    the models, so the two defaults agree.
    """
    if isinstance(layout, str) and layout:
        return layout
    return os.path.splitext(path)[0] + ".krsly"


def plan_output_paths(path: str, names) -> list:
    """Return one output ``.krsm`` path per entry in ``names``.

    ``path`` is honoured verbatim when it is the only target. For several
    targets the directory and stem of ``path`` are reused and each mesh name is
    appended, with a numeric suffix when two meshes sanitize to the same
    fragment (``hero_arm``, ``hero_arm_2``).
    """
    names = list(names)
    if len(names) <= 1:
        return [path]

    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    if not stem:
        stem, ext = base, ".krsm"

    paths = []
    seen = {}
    for name in names:
        fragment = sanitize_name(name)
        count = seen.get(fragment, 0)
        seen[fragment] = count + 1
        unique = fragment if count == 0 else f"{fragment}_{count + 1}"
        paths.append(os.path.join(directory, f"{stem}_{unique}{ext}"))
    return paths


def write_pair(model, path: str, encoded) -> str:
    """Write ``model`` to ``path`` and ``encoded`` geometry beside it.

    Returns the geometry path. Both files are written the way every DCC
    integration already did it, so cached digests keep matching.
    """
    model.save(path)
    geometry_path = geometry_path_for(path)
    with open(geometry_path, "wb") as fh:
        fh.write(bytes(encoded))
    return geometry_path


def require_polygons(name: str, offsets, indices) -> None:
    """Raise a clear error when a mesh has no polygons worth exporting.

    Every ``.krsgeo`` is polygon geometry, so a face-less selection (a locator
    shape, a point-only mesh, a SOP whose polygons failed to build) is a user
    error. Checking here names the offending node instead of letting empty index
    buffers reach the native encoder.
    """
    if len(offsets) <= 1 or len(indices) == 0:
        raise ValueError(f"no polygons found in {name!r} (nothing to export)")


def weld_uv_corners(indices, corner_uvs, tolerance: float = 1e-6):
    """Collapse per-corner UVs into shared UV indices keyed by ``(vertex, u, v)``.

    Corners that share a mesh vertex *and* the same UV value (within
    ``tolerance``) share one UV index so imported meshes keep sewn UV shells,
    while genuine UV seams — same vertex, different UV — stay split.

    Returns ``(u_values, v_values, uv_indices)``, or ``(None, None, None)``
    when ``corner_uvs`` is ``None``.
    """
    if corner_uvs is None:
        return None, None, None

    scale = 1.0 / tolerance
    lookup = {}
    u_values = []
    v_values = []
    uv_indices = []
    for corner, vertex in enumerate(indices):
        u = corner_uvs[2 * corner]
        v = corner_uvs[2 * corner + 1]
        key = (int(vertex), round(u * scale), round(v * scale))
        uv_id = lookup.get(key)
        if uv_id is None:
            uv_id = len(u_values)
            lookup[key] = uv_id
            u_values.append(u)
            v_values.append(v)
        uv_indices.append(uv_id)
    return u_values, v_values, uv_indices
