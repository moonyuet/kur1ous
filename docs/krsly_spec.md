# KRSLY — Layout Format

Extension: `.krsly`
Kind code: `0x07`
Status: v0.1

## Purpose

The **transform sidecar** for static assets. A layout places models into a
scene by name, each with a 4x4 transform and an optional parent node, forming a
lightweight scene graph.

Layouts carry **transforms only**: geometry stays in the `.krsm` / `.krsgeo`
pair and is referenced by the model's display name. That keeps a layout small,
diffable, and cheap to re-author — you can re-place a whole set without
touching (or re-hashing) the content-addressed geometry payloads.

A layout node can also act as the **parent transform** for a model, a cache, or
other downstream data, since a node with no `model` is a pure transform group.

> Note: `.krsl` is already reserved for the *Library* kind (`0x06`), so the
> layout extension is `.krsly`.

## Logical model

| Field   | Type   | Notes                                    |
|---------|--------|------------------------------------------|
| `name`  | string | display name, used for hand-off matching |
| `nodes` | list   | ordered placement nodes                  |

Each node:

| Field       | Type      | Notes                                                        |
|-------------|-----------|--------------------------------------------------------------|
| `name`      | string    | node name, unique within the layout                          |
| `model`     | string?   | display name of the `Model` to place; omitted for a group    |
| `parent`    | string?   | parent node name; omitted for a root node                    |
| `transform` | f32[16]   | row-major 4x4, column-vector convention, relative to parent  |

## Coordinate conventions

Transforms are stored in the same **canonical space** as geometry
(right-handed, Y-up, meters). A root node's transform is relative to canonical
space; a child's is relative to its parent. The matrix is **row-major** with
**column-vector** convention — translation lives in the 4th column (`m[3]`,
`m[7]`, `m[11]`), matching the matrix the `kur1ous-py` geometry bindings take.

The identity transform is:

```json
[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
```

## Payload encoding

v0.1 serializes the logical model as JSON inside the shared container payload.

```json
{
  "name": "hero_set",
  "nodes": [
    { "name": "hero", "model": "hero" },
    { "name": "hero_prop", "model": "crate", "parent": "hero",
      "transform": [1,0,0,1, 0,1,0,0, 0,0,1,0.5, 0,0,0,1] }
  ]
}
```

`model`, `parent`, `transform`, and `camera` are omitted from the JSON when they hold
their defaults (absent / identity), so minimal group nodes serialize as just
`{ "name": "…" }`. Encoding refuses a non-finite transform element.

## Rust API

- `kur1ous_layout::Layout` / `LayoutNode` — the domain types
- `Layout::encode() -> Vec<u8>` — build a complete container
- `Layout::decode(&[u8]) -> Result<Layout, _>` — read a container

## Python API

- `kur1ous.layout.Layout` / `LayoutNode` — dataclasses
- `Layout.encode() -> bytes`, `Layout.save(path)`, `Layout.load(path)`,
  `Layout.decode(data)` — build/read containers via the PyO3 binding
- `kur1ous.layout.IDENTITY` — the 4x4 identity transform

## Related

- `.krsm` (Model) — the geometry + material slots a node places
- `.krsc` (Combo, v0.3) — will bundle a layout with a model, look, and light
