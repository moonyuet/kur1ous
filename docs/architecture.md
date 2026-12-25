# Architecture

Kur1ous is one **content-addressed format family** with one reader path: a Rust core that owns the
container, the geometry codec and one crate per member; a Python API that mirrors each member; and
host plugins that translate between a DCC's scene and canonical data. This document is the map. The
per-member specs in this directory carry the payload detail, and
[`roadmap.md`](roadmap.md) carries what exists, what remains, and why.

## Layers

```
┌────────────────────────────────────────────────────────────────────────────┐
│  Hosts                                                                     │
│  Maya  │  Blender  │  3ds Max  │  Houdini  │  Nuke (stub, excluded)         │
│  python/kur1ous/dcc/<host>/ — dataclass, geometry, materials, controller   │
│  (plus blender/ui.py); inherits from python/kur1ous/host/ base layer       │
│  (HostConfig, ShaderProfile, SkinWeights, BaseGeometryAdapter,             │
│  BaseMaterialAdapter, BaseHostController, bind_host_api)                   │
├────────────────────────────────────────────────────────────────────────────┤
│  Python API                                                                │
│  model look material camera layout rig animation blend cache combo library reference  │
│  store · assigner · _member (MemberFile) · _json                           │
├────────────────────────────────────────────────────────────────────────────┤
│  PyO3 binding — crate `kur1ous-py`, module `kur1ous._native`               │
│  member encode/decode in one macro list · buffer-protocol geometry         │
├────────────────────────────────────────────────────────────────────────────┤
│  Rust core — `crates/`                                                     │
│  index (header, record, mmap) · hash · geometry · diff · one crate/member  │
├────────────────────────────────────────────────────────────────────────────┤
│  Storage                                                                   │
│  SHA-256 addressing · mmap readers · files and content-addressed stores    │
└────────────────────────────────────────────────────────────────────────────┘
```

## Members

| extension | kind | crate | payload |
|---|---:|---|---|
| `.krs` | `0x01` | `kur1ous-index` | the human-readable JSON twin of any member |
| `.krsm` + `.krsgeo` | `0x02` / `0x0F` | `kur1ous-model` / `kur1ous-geometry` | geometry + material slots, and the geometry blob it names |
| `.krsz` | `0x03` | `kur1ous-look` | texture references and material bindings, by address |
| `.krsx` | `0x04` | `kur1ous-light` | light rig — `VERSION 0` stub |
| `.krsc` | `0x05` | `kur1ous-combo` | a bundle: model + optional geometry, look, light, materials, texture payloads |
| `.krsl` | `0x06` | `kur1ous-library` | named presets pointing at looks, lights, materials |
| `.krsly` | `0x07` | `kur1ous-layout` | placements: node, model, parent, local transform |
| `.krscam` | `0x08` | `kur1ous-camera` | cameras: shot parameters and a canonical placement |
| `.krsr` | `0x09` | `kur1ous-rig` | joints with local transforms, parented by name |
| `.krsa` | `0x0A` | `kur1ous-animation` | tracks of keyed channels on named targets |
| `.krsf` | `0x0B` | `kur1ous-cache` | frames naming geometry payloads, canonical seconds |
| `.krspt` | `0x0C` | `kur1ous-pointcloud` | positions without polygons; a cache cannot hold one |
| `.krsvol` | `0x11` | `kur1ous-volume` | VDB references: path plus content hash, resolved by hash |
| `.krstx` | `0x12` | `kur1ous-texture` | KTX2 bytes, addressed by their SHA-256 |
| `.krsmt` | `0x0D` | `kur1ous-material` | the material a look binding points at |
| `.krsb` | `0x0E` | `kur1ous-blend` | shapes: per-vertex offsets over one vertex count |
| `.krsref` | `0x13` | `kur1ous-reference` | external references: path, optional pin, nested namespaces, unloaded payloads |

`kur1ous-fixtures` holds the canonical fixtures and the test that they are reproduced byte for byte.

`kur1ous.openpbr` is the **OpenPBR look profile**: it maps the canonical channels to OpenPBR
surface inputs, reports unmapped OpenPBR inputs in notes, and has an explicit JSON document
form. The four host plugins use it for OpenPBR apply and capture.

`kur1ous.materialx` reads MaterialX `.mtlx` documents (`open_pbr_surface` and
`standard_surface`) through that profile into `.krsmt`, resolves images to content
addresses, reports unsupported nodes and unresolved textures, and emits deterministic
`.mtlx` per material or `.krsz` look.

## One container, every member

`[header][record × N][payloads]`: a 16-byte header, a 64-byte record per payload, then the payloads.

- A **member file** is one record: its kind, the member version, and the SHA-256 of its payload.
- A **bundle** is several records. `.krsc` record 0 is the combo manifest and the rest are the
  payloads it names **in the manifest's order**; `unpack` checks that order and then each payload's
  hash before trusting anything. A cache stores its frames as a manifest plus a `_frames/` store, and
  a combo can embed its geometry and materials instead of leaving them beside it.
- **Addresses**: a member's address is the SHA-256 of its canonical JSON payload. Geometry's
  *canonical* address is the SHA-256 of its canonical binary form, so an ASCII and a binary blob of
  the same mesh share one address — and that is deliberately not the hash of the file on disk. A
  bundle or cache that names payloads addresses the **encoded bytes** it carries, which the container
  verifies; the distinction is written down wherever it matters rather than blurred.
