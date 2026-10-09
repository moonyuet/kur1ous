# KRSM — Model Format

Extension: `.krsm`
Kind code: `0x02`
Status: v0.1

## Purpose

The look target. A model describes geometry and the ordered **material slots**
that a `.krsz` look fills. Geometry itself is referenced by content address,
never embedded.

## Logical model

| Field            | Type             | Notes                                    |
|------------------|------------------|------------------------------------------|
| `name`           | string           | display name, used for hand-off matching |
| `geometry`       | payload ref      | `{ hash, size }` of the geometry blob    |
| `material_slots` | string[]         | ordered slot names a look binds into     |

## Slots and faces

`material_slots` names the materials a look can bind into, and it is a name list only —
nothing in the model says which face uses which slot. That assignment travels with the
geometry instead, as the `.krsgeo` sidecar's optional `face_slots` array (one index into
`material_slots` per polygon); a sidecar without it means every face uses the first slot,
which is what models written before 2026-10 mean. Slot names are DCC-native **material**
names: Maya records the shader driving the shading group, Blender and 3ds Max the
material name, and Houdini the material node name read from the per-primitive
`shop_materialpath` attribute — so an equivalent scene exports the same names from all
four.

## Payload encoding

v0.1 serializes the logical model as JSON inside the shared container payload.
A future v0.2 will move to a compact binary encoding.

```json
{
  "name": "hero",
  "geometry": { "hash": "0f3a…", "size": 123456 },
  "material_slots": ["skin", "cloth", "eyes"]
}
```

## Rust API

- `kur1ous_model::Model` — the domain type
- `Model::encode() -> Vec<u8>` — build a complete container
- `Model::decode(&[u8]) -> Result<Model, _>` — read a container

## Python API

- `kur1ous.model.Model` — dataclass
- `Model.encode() -> bytes`, `Model.save(path)`, `Model.load(path)`,
  `Model.decode(data)` — build/read containers via the PyO3 binding

### DCC import / export

Every integration (`kur1ous.dcc.maya`, `.blender`, `.max`, `.houdini`, `.nuke`)
exposes a matching pair:

- `export_model(path, ...) -> list[Model]` — writes one `.krsm` + `.krsgeo` pair
  **per mesh found** under the selection, returned in discovery order
- `import_model(path) -> object` — rebuilds one model into the scene

A `.krsm` references exactly one geometry blob, so a selection that resolves to
several meshes — a Maya group / locator / set, a Blender parent or collection
empty, a 3ds Max group or container, a Houdini subnet — fans out to one model per
mesh. The caller's path is written verbatim when exactly one mesh is found;
several meshes reuse its directory and stem and gain a `_<mesh>` suffix
(`hero.krsm` → `hero_arm.krsm`, `hero_head.krsm`), so nothing is overwritten.

Selections are walked recursively, and what each integration walks through is
deliberate:

| DCC | walked through | never exported |
|-----|----------------|----------------|
| Maya | groups, locators, `objectSet`s, display/render layers | intermediate (history) shapes |
| Blender | parent empties, collection empties, collections | — |
| 3ds Max | group heads, containers, any parent (`node.children`) | target objects |
| Houdini | subnets, geo objects | container nodes, content-less SOPs |
