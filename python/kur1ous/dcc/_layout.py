"""Shared ``.krsly`` layout plumbing for the DCC integrations.

A layout places models by name: each node carries a *local* transform and an optional
parent, while the models themselves live in separate ``.krsm`` + ``.krsgeo`` pairs.
Applying one is therefore "for each node, parents first: import its model, parent it, then
put it at its converted transform".

This module holds the DCC-independent half — finding the models, ordering the nodes, and
converting a canonical transform into a scene's axis and unit conventions — so each
integration only has to talk to its own API.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple

if TYPE_CHECKING:  # the annotation below names Model; the body imports it for real
    from kur1ous.model import Model

from kur1ous.layout import Layout, LayoutNode

__all__ = [
    "canonical_matrix_to_scene",
    "canonical_to_scene_point",
    "capture_layout",
    "load_layout_models",
    "plan_look_for_layout",
    "order_layout_nodes",
    "resolve_layout_cameras",
    "resolve_layout_models",
    "sole_rig",
    "scene_matrix_to_canonical",
    "transpose_4x4",
]


def transpose_4x4(matrix: Sequence[float]) -> List[float]:
    """Transpose a flat row-major 4x4 matrix between row- and column-vector forms."""
    return [matrix[column * 4 + row] for row in range(4) for column in range(4)]


def resolve_layout_cameras(
    layout: Layout,
    directory: Optional[str] = None,
    rig=None,
):
    """Load the ``.krscam`` rig a layout's camera references point into.

    A node names a *camera*, not a file, and cameras travel in a rig. ``rig`` — a path, a
    ``CameraRig``, or a name -> ``Camera`` mapping — wins; otherwise the single ``.krscam`` in
    ``directory`` (normally the layout's own folder) is used, because a layout that names a
    camera has to mean some rig. Returns ``(cameras, missing)`` so a caller can report every
    reference nothing could answer rather than failing on the first.
    """
    wanted: List[str] = []
    for node in layout.nodes:
        if node.camera and node.camera not in wanted:
            wanted.append(node.camera)
    if not wanted:
        return {}, []

    from kur1ous.camera import CameraRig

    if rig is None:
        rig = sole_rig(directory)
    if isinstance(rig, str):
        rig = CameraRig.load(rig)
    if isinstance(rig, CameraRig):
        available = {camera.name: camera for camera in rig.cameras}
    elif isinstance(rig, dict):
        available = dict(rig)
    else:
        available = {}

    found = {name: available[name] for name in wanted if name in available}
    missing = [name for name in wanted if name not in available]
    return found, missing


def sole_rig(directory: Optional[str]):
    """The only ``.krscam`` in ``directory``, or ``None`` — a layout's rig sits beside it."""
    if not directory or not os.path.isdir(directory):
        return None
    rigs = sorted(name for name in os.listdir(directory) if name.lower().endswith(".krscam"))
    return os.path.join(directory, rigs[0]) if len(rigs) == 1 else None


def resolve_layout_models(
    layout: Layout,
    directory: Optional[str] = None,
    models: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], List[str]]:
    """Locate the ``.krsm`` for every model a layout references.

    ``models`` (model name -> path) wins; otherwise ``<name>.krsm`` is looked for in
    ``directory`` (normally the layout's own folder). Returns ``(found, missing)`` so a
    caller can report every absent model at once instead of failing on the first.
    """
    wanted: List[str] = []
    for node in layout.nodes:
        if node.model and node.model not in wanted:
            wanted.append(node.model)

    found: Dict[str, str] = {}
    missing: List[str] = []
    for name in wanted:
        candidate = None
        if models and name in models:
            candidate = models[name]
        elif directory:
            path = os.path.join(directory, f"{name}.krsm")
            if os.path.exists(path):
                candidate = path
        if candidate:
            found[name] = candidate
        else:
            missing.append(name)
    return found, missing


