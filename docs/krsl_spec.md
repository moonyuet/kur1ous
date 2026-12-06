# .krsl — library / palette (`0x06`)

Status: v1. A library is a table of contents: named presets pointing at looks, lights and materials by content
address. It is deliberately manifest-only — it has no precedence or inheritance rules, so a
resolver, not the library, decides what a name wins with.

## Payload

```json
{
  "name": "hero_library",
  "presets": [
    { "name": "hero_day",   "kind": ".krsz",  "address": [ ...32 bytes... ] },
    { "name": "studio_soft", "kind": ".krsx", "address": [ ...32 bytes... ] },
    { "name": "skin",       "kind": ".krsmt", "address": [ ...32 bytes... ] }
  ]
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the library's name |
| `presets` | array | named references, in authored order |
| `presets[].name` | string | the preset's name, unique in the library |
| `presets[].kind` | string | a known extension: `.krsz`, `.krsx` or `.krsmt` |
| `presets[].address` | 32 bytes | the content address of the payload it names |

## Container and address

One record, kind `0x06`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_library.krsl`.

## Rules

- **Names are unique**, and validation order is names, then kinds, then addresses, so the error a
  reader sees is the first thing actually wrong.
- **Kinds are known extensions**: `KNOWN_KINDS` is `.krsz` (look), `.krsx` (light) and `.krsmt`
  (material). An unknown kind is refused rather than ignored.
- **An address of all zeroes names nothing** and is refused.
- **The bundled form** is the manifest, then each distinct preset payload once in preset order, under
  the kind its preset declares; a preset naming the same payload twice is deduped. `unpack` proves
  the kind sequence, every address and the presence of everything referenced.
- **A host palette** writes this member from a scene's resolved materials, one preset per slot, with
  payloads in `<palette stem>_materials/`.

## Tests

The crate's own tests (encode rules, bundle round trip, order and address refusals) plus the Python suite `tests/test_library.py`; `tests/dcc/library_palette.py` runs in the hosts.
