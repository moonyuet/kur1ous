"""Codec tests for ``.krsgeo`` — the ASCII (JSON) and binary encodings.

Run with::

    python tests/test_geometry_codec.py

These go through the same native entry points the DCC integrations use, so they
cover what an export/import actually does. They exist because the two encodings
used to disagree: non-finite coordinates were written as JSON ``null`` (an
undecodable blob) and degenerate topology surfaced as an opaque
``BufferError: buffer contents are insufficiently aligned for i32``.
"""

import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402

IDENTITY = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]

CODECS = ("ascii", "binary")

QUAD_VERTS = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0]
QUAD_OFFSETS = [0, 4]
QUAD_INDICES = [0, 1, 2, 3]
QUAD_UVS = [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]


def encode(
    verts,
    offsets,
    indices,
    uvs=None,
    encoding="ascii",
    matrix=None,
    face_slots=None,
    corner_normals=None,
    uv_sets=None,
):
    native = _ensure_native()
    return native.encode_geometry(
        array("f", verts),
        list(matrix or IDENTITY),
        array("i", offsets),
        array("i", indices),
        encoding,
        None if uvs is None else array("f", uvs),
        None if face_slots is None else array("i", face_slots),
        None,
        None if corner_normals is None else array("f", corner_normals),
        uv_sets,
    )


def decode_full(blob, scene_up="Y", scale=1.0):
    verts, offsets, indices, uvs, slots = _ensure_native().decode_geometry_full(
        blob, scene_up, scale
    )
    return (
        list(verts),
        list(offsets),
        list(indices),
        None if uvs is None else list(uvs),
        None if slots is None else list(slots),
    )


def decode(blob, scene_up="Y", scale=1.0):
    verts, offsets, indices, uvs = _ensure_native().decode_geometry_uv(
        blob, scene_up, scale
    )
    return (
        list(verts),
        list(offsets),
        list(indices),
        None if uvs is None else list(uvs),
    )


def f32_bits(value):
    return struct.unpack("<I", struct.pack("<f", value))[0]


def test_round_trip_in_both_codecs():
    for codec in CODECS:
        blob, digest = encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, codec)
        assert len(blob) > 0
        assert len(digest) == 32
        verts, offsets, indices, uvs = decode(blob)
        assert verts == QUAD_VERTS, f"{codec}: positions changed"
        assert offsets == [0, 4], f"{codec}: offsets changed"
        assert indices == QUAD_INDICES, f"{codec}: indices changed"
        assert uvs == QUAD_UVS, f"{codec}: corner UVs changed"


def test_codecs_decode_to_the_same_geometry_and_share_one_address():
    native = _ensure_native()
    decoded = {}
    digests = {}
    blobs = {}
    for codec in CODECS:
        blob, digest = encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, codec)
        blobs[codec] = blob
        digests[codec] = digest
        decoded[codec] = decode(blob)

    assert decoded["ascii"] == decoded["binary"], "codecs disagree on content"

    # The content address covers the canonical binary form, so it does not depend
    # on the encoding that was written...
    assert digests["ascii"] == digests["binary"], (
        "geometry address changed with the encoding: " + digests["ascii"].hex()[:16]
        + " vs " + digests["binary"].hex()[:16]
    )
    # ...and for a binary payload that is exactly the blob's own SHA-256, while an
    # ASCII payload's bytes hash to something else on purpose.
    assert native.sha256_hex(blobs["binary"]) == digests["binary"].hex()
    assert native.sha256_hex(blobs["ascii"]) != digests["ascii"].hex()


def test_ascii_preserves_awkward_floats_bit_for_bit():
    # -0.0 is excluded on purpose: baking the object matrix adds the translation
    # (+0.0) and IEEE 754 gives -0.0 + 0.0 == +0.0, so the sign of zero is
    # normalised before either codec ever sees it — asserted separately below.
    values = [0.1, 1.0 / 3.0, 1.0e-30, 3.4028235e38, 1.1754944e-38]
    verts = []
    for value in values:
        verts.extend((value, -value, value * 0.5))

    decoded = {}
    for codec in CODECS:
        blob, _ = encode(verts, [0, 3], [0, 1, 2], None, codec)
        decoded[codec] = decode(blob)[0]

    for codec, got in decoded.items():
        assert len(got) == len(verts)
        for expected, actual in zip(verts, got):
            assert f32_bits(expected) == f32_bits(actual), (
                f"{codec}: {expected!r} came back as {actual!r}"
            )
    assert decoded["ascii"] == decoded["binary"]


