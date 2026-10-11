# KRS — Container, Index & JSON Specification

Status: v0.1 (draft)
This document is the canonical home of the family-wide format rules: the shared
container layout, the 64-byte binary index record, and the `.krs` JSON form.

## Extension map

| Extension | Name    | Purpose                                        | Status          |
|-----------|---------|------------------------------------------------|-----------------|
| `.krs`    | Plain   | JSON form of any family member (debug/diff/VC) | v0.1            |
| `.krsm`   | Model   | Geometry + material slots — the look target    | v0.1            |
| `.krsz`   | Look    | Textures + material bindings                   | v0.1            |
| `.krsx`   | Light   | Lighting rig / HDRI / render context           | v0.2 (reserved) |
| `.krsly`  | Layout  | Static model placement / scene transforms      | v0.1            |
| `.krscam` | Camera  | Cameras for a shot / the camera layer          | v0.1            |
| `.krsmt`  | Material | A material definition a look binds by address  | v0.1            |
| `.krsc`   | Combo   | Model + Look + Light bundle                    | v0.3 (reserved) |
| `.krsl`   | Library | Collection of looks / lights / presets         | v0.4 (reserved) |

## Container layout

Every binary member of the family shares one container:

```
┌───────────────────────────────┐
│ Header (16 bytes)             │  magic "KRSC", version, record count
├───────────────────────────────┤
│ Index: record_count × 64 B    │  one KRSRecord per payload
├───────────────────────────────┤
│ Payloads                      │  arbitrary, content-addressed blobs
└───────────────────────────────┘
```

Readers memory-map the file once, walk the index in place, and hand out
zero-copy slices into the payload region — no per-record allocation.

### Header (16 bytes)

| Offset | Size | Field          | Notes             |
|-------:|-----:|----------------|-------------------|
| 0      | 4    | magic          | `KRSC`            |
| 4      | 2    | version        | container version |
| 6      | 2    | header_size    | always 16         |
| 8      | 4    | record_count   | number of records |
| 12     | 4    | reserved       | zero              |

### Record (64 bytes)

| Offset | Size | Field    | Notes              |
|-------:|-----:|----------|--------------------|
| 0      | 4    | magic    | `KRS1`             |
| 4      | 1    | kind     | see kind codes     |
| 5      | 1    | flags    | zero in v0.1       |
| 6      | 2    | version  | member version     |
| 8      | 8    | offset   | payload start      |
| 16     | 8    | size     | payload byte length|
| 24     | 32   | hash     | SHA-256 of payload |
| 56     | 8    | reserved | zero               |

All integers are little-endian. The record is exactly 64 bytes, so records can
be iterated as a contiguous `KRSRecord` array directly over the mapped region.

### Kind codes

| Code | Kind    |
|-----:|---------|
| 0x01 | Json    |
| 0x02 | Model   |
| 0x03 | Look    |
| 0x04 | Light   |
| 0x05 | Combo   |
| 0x06 | Library |
| 0x07 | Layout  |
| 0x08 | Camera  |
| 0x0D | Material |
| 0x09 | Rig |

## The `.krs` JSON form

`.krs` is the human-readable twin of any member. It carries the same logical
content as the binary sibling plus provenance for debug/diff and version
control:

```json
{
  "krs": "1",
  "kind": "model",
  "source": "hero.krsm",
  "source_hash": "0f3a…",
  "data": { }
}
```

`data` is the member-specific payload as JSON (see the individual member
specs). Round-tripping `.krsm` → `.krs` → `.krsm` must be lossless.

## Coordinate conventions

Geometry payloads are stored in a **canonical space**: right-handed, **Y-up**,
in **meters**. Each DCC plugin converts between its native space and the
canonical space at the boundary, so a given geometry blob hashes identically
regardless of which tool produced it.

Blender (Z-up, right-handed) maps to canonical Y-up with:

```text
(x, y, z)ᵧᵤₚ = (x, z, -y)ᵦₗₑₙₑᵣ
```

and back with `(x, -z, y)`. Blender's scene unit scale (`scale_length`) is
applied on export so the blob is always in meters, and re-applied on import so
the object lands at the correct real-world size in the current scene.

The geometry sidecar uses the `.krsgeo` extension — either ASCII (JSON) or a
binary blob with the `KRSG` magic — and `kur1ous_geometry::Geometry::decode`
auto-detects the encoding.

## Project layout

```text
kur1ous/
├── Cargo.toml                  # workspace
├── pyproject.toml              # maturin
├── docs/
│   ├── krs_spec.md             # ← this document
│   ├── krsm_spec.md
│   ├── krsz_spec.md
│   ├── krsx_spec.md            # draft
│   ├── krsly_spec.md
│   └── architecture.md
├── crates/
│   ├── kur1ous-index/          # shared binary index (used by ALL)
│   │   ├── src/lib.rs
│   │   ├── src/record.rs       # 64-byte KRSRecord
│   │   ├── src/mmap.rs         # mmap + zero-copy
│   │   └── tests/
│   ├── kur1ous-model/          # .krsm
│   ├── kur1ous-look/           # .krsz
│   ├── kur1ous-light/          # .krsx (stub for v0.2)
│   ├── kur1ous-layout/         # .krsly
│   ├── kur1ous-diff/           # diff engine
│   ├── kur1ous-hash/           # SHA-256 wrappers
│   └── kur1ous-py/             # PyO3 bindings
├── python/
│   └── kur1ous/
│       ├── __init__.py
│       ├── model.py
│       ├── look.py
│       ├── light.py
│       ├── layout.py
│       ├── assigner.py
│       └── dcc/
│           ├── blender.py
│           ├── maya.py
│           └── houdini.py
├── tests/
│   └── fixtures/
│       ├── hero.krsm
│       ├── hero_day.krsz
│       ├── hero_set.krsly
│       └── studio_soft.krsx
└── cli/
    └── kur1ous                  # CLI binary
```
