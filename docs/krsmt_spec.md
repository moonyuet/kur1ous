# KRSMT — Material Format

Extension: `.krsmt`
Kind code: `0x0D`
Status: **v0.1** — produced and consumed by `kur1ous-material`, `kur1ous.material` and
`kur1ous.store`

## Purpose

A material definition: what a `.krsz` binding points at. A look records *addresses*
(`MaterialBinding.material_hash`) and nothing in the family could produce one until this member
existed, so applying a look meant handing the importer a map of invented hashes to definitions.
A material's content address **is** the hash a look binds, so a `MaterialStore` of `.krsmt`
files resolves a look with no hand-written mapping — which is what lets a look finally travel
together with the materials it refers to.

## Logical model

| Field         | Type                  | Notes                                                             |
|---------------|-----------------------|-------------------------------------------------------------------|
| `name`        | string                | display name; a store indexes by it as well as by address           |
| `shader`      | string                | free-form host hint (`principled`, `materialx`, …); a hint the host knows selects that profile, an unknown one is reported and the default used, empty = default |
| `textures`    | map<string, string>   | canonical channel → a texture's content address, `<UDIM>` pattern address, or path |
| `values`      | map<string, any>      | canonical channel → value: a colour is three numbers, the rest scalars |
| `colorspaces` | map<string, string>   | optional per-channel colour space override (`"srgb"`, `"raw"`, …); omitted when empty |

```json
{
  "name": "skin",
  "shader": "principled",
  "textures": { "color": "skin_albedo.png" },
  "values": { "color": [0.8, 0.2, 0.2], "metallic": 1.0, "roughness": 0.35 }
}
```

## Conventions

- **The payload is deterministic.** Field order is fixed and both maps are sorted, so the same
  material always encodes to the same bytes and therefore the same address, however the caller
  happened to build it. Since a look binds that address, this is correctness rather than
  tidiness — and it is why `values` is a `BTreeMap` on the Rust side.
- **Shape-compatible with the DCC layer.** `kur1ous.material.Material` carries the same four
  attributes as `MaterialDef`, and `resolve_material` normalises a payload-shaped answer into a
  `MaterialDef`, so a store drops straight into `import_look(look, store)` with no adapter.
- **The `shader` hint is advice, not a command.** It names a host profile when the host has
  one (`principled`, `materialx` in Houdini) and is ignored with a note when it does not, rather
  than failing the import or passing silently. Only Houdini has profiles today; the other hosts
  have one material type each, so a hint there is a no-op by construction.
- **A look touches only what it names.** `import_look` plans against the slots bound in the
  look; a material for a slot the look does not mention is left exactly as it is. That is why
  the unbound-slot checks in the DCC suites matter.
- **Channels** are the canonical set — `color`, `roughness`, `metallic`, `specular`,
  `emission`, `opacity`, `normal`, `bump`, `displacement`. Colour channels (`color`, `emission`)
  default to `"srgb"`; non-colour data channels default to `"raw"`. A host that cannot express one
  says so in the application notes rather than dropping it silently (Houdini's MaterialX profile
  notes `specular` and `opacity`; its Principled profile maps `specular` onto `reflect`).

## API

- **Rust** — `kur1ous_material::Material`: `new`, `with_value`, `with_texture`, `with_shader`,
  `encode`, `decode`; `VERSION` is `1`.
- **Python** — `kur1ous.material.Material` (`encode`, `save`, `decode`, `load`, `address`,
  `from_def`) and `kur1ous.store.MaterialStore` (`add`, `load`, `resolve`, `missing`,
  `by_name`; it is both a mapping and a callable, which is every resolver form the seam takes).
- **Binding** — `encode_material`, `decode_material`, and `container_hash`: the generic address
  reader that made `material_hash` computable for the first time. It works for any member, so a
  look or a model can now report its own address too.

## Not in this version

- **KTX2 binary texture members.** Image files and `<UDIM>` tile sequences resolve through `TextureStore`
  by content address today; KTX2 binary members can travel beside `.krsmt` in bundles later.
- **Material layers and shader graphs.** Additions rather than changes: extra optional fields are
  ignored by older readers.