def order_layout_nodes(layout: Layout) -> List[LayoutNode]:
    """Return the nodes parents-first, keeping file order within a level.

    A node whose parent is not in the layout is treated as a root, and a cycle stops
    rather than recursing forever, so a hand-edited layout can never hang an import.
    """
    by_name = {node.name: node for node in layout.nodes}
    ordered: List[LayoutNode] = []
    placed: set = set()

    def visit(node: LayoutNode, trail: set) -> None:
        if node.name in placed or node.name in trail:
            return
        trail.add(node.name)
        parent = by_name.get(node.parent) if node.parent else None
        if parent is not None:
            visit(parent, trail)
        if node.name not in placed:
            placed.add(node.name)
            ordered.append(node)

    for node in layout.nodes:
        visit(node, set())
    return ordered


def canonical_to_scene_point(x: float, y: float, z: float, scene_up: str = "Y"):
    """A canonical (Y-up, metres) point in a scene's axes."""
    if scene_up == "Y":
        return (x, y, z)
    return (x, -z, y)


def _axis_basis(scene_up: str):
    """The canonical basis in scene axes: the columns of the change of basis ``C``."""
    if scene_up == "Y":
        return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    # canonical (x, y, z) -> scene (x, -z, y)
    return (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)


def canonical_matrix_to_scene(
    matrix: Sequence[float],
    scene_up: str = "Y",
    metres_per_unit: float = 1.0,
    row_vector: bool = False,
) -> List[float]:
    """Convert a canonical 4x4 transform into a scene's conventions.

    The layout's matrices are row-major with translation in the fourth *column* (the
    column-vector convention ``kur1ous.layout.IDENTITY`` documents).

    Importers convert the *vertices* into the scene's axes, so a transform has to be
    conjugated with the same change of basis: ``C · T · C⁻¹``, with ``C`` mapping canonical
    axes to scene axes. Only the translation is also divided by ``metres_per_unit`` — a
    rotation or a scale is dimensionless and means the same thing in any unit. For a Y-up
    scene ``C`` is the identity, which is why Maya and Houdini need no adjustment.

    ``row_vector=True`` returns the transpose, which is what Maya, 3ds Max and Houdini
    expect (translation in the fourth row).
    """
    c0, c1, c2 = _axis_basis(scene_up)

    def apply_c(vector):
        """``C @ vector`` (``C``'s columns are ``c0``, ``c1``, ``c2``)."""
        return (
            c0[0] * vector[0] + c1[0] * vector[1] + c2[0] * vector[2],
            c0[1] * vector[0] + c1[1] * vector[1] + c2[1] * vector[2],
            c0[2] * vector[0] + c1[2] * vector[1] + c2[2] * vector[2],
        )

    canonical_columns = [
        (matrix[0], matrix[4], matrix[8]),
        (matrix[1], matrix[5], matrix[9]),
        (matrix[2], matrix[6], matrix[10]),
    ]
    # Columns of C⁻¹ are C's rows, and C⁻¹·e_j is C's j-th row.
    inverse_rows = [
        (c0[0], c1[0], c2[0]),
        (c0[1], c1[1], c2[1]),
        (c0[2], c1[2], c2[2]),
    ]

    scene_columns = []
    for row in inverse_rows:
        rotated = tuple(
            sum(canonical_columns[k][axis] * row[k] for k in range(3)) for axis in range(3)
        )
        scene_columns.append(apply_c(rotated))

    scale = 1.0 / metres_per_unit if metres_per_unit else 1.0
    translation = apply_c((matrix[3] * scale, matrix[7] * scale, matrix[11] * scale))

    rows = [[0.0, 0.0, 0.0, 0.0] for _ in range(4)]
    for axis, column in enumerate(scene_columns):
        rows[0][axis], rows[1][axis], rows[2][axis] = column
    rows[0][3], rows[1][3], rows[2][3] = translation
    rows[3][3] = 1.0

    flat = [value for row in rows for value in row]
    if not row_vector:
        return flat
    return transpose_4x4(flat)


