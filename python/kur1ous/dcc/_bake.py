"""Matrix and quaternion arithmetic for the hosts that capture animation by baking.

Two hosts work this way now: Houdini, whose joints are a SOP's cooked points, and 3ds Max, whose
`read_skeleton` already converts scene units and composes a parent. Both step frames and read a
canonical transform, then need it as the channels a clip carries - translation, a **quaternion** and
scale, because a quaternion is what USD uses and what the skinning arc taught us to prefer over an
euler plus an order.

These live in their own module rather than beside `quaternion_matrix` in `_plugin.py`, which is a
class body: an edit that anchors on a function name there matches the *indented* method, and that is
how a helper move put two hosts out of action in one step.

Houdini still carries private copies of `column_length` and `quaternion_from_matrix` from before
this module existed. Folding them in is a one-line import once the anchors can be verified, and it
is written down here rather than left for someone to discover as a duplication.
"""

from __future__ import annotations


def quaternion_matrix(quaternion):
    """A canonical row-major 4x4 from `(w, x, y, z)`, translation in the fourth column."""
    w, x, y, z = quaternion
    return [
        1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y), 0.0,
        2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x), 0.0,
        2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def column_length(values):
    """The magnitude of a three-vector, which is a matrix column's scale."""
    return sum(float(value) * float(value) for value in values) ** 0.5


def quaternion_from_matrix(flat, scale):
    """A canonical row-major matrix's rotation as `(w, x, y, z)`.

    The columns are unit-scaled first, so a scaled joint does not read as a rotation. A host that
    stores a matrix rather than a quaternion needs this, and a clip's vocabulary is quaternions -
    which is why nothing writes an euler angle into a track.
    """
    columns = [
        [float(flat[column]) / (scale[0] or 1.0) for column in (0, 4, 8)],
        [float(flat[column]) / (scale[1] or 1.0) for column in (1, 5, 9)],
        [float(flat[column]) / (scale[2] or 1.0) for column in (2, 6, 10)],
    ]
    m00, m10, m20 = columns[0]
    m01, m11, m21 = columns[1]
    m02, m12, m22 = columns[2]
    trace = m00 + m11 + m22
    if trace > 0.0:
        root = (trace + 1.0) ** 0.5 * 2.0
        return (0.25 * root, (m21 - m12) / root, (m02 - m20) / root, (m10 - m01) / root)
    if m00 > m11 and m00 > m22:
        root = (1.0 + m00 - m11 - m22) ** 0.5 * 2.0
        return ((m21 - m12) / root, 0.25 * root, (m01 + m10) / root, (m02 + m20) / root)
    if m11 > m22:
        root = (1.0 + m11 - m00 - m22) ** 0.5 * 2.0
        return ((m02 - m20) / root, (m01 + m10) / root, 0.25 * root, (m12 + m21) / root)
    root = (1.0 + m22 - m00 - m11) ** 0.5 * 2.0
    return ((m10 - m01) / root, (m02 + m20) / root, (m12 + m21) / root, 0.25 * root)


def channels_for(target, flat):
    """A canonical transform as `((channel, value), ...)` for one target.

    The vocabulary the format settled on: `translations.x|y|z`, `rotations.qw|qx|qy|qz` and
    `scales.x|y|z`, with the translation in the matrix's fourth column.
    """
    translation = (float(flat[3]), float(flat[7]), float(flat[11]))
    scale = (
        column_length((flat[0], flat[4], flat[8])),
        column_length((flat[1], flat[5], flat[9])),
        column_length((flat[2], flat[6], flat[10])),
    )
    quaternion = quaternion_from_matrix(flat, scale)
    return (
        ("translations.x", translation[0]), ("translations.y", translation[1]),
        ("translations.z", translation[2]),
        ("rotations.qw", quaternion[0]), ("rotations.qx", quaternion[1]),
        ("rotations.qy", quaternion[2]), ("rotations.qz", quaternion[3]),
        ("scales.x", scale[0]), ("scales.y", scale[1]), ("scales.z", scale[2]),
    )
