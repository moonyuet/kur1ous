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
- **The `shader` hint is advice, not a command.** It names a host profile when the host has one
  (Houdini: `principled`, `materialx`, `openpbr`; Maya: `standardSurface`, and `openpbr` → its
  `openPBRSurface`; 3ds Max: `openpbr` → its OpenPBR material; Blender always builds its
  Principled BSDF) and is ignored with a note when it does not, rather than failing the import
  or passing silently.
- **A look touches only what it names.** `import_look` plans against the slots bound in the
  look; a material for a slot the look does not mention is left exactly as it is. That is why
  the unbound-slot checks in the DCC suites matter.
- **Channels** are the canonical set — `color`, `roughness`, `metallic`, `specular`,
  `emission`, `opacity`, `normal`, `bump`, `displacement`. Colour channels (`color`, `emission`)
  default to `"srgb"`; non-colour data channels default to `"raw"`. A host that cannot express one
  says so in the application notes rather than dropping it silently (Houdini's MaterialX profile
  notes `specular` and `opacity`; its Principled profile maps `specular` onto `reflect`).

## OpenPBR look profile

`kur1ous.openpbr` is the shared profile between the OpenPBR surface inputs and the canonical
channels. The `.krs*` wire format does not change: an OpenPBR material is captured into `.krsmt`
with the `openpbr` shader hint, and `import_look` builds an OpenPBR-backed host material from it.

| canonical channel | OpenPBR input |
|---|---|
| `color` | `base_color` |
| `roughness` | `specular_roughness` |
| `metallic` | `base_metalness` |
| `specular` | `specular_weight` |
| `emission` | `emission_color` |
| `opacity` | `geometry_opacity` |
| `normal` | `geometry_normal` (texture) |

**Unmapped inputs are reported, never dropped.** Every other OpenPBR surface input — `coat_*`,
`fuzz_*`, `transmission_*`, `subsurface_*`, `thin_film_*`, `specular_color`, `specular_ior`,
`specular_ior_level`, `base_weight`, `base_diffuse_roughness`, `emission_luminance`, the geometry
tangents, … — is carried in `OpenPbrCapture.unmapped` with a human-readable note when it is present
and not at its default. Inputs outside the OpenPBR vocabulary are listed in `.unknown`. The
canonical channels OpenPBR has no input for (`bump`, `displacement`) are reported in
`OpenPbrSurface.unmapped` on the way out.

**Emission.** `emission` is a colour in `.krsmt` and has no separate luminance. Applying it writes
`emission_luminance = 1.0`; capture maps `emission_color` only when the luminance is above zero,
treats `1.0` as the neutral factor, and reports any other non-zero luminance as unmapped.

