# .krsc — combo bundle (`0x05`)

Status: v1. A combo names a model and, optionally, its geometry, the look and light that finish it, and the
materials its look binds — each by content address.

## Payload

```json
{
  "name": "hero",
  "model": [ ...32 bytes... ],
  "geometry": [ ...32 bytes... ],
  "look": [ ...32 bytes... ],
  "light": [ ...32 bytes... ],
  "materials": [ [ ...32 bytes... ], [ ...32 bytes... ] ]
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the bundle's name |
| `model` | 32 bytes | the `.krsm` payload's address (required) |
| `geometry` | 32 bytes, optional | a `.krsgeo` payload carried by the bundle |
| `look` / `light` | 32 bytes, optional | the `.krsz` / `.krsx` payloads |
| `materials` | array of 32 bytes | `.krsmt` payloads in the look's binding order |
| `layout` | 32 bytes, optional | an embedded `.krsly` layout payload |
| `camera` | 32 bytes, optional | an embedded `.krscam` camera-rig payload |

## Container and address

One record, kind `0x05`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_bundle.krsc`.

## Rules

- **A manifest-only file is valid**: it points at parts living in a store, which is the common case.
- **A bundle is the manifest record followed by its parts in the manifest's order.** The order is part
  of the format, and `unpack` checks the kinds against it and then each payload's hash.
- **Geometry and materials can be embedded.** The geometry record is kind `0x0F`; materials travel in
  the look's **binding order**. Their addresses are the hashes of the encoded payloads in the bundle,
  which for geometry is the model's canonical address only when that payload is binary.
- **A reference of all zeroes names nothing** and is refused (`model` is required).
- The optional parts are `geometry`, `look`, `light`, `materials`, `layout` and `camera`; a missing part is reported by
  name rather than as a generic order mismatch.

## Tests

The crate's own tests (manifest, bundle round trip, missing/unreferenced/address mismatch) plus the Python suite `tests/test_combo.py`; `tests/dcc/combo_bundle.py` runs in the hosts.