- **Append-only sections.** `.krsgeo` grows by flag bits — corner UVs (bit 0), per-face material
  slots (bit 1), skin weights (bit 2) — so an older reader refuses a file with a bit it does not know
  instead of misreading the bytes after the sections it does.

## Canonical space

Geometry and every transform use one space: **right-handed, Y-up, metres, row-major 4×4 with the
translation in the fourth column**. Each plugin converts at the boundary, so the same data hashes the
same way whichever host produced it. Animation times are **canonical seconds**, with an explicit rate
and span; rotations are **quaternions**, not eulers, and a clip's rate retimes the host on apply.

## The Rust core

| crate | responsibility |
|---|---|
| `kur1ous-index` | header, 64-byte record, mmap reader, multi-record builder, the `Member` trait and `member_impl!` |
| `kur1ous-hash` | SHA-256 and hex helpers |
| `kur1ous-geometry` | the `.krsgeo` codec: ASCII and binary, UVs, face slots, skin weights |
| `kur1ous-diff` | line-based diff over the JSON forms |
| `kur1ous-py` | the PyO3 extension: every member encode/decode in one macro list, buffer-protocol geometry |
| one crate per member | its payload type, its rules, and its refusals — a member validates before writing |

## The Python API

One module per member (`kur1ous/model.py`, `kur1ous/reference.py`, …), all built on `MemberFile` for `encode`/`decode`/
`save`/`load`, with `store.py` (materials and textures by address), `assigner.py` (look → slot
policy) and `dcc/` for the hosts.

## The plugin contract

`kur1ous.dcc._plugin.DccPlugin` has two halves, and the split is the point:

- **Primitives** — what only a host's API can answer: selection, meshes, names, geometry extraction,
  world matrices, parenting, `set_local_transform`, material read/write, skeleton and animation
  primitives (`open_skeleton`, `create_joint`, `set_frame_rate`, `set_frame`, `animation_targets`,
  `read_animation`, `key_transform`), cameras, and the unit/axis conversion.
- **Flows** — shared orchestration that walks the format's own order: `import_model`, `export_model`
  (with its layout capture), `import_layout`, `export_look`, `import_camera`, `export_camera`,
  `import_rig`, `export_rig`, `import_animation`, `export_animation`, `export_combo`, `export_cache`,
  plus `plan_look` and `plan_look_for_layout`.

Model import is a template method as well: `import_model` reads the sidecar, decodes it for the
host's axis and unit, and hands the arrays to `create_model_mesh`, which builds the mesh, its slots
and its per-face assignment. Houdini overrides nothing but the primitive itself — it points its hidden
decode asset at the files instead of rebuilding the mesh in Python, so the decoded arrays are unused
there and the files are the interface.

Material application is a template method too: `import_look` plans with the host's `iter_targets`,
resolves each binding's address through the caller's resolver, and calls two primitives —
`look_material` (build one material) and `assign_look_materials` (attach the built ones) — with
`look_scope` for hosts that move the selection while they build (Maya restores it). The four hosts
had four copies of that loop; the remaining per-host code is what only that host can answer.

Host-shaped differences are declared, not special-cased inside flows: 3ds Max is Z-up and extracts
geometry in world space, so it overrides `bake_matrix`; its keying is atomic, so it sets
`keys_transform` and the flow hands it the matrix instead of posing first; Houdini's animation is a
bake, so its `read_animation` steps frames and its `animation_targets` raises. The registry is
`register`, `plugin_for(host)` and `load()`; each host module still exposes thin wrappers so callers
and tests never need the singleton.

A *mesh* is an opaque host descriptor — Maya a `(path, dag, fn_mesh)` triple, Houdini a
`(sop, obj, geo)` triple, Blender an object, Max a node — so one walk serves geometry, transform and
materials.

## Data flow

1. A plugin gathers scene state through its primitives.
2. The Python API builds the member objects.
3. The PyO3 binding crosses into Rust, using the buffer protocol for bulk geometry.
4. The member crate validates, hashes, and lays out the container.
5. Readers mmap the file and hand out zero-copy slices.

## Testing and the gate

Two layers, documented in [`tests/README.md`](../tests/README.md):

- **DCC-free suites** (`tests/test_*.py`, one per member or seam) run anywhere Python runs.
- **Hand-off suites** (`tests/dcc/`) drive the real applications — `mayapy`, `blender`,
  `3dsmaxbatch`, `hython` — and produce canonical numbers the gate compares across hosts.

Fixtures are one table in `kur1ous_fixtures::canonical_fixtures`, used by both the writer and the
byte-for-byte test, so the two cannot disagree. The committed pre-push hook (`.githooks/pre-push`)
runs `cargo test --workspace` and the DCC-free suites.

## Build

Rust 1.75+, Python 3.11+ (the wheel is `abi3-py311`). The Python package is built by maturin:

```bash
pip install -e .                 # builds kur1ous._native
cargo test --workspace
python tests/test_animation.py   # any DCC-free suite, standalone
```

The DCC suites need the hosts installed; run them as shown in their headers, e.g.
`mayapy tests/dcc/rig_roundtrip.py`.