def test_negative_zero_is_normalised_identically_by_both_codecs():
    verts = [-0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    ascii_verts = decode(encode(verts, [0, 3], [0, 1, 2], None, "ascii")[0])[0]
    binary_verts = decode(encode(verts, [0, 3], [0, 1, 2], None, "binary")[0])[0]
    assert ascii_verts == binary_verts
    assert f32_bits(ascii_verts[0]) == f32_bits(0.0), "expected -0.0 + 0.0 == +0.0"


def test_non_finite_coordinates_rejected_by_both_codecs():
    for bad in (float("nan"), float("inf"), float("-inf")):
        verts = QUAD_VERTS + [bad, 0.0, 0.0]
        for codec in CODECS:
            try:
                encode(verts, [0, 4], QUAD_INDICES, None, codec)
            except ValueError as exc:
                message = str(exc)
                assert "not finite" in message, message
                assert "vertex 4" in message, message
            else:
                raise AssertionError(
                    f"{codec} accepted a non-finite vertex ({bad}); ascii would "
                    "write null and produce an undecodable blob"
                )


def test_non_finite_corner_uvs_rejected():
    for codec in CODECS:
        try:
            encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, [0.0, float("inf")] * 4, codec)
        except ValueError as exc:
            assert "corner uv" in str(exc), str(exc)
        else:
            raise AssertionError(f"{codec} accepted a non-finite corner UV")


def test_degenerate_topology_is_not_a_buffer_error():
    cases = {
        "no polygons": ([0.0, 0.0, 0.0], [0], []),
        "no verts": ([], [0], []),
        "no offsets": ([0.0, 0.0, 0.0], [], []),
    }
    for label, (verts, offsets, indices) in cases.items():
        decoded = {}
        for codec in CODECS:
            try:
                blob, _ = encode(verts, offsets, indices, None, codec)
            except BufferError as exc:  # the old failure mode
                raise AssertionError(f"{label}/{codec}: opaque BufferError: {exc}") from exc
            assert len(blob) > 0, f"{label}/{codec}: empty blob"
            decoded[codec] = decode(blob)
        assert decoded["ascii"] == decoded["binary"], f"{label}: codecs disagree"


def test_corner_uv_count_must_match_the_corner_count():
    for uvs in ([0.0, 0.0, 1.0, 0.0], [0.0] * 12):
        for codec in CODECS:
            try:
                encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, uvs, codec)
            except ValueError as exc:
                assert "one U/V pair per polygon index" in str(exc), str(exc)
            else:
                raise AssertionError(f"{codec} accepted {len(uvs) // 2} UVs for 4 corners")


def test_unknown_encoding_is_reported():
    try:
        encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, "zlib")
    except ValueError as exc:
        assert "unknown geometry encoding" in str(exc), str(exc)
    else:
        raise AssertionError("an unknown encoding was accepted")


def test_wrong_buffer_types_are_reported_clearly():
    native = _ensure_native()
    for bad, expected in (([1.0, 2.0], "verts"), (bytearray(12), "verts")):
        try:
            native.encode_geometry(
                bad, IDENTITY, array("i", QUAD_OFFSETS), array("i", QUAD_INDICES), "binary", None
            )
        except TypeError as exc:
            assert expected in str(exc), str(exc)
        else:
            raise AssertionError(f"{type(bad).__name__} was accepted as a vertex buffer")


def test_matrix_is_baked_into_the_positions():
    translated = [
        1.0, 0.0, 0.0, 5.0,
        0.0, 1.0, 0.0, 2.0,
        0.0, 0.0, 1.0, 3.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    blob, _ = encode(
        [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
        [0, 3],
        [0, 1, 2],
        None,
        "binary",
        matrix=translated,
    )
    verts = decode(blob)[0]
    assert verts[0:3] == [5.0, 2.0, 3.0], verts
    assert verts[3:6] == [6.0, 2.0, 3.0], verts


def test_decode_converts_into_scene_space():
    blob, _ = encode(
        [1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0], [0, 3], [0, 1, 2], None, "binary"
    )
    # Canonical Y-up metres -> Z-up centimetres: (x, y, z) -> (x, -z, y) / 0.01
    verts = decode(blob, scene_up="Z", scale=0.01)[0]
    assert verts[0:3] == [100.0, -300.0, 200.0], verts


def test_decode_rejects_junk():
    for label, blob in (("junk", b"not geometry"), ("truncated", b"KRSG\x01\x00"), ("empty", b"")):
        try:
            decode(blob)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{label} decoded without error")


def test_face_slots_round_trip_in_both_codecs():
    """A per-face material assignment travels with the geometry."""
    verts = QUAD_VERTS + [2.0, 0.0, 0.0, 2.0, 1.0, 0.0]
    offsets = [0, 4, 8]
    indices = [0, 1, 2, 3, 1, 5, 4, 2]
    for codec in CODECS:
        blob, _ = encode(verts, offsets, indices, None, codec, face_slots=[0, 1])
        assert decode_full(blob)[4] == [0, 1], f"{codec}: face slots changed"
        # The older entry points keep their arity, so existing callers are unaffected.
        assert len(decode(blob)) == 4
        assert len(_ensure_native().decode_geometry(blob, "Y", 1.0)) == 3

    ascii_blob, ascii_digest = encode(verts, offsets, indices, None, "ascii", face_slots=[0, 1])
    binary_blob, binary_digest = encode(verts, offsets, indices, None, "binary", face_slots=[0, 1])
    assert ascii_digest == binary_digest
    assert decode_full(ascii_blob)[4] == decode_full(binary_blob)[4] == [0, 1]


def test_all_zero_face_slots_share_the_address_of_no_slots():
    """Recording "every face uses slot 0" must not fork the content address."""
    _, without = encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, "binary")
    blob, with_zeros = encode(
        QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, "binary", face_slots=[0]
    )
    assert with_zeros == without
    assert decode_full(blob)[4] is None

    # A real assignment does change the address.
    _, assigned = encode(
        QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, "binary", face_slots=[1]
    )
    assert assigned != without


def test_face_slot_count_and_range_are_validated():
    for codec in CODECS:
        try:
            encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, codec, face_slots=[0, 1])
        except ValueError as exc:
            assert "one material slot index per polygon" in str(exc), str(exc)
        else:
            raise AssertionError(f"{codec}: accepted two slot indices for one polygon")

        try:
            encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, None, codec, face_slots=[-1])
        except ValueError as exc:
            assert "out-of-range material slot" in str(exc), str(exc)
        else:
            raise AssertionError(f"{codec}: accepted a negative slot index")


