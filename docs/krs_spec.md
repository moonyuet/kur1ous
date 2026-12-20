# KRS — Container, Index & Family Rules

Status: v0.1 (current). This document is the canonical home of the **family-wide** rules: the shared
container layout, the 64-byte binary index record, the record-kind and extension table, and the
conventions every member shares. Per-member payload rules live in the member specs listed at the end
and in each crate's documentation.

## Extension map

| Extension | Name | Purpose | Status |
|---|---|---|---|
| `.krs` | Plain | JSON form of any member (debug, diff, version control) | v0.1 |
| `.krsm` + `.krsgeo` | Model + Geometry | geometry, material slots, and the geometry payload it names | v0.1 |
| `.krsz` + `.krsmt` | Look + Material | texture references and material bindings, each material a content-addressed payload | v0.1 |
| `.krsx` | Light | lighting rig / HDRI / render context | stub (`VERSION 0`) |
| `.krsly` | Layout | static model placement / scene transforms | v0.1 |
| `.krscam` | Camera | cameras for a shot / the camera layer | v0.1 |
| `.krsr` | Rig | skeleton: joints with local transforms, parented by name | v0.1 |
| `.krsa` | Animation | keyed channels on named targets, canonical seconds | v0.1 |
| `.krsf` | FX cache | frames naming geometry payloads by address | v0.1 |
| `.krspt` | Point cloud | positions without polygons | v0.1 |
| `.krsvol` | Volume references | VDB files by path plus content hash, never embedded | v0.1 |
| `.krstx` | Texture payload | a KTX2 file's bytes, addressed by its SHA-256 | v0.1 |
| `.krsref` | Reference layer | external `.krs*` files by path, optional byte pin, nested namespaces | v0.1 |
| `.krsb` | Blend shapes | per-vertex offsets over one vertex count | v0.1 |
| `.krsc` | Combo | a bundle: model + optional geometry, look, light, materials | v0.1 |
| `.krsl` | Library | named presets pointing at looks, lights and materials | v0.1 |

## Container layout

Every binary member shares one container:

```
┌───────────────────────────────┐
│ Header (16 bytes)             │  magic "KRSC", version, record count
├───────────────────────────────┤
│ Index: record_count × 64 B    │  one KRSRecord per payload
├───────────────────────────────┤
│ Payloads                      │  content-addressed blobs
└───────────────────────────────┘
```

Readers memory-map the file once, walk the index in place, and hand out zero-copy slices into the
payload region — no per-record allocation.

### Header (16 bytes)

| Offset | Size | Field | Notes |
|-------:|-----:|-------|-------|
| 0 | 4 | magic | `KRSC` |
| 4 | 2 | version | container version |
| 6 | 2 | header_size | always 16 |
| 8 | 4 | record_count | number of records |
| 12 | 4 | reserved | zero |

### Record (64 bytes)

| Offset | Size | Field | Notes |
|-------:|-----:|-------|-------|
| 0 | 4 | magic | `KRS1` |
| 4 | 1 | kind | see kind codes |
| 5 | 1 | flags | zero in v0.1 |
| 6 | 2 | version | member version |
| 8 | 8 | offset | payload start |
| 16 | 8 | size | payload byte length |
| 24 | 32 | hash | SHA-256 of the payload bytes |
| 56 | 8 | reserved | zero |

All integers are little-endian. The record is exactly 64 bytes, so records are iterated as a
contiguous `KRSRecord` array directly over the mapped region.

### Kind codes

| Code | Kind | Extension |
|-----:|------|-----------|
| `0x01` | Json | `.krs` |
| `0x02` | Model | `.krsm` |
| `0x03` | Look | `.krsz` |
| `0x04` | Light | `.krsx` |
| `0x05` | Combo | `.krsc` |
| `0x06` | Library | `.krsl` |
| `0x07` | Layout | `.krsly` |
| `0x08` | Camera | `.krscam` |
| `0x09` | Rig | `.krsr` |
| `0x0A` | Animation | `.krsa` |
| `0x0B` | Cache | `.krsf` |
| `0x0C` | PointCloud | `.krspt` |
| `0x0D` | Material | `.krsmt` |
| `0x0E` | Blend | `.krsb` |
| `0x0F` | Geometry | `.krsgeo` — a geometry payload inside a bundle |
| `0x11` | Volume | `.krsvol` — volume references, never embedded |
| `0x12` | Texture | `.krstx` — a KTX2 texture payload |
| `0x13` | Reference | `.krsref` — external references, optional content pin and unloaded payloads |

