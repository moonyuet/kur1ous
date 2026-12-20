# .krsb — blend shapes (`0x0E`)

Status: v1. A blend set is per-vertex offsets over a declared vertex count: a shape is a name and a flat
`3 x vertex_count` array of canonical metre offsets.

## Payload

```json
{
  "name": "hero_blend",
  "vertex_count": 8,
  "shapes": [ { "name": "jaw_open", "offsets": [0.0, 0.0, 0.1, 0.0, 0.0, 0.1, "..."] } ]
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the set's name |
| `vertex_count` | u32 | the vertex count every shape must cover |
| `shapes` | array | named shapes |
| `shapes[].name` | string | the shape's identity |
| `shapes[].offsets` | floats | exactly `3 * vertex_count` metre deltas |

## Container and address

One record, kind `0x0E`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_blend.krsb`.

## Rules

- **`offsets` must cover exactly `vertex_count` vertices** (`3 * vertex_count` floats). A mismatch
  is refused on encode with both numbers in the error, so a shape cannot silently deform a mesh it
  was not authored for.
- **Names identify shapes**; a set with no shapes or no vertices, or a shape with a blank name, is
  refused. Non-finite offsets are refused on encode as well.
- Offsets are **deltas**, not absolute positions, and are applied to a mesh's vertices in order.

## Tests

The crate's own tests (round trip, vertex-count refusal, empty/unnamed refusal, non-finite offsets) plus the Python suite `tests/test_blend.py`; no host apply yet — the format and Python API are verified.
