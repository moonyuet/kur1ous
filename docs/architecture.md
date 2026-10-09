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
│  Blender (bpy)  │  Maya (cmds)  │  Houdini (hou)         │
├──────────────────────────────────────────────────────────┤
│                    Python API                             │
│  kur1ous.model  │  kur1ous.look  │  kur1ous.light        │
│  kur1ous.assign │  kur1ous.diff  │  kur1ous.pack         │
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
| `kur1ous-index` | all    | header + 64-byte record + mmap zero-copy reader  |
| `kur1ous-hash`  | all    | SHA-256 + hex helpers                            |
| `kur1ous-model` | `.krsm`| geometry + material slots                        |
| `kur1ous-look`  | `.krsz`| textures + material bindings                     |
| `kur1ous-light` | `.krsx`| light rig (stub, v0.2 reserved)                  |
| `kur1ous-diff`  | —      | line-based diff engine                           |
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