`Unknown(u8)` exists for forward compatibility and is never written: `as_byte` returns the payload it
carries. A reader that meets a kind it does not know can still hash and copy the payload.

## Single records and bundles

- **A member file holds one record.** Its hash is the SHA-256 of the member's canonical JSON payload,
  and that value is also the member's *address* — what a look binding, a layout or a combo manifest
  stores to point at it.
- **A bundle holds several, and the order is format.** `.krsc` record 0 is the combo manifest, and
  records 1..N are the payloads it names **in the manifest's order**; a reader checks the kinds
  against that order and then each payload's hash before handing anything back. `kur1ous-index`
  provides the multi-record builder (`build_container_multi`) and a `payload_of_kind` lookup.
- **A combo can embed what a model and look only reference.** A model names its geometry by address
  and a look names its materials that way; a bundle may carry both, the geometry under kind `0x0F`
  and the materials in the look's **binding order**, so a file can be self-contained. A bundle may also carry the KTX2 texture payloads those
    materials name, under kind `0x12` after the materials, in the manifest's `textures` order. Their manifest
  addresses are the hashes of the **encoded payloads** in the bundle — which, for geometry, is the
  model's canonical address only when that payload is binary. The canonical address and the payload
  address are both defined; they are not used interchangeably.

## Addresses

| thing | address is | used by |
|---|---|---|
| a member payload | SHA-256 of its canonical JSON | `.krsz` bindings, `.krsly` model references, `.krsc`/`.krsl` manifests |
| geometry, canonically | SHA-256 of the canonical **binary** form | `.krsm.geometry_hash` — one address for both encodings |
| a payload inside a bundle | SHA-256 of the **encoded bytes carried** | `.krsc` records, `.krsf` frames |
| a texture file | SHA-256 of the file bytes | `.krsz` texture references |
| a reference pin | SHA-256 of the target file's bytes | `.krsref` `hash` (the path remains the identity) |
| a material payload | SHA-256 of its canonical JSON | `.krsz.material_hash`, `.krsl` presets |

Compression, when it is added, belongs to the **store**: the address covers the uncompressed form, so
compressing a container never moves a hash.

## `.krsgeo` encodings and append-only sections

Geometry is written either as **ASCII** (compact JSON, diffable) or as a **binary** blob with the
`KRSG` magic; `kur1ous_geometry::Geometry::decode` auto-detects which. Both decode to the same
`Geometry`, and the canonical address is the same for both.

The binary blob grows by **append-only sections behind flag bits**, so an older reader refuses a file
whose flags carry a bit it does not know rather than misreading the bytes after it:

| bit | section |
|---:|---|
| 0 | corner UVs |
| 1 | per-face material slot indices |
| 2 | skin weights: joints **by name**, indices, weights, and the influence count |
| 3 | named per-vertex attributes: a count, then `(name, width, floats)` per attribute |

The weights section widened the decoder's mask from `!0b11` to `!0b111` and attributes widened it to
`!0b1111`: a reader
that predates skinning now refuses a skinned file instead of reading it as an unweighted one.

## Coordinate and unit conventions

Geometry and every transform are stored in one **canonical space**: right-handed, **Y-up**, in
**metres**, with matrices **row-major** and the translation in the **fourth column** (elements `[3]`,
`[7]`, `[11]`). Each plugin converts at its boundary, so geometry hashes the same whichever host
produced it. Hosts differ and the plugins own that difference: Blender and 3ds Max are Z-up, Max also
extracts geometry in world space, Maya works in centimetres internally, Houdini's skeleton is a SOP's
points.

