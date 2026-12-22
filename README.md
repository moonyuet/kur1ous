<p align="center">
  <img src="icons/kur1ous_banner.jpg" alt="Kur1ous banner" width="100%" />
</p>

<h1 align="center">
  <img src="icons/kur1ous_logo.png" alt="Kur1ous logo" width="36" align="absmiddle" />
  Kur1ous
</h1>

<p align="center">
  <strong>One asset format, four DCCs.</strong> A family of content-addressed binary files for look development —
  models, looks, lights, cameras, rigs, animation, FX caches and combos — read and written by <strong>Maya,
  Blender, 3ds Max and Houdini</strong> through one shared plugin contract.
</p>

<p align="center">
  <a href="https://github.com/moonyuet/kur1ous/actions/workflows/ci.yml"><img src="https://github.com/moonyuet/kur1ous/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/moonyuet/kur1ous/releases"><img src="https://img.shields.io/github/v/release/moonyuet/kur1ous?label=release" alt="Release" /></a>
</p>

<p align="center">
  [MITNC-1.0](LICENSE) · Rust core + PyO3 Python API · Python 3.11+ · pre-1.0
</p>

## Why it exists

- **Slow iteration** — existing pipelines reload geometry, shaders and textures on every look change.
- **Broken hand-offs** — looks lose textures, lighting is divorced from the look, and DCCs disagree
  about units and axes.
- **Opaque formats** — look data is locked inside proprietary scene files.

Kur1ous answers with one **canonical** representation (right-handed, Y-up, metres, row-major, with
the translation in the fourth column), a SHA-256 address for every payload, and an mmap-friendly
index — so a model, a look, a camera rig or a cache can be diffed, deduped, verified and moved
between hosts.

## What it covers today

| | format | state |
|---|---|---|
| Model + geometry | `.krsm` / `.krsgeo` | **4 DCCs** — canonical hash, corner UVs, per-face slots |
| Look + materials | `.krsz` / `.krsmt` | **4 DCCs** — content-addressed textures, store-backed resolver, OpenPBR look profile, MaterialX `.mtlx` interchange |
| Layout / camera / rig | `.krsly` / `.krscam` / `.krsr` | **4 DCCs** |
| Skin weights | in `.krsgeo` / `.krsm` | **4 DCCs**, cross-host acceptance test |
| Animation | `.krsa` | capture in **4**, apply in **3** |
| FX cache | `.krsf` | capture in **3** (Maya, Blender, Houdini), per-vertex attributes, dedupe verified (one blob for 13 still frames) |
| Point clouds | `.krspt` | format + API |
| Volume references | `.krsvol` | format + API — resolve by content, moves detected |
| Reference layers | `.krsref` | format + API — external files, nested namespaces, optional pins, unloaded payloads |
| KTX2 textures | `.krstx` | format + API — embeds in `.krsc` bundles beside `.krsmt` |
| Blend shapes | `.krsb` | format + API |
| Combo / library | `.krsc` / `.krsl` | format + API — verified bundles, embedded geometry and materials |
| Light rig | `.krsx` | **4 DCCs** — v1 schema, fixture, create/read |

The open work is a single list in [`docs/roadmap.md`](docs/roadmap.md#open-work-the-todo-list).

## How it works

- **One container layout, every file.** A 16-byte header, a 64-byte index record per payload, then
  the payloads — `[header][record x N][payloads]`. One reader path serves every `.krs*` file.
- **Content addressing.** A payload's filename-independent identity is the SHA-256 of its canonical
  form, so identical data stores once and a file can be verified without trusting where it came from.
- **Append-only sections behind flag bits.** New features add sections rather than moving old ones,
  so an older reader refuses a file it does not understand instead of misreading it.
- **Two geometry encodings, one address.** Human-readable ASCII for diffs, compact binary for
  shipping — both address the same geometry.
- **A shared plugin contract.** Hosts implement primitives (what only their API can do); the format
  order, conversion and orchestration live in shared flows, so four integrations share one reader.

## Quickstart

```bash
pip install -e .
```

```python
from kur1ous.model import Model
from kur1ous.look import Look

model = Model.load("hero.krsm")     # geometry is a content-addressed .krsgeo beside it
look = Look.load("hero_day.krsz")   # materials resolve from a store by address
```

Inside a host, the same file goes through its plugin:

```python
from kur1ous.dcc import maya

maya.import_model("hero.krsm")
```

## Repository layout

| path | what |
|---|---|
| `crates/` | the Rust core: one crate per member, plus the index, geometry codec, PyO3 binding and fixtures |
| `python/kur1ous/` | the Python API, the look tools, and `dcc/` — one plugin per host |
| `plugins/` | installable host entry points: Blender add-on, Maya plug-in, Houdini shelf, 3ds Max MacroScripts |
| `docs/` | the specs (`krs_spec.md`, one per member), the roadmap, the architecture |
| `tests/` | DCC-free suites, plus `tests/dcc/` hand-off suites that drive the real applications |
| `icons/` | project branding (README banner, logo PNG, and Windows `.ico` for `.krs*` files) |

## Building and testing

```bash
pip install -e .                 # builds the Rust extension via maturin
cargo test --workspace           # the Rust side
python tests/test_combo.py       # any DCC-free suite; each file runs standalone
```

The DCC hand-off suites need the host binaries: `mayapy`, `blender`, `3dsmaxbatch`, `hython`. See
[`tests/README.md`](tests/README.md) for what each one proves and the quirks they encode.

## Documentation

- [`docs/krs_spec.md`](docs/krs_spec.md) — the format index and the conventions every member shares
- [`docs/roadmap.md`](docs/roadmap.md) — what exists, what each member means, and the open work
- [`docs/architecture.md`](docs/architecture.md) — the layers, crates, and plugin contract
- [`tests/README.md`](tests/README.md) — the suites, including what a DCC hand-off test can reach
