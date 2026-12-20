# .krsf — FX cache (`0x0B`)

Status: v1. A cache is a **manifest**: each frame names a `.krsgeo` payload by content address and records its
uncompressed size, so repetition across frames is stored once.

## Payload

```json
{
  "name": "hero_cache",
  "frames": [
    { "time": 0.0, "geometry": [ ...32 bytes... ], "size": 143 },
    { "time": 0.0416667, "geometry": [ ...same 32 bytes... ], "size": 143 }
  ]
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the cache's name |
| `frames` | array | samples, strictly increasing in time |
| `frames[].time` | f32 | canonical seconds |
| `frames[].geometry` | 32 bytes | content address of a `.krsgeo` payload |
| `frames[].size` | u64 | that payload's uncompressed byte cost |

## Container and address

One record, kind `0x0B`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_cache.krsf`.

## Rules

- **Times are canonical seconds and must strictly increase**, and each must be finite: a cache is a
  sequence over time, and two entries at one instant are not one. An empty cache is refused.
- **No payload bytes in the manifest.** A frame costs an address and two numbers; the blobs live in a
  store keyed by address, or travel in the **bundled form**.
- **Compression belongs to the store**: the address is the SHA-256 of the *uncompressed* form, so a
  store may compress a blob as long as it decompresses before hashing.
- **The bundled form** is one container: the manifest record, then each distinct payload once in
  first-appearance order (`0x0F` geometry records). `Cache::unpack` proves the kinds, the addresses
  and each frame's declared size before handing anything back.
- **Point clouds are not this member**: they are a different payload (`0x0C`, the `.krspt` member).

## Tests

The crate's own tests (ordering, dedupe maths, bundle round trip) plus the Python suite `tests/test_cache.py`; `tests/dcc/cache_capture.py` runs in the hosts.
