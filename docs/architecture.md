# Architecture

## The combo

```
┌──────────────────────────────────────────────────────────┐
│                     .krsc (Combo)                        │
│  ┌───────────┐   ┌───────────┐   ┌───────────┐          │
│  │  .krsm    │ + │  .krsz    │ + │  .krsx    │          │
│  │  Model    │   │  Look     │   │  Light    │          │
│  └───────────┘   └───────────┘   └───────────┘          │
│        │               │               │                 │
│        └───────────────┴───────────────┘                 │
│                        │                                 │
│                        ▼                                 │
│              ┌──────────────────┐                        │
│              │  kur1ous-index   │  ← shared binary layer │
│              │  (crates/index)  │                        │
│              └──────────────────┘                        │
└──────────────────────────────────────────────────────────┘
```

## Layering

```
┌──────────────────────────────────────────────────────────┤
│                    DCC Plugins                            │
│  kur1ous.dcc._plugin — DccPlugin ABC + registry           │
│  Maya │ Blender │ 3ds Max │ Houdini │ (Nuke: stub)        │
├──────────────────────────────────────────────────────────┤
│                    Python API                             │
│  model │ look │ light │ camera │ layout │ assigner        │
├──────────────────────────────────────────────────────────┤
│                 PyO3 Bindings                             │
│  buffer protocol  │  GIL release  │  numpy views          │
├──────────────────────────────────────────────────────────┤
│                  Rust Core (crates/)                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐    │
│  │ kur1ous-index│  │ kur1ous-look │  │ kur1ous-model│    │
│  │ (shared)     │  │ (.krsz)      │  │ (.krsm)      │    │
│  └──────────────┘  └──────────────┘  └──────────────┘    │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐    │
│  │ kur1ous-light│  │ kur1ous-diff │  │ kur1ous-hash │    │
│  │ (.krsx)      │  │              │  │              │    │
│  └──────────────┘  └──────────────┘  └──────────────┘    │
├──────────────────────────────────────────────────────────┤
│                    Runtime Services                       │
│  mmap  │  KTX2 codec  │  SHA-256  │  zip (store-mode)   │
└──────────────────────────────────────────────────────────┘
```

## Crate responsibilities

| Crate           | Format | Responsibility                                  |
|-----------------|--------|--------------------------------------------------|
| `kur1ous-index` | all    | header + 64-byte record + mmap reader, and the `Member` trait: one `encode_member`/`decode_member` and one shared `MemberError` for every JSON member |
| `kur1ous-hash`  | all    | SHA-256 + hex helpers                            |
| `kur1ous-model` | `.krsm`| geometry + material slots                        |
| `kur1ous-look`  | `.krsz`| textures + material bindings                     |
| `kur1ous-light` | `.krsx`| light rig (stub, v0.2 reserved)                  |
| `kur1ous-diff`  | —      | line-based diff engine                           |
| `kur1ous-geometry` | `.krsgeo` | polygon payload: vertices, corner UVs, per-face slots, its own binary layout |
| `kur1ous-layout` | `.krsly` | placements: name, model, parent, local transform |
| `kur1ous-camera` | `.krscam` | camera rig: shot parameters plus a canonical placement |
| `kur1ous-fixtures` | —    | the canonical fixtures, and the test that they are reproduced byte for byte |

## The plugin contract

Every host integration is a subclass of `kur1ous.dcc._plugin.DccPlugin`. The class holds the
orchestration **once** — the recursive `export_model` including its `.krsly` capture,
`import_layout`, `plan_look_for_layout`, `plan_look`, and the axis/unit conversion — and each
host supplies only the primitives that need its own API: `metres_per_unit`, `selection`,
`iter_meshes`, `mesh_name`, `node_name`, `extract_geometry`, `mesh_geometry`, `world_matrix`,
`parent_name`, `material_slots`, `create_empty`, `import_model`, `set_parent`,
`set_local_transform`, `scene_targets`, and optionally `transform_matrix`/`bake_matrix`.

A *mesh* is an opaque host descriptor produced by `iter_meshes`: Maya passes the
`(path, dag, fn_mesh)` triple it already walks, Houdini the `(sop, obj, geo)` triple, so one
walk serves geometry, transform and materials. Matrices cross the boundary in column-vector
form whatever convention the host stores, and `node_name` exists because Maya and Houdini
record a *container* — a transform, an OBJ — as the thing a layout places, while the model is
named after the geometry inside it. `bake_matrix` exists because 3ds Max extracts geometry
already in world space, so for it "bake the world" means "do not apply the transform twice".

The module-level functions (`kur1ous.dcc.maya.export_model`, …) remain thin wrappers over a
plugin singleton, so existing callers and tests are unaffected, while `plugin_for(host)` and
`load()` hand back the plugin itself. Adding a host is one subclass plus `@register_plugin`.

Still per-host, and next on the list: material *application* — `import_look`, `import_model`
and `_apply_material_def` — which the base does not yet own.
| `kur1ous-py`    | —      | PyO3 bindings over the Rust core                 |

## Data flow

1. A DCC plugin (`python/kur1ous/dcc/*`) gathers scene state.
2. The Python API (`python/kur1ous/`) builds domain objects.
3. PyO3 bindings (`kur1ous-py`) cross into Rust without copying via the buffer
   protocol where possible.
4. The format crates hash payloads (`kur1ous-hash`), lay them into the shared
   container (`kur1ous-index`), and return bytes.
5. Readers mmap the file and hand out zero-copy slices.

## Build

```powershell
# Rust only (all crates except the Python extension)
cargo build

# Python extension (requires a Python 3.9+ interpreter)
maturin develop
```
