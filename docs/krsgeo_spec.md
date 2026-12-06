# KRSGEO - Geometry Sidecar

The `.krsgeo` sidecar stores positions in canonical Y-up meters, polygon
vertex indices, and optionally one `(u, v)` pair per polygon corner. Corner
UVs follow the flattened polygon index order, so corners sharing a position
can have different UVs across seams. Only one UV set is stored.

ASCII geometry is JSON with `up_axis`, `units`, `verts`, `polys`, an optional
`corner_uvs` array of `[u, v]` pairs, and an optional `face_slots` array holding one
material-slot index per polygon. Geometry without UVs or without a face mapping omits
those fields; older JSON sidecars remain readable.

Binary geometry starts with `KRSG`, version byte `1`, then a flags byte. Sections are
**append-only and announced by a flag bit**, in this order:

| bit | section |
|---:|---|
| 0 | corner UVs: one little-endian `f32` U/V pair per polygon index |
| 1 | per-face material slots: one `u16` slot index per polygon |
| 2 | skin weights: the influence count, joints **by name**, one `u16` index and one `f32` weight per influence per vertex |
| 3 | named per-vertex attributes (below) |

Files with a zero flags byte retain the old binary layout. A reader refuses a file whose
flags carry a bit it does not know (`BadFlags`) rather than reading past a section it
cannot skip, which is why the decoder's mask widened from `!0b11` to `!0b111` when
weights landed and to `!0b1111` when attributes did.

**Per-vertex attributes** are self-describing, so a new attribute needs no new flag bit:
after the count (`u32`), each attribute is a string name, a `u32` width, and
`width * vertex_count` `f32` values in vertex order. `velocity` (width 3) and `seed`
(width 1) are what the cache flow writes; the format does not close the list. Names must
be unique and non-empty, and the data must cover every vertex exactly, or the encoder
refuses with the two numbers.

Python callers may pass a flat `f32` corner UV buffer and a flat `i32` face-slot buffer
as optional arguments of `encode_geometry`; an all-zero face-slot buffer is dropped, so
"every face uses slot 0" hashes like no mapping at all. Per-vertex attributes are the
optional `attributes` argument: `[(name, [floats])]`, where the width is inferred from
the buffer and the vertex count and a buffer that does not divide evenly is refused.
`decode_geometry_uv` returns positions, polygon offsets, indices, and optional flat
corner UVs; `decode_geometry` still returns three values and `decode_geometry_full`
adds the face slots as a fifth. `decode_geometry_attributes` returns
`[(name, width, data)]`, empty for a geometry written before the section existed.

## Content address

The `geometry.hash` a `.krsm` stores is the SHA-256 of the geometry's
**canonical form — the binary encoding** — not of whichever payload was written.
A geometry written as ASCII and the same geometry written as binary therefore
share one address, so dedupe and any cache keyed on `geometry_hash` survive a
change of the `encoding` setting. For a binary payload the address is also the
blob's own SHA-256; for an ASCII payload it deliberately is not, because the
address describes the geometry rather than the file. `geometry.size` remains the
size of the file that was actually written.