def scene_matrix_to_canonical(
    matrix: Sequence[float],
    scene_up: str = "Y",
    metres_per_unit: float = 1.0,
    row_vector: bool = False,
) -> List[float]:
    """Turn a scene transform back into canonical Y-up metres.

    The exact inverse of :func:`canonical_matrix_to_scene`: the linear part is conjugated
    with the same change of basis (``C⁻¹·R·C``), the translation is mapped back and
    multiplied by ``metres_per_unit``, and ``row_vector=True`` says the *input* is in the
    convention Maya, 3ds Max and Houdini store (translation in the fourth row). The result
    is always canonical, which is column-vector — the flag describes where the matrix came
    from, not where it is going.
    """
    if row_vector:
        matrix = transpose_4x4(matrix)

    c0, c1, c2 = _axis_basis(scene_up)

    def apply_c_inverse(vector):
        """``C⁻¹ @ vector`` with ``C⁻¹ = Cᵀ`` (``C`` is a signed permutation)."""
        return (
            c0[0] * vector[0] + c0[1] * vector[1] + c0[2] * vector[2],
            c1[0] * vector[0] + c1[1] * vector[1] + c1[2] * vector[2],
            c2[0] * vector[0] + c2[1] * vector[1] + c2[2] * vector[2],
        )

    scene_columns = [
        (matrix[0], matrix[4], matrix[8]),
        (matrix[1], matrix[5], matrix[9]),
        (matrix[2], matrix[6], matrix[10]),
    ]

    canonical_columns = []
    for basis in (c0, c1, c2):
        # Column j of `C⁻¹·R·C` is `C⁻¹·R·(C·e_j)`, and `C·e_j` is column j of `C` — the
        # basis vectors above *are* those columns, not their rows. (In a Y-up scene `C` is
        # the identity, so the two are indistinguishable there.)
        rotated = tuple(
            sum(scene_columns[k][component] * basis[k] for k in range(3))
            for component in range(3)
        )
        canonical_columns.append(apply_c_inverse(rotated))

    # Scene units back to canonical metres (the forward conversion divided).
    unit = metres_per_unit if metres_per_unit else 1.0
    translation = apply_c_inverse(
        (matrix[3] * unit, matrix[7] * unit, matrix[11] * unit)
    )

    rows = [[0.0, 0.0, 0.0, 0.0] for _ in range(4)]
    for axis, column in enumerate(canonical_columns):
        rows[0][axis], rows[1][axis], rows[2][axis] = column
    rows[0][3], rows[1][3], rows[2][3] = translation
    rows[3][3] = 1.0

    # Always canonical (column-vector) out, whatever convention came in.
    return [value for row in rows for value in row]


def load_layout_models(
    layout: Layout,
    directory: Optional[str] = None,
    models: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, "Model"], List[str]]:
    """Load every ``.krsm`` a layout references, as ``{model name: Model}``.

    ``kur1ous.assigner.plan_for_layout`` plans against loaded models, so this is what
    turns a ``.krsly`` on disk into something a DCC session can plan with. Returns
    ``(models_by_name, missing)``; a node with no model is not represented here, because
    the planner already reports those as unresolved on its own.
    """
    from kur1ous.model import Model

    found, missing = resolve_layout_models(layout, directory, models)
    return {name: Model.load(path) for name, path in found.items()}, missing


def plan_look_for_layout(look, layout, models=None, policy=None):
    """Plan one look across a whole ``.krsly``, without importing it into a scene.

    Needs no host at all — only the layout and the ``.krsm`` files it points at — so it
    lives here and every DCC integration delegates to it. ``layout`` may be a path or an
    already-loaded ``Layout``; ``models`` maps a model name to a ``.krsm`` path and
    overrides looking beside the layout. Each placement that references a model becomes its
    own target, keyed by **node name**, so the same model placed twice is planned twice —
    which is what lets one look fan across a set. Apply the result with ``import_layout``
    followed by ``import_look``.
    """
    from kur1ous.assigner import plan_for_layout

    from ._look import DEFAULT_POLICY

    policy = DEFAULT_POLICY if policy is None else policy
    if isinstance(layout, str):
        directory = os.path.dirname(os.path.abspath(layout))
        layout = Layout.load(layout)
    else:
        directory = None
    models_by_name, missing = load_layout_models(layout, directory, models)
    if missing:
        raise ValueError("layout refers to models that were not found: " + ", ".join(missing))
    return plan_for_layout(look, layout, models_by_name, policy)