**Host adapters** use the same mapping: Maya `openPBRSurface` (hint `openpbr`), Houdini
`mtlxopen_pbr_surface` (profile `openpbr`), 3ds Max `OpenPBR` (hint `openpbr`), and Blender's
Principled BSDF (Blender's OpenPBR adapter; captured materials keep the `principled` hint). Each
host's `read_materials(selection, notes=None)` appends `(slot, note)` pairs for unmapped OpenPBR
inputs, and `export_look(..., notes=None)` forwards the list; the look still exports.

**Explicit conversion form.** `openpbr.to_openpbr(material)` returns an `OpenPbrSurface` whose
`to_dict()` is JSON-serialisable (`name`, `shader`, `inputs`, `textures`, `colorspaces`,
`unmapped`, `notes`); `openpbr.from_document(...)` reads it back into a material through
`openpbr.from_openpbr(...)` — which is also the DCC capture entry point and returns
`OpenPbrCapture(material, unmapped, unknown, notes)`.

Tests: `tests/test_openpbr.py` (DCC-free: mapping, notes, emission, document, store workflow) and
`tests/dcc/openpbr_look.py` (the round trip in Maya, Blender, Houdini and 3ds Max).

## Specular/glossiness look profile

The same `.krsmt` payload also carries the classic specular/glossiness workflow. A material
using that workflow sets the `shader` hint to `specular_glossiness` (aliases:
`specularGlossiness`, `specgloss`, `specular_gloss`). The canonical bridge is:

| spec/gloss input | canonical channel | conversion |
|---|---|---|
| `diffuse` | `color` | direct (also accepted as `color`) |
| `glossiness` | `roughness` | `roughness = 1 - glossiness` |
| `specular` | `specular` | colour/scalar reflectance |
| `normal` | `normal` | direct |
| `emission` | `emission` | direct |
| `opacity` | `opacity` | direct |

`diffuse` and `glossiness` are accepted as aliases when such a material is captured; OpenPBR
materials continue to use `color`/`roughness` with the `openpbr` hint. A host that cannot express
one of these inputs reports it as an application note. Enigma renders both profiles through the
same Look pass, with glossiness converted to roughness and specular treated as an F0 colour.

## MaterialX interchange (`kur1ous.materialx`)

MaterialX is an interchange graph, not the canonical format: the `.krs*` wire format never depends
on it. `kur1ous.materialx` reads `.mtlx` documents (or in-memory `ElementTree` graphs) whose
`open_pbr_surface` or `standard_surface` shaders map through the OpenPBR profile above into
canonical `.krsmt` materials, and emits deterministic `.mtlx` documents from canonical materials
or an existing `.krsz` look. It uses the Python standard library's XML support — no MaterialX
runtime is required.

**Import.** `import_mtlx(source, texture_store=None, base_directory=None, name=None)` accepts a
file path, XML text, `Element`, or `ElementTree`, and returns a `MaterialXImport` whose
`materials` are `MaterialXMaterial` items (`material`, `surface`, `inputs`, `textures`, `unmapped`,
`unknown`, `unsupported_nodes`, `unresolved`, `notes`). `open_pbr_surface` inputs go straight to
`kur1ous.openpbr`; `standard_surface` inputs are mapped onto OpenPBR inputs first (base colour,
metalness, specular/roughness, transmission, subsurface, coat, sheen, thin film, emission,
opacity, normal/tangent, …). MaterialX `<image>` (and `<tiledimage>`) references — including a
simple `<normalmap>` wrapping an image — are resolved through `TextureStore` to content addresses
(the image is copied into the store's directory); with no store the existing file is still hashed
to its address. A missing file, a URL or `op:` reference, or a content address with no store is
kept as written and listed in `unresolved`/`notes`. A node driving an input that is not an image
(e.g. `mix`) is listed in `unsupported_nodes`/`notes`; inputs OpenPBR does not know are listed as
`unknown`.

**Export.** `export_mtlx(material, name=None, surface="open_pbr_surface", texture_store=None)`
converts through `kur1ous.openpbr` and writes a deterministic document (input order preserved,
image nodes first, `surfacematerial` last). Content-address texture references are resolved back to
file paths through `texture_store`; an address the store cannot resolve stays as written and is
reported in `unresolved`/`notes`. `surface="standard_surface"` emits the same material through the
standard-surface profile; canonical channels OpenPBR cannot express (`bump`, `displacement`) are
reported in `unmapped`/`notes`. `export_look_mtlx(look, resolver, …)` emits one document per bound
material of a `.krsz` look (missing bindings go to `missing`/`notes`), and
`write_look_mtlx(look, resolver, directory, …)` writes `<slot>.mtlx` files.

`tests/test_materialx.py` covers both surface profiles, content-addressed textures, `.krsmt` round
trips, unsupported nodes, unresolved textures, in-memory graphs and emission from a look.

**Host flows.** `DccPlugin.import_mtlx(path, texture_directory=None, notes=None)` imports a
document and builds each material through the host's `look_material` primitive (image
references resolved back to host paths; ``notes`` receives unmapped inputs, unsupported nodes,
unresolved textures and host channel notes). `DccPlugin.export_mtlx(directory, selection=None,
texture_directory=None, notes=None, surface="open_pbr_surface")` captures the scene with
`read_materials` and writes one `.mtlx` per material inside `directory`. Module wrappers
(`import_mtlx`, `export_mtlx`) exist in Maya, Blender, Houdini and 3ds Max, and the live hand-off
suite is `tests/dcc/materialx_look.py`.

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

- **MaterialX document adapter.** `kur1ous.materialx` for `.mtlx` documents is still proposed;
  the OpenPBR look profile below is the mapping it builds on. KTX2 payloads already travel as
  `.krstx` members and embed in `.krsc` bundles beside `.krsmt`.
- **Material layers and shader graphs.** Additions rather than changes: extra optional fields are
  ignored by older readers.
