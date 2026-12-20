"""Nuke integration.

Importing this module does not require ``nuke`` — the host package is only
imported inside the functions that need it. It mirrors the Maya/Houdini
integrations: ``export_model`` writes a ``.krsm`` + ``.krsgeo`` pair from a
ReadGeo node, and ``import_model`` rebuilds geometry from such a pair.

Nuke is Y-up and has no unit system, so positions pass through unscaled.
Because Nuke's Python API has no mesh-construction kernel, geometry is bridged
through a sibling ``.obj`` file that a ``ReadGeo`` node reads.
"""

from __future__ import annotations

import os
import sys
from array import array

# Allow this file to be used as a standalone Nuke script: expose the sibling
# package directory so `kur1ous` is importable either way.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(os.path.join(_ROOT, "kur1ous")) and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from kur1ous import _ensure_native
from kur1ous.look import Look
from kur1ous.model import Model

# Canonical space for `.krs*` geometry: right-handed, Y-up, meters.
UP_AXIS = "Y"
UNITS = "meters"

# Nuke has no unit system, so the export transform is the identity.
_IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def _require_nuke():
    try:
        import nuke  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Nuke
        raise RuntimeError("the nuke module is only available inside Nuke") from exc
    return nuke


def _transform_matrix(scene_up: str, scale: float, world):
    """Row-major 4x4 mapping object-local space to canonical Y-up meters.

    ``world`` is the node's world matrix as a flat, row-major 4x4 in
    column-vector convention (translation in the 4th column), matching what
    the Rust core applies to object-space vertices.
    """
    scaled = [scale * value for value in world]
    if scene_up == "Y":
        return scaled
    # Z-up source: (x, y, z) -> (x, z, -y), i.e. swap and negate rows 1 and 2.
    return [
        scaled[0], scaled[1], scaled[2], scaled[3],
        scaled[8], scaled[9], scaled[10], scaled[11],
        -scaled[4], -scaled[5], -scaled[6], -scaled[7],
        scaled[12], scaled[13], scaled[14], scaled[15],
    ]


def _parse_obj(obj_path, with_uv=False):
    """Parse a Wavefront OBJ into flat vertex/topology buffers.

    Returns ``(verts, offsets, indices)``; when ``with_uv`` is true the return
    is ``(verts, offsets, indices, corner_uvs)`` with per-corner U/V pairs in
    index order (``corner_uvs`` is ``None`` when the OBJ carries no ``vt``).
    """
    verts = array("f")
    offsets = array("i", [0])
    indices = array("i")
    texcoords = []
    corner_uvs = array("f")
    total = 0

    with open(obj_path) as fh:
        for line in fh:
            if line.startswith("v "):
                verts.extend(float(x) for x in line.split()[1:4])
            elif line.startswith("vt "):
                texcoords.append(tuple(float(x) for x in line.split()[1:3]))
            elif line.startswith("f "):
                for token in line.split()[1:]:
                    parts = token.split("/")
                    vi = int(parts[0])
                    if vi < 0:
                        # OBJ negative indices are relative to the current end and still
                        # 1-based: -1 is the last vertex.
                        vi += len(verts) // 3 + 1
                    indices.append(vi - 1)
                    if with_uv and len(parts) > 1 and parts[1]:
                        ti = int(parts[1])
                        if ti < 0:
                            ti += len(texcoords) + 1
                        u, v = texcoords[ti - 1]
                        corner_uvs.extend((u, v))
                total += len(line.split()) - 1
                offsets.append(total)

    if with_uv:
        return verts, offsets, indices, (corner_uvs if corner_uvs else None)
    return verts, offsets, indices


def _write_obj(obj_path, verts, offsets, indices, corner_uvs=None):
    """Write flat buffers to a Wavefront OBJ and return its path.

    Faces are written 1-based; when ``corner_uvs`` is given, ``vt`` records and
    ``f v/vt`` faces are emitted so the UVs survive the round-trip.
    """
    lines = ["# kur1ous OBJ"]
    for i in range(0, len(verts), 3):
        lines.append(f"v {verts[i]} {verts[i + 1]} {verts[i + 2]}")
    if corner_uvs is not None:
        for i in range(0, len(corner_uvs), 2):
            lines.append(f"vt {corner_uvs[i]} {corner_uvs[i + 1]}")

    for p in range(len(offsets) - 1):
        start, end = offsets[p], offsets[p + 1]
        parts = []
        for k in range(start, end):
            vertex = indices[k] + 1
            parts.append(f"{vertex}/{k + 1}" if corner_uvs is not None else str(vertex))
        lines.append("f " + " ".join(parts))

    with open(obj_path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return obj_path


def _selected_readgeo(nuke, node=None):
    """Return the target ReadGeo node (selected one when ``node`` is omitted)."""
    node = node or nuke.selectedNode()
    if node is None:
        raise ValueError("select a ReadGeo node first (or pass node=...)")
    if node.Class() != "ReadGeo":
        raise ValueError(f"{node.name()!r} is a {node.Class()}, not a ReadGeo")
    return node


def export_model(path, encoding="ascii", node=None):
    """Export a ReadGeo node as a ``.krsm`` model.

    Writes the descriptor to ``path`` and the content-addressed geometry blob
    to the same path with the extension replaced by ``.krsgeo``. ``encoding``
    is the geometry codec: "ascii" (readable) or "binary" (compact). ``node``
    optionally names a specific ReadGeo; the current selection is used when
    omitted.
    """
    nuke = _require_nuke()
    native = _ensure_native()

    node = _selected_readgeo(nuke, node)
    obj_path = str(node["file"].value())
    verts, offsets, indices, corner_uvs = _parse_obj(obj_path, with_uv=True)
    matrix = _transform_matrix("Y", 1.0, _IDENTITY)

    encoded, digest = native.encode_geometry(
        verts, matrix, offsets, indices, encoding, corner_uvs
    )

    model = Model(
        name=node.name(),
        material_slots=[],
        geometry_hash=bytes(digest),
        geometry_size=len(encoded),
    )
    model.save(path)

    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "wb") as fh:
        fh.write(bytes(encoded))

    return model


def import_model(path, name=None):
    """Rebuild geometry from a ``.krsm`` model + its ``.krsgeo`` blob.

    Decodes the blob, writes a sibling ``.obj`` and creates a ``ReadGeo`` node
    that reads it. ``name`` optionally overrides the node name (the model's
    name is used otherwise). Returns the new ReadGeo node.
    """
    nuke = _require_nuke()
    native = _ensure_native()

    model = Model.load(path)

    geometry_path = os.path.splitext(path)[0] + ".krsgeo"
    with open(geometry_path, "rb") as fh:
        data = fh.read()

    verts, offsets, indices, corner_uvs = native.decode_geometry_uv(data, "Y", 1.0)

    obj_path = os.path.splitext(path)[0] + ".obj"
    _write_obj(obj_path, verts, offsets, indices, corner_uvs)

    node = nuke.createNode("ReadGeo")
    node.setName(name or model.name)
    node["file"].setValue(obj_path.replace("\\", "/"))
    return node


def import_look(look: Look) -> None:
    """Apply a look to the current Nuke script (planned for v0.2)."""
    try:
        import nuke  # type: ignore
    except ImportError as exc:  # pragma: no cover - only inside Nuke
        raise RuntimeError("the nuke module is only available inside Nuke") from exc
    del nuke
    raise NotImplementedError("Nuke look import is planned for v0.2")