def test_decode_geometry_buffers_returns_typed_memoryviews():
    native = _ensure_native()
    verts = QUAD_VERTS + [2.0, 0.0, 0.0, 2.0, 1.0, 0.0]
    offsets = [0, 4, 8]
    indices = [0, 1, 2, 3, 1, 5, 4, 2]
    uvs = QUAD_UVS + [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    blob, _ = encode(verts, offsets, indices, uvs, "binary", face_slots=[0, 1])

    mv_verts, mv_offsets, mv_indices, mv_uvs, mv_slots = native.decode_geometry_buffers(
        blob, "Y", 1.0
    )
    assert isinstance(mv_verts, memoryview) and mv_verts.format == "f"
    assert isinstance(mv_offsets, memoryview) and mv_offsets.format == "I"
    assert isinstance(mv_indices, memoryview) and mv_indices.format == "I"
    assert isinstance(mv_uvs, memoryview) and mv_uvs.format == "f"
    assert isinstance(mv_slots, memoryview) and mv_slots.format == "H"

    full = decode_full(blob, "Y", 1.0)
    assert (
        list(mv_verts),
        list(mv_offsets),
        list(mv_indices),
        list(mv_uvs),
        list(mv_slots),
    ) == full

    # Empty mesh + absent optional sections stay valid typed memoryviews / None.
    empty_blob, _ = encode([], [0], [], None, "binary")
    e_verts, e_offsets, e_indices, e_uvs, e_slots = native.decode_geometry_buffers(
        empty_blob, "Y", 1.0
    )
    assert isinstance(e_verts, memoryview) and len(e_verts) == 0
    assert list(e_offsets) == [0]
    assert isinstance(e_indices, memoryview) and len(e_indices) == 0
    assert e_uvs is None and e_slots is None


def test_corner_normals_round_trip_and_matrix_transform():
    native = _ensure_native()
    # Non-uniform scale (2x on X, 1x on Y/Z): inverse-transpose scales X normal by 0.5
    # before re-normalizing. Input normal [1, 1, 0] transforms to [0.5, 1, 0] normalized.
    non_uniform = [
        2.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    normals = [
        0.0, 0.0, 1.0,
        1.0, 1.0, 0.0,
        0.0, 0.0, 0.0,
        0.0, 1.0, 0.0,
    ]
    hashes = []
    for codec in CODECS:
        blob, address = encode(
            QUAD_VERTS,
            QUAD_OFFSETS,
            QUAD_INDICES,
            QUAD_UVS,
            codec,
            matrix=non_uniform,
            corner_normals=normals,
        )
        hashes.append(address)
        y_up = native.decode_geometry_normals(blob, "Y")
        assert y_up is not None and len(y_up) == 12
        assert abs(y_up[2] - 1.0) < 1e-6
        inv_sqrt5 = 1.0 / (5.0 ** 0.5)
        assert abs(y_up[3] - inv_sqrt5) < 1e-6 and abs(y_up[4] - 2.0 * inv_sqrt5) < 1e-6
        assert y_up[6:9] == [0.0, 0.0, 0.0]
        assert y_up[9:12] == [0.0, 1.0, 0.0]

        z_up = native.decode_geometry_normals(blob, "Z")
        assert z_up is not None
        # Canonical +Y becomes (0, 0, +1) in Z-up.
        assert z_up[9:12] == [0.0, 0.0, 1.0]
    assert hashes[0] == hashes[1], "ascii and binary corner_normals share one content address"

    plain_blob, _ = encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, "binary")
    assert native.decode_geometry_normals(plain_blob, "Y") is None

    try:
        encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, "binary", corner_normals=[0.0, 0.0, 1.0])
    except ValueError as exc:
        assert "corner normal" in str(exc).lower(), str(exc)
    else:
        raise AssertionError("accepted mismatched corner_normals count")


