# KRSGEO - Geometry Sidecar

The `.krsgeo` sidecar stores positions in canonical Y-up meters, polygon
vertex indices, and optionally one `(u, v)` pair per polygon corner. Corner
UVs follow the flattened polygon index order, so corners sharing a position
can have different UVs across seams. Only one UV set is stored.

ASCII geometry is JSON with `up_axis`, `units`, `verts`, `polys`, an optional
`corner_uvs` array of `[u, v]` pairs, and an optional `face_slots` array holding one
material-slot index per polygon. Geometry without UVs or without a face mapping omits
those fields; older JSON sidecars remain readable.

Binary geometry starts with `KRSG`, version byte `1`, then a flags byte. Bit 0
indicates corner UVs and bit 1 indicates face slots; other bits are reserved. The
existing metadata, position, polygon offset, and index sections are unchanged. If bit
0 is set, exactly one little-endian `f32` U and V pair per polygon index follows the
index section; if bit 1 is set, one little-endian `u16` material-slot index per polygon
follows *that*. Files with a zero flags byte retain the old binary layout, and because
the face-slot section comes last, a reader that predates it sees the flags it knows and
ignores the trailing bytes.

Python callers may pass a flat `f32` corner UV buffer and a flat `i32` face-slot buffer
as the optional final arguments of `encode_geometry`; an all-zero face-slot buffer is
dropped, so "every face uses slot 0" hashes like no mapping at all.
`decode_geometry_uv` returns positions, polygon offsets, indices, and optional flat
corner UVs; `decode_geometry` still returns three values and `decode_geometry_full`
adds the face slots as a fifth.

## Content address

The `geometry.hash` a `.krsm` stores is the SHA-256 of the geometry's
**canonical form — the binary encoding** — not of whichever payload was written.
A geometry written as ASCII and the same geometry written as binary therefore
share one address, so dedupe and any cache keyed on `geometry_hash` survive a
change of the `encoding` setting. For a binary payload the address is also the
blob's own SHA-256; for an ASCII payload it deliberately is not, because the
address describes the geometry rather than the file. `geometry.size` remains the
size of the file that was actually written.