def _unique_names(names: Sequence[str]) -> List[str]:
    """Make names unique, keeping the first occurrence as-is and numbering the rest."""
    counts: Dict[str, int] = {}
    out: List[str] = []
    for name in names:
        if name not in counts:
            counts[name] = 1
            out.append(name)
        else:
            counts[name] += 1
            out.append(f"{name}_{counts[name]}")
    return out


def _matmul_4x4(left: Sequence[float], right: Sequence[float]) -> List[float]:
    """``left @ right`` for two flat, row-major 4x4 matrices."""
    out = [0.0] * 16
    for row in range(4):
        for column in range(4):
            out[row * 4 + column] = sum(
                left[row * 4 + k] * right[k * 4 + column] for k in range(4)
            )
    return out


def _invert_4x4(matrix: Sequence[float]) -> List[float]:
    """Invert a flat, row-major 4x4 by Gauss-Jordan with partial pivoting.

    Written out rather than taken from a DCC: the capture path needs a parent's inverse
    world matrix, and doing it here keeps that arithmetic in one tested place.
    """
    work = [[matrix[row * 4 + column] for column in range(4)] for row in range(4)]
    inverse = [[1.0 if row == column else 0.0 for column in range(4)] for row in range(4)]

    for column in range(4):
        pivot = max(range(column, 4), key=lambda row: abs(work[row][column]))
        if abs(work[pivot][column]) < 1e-12:
            raise ValueError("matrix is singular and cannot be inverted")
        if pivot != column:
            work[column], work[pivot] = work[pivot], work[column]
            inverse[column], inverse[pivot] = inverse[pivot], inverse[column]

        divisor = work[column][column]
        for k in range(4):
            work[column][k] /= divisor
            inverse[column][k] /= divisor

        for row in range(4):
            if row == column:
                continue
            factor = work[row][column]
            if factor == 0.0:
                continue
            for k in range(4):
                work[row][k] -= factor * work[column][k]
                inverse[row][k] -= factor * inverse[column][k]

    return [value for row in inverse for value in row]


def capture_layout(
    name: str,
    entries: Sequence[Tuple[str, Optional[str], Optional[str], Sequence[float]]],
    scene_up: str = "Y",
    metres_per_unit: float = 1.0,
    row_vector: bool = False,
) -> Layout:
    """Build a :class:`Layout` from what a DCC knows about the objects it exported.

    ``entries`` is ``(node name, model, parent source name, world matrix)`` per exported
    object, in the DCC's own names and convention — a world matrix is the one thing every
    integration already computes for its own export.

    A node whose parent is **also in the set** gets its transform computed as
    ``parent⁻¹ · child``, so the layout composes the parent chain on import. A node whose
    parent is not in the set becomes a root and keeps its world transform, so applying the
    layout on its own reproduces the placement.
    """
    sources = [entry[0] or f"node_{index + 1}" for index, entry in enumerate(entries)]
    unique = _unique_names(sources)
    # A parent reference is a *name*, so it can only mean the first object with that name —
    # keeping the first also stops a de-duplicated node becoming its own parent.
    by_source: Dict[str, str] = {}
    for source, unique_name in zip(sources, unique):
        by_source.setdefault(source, unique_name)

    worlds: Dict[str, List[float]] = {}
    for unique_name, entry in zip(unique, entries):
        worlds[unique_name] = scene_matrix_to_canonical(
            entry[3], scene_up, metres_per_unit, row_vector
        )

    nodes: List[LayoutNode] = []
    for unique_name, entry in zip(unique, entries):
        _source, model, parent, _world = entry
        parent_name = by_source.get(parent) if parent else None
        world = worlds[unique_name]
        if parent_name and parent_name != unique_name:
            transform = _matmul_4x4(_invert_4x4(worlds[parent_name]), world)
        else:
            parent_name = None
            transform = world
        nodes.append(
            LayoutNode(name=unique_name, model=model, parent=parent_name, transform=transform)
        )
    return Layout(name=name, nodes=nodes)
