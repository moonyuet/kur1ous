# `.krsref` — Reference Layers

Extension: `.krsref`
Kind code: `0x13`
Status: v0.1

## Purpose

A reference layer mounts **external** kur1ous files instead of copying their payloads into a
bundle. It is the USD **referencing** idea for the `.krs*` family: assets and scenes point at other
`.krs*` files, relative paths resolve beside the layer that names them, a reference to another
`.krsref` nests, and editing a referenced file is visible on the next resolve without re-exporting
the parent.

A reference also has two kur1ous additions: it can stay **live** (path only) or **pin** the target
file's bytes with SHA-256, and it can be marked as an **unloaded payload** (`load: false`) so a
scene can keep an optional part in its graph without opening it. Reference names form
slash-separated namespace paths, standing in for USD prim paths.

Overrides, variants and expression evaluation are deliberately not part of this version; a
reference layer points at whole files.

## Logical model

| Field | Type | Notes |
|---|---|---|
| `name` | string | the layer's display name |
| `references` | list | ordered reference entries; order is authored order |

Each reference:

| Field | Type | Notes |
|---|---|---|
| `name` | string | non-empty, unique in the layer, no `/`; a namespace segment |
| `path` | string | target `.krs*` path, relative to this `.krsref` (or absolute) |
| `hash` | 32 bytes, optional | SHA-256 of the target **file bytes**; absent means live |
| `size` | u64, optional | target file size, only meaningful with `hash` |
| `load` | bool | default `true`; `false` is an unloaded payload |

`hash` is a pin, not the target's content address: the target is still found by path. A moved file
is therefore a missing reference; update the path or re-create the reference. This is different
from `.krsvol`, where the content hash is the identity.

## Payload encoding

v0.1 serializes the logical model as JSON inside the shared container payload. Optional fields are
omitted when they hold their defaults (a live reference has no `hash`/`size`, and `load: true` is
omitted).

```json
{
  "name": "hero_scene",
  "references": [
    { "name": "model", "path": "hero.krsm",
      "hash": [69,235,103,253,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0],
      "size": 268 },
    { "name": "look", "path": "hero_day.krsz" },
    { "name": "rig", "path": "hero_rig.krsr", "load": false }
  ]
}
```

Encoding refuses:

- an empty reference name;
- a reference name containing `/`, which would blur the namespace path;
- duplicate reference names;
- an empty path;
- an all-zero hash;
- a size without a hash.

## Resolution

`kur1ous.reference.resolve(path, recursive=True)` resolves a `.krsref` file and, with
`recursive=True`, each loaded reference to another `.krsref` under a parent/child namespace:

| status | meaning |
|---|---|
| `ok` | the target exists, is a valid `.krs*` container, and matches any pin |
| `unloaded` | `load` is false; the target was not opened (so `kind` is absent) |
| `missing` | no file exists at the resolved path |
| `changed` | the target is a valid container but its hash (or recorded size) no longer matches |
| `invalid` | the target exists but is not a valid `.krs*` container (or a nested `.krsref` cannot be decoded) |
| `cycle` | the target is already being resolved in this reference chain |

A resolution reports its slash-separated `namespace`, the recorded `path`, the resolved absolute
path, the target's canonical extension as `kind` when it was opened, and the original `Reference`.
A `load: false` reference is still reported, including its computed path, but its `kind` is
`None`. A cycle is reported rather than followed, and the repeated target is not descended into.

Relative paths are relative to the **containing** `.krsref`, so a nested reference's target is
resolved beside the nested file, not beside the root. A direct reference back to the root file is a
cycle from the root context.

## Rust API

- `kur1ous_reference::{Reference, ReferenceSet, EncodeError, VERSION}`
- `ReferenceSet::encode() -> Vec<u8>`, `ReferenceSet::decode(&[u8]) -> Result<ReferenceSet, _>`
- `Reference::new(name, path)`, `.with_pin(hash, size)`, `.with_load(load)`, `.pinned()`
- `ReferenceSet::names()`, `ReferenceSet::reference(name)`

The member implements `Member` for `RecordKind::Reference` (kind code `0x13`), so one container
record holds the canonical JSON payload.

## Python API

- `kur1ous.reference.Reference`: `name`, `path`, optional `hash` bytes, optional `size`, `load`;
  `Reference.from_file(name, path, recorded=..., pin=True)` hashes and sizes a file now, or
  creates a live reference with `pin=False`.
- `ReferenceSet`: `MemberFile` methods plus `names()`, `reference(name)`, and
  `resolve(base_directory=..., recursive=True, source_path=...)`.
- `ReferenceResolution`: `namespace`, `path`, `absolute`, `status`, `kind`, `reference`,
  `pinned`, and `.load()` for an `ok` resolution.
- `kur1ous.reference.load_member(path)`: load a typed member by its first record kind, so an
  `ok` reference can be opened without mapping its extension to a class first.
- `kur1ous.reference.resolve(path, recursive=True)`: load a `.krsref` from disk and resolve it.

## Fixture

`tests/fixtures/hero_scene.krsref` mounts fixtures beside it: pinned `model` and `look`, a live
`light`, and an unloaded `rig`. `tests/test_reference.py` covers the round trip, fixture
resolution, live-vs-pinned updates, namespaces, payload unload, invalid/missing targets, and a
two-file cycle.

## Related

- `docs/krsvol_spec.md` — volume references, where the content hash is the identity
- `docs/krsc_spec.md` — combo bundles, which embed their parts instead of referencing files
- `docs/krs_spec.md` — container, kind codes and shared conventions
