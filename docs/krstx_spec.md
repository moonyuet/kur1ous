# `.krstx` — KTX2 texture payloads

A `.krsmt`'s texture references are content addresses — the SHA-256 of a texture file's bytes, which
is what `TextureStore` already computes for a file on disk. A `.krstx` member carries those bytes in
a record of kind `Texture` (`0x12`), so the payload's address **is** the reference a material
already holds, and it can travel inside a bundle beside the `.krsmt` payloads that name it.

## Payload

The record payload is the **KTX2 file's bytes**, not JSON. It must begin with the 12-byte KTX2
identifier and contain the full 80-byte header:

```
AB 4B 54 58 20 32 30 BB 0D 0A 1A 0A     # «KTX 20»\r\n\x1A\n
```

The bytes are carried verbatim: nothing is transcoded or re-encoded, so what the host reads is
byte-for-byte the file the address names. The KTX2 header is validated again on decode.

- Address: **SHA-256 of the file bytes** — the same value a `.krsmt` `textures` entry holds, so a
  material and its texture payload share one address.
- A `.krstx` member file is one record of kind `0x12`.

## Embedding in bundles

A combo (`.krsc`) may embed texture payloads **after** the materials. Record order is manifest,
model, geometry, look, light, materials (look binding order), then textures; the manifest lists
them in `textures` (omitted when empty, so a combo without textures keeps its exact bytes and
address). `unpack` verifies each texture payload against the manifest's address before returning
it; a missing, unreferenced or mismatched texture payload is refused like any other part.

## Python API

- `kur1ous.texture.Texture` — `data`, `from_file(path)`, `encode()` / `decode()` / `save()` /
  `load()`, and `address` (SHA-256 of the bytes).
- `Combo.bundle(name, model, look=..., light=..., geometry=..., materials=..., textures=[...])`
  takes the raw KTX2 payloads and embeds them; `Combo.unpack` returns
  `(combo, model, look, light, geometry, materials, textures)`.

## Tests

- Fixture: `tests/fixtures/hero_texture.krstx` (a minimal KTX2 header).
- Crate: `kur1ous-texture` (round trip, non-KTX2 and short-header refusal, wrong kind, tampered
  payload).
- Python: `tests/test_texture.py` (the member, and embedding beside a `.krsmt` in a `.krsc` bundle).
