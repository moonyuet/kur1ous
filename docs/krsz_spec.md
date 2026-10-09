# KRSZ — Look Format

Extension: `.krsz`
Kind code: `0x03`
Status: v0.1

## Purpose

Textures + material bindings. A look binds materials and textures into the
material slots of a target `.krsm` model, keeping the look decoupled from the
geometry.

## Logical model

| Field      | Type   | Notes                                  |
|------------|--------|----------------------------------------|
| `name`     | string | display name                           |
| `bindings` | list   | one `MaterialBinding` per filled slot  |

`MaterialBinding`:

| Field           | Type | Notes                                  |
|-----------------|------|----------------------------------------|
| `slot`          | string   | material-slot name on the model     |
| `material_hash` | bytes[32]| content address of the material      |
| `textures`      | list     | `{ channel, texture_hash }` entries  |

## Payload encoding

v0.1 serializes the logical look as JSON inside the shared container payload.

```json
{
  "name": "hero_day",
  "bindings": [
    {
      "slot": "skin",
      "material_hash": "…",
      "textures": [
        { "channel": "albedo", "texture_hash": "…" },
        { "channel": "roughness", "texture_hash": "…" }
      ]
    }
  ]
}
```

## Rust API

- `kur1ous_look::Look`
- `Look::encode() -> Vec<u8>`
- `Look::decode(&[u8]) -> Result<Look, _>`

## Python API

- `kur1ous.look.Look` — dataclass
- `Look.encode() / save(path) / load(path) / decode(data)` via the PyO3 binding

## Assignment

A look is applied to a model by matching binding slots against the model's
`material_slots`. `kur1ous.assigner` is the DCC-independent half of that job: it
decides what should be assigned and reports everything that does not line up, so an
integration never half-applies a look.

Matching rules, in order:

1. **Exact** — the model slot name equals the binding's `slot`. Always wins, and is
   the only rule when `case_insensitive` is off.
2. **Case-insensitive** — after stripping and lowercasing both names; applied only
   when exactly one binding matches. A slot several bindings match is reported as a
   conflict and left unassigned rather than guessed at.
3. **First binding wins** — a look that binds one slot twice uses the first entry and
   reports the slot as a duplicate.

A look may cover several models and carry bindings for slots a given model does not
have, so per-target `unused` bindings are reported but do not by themselves make that
target incomplete. Missing slots, conflicts, duplicates and unresolved layout
placements do.

```python
from kur1ous.assigner import MatchPolicy, plan_assignments, plan_for_layout

report = plan_assignments(look, [model])                 # or plan_for_layout(look, layout, models)
print(report.format())                                   # readable summary
report.complete                                          # nothing missing, ambiguous or duplicated
report.assigned                                          # {"hero": {"skin": "2222…"}}
report.to_dict()                                         # JSON-serialisable plan
plan_assignments(look, [model], MatchPolicy(strict=True))  # raises AssignmentError
```

`AssignmentReport.targets[i].slots` is what a DCC walks: one entry per filled slot,
carrying the material hash, the texture channels, and whether the match was exact or
case-insensitive. `plan_assignments` covers a list of models; `plan_for_layout` fans
the same look out across a `.krsly` layout, keying each target by node name and
reporting nodes whose model was not supplied.

Each DCC integration exposes `plan_look(look)` for the current selection, and
`import_look(look, resolver)` applies it once the caller says what each material hash
means.

## Applying a look: the resolver

A binding holds content addresses and no parameters, so the caller supplies the
missing half. A **resolver** is either a mapping of hex material address to definition
or a callable taking the hex address; it returns a `MaterialDef` (or `None` when it has
nothing for that hash):

```python
from kur1ous.dcc._look import MaterialDef

resolver = {
    "2222…22": MaterialDef(
        shader="standardSurface",          # "" -> the DCC's default surface shader
        values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
        textures={"color": "/tex/skin_albedo.png"},
        name="skin_mat",
    ),
}
result = import_look(look, resolver)       # Maya / Blender / 3ds Max
print(result.format())                     # what was applied, and any notes
```

Canonical channels are `color`, `roughness`, `metallic`, `specular`, `emission` and
`opacity`; each integration maps them onto its own shader (Maya `standardSurface`
attributes, Principled BSDF sockets, 3ds Max PhysicalMaterial properties) and takes the
texture's colour for colour channels and its alpha for scalar ones. A channel the
chosen shader does not expose is reported as a *note* — it does not fail the apply —
while a material the resolver does not cover is a *skip*, which `strict=True` turns
into a `ValueError`.

Nothing about the file format changes: the numbers live in the caller's resolver, so
the same look applies to a different studio's materials by swapping it.

The resolver is also the seam for a future format change. Should materials ever travel
with the look, the same call keeps working: a store-backed resolver that reads a
material payload addressed by `material_hash` (or a `.krsz` that carries the parameters
inline) replaces the hand-written mapping and nothing in the integrations changes.

## Slot naming

`MaterialBinding.material_hash` and `TextureRef.texture_hash` are content addresses;
neither they nor `Model.material_slots` are normalised. Slot **names** are the DCC's
material names, and all four integrations record them the same way: Blender and 3ds Max
use the material node name, Maya the shader driving the shading group (a default cube
exports `openPBR_shader1`, not `initialShadingGroup`), and Houdini the material node name
taken from the per-primitive `shop_materialpath` attribute (`skin` from `/mat/skin`). An
equivalent scene therefore exports the same slot names from all four, so one look binds
across them.