Animation is the one member with a time axis: its times are **canonical seconds**, its rotations are
**quaternions**, and a clip carries an explicit rate and span. On apply, the clip's rate becomes the
host's (`set_frame_rate`) so one sample is one frame.

## The `.krs` JSON form

`.krs` is the human-readable twin of any member. It carries the same logical content as the binary
sibling plus provenance for debug, diff and version control:

```json
{
  "krs": "1",
  "kind": "model",
  "source": "hero.krsm",
  "source_hash": "0f3a…",
  "data": { }
}
```

`data` is the member-specific payload as JSON. Round-tripping `.krsm` → `.krs` → `.krsm` must be
lossless.

## Project layout

```text
kur1ous/
├── Cargo.toml                  # workspace
├── pyproject.toml              # maturin
├── docs/
│   ├── krs_spec.md             # ← this document
│   ├── krsm_spec.md  krsz_spec.md  krsx_spec.md  krsmt_spec.md
│   ├── krsly_spec.md  krsgeo_spec.md  krscam_spec.md
  │   ├── krspt_spec.md  krsvol_spec.md  krstx_spec.md
│   ├── architecture.md         # the map: layers, members, plugin contract
│   └── roadmap.md              # what exists, what remains
├── crates/                     # one crate per member, plus:
│   ├── kur1ous-index/          # header, record, mmap, multi-record builder
│   ├── kur1ous-hash/           # SHA-256 helpers
│   ├── kur1ous-geometry/       # the .krsgeo codec
│   ├── kur1ous-diff/           # diff engine
│   ├── kur1ous-fixtures/       # canonical fixtures + byte-for-byte test
│   └── kur1ous-py/             # the PyO3 extension (_native)
├── python/kur1ous/             # the Python API, one module per member
│   └── dcc/                    # one plugin per host: maya, blender, max, houdini, nuke (stub)
├── tests/
│   ├── test_*.py               # DCC-free suites, one per member or seam
│   ├── dcc/                    # hand-off suites that drive the real applications
│   └── fixtures/               # the canonical fixtures
└── cli/kur1ous                  # hash / inspect / diff
```

## Member specs

- [`krsm_spec.md`](krsm_spec.md) — model + material slots
- [`krsgeo_spec.md`](krsgeo_spec.md) — geometry payload, encodings and sections
- [`krsz_spec.md`](krsz_spec.md) — look: bindings and texture references
- [`krsmt_spec.md`](krsmt_spec.md) — material payload
- [`krsx_spec.md`](krsx_spec.md) — light rig (stub)
- [`krsly_spec.md`](krsly_spec.md) — layout placements
- [`krscam_spec.md`](krscam_spec.md) — cameras and per-host conversions
- [`krsr_spec.md`](krsr_spec.md) — rigs: joints, parents by name, local transforms
- [`krsa_spec.md`](krsa_spec.md) — animation: scalar channels of named targets, seconds
- [`krsb_spec.md`](krsb_spec.md) — blend shapes: per-vertex offsets over a vertex count
- [`krsf_spec.md`](krsf_spec.md) — FX caches: frames naming payloads, and the bundled form
- [`krsc_spec.md`](krsc_spec.md) — combo bundles: manifest order, embedded parts
- [`krsl_spec.md`](krsl_spec.md) — libraries: named presets and the bundled form
- [`krspt_spec.md`](krspt_spec.md) — point clouds: positions without polygons
- [`krsvol_spec.md`](krsvol_spec.md) — volume references: path plus content hash, resolved by hash
- [`krstx_spec.md`](krstx_spec.md) — KTX2 texture payloads, embedded in combo bundles
- [`krsref_spec.md`](krsref_spec.md) — reference layers: external files, nested namespaces, pins and unloaded payloads

Every member now has a spec beside the older ones. The design arguments for each still live in
[`roadmap.md`](roadmap.md), and the crate documentation carries the doc comments; the roadmap also
holds what is still open.