def test_an_empty_uv_set_list_is_the_same_as_none():
    for codec in CODECS:
        plain_blob, plain_address = encode(
            QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, codec
        )
        empty_blob, empty_address = encode(
            QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, codec, uv_sets=[]
        )
        assert bytes(plain_blob) == bytes(empty_blob), codec
        assert plain_address == empty_address, codec
        assert _ensure_native().decode_geometry_uv_sets(empty_blob) == []


def test_named_uv_sets_round_trip_and_validate():
    native = _ensure_native()
    map2 = [0.1, 0.1, 0.9, 0.1, 0.9, 0.9, 0.1, 0.9]
    lightmap = [0.2, 0.2, 0.8, 0.2, 0.8, 0.8, 0.2, 0.8]
    sets = [("map2", map2), ("lightmap", lightmap)]

    hashes = []
    for codec in CODECS:
        blob, address = encode(
            QUAD_VERTS,
            QUAD_OFFSETS,
            QUAD_INDICES,
            QUAD_UVS,
            codec,
            uv_sets=sets,
        )
        hashes.append(address)
        decoded = native.decode_geometry_uv_sets(blob)
        assert len(decoded) == 2
        assert decoded[0][0] == "map2"
        assert [round(v, 4) for v in decoded[0][1]] == map2
        assert decoded[1][0] == "lightmap"
        assert [round(v, 4) for v in decoded[1][1]] == lightmap
    assert hashes[0] == hashes[1], "ascii and binary uv_sets share one content address"

    plain_blob, _ = encode(QUAD_VERTS, QUAD_OFFSETS, QUAD_INDICES, QUAD_UVS, "binary")
    assert native.decode_geometry_uv_sets(plain_blob) == []

    try:
        encode(
            QUAD_VERTS,
            QUAD_OFFSETS,
            QUAD_INDICES,
            QUAD_UVS,
            "binary",
            uv_sets=[("map2", map2), ("map2", lightmap)],
        )
    except ValueError:
        pass
    else:
        raise AssertionError("accepted duplicate uv_set names")

    try:
        encode(
            QUAD_VERTS,
            QUAD_OFFSETS,
            QUAD_INDICES,
            QUAD_UVS,
            "binary",
            uv_sets=[("map2", [0.0, 0.0])],
        )
    except ValueError:
        pass
    else:
        raise AssertionError("accepted mismatched uv_set length")

    # Strings over 255 bytes must be refused instead of truncating the binary length byte.
    try:
        encode(
            QUAD_VERTS,
            QUAD_OFFSETS,
            QUAD_INDICES,
            QUAD_UVS,
            "binary",
            uv_sets=[("a" * 260, [0.0] * 8)],
        )
    except ValueError:
        pass
    else:
        raise AssertionError("accepted uv_set name exceeding 255 bytes")

    # Empty-mesh short-name UV set round-trips cleanly.
    native = _ensure_native()
    empty_blob, _ = native.encode_geometry(
        array("f"), IDENTITY, array("i", [0]), array("i"), "binary", uv_sets=[("uv", [])]
    )
    assert native.decode_geometry_uv_sets(empty_blob) == [("uv", [])]


if __name__ == "__main__":
    test_round_trip_in_both_codecs()
    test_codecs_decode_to_the_same_geometry_and_share_one_address()
    test_ascii_preserves_awkward_floats_bit_for_bit()
    test_negative_zero_is_normalised_identically_by_both_codecs()
    test_non_finite_coordinates_rejected_by_both_codecs()
    test_non_finite_corner_uvs_rejected()
    test_degenerate_topology_is_not_a_buffer_error()
    test_corner_uv_count_must_match_the_corner_count()
    test_face_slots_round_trip_in_both_codecs()
    test_all_zero_face_slots_share_the_address_of_no_slots()
    test_face_slot_count_and_range_are_validated()
    test_unknown_encoding_is_reported()
    test_wrong_buffer_types_are_reported_clearly()
    test_matrix_is_baked_into_the_positions()
    test_decode_converts_into_scene_space()
    test_decode_rejects_junk()
    test_decode_geometry_buffers_returns_typed_memoryviews()
    test_corner_normals_round_trip_and_matrix_transform()
    test_an_empty_uv_set_list_is_the_same_as_none()
    test_named_uv_sets_round_trip_and_validate()
    print("geometry codec tests: ok")
