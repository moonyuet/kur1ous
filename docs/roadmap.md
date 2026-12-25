# Roadmap — the content layers

This is the *content* architecture: which layers of scene data the `.krs*` family carries,
what exists today, and what each remaining layer needs. `docs/architecture.md` covers the
*stack* (DCC plugins → Python API → bindings → Rust core); this covers the payloads.

## Where the family stands

| Layer | Extension | Kind | State |
|---|---|---|---|
| Mesh / geometry | `.krsm` + `.krsgeo` | `0x02` | **done** — canonically hashed, corner UVs, per-face material slots, skin weights, per-vertex attributes, corner normals (bit 4), named UV sets (bit 5), verified in 2 DCCs (Blender, Houdini) |
| Look / material binding | `.krsz` | `0x03` | **done** — assignment + apply in 2 DCCs, `.krsmt` payloads, store-backed resolver, content-addressed textures, capture (DCC → look) in 2 DCCs, the overwrite flag in Houdini; OpenPBR look profile (2026-12-16), MaterialX `.mtlx` adapter and host flows (2026-12-20); Enigma render acceptance deferred to the satellite |
| Layout | `.krsly` | `0x07` | **done** — import in 2 DCCs, capture (DCC → file), a node can name a camera |
| Camera | `.krscam` | `0x08` | **done** — create/read in 2 DCCs, conversions in `dcc/camera.py`, placed by `import_layout` |
| Light rig | `.krsx` | `0x04` | **done** — v1 schema, fixture, Python API, and create/read in 2 DCCs; directional, point, area and dome (ambient) lights export, plus light `color_map` and colour temperature where hosts expose it (2026-12-19) |
| Rig / skeleton | `.krsr` | `0x09` | **done** — member, fixture, Python API, and create/read in both hosts, verified by a standing suite |
| Animation | `.krsa` | `0x0A` | **done** — member, binding, Python API, sampling, one format for joints and shape keys; capture in both hosts (Houdini as a cache), apply in Blender |
| Blend shapes | `.krsb` | `0x0E` | **done** — member, fixture, binding and Python API; shapes are per-vertex offsets a mesh is driven by |
| FX cache | `.krsf` | `0x0B` | **done** — format, Python API, fixture, bundled form, per-vertex attributes (`.krsgeo` bit 3), and `export_cache` verified in Blender and Houdini with matching canonical positions; point clouds and volume references are separate members |
| Point cloud | `.krspt` | `0x0C` | **done** — positions without polygons; a cache cannot hold one |
| Volume references | `.krsvol` | `0x11` | **done** — path plus content hash, hash is identity; `resolve` detects moves |
| Texture payload | `.krstx` | `0x12` | **done** — KTX2 bytes as a content-addressed member; embeds in `.krsc` beside `.krsmt` |
| Combo bundle | `.krsc` | `0x05` | **started** — member, manifest, verified bundle, Python API and fixtures, `export_combo` (capture or compose) that embeds geometry and materials, and a host-level bundle test in Blender |
| Library | `.krsl` | `0x06` | **done** — member, kind, unique-name and known-kind checks, Python API, fixture, bundled form, and `export_library` verified in Blender and Houdini |
| Reference layer | `.krsref` | `0x13` | **done** — external references by relative path, optional SHA-256 pin, nested namespaces and unloaded payloads; resolve reports ok/unloaded/missing/changed/invalid/cycle |

## Open work (the todo list)

**No open work remains as of 2026-12-20** — every planned item in this repository has landed.

Everything not done, in one place, so a session can pick the next thing without re-deriving it from
the sections. The detail lives in those sections; this is the index, and **the rule is that whatever
lands updates its own section and this list in the same commit** — the drift this document has
had to repair twice is what a second list would invite.

**Services and tooling**

The CLI is complete: `hash`, `inspect`, `diff`, `verify`, `plan`, `assign`. Supported DCC hosts in
this repository are **Blender** and **Houdini**.

**Prioritized fixes (2026-12-13 review)**

Urgent (P0/P1) fixes are landed: compressed bundle/CLI verification, `Cache`/`Library` bundle
manifest framing and order/size checks, `krsgeo` 255-byte string validation and empty-mesh UV sets,
PyO3 `bytes` returns (`container_payload`, cache/library bundles) and light validation, CLI
`inspect`/`plan`/`assign` matching, `Assigner.raise_if_incomplete`, `MaterialStore` sanitization and
`write_look`/`__getitem__`, `Rig.order` orphan subtrees, and shared/host DCC fixes (`_bake.py`
quaternion/scale extraction, `posed_transform`, `export_library` name, Houdini layout/cache/MaterialX/
look-reuse, Blender EditBone/data-textures/pose-bones).

The **Core robustness, validation & spec alignment** item landed 2026-12-20: `kur1ous-diff`
backtracks iteratively and refuses a table over 4M cells (the CLI reports the error), `rewrite_container`
bounds-checks the record table before allocating, cache byte totals saturate instead of overflowing,
`Shape::at` is overflow-safe with a Python negative-index guard, `blend`/`animation`/`rig`/`layout`
refuse non-finite values on encode, `Track::sample(NaN)` returns nothing and unsorted or duplicate
key times are refused, empty `attributes=[]`/`uv_sets=[]` normalize to absent, `krsly` omits the
identity transform, `krsb` refuses empty sets/unnamed shapes, a `hero_walk.krsa` fixture exists,
and workspace/fixture `Cargo.toml` indentation is clean. The specs and tests were updated with it.

The **Store, scripts & packaging polish** item landed 2026-12-20: `TextureStore` groups both
dot-named and underscore-named UDIM tiles and compares Windows paths with `normcase`; both deploy
scripts dry-run cleanly with no wheel present (the PowerShell script accepts comma-separated
`-Dcc`, honours `KUR1OUS_PYTHON`, and leaves no dry-run side effects; the shell script finds
macOS Blender's bundled Python and lists candidates newline-safely for paths with spaces); the
pre-push hook selects POSIX or Windows Python; `kur1ous.__version__` and the Blender add-on
version are 0.1.1; `test_layout_schema()` runs in the suite; and the leaked `mkdtemp` directories
are cleaned up.

The **Secondary DCC parity & live host verification** item landed 2026-12-20: Blender exact slot
material names on repeated instances, non-metre child-bone units, rest-orientation rotation
round-trips, evaluated depsgraph in `export_cache`, and `create_model_mesh` honoring the layout node
name in both hosts. The live suites pass in Blender and Houdini (including Houdini's layout-name
check and skin-weights round-trip). No planned open work remains.

The **installable DCC plugins** landed 2026-12-20: `plugins/blender/kur1ous_blender.py`
(Blender add-on entry point) and `plugins/houdini/Kur1ous.shelf` (Houdini shelf). Both expose the
shared 17-action catalogue in `python/kur1ous/dcc/plugin_actions.py`: models, layouts, looks,
lights, cameras, rigs, animation, MaterialX, combos and libraries. Both deploy scripts install the
matching plugin file after the wheel, and a dry run reports the planned destination. The Blender
add-on was installed and enabled in a temp profile; its generic action operator exported and
re-imported a model and exported MaterialX, and the original model operators still pass. The
Houdini shelf loaded 17 tools from the user toolbar. `tests/test_plugins.py` guards the artifacts
and the dispatcher DCC-free.

The **USD-style reference layer** landed 2026-12-20: a new member, kind
`0x13` / `.krsref`, mounts external `.krs*` files by path instead of embedding them.
References resolve relative to the containing layer, can nest (another `.krsref`),
carry an optional SHA-256 and size pin while staying live by default, and can be marked
`load: false` as unloaded payloads; `kur1ous.reference.resolve` reports namespaces and
`ok`/`unloaded`/`missing`/`changed`/`invalid`/`cycle` and refuses to follow cycles. The
Rust crate, PyO3 pair, Python module, `hero_scene.krsref` fixture and `tests/test_reference.py`
house the feature; `docs/krsref_spec.md` is its format spec. Overrides, variants and
expression evaluation are deliberately left out of v1.

**The plugin contract has a suite (2026-12-06).** `tests/test_plugin_conformance.py` is DCC-free: it
imports each registered host module, asserts the plugin instantiation, the primitives and the
inherited template methods, checks a resolver-less look explains the format gap, and proves a broken
plugin is refused. It runs in the gate and CI, and it is what makes a new host's gaps visible.

## Satellites (later, separate repositories)

Two pieces are designed but deliberately **not built here**: each is its own product with its own
release cadence, audience and dependencies, and neither should make this workspace heavier. They were
deferred on 2026-12-06; this section is where the decisions live so a future session does not re-derive
them. Nothing below is tracked as open work in this repository.

### `kur1ous-optics` — layered keys and visions

The security layer: content-addressed payloads stay in the family's formats, while **who can read
which layer** becomes explicit.

- **Key hierarchy.** `K_workspace` derives `K_layer` per layer (the layer-specific key) and one
  `K_view` per **role's ordered layer set** (the interlocking key). A payload's data key is sealed by
  both, so a role with a layer key but no matching view key cannot open it — that is the
  "double-encrypted" requirement, and the view transcript (every layer's root address) is what binds
  layers together and fails closed when a layer is swapped.
- **Addressing decision (pending).** Plaintext-hash addressing preserves dedupe and cross-file
  identity and leaks equality; ciphertext-hash hides equality and loses cross-user dedupe. The
  recommendation is plaintext-hash, documented, so the family's content addressing keeps working.
- **Custody (pending).** A passphrase-protected `<project>.krskeystore` is the recommendation
  (works with DCCs and CI); OS keystore and environment variables are the alternatives.
- **Roles (proposed).** `modeler` (geometry, layout), `look-dev` (geometry, look, materials),
  `lighter` (look, light), `animator` (rig, animation), `supervisor` (all + the chain key).
- **Shape.** Rust crate `kur1ous-optics` (hkdf, chacha20poly1305, zeroize) + PyO3 package + `seal`,
  `open`, `keystore grant` CLI. It consumes the `kur1ous` crates, pinned.
- **What stays here when it is built:** the envelope **contract** — a reserved record kind
  (`0x10` proposed) and a `docs/sealed_envelope.md` that fixes the bytes — plus a fake-envelope
  contract test with no crypto dependency, so this repository never gains one.
- **Limits to state plainly:** it protects data at rest and from other users on a share. It is not
  DRM: a user who can run the host app can see what that app renders, and keys in their memory are
  theirs.

### `kur1ous-enigma` — the visualizer and configurator

A GPU viewer for the family, and later the place where a role's "vision" is visible.

- **Backend:** wgpu 31 with **Vulkan as the primary backend**, falling back to Metal/DX12; headless
  rendering for tests, software Vulkan (lavapipe/SwiftShader) in CI. Raw Vulkan via `ash` remains
  possible as a later backend behind the render crate.
- **Shape:** `enigma-core` (members to a scene, no GPU, unit-tested), `enigma-render` (wgpu),
  `enigma-ui` (egui), and the `enigma` binary with a headless `render` command.
- **Phases.** 1: open a model/geometry/combo, orbit, per-face slot colours, an inspector of every
  record (kind, address, size, verification), golden-image tests. 2: layout, cameras, skeletons,
  animation and cache playback, store-resolved textures. 3: the configurator — layer toggles as
  a vision, slot look preview and editing, the library as a palette, and `kur1ous-optics` roles shown
  as locked or open layers.
- **Constraint:** GitHub runners have no GPU, so logic tests gate every push and visual tests run on
  software Vulkan (nightly, tolerant goldens).
- **MaterialX render acceptance:** when Enigma exists, render every channel of the OpenPBR /
  `standard_surface` MaterialX round trip (colour, roughness, metallic, specular, normal, emission,
  opacity) and keep unsupported nodes / unresolved textures reported. The adapter and host flows
  are in `kur1ous` (`kur1ous.materialx`, `DccPlugin.{import,export}_mtlx`,
  `tests/dcc/materialx_look.py`).

## Layer 1 — assets (content of one thing)

### Mesh — done

Geometry is content-addressed on its canonical binary form, so ASCII and binary agree; new data has
been added as **append-only sections** three times (corner UVs, face slots, skin weights, plus
per-vertex attributes), which is the mechanism every later layer reuses.

**Skin weights (flag bit 2) and per-vertex attributes (flag bit 3) are shipped:**

- Flag **bit 2** (`weights`) and flag **bit 3** (`attributes`) widen the decoder's flag mask to
  `!0b1111`, so readers accept both sections while older readers **refuse** files with bits they do
  not know rather than misreading trailing bytes.
- `weights: Option<Weights>` holds **joint names**, not indices into a rig: a mesh can then be
  bound without the rig present, and `.krsm`'s optional `rig` reference stays a hint rather than a
  dependency. Four influences per vertex as `indices: Vec<u16>` and `weights: Vec<f32>`.
- Validation on both sides: `indices.len() == weights.len() == 4 x vertex_count`, every index in
  range, every weight finite.
- `normalized()` drops an all-zero set, the way it drops all-zero `face_slots`: it states what
  absent states.

### Material — done

Everything on this list landed: `.krsmt` payloads, the store-backed resolver, textures by
content address, the `shader` hint selecting a host profile, and the overwrite flag in Houdini.

Material *application* is finished in both Blender and Houdini: in Houdini, slots come from
`shop_materialpath`, per-polygon assignment from `face_slots`, import rebuilds a Material SOP
plus Principled Shaders (or MaterialX/OpenPBR per profile); in Blender, slots map onto Principled
BSDF sockets and Image Texture nodes.

**Landed 2026-10-11 — the store.** `.krsmt` (`0x0D`) gives a material definition a serialised
form whose content address **is** the hash a `.krsz` binding carries. `container_hash` in the
binding is the generic address reader that made `material_hash` computable at all, and
`kur1ous.store.MaterialStore` indexes payloads by address and drops into
`import_look(look, store)` with no adapter, because `resolve_material` now normalises a
payload-shaped answer.

**Completed items:**

1. ~~**A bound look fixture.**~~ **Done 2026-10-11.** `hero_day_materials()` in
   `kur1ous-fixtures` writes `skin`/`cloth`/`eyes` `.krsmt` payloads beside the look, and
   `hero_day.krsz` binds their real addresses. `tests/test_material_store.py` proves a
   `MaterialStore` over `tests/fixtures` finds nothing missing for it.
2. ~~**Texture payloads.**~~ **Done 2026-10-11.** `kur1ous.store.TextureStore` addresses any
   texture file by the SHA-256 of its bytes, and a `MaterialStore` built with one hands hosts
   materials whose `textures` are **paths**, so nothing downstream knows about addresses.
3. ~~**A payload producer on the way out.**~~ **Done 2026-10-11 in Blender and Houdini.**
   **Blender** implements `read_materials`: a channel is a Principled BSDF input socket's default,
   a texture is the Image Texture node wired into it, and a material with no Principled node is
   skipped rather than guessed at. `tests/dcc/blender_look_export.py` verifies it against the
   writer. **Houdini** implements `read_materials`, reading `/mat` back through the same profile
   table that writes it — channels from their parms, textures from the texture parm or wired image
   node, and the profile name as the payload's `shader` hint. `tests/dcc/houdini_look_export.py`
   verifies Principled and MaterialX round trips against a fresh store.
   `DccPlugin.export_look(path)` writes the look and a `.krsmt` per material to
   `<look>_materials/` and returns the store.
4. ~~**Make `shader` mean something.**~~ **Done 2026-10-11.** `profile_for_material` selects the
   requested host profile in Houdini, and falls back to the default **with a note** when a hint is
   unrecognised. Blender has one material type, so a hint there is a no-op by construction.
5. ~~**Decisions still open.**~~ **Resolved 2026-10-11.** *Specular*: Houdini Principled applies
   it to `reflect` with a note, MaterialX reports it as unexpressible. *Overwriting*: Houdini takes
   `reuse_existing=False` to build beside the artist's material (`skin_2`) instead of replacing it.

- **Applying a look touches only the slots it names.** A store and `import_look` leave a material
  for an unmentioned slot alone, which the unbound-slot checks assert.

### OpenPBR and MaterialX interchange — profiles, adapter and host flows done; Enigma acceptance deferred

OpenPBR is the material model; MaterialX is one interchange graph that can carry it. Neither
replaces `.krsmt`/`.krsz`: the `.krs*` family stays canonical, and both are conversion targets for
the look workflow.

**Landed (2026-12-16): the OpenPBR look profile.** `kur1ous.openpbr` maps the canonical channels
to OpenPBR inputs and reports every other OpenPBR input the canonical model cannot carry in
`OpenPbrCapture.unmapped` with notes; it also has a JSON document form. Both hosts apply and capture
it (Houdini `mtlxopen_pbr_surface` and Blender's Principled BSDF as its adapter), and
`export_look(..., notes=...)` forwards the unmapped notes while resolving textures to content
addresses. `tests/dcc/openpbr_look.py` verifies the round trip in both hosts and
`tests/test_openpbr.py` the DCC-free profile.

**MaterialX adapter — done (2026-12-20)**

`kur1ous.materialx` reads `.mtlx` documents or in-memory ElementTree graphs (stdlib XML, no
MaterialX runtime dependency): `open_pbr_surface` inputs go straight through `kur1ous.openpbr`,
`standard_surface` inputs are mapped onto OpenPBR inputs first, `<image>`/`<tiledimage>` (and a
simple `<normalmap>` wrapping an image) resolve through `TextureStore` to content addresses,
unsupported nodes and unresolved textures are listed with notes, and `.krsmt` round trips are
covered by `tests/test_materialx.py`. Deterministic `.mtlx` is emitted per material or per
`.krsz` look (`export_mtlx`, `export_look_mtlx`, `write_look_mtlx`). Host-side `.mtlx` flows
landed in both Blender and Houdini: `DccPlugin.import_mtlx` builds host materials through each
host's `look_material` and `DccPlugin.export_mtlx` captures via `read_materials` and writes one
`.mtlx` per material, with the live hand-off suite `tests/dcc/materialx_look.py`. Render acceptance
belongs to the deferred `kur1ous-enigma` satellite.

### Skinning — done in Blender and Houdini, with an acceptance test

**Capture and apply.** Each host keys weights off joint **names in vertex order**, which is what the
`.krsgeo` section carries: Blender's vertex groups and Houdini's `boneCapture` point attribute
(pairs of `(index, weight)`, the index referring to the skeleton's point order).

**The acceptance test** — `tests/dcc/skin_deform.py` — passes in Blender; Houdini checks the
weights round-trip in the same suite and skips the pose step because its joints are node code.

**Designs that paid off**

- **The unit factor is derived, not tabulated.** Each host reports where it put the fixture's hip.
- **Positions are compared sorted.** Hosts' primitives order their vertices differently, so an
  index-by-index comparison would measure primitive ordering rather than deformation.
- **A sentinel, because hosts swallow failures.** Blender can exit **0 with a traceback and no
  result**, so the test prints `SKIN-DEFORM-OK`, fails on its own exception, and fails when no
  checks ran at all.
- **The rectangular payload forces padding in every host.**
- **A bone matrix carries its rest orientation.** A pose is the world-frame delta composed with the
  bone's rest matrix, not the local matrix composed onto the parent's pose.

### Animation — both hosts capture, Blender applies

| host | capture | apply |
| --- | --- | --- |
| Blender | a bake through `read_skeleton`'s inverse | `key_transform` + the shared flow; suite passes |
| Houdini | a **cache**: step the frames, let the SOP cook, read the skeleton | out of scope, and that is the decision below |

The vocabulary is settled and tested end to end: `translations.x|y|z`, `rotations.qw|qx|qy|qz`,
`scales.x|y|z`, targets as names so a joint and a shape key share one format, **quaternions** rather
than euler, an explicit span and a recorded fps, and `frame_of` refusing to guess a rate.

**Decided: Houdini captures as a cache and does not apply.** Its joints are a SOP's cooked points,
so a bake is what its animation naturally is rather than a workaround — and a baked
`UsdSkel.Animation` is the same shape. `read_animation` steps the frames and emits canonical
channels; `animation_targets` raises, because there is no per-joint handle to return.

**`bezier` — decided 2026-12-06: linear, and said so.** Sampling is linear between keys because
auto-tangent laws and handle encodings differ across hosts. Revisiting it is a v2 format decision.

### Rules this arc produced

- **Read the region before patching it.** Every successful patch used a verified anchor.
- **Never filter host output.** Unfiltered logs catch exceptions like `hou.OperationFailed` that do
  not contain the word `Error`.
- **Payload bytes are canonical, so decoding a blob is not an import.** Conversion belongs to the
  import side, where the direction is known.
- **A host that evaluates lazily needs a refresh before the capture.** Blender's per-frame hook
  needs a depsgraph update (`view_layer.update()`).
- **An index is an ordering, not an identity.** Key geometry comparisons by position.
- **A bone matrix carries its rest orientation.**

### Camera — done, Blender and Houdini

`kur1ous-camera` (`0x08`), the PyO3 binding, `kur1ous.camera`, the spec and a fixture are all in
place and tested.

1. ~~**DCC import/export.**~~ **Done 2026-10-11 in Blender and Houdini.** Blender uses millimetres
   for `lens` and `sensor_width` with clips in scene units (and `view_layer.update()` before reading
   `matrix_world`); **Houdini's `aperture` is millimetres, not inches**, and it carries
   `projection` (`0` perspective, `1` orthographic).
2. ~~**Field review.**~~ **Decided 2026-10-11:** the v0.1 set stands; sensor height, lens shift,
   shutter, focus distance and anamorphic squeeze are a deliberate v0.2 addition recorded in
   `docs/krscam_spec.md`.
3. ~~**Layout interaction.**~~ **Done 2026-10-11.** `LayoutNode` carries an optional `camera`, and
   `import_layout` places it from the single `.krscam` beside the layout. The created node is named
   after the layout node.
4. ~~**`python/kur1ous/dcc/camera.py`**~~ **Done 2026-10-11.** Holds shared pure-Python camera unit
   and FOV/focal conversions with tests.

### Rig — done 2026-10-11

`kur1ous-rig` (kind `0x09`, `.krsr`) carries named joints with parent-by-name and local canonical
transforms. `hero_rig.krsr` ships beside the other fixtures, `python/kur1ous/rig.py` provides
`Rig.order()`, and `tests/test_rig.py` covers round trips and hierarchy rules.

**Host integration is done in Blender and Houdini.** `open_skeleton` returns an **armature object**
in Blender and an **accumulator** in Houdini (where joints materialize inside a Python SOP).
`tests/dcc/rig_roundtrip.py` proves the fixture round-trips in both hosts.

### FX cache — done

Where content addressing pays off: a cache is geometry over time, and **identical frames store
once**. A 100-frame cache of a mostly-static object costs one payload, not 100.

**The format** — `kur1ous-cache`, kind `0x0B`:

- **The manifest carries no payload bytes.** `frames: [{time, geometry, size}]` names a `.krsgeo`
  payload per frame by content address.
- **Compression belongs to the store, not the payload.** The address is the SHA-256 of the
  *uncompressed* form.
- **Canonical seconds, strictly increasing.** An empty cache, a repeated time and a non-finite
  time are refused before a byte is written.
- `authored_bytes` / `stored_bytes` / `dedupe_factor` make the dedupe claim checkable.

**Per-vertex attributes (2026-12-06).** `.krsgeo` bit 3 carries named attributes `(name, width,
floats)` in vertex order.

**Bundled form (2026-12-06).** `Cache::bundle` / `unpack` pack and verify the manifest plus each
distinct payload once.

**Blender and Houdini capture (2026-12-06).** Both run `tests/dcc/cache_capture.py` through the
shared `export_cache`: thirteen frames over one payload when still (one blob named by the frame
addresses), thirteen payloads when moving, with matching canonical positions.

### Layout — done, both directions

`export_model(..., layout=True)` captures the hierarchy as a `.krsly` beside the fan-out — one
node per mesh, `model` = the `.krsm` stem, `parent` = the parent's node name when that parent is
in the set, and the **local** transform in canonical space. `import_layout` applies it parents
first, creating an empty for a node with no model, and `plan_look_for_layout` fans one look across
every placement keyed by node name.

### Combo (`.krsc`) — started

A combo is **one file that holds a model and the look and light that finish it**: record 0 is the
manifest and records 1..N are the payloads it names, each under its own kind (`0x05` / `0x0F` /
`.krsmt`). `export_combo` captures or composes and embeds geometry and materials when every binding
resolves. `tests/dcc/combo_bundle.py` verifies it in Blender.

### Library (`.krsl`) — done

A library (kind `0x06`) is a named collection of presets (`.krsz`, `.krsx`, `.krsmt`) with unique
names, authored order, known kinds, and bundled form (`Library::bundle` / `unpack`).
`export_library` is verified in **Blender and Houdini** (`tests/dcc/library_palette.py`).

## Layer 3 — services and tooling

| Concern | State | Note |
|---|---|---|
| mmap reader, SHA-256, index record | done | |
| Store-backed resolver | **done** | `.krsmt` payloads indexed by address |
| Texture addressing | **done** | files addressed by SHA-256; KTX2 payloads travel as `.krstx` and embed in `.krsc` |
| OpenPBR look profile | **done** | `kur1ous.openpbr` maps canonical channels to OpenPBR inputs with notes; adapters in Blender and Houdini (`tests/dcc/openpbr_look.py`) |
| MaterialX adapter | **done** | `kur1ous.materialx` reads/emits `.mtlx` (`open_pbr_surface`/`standard_surface`) with content-addressed textures; host flows in Blender and Houdini (`tests/dcc/materialx_look.py`) |
| Payload compression | **done** | transparent zlib per-record compression preserving the uncompressed SHA-256 address |
| Installable DCC plugins | **done** | `plugins/` holds the Blender add-on and Houdini shelf over the 17-action catalogue in `kur1ous.dcc.plugin_actions` |
| Canonical time | **done** | `.krsa` and `.krsf` carry canonical seconds |
| Plugin architecture | **done** | `kur1ous.host` base layer + `DccPlugin` registry + per-host `blender/` and `houdini/` packages |
| Pre-push gate | **done** | `.githooks/pre-push` and `.github/workflows/ci.yml` run `cargo test --workspace`, all `tests/test_*.py`, and `ruff` |
| CLI | **done** | `hash`, `inspect`, `diff`, `verify`, `plan`, and `assign` |
| `docs/architecture.md` | **current** | covers crates, `kur1ous.host`, `dcc/blender/` & `dcc/houdini/`, bundle pattern, canonical space, and testing gate |

## Kind codes and extensions to allocate

| Kind | Extension | Member | Status |
|---|---|---|---|
| `0x05` | `.krsc` | Combo bundle | **taken** |
| `0x06` | `.krsl` | Library | **taken** |
| `0x08` | `.krscam` | Camera | **taken** |
| `0x09` | `.krsr` | Rig / skeleton | **taken** |
| `0x0A` | `.krsa` | Animation | **taken** |
| `0x0B` | `.krsf` | FX cache manifest | **taken** |
| `0x0C` | `.krspt` | Point cloud | **taken** |
| `0x0D` | `.krsmt` | Material payload | **taken** |
| `0x0E` | `.krsb` | Blend shapes | **taken** |
| `0x0F` | `.krsgeo` | Geometry payload (inside bundles) | **taken** |
| `0x11` | `.krsvol` | Volume references | **taken** |
| `0x12` | `.krstx` | KTX2 texture payload | **taken** |
| `0x13` | `.krsref` | Reference layer | **taken** |

Every allocated kind is taken. `0x10` stays reserved for the sealed-envelope proposal in
`kur1ous-optics`.

## Recommended order

All planned items are done:

1. **Skeleton host integration** — done in Blender and Houdini (`tests/dcc/rig_roundtrip.py`).
2. **Blend shapes (`.krsb`)** — done, kind `0x0E`, with `hero_blend.krsb` fixture.
3. **Skin weights** — done in Blender (vertex groups) and Houdini (`boneCapture`).
4. **Deformed-vertex acceptance test** — `tests/dcc/skin_deform.py` passes in Blender and verifies
   weight round-trips in Houdini.
5. **Animation (`.krsa`)** — capture in Blender and Houdini (cache), apply in Blender.
6. **Combo bundle (`.krsc`)** — verified in Blender (`tests/dcc/combo_bundle.py`).
7. **Library (`.krsl`)** — verified in Blender and Houdini (`tests/dcc/library_palette.py`).
8. **FX cache (`.krsf`)** — verified in Blender and Houdini (`tests/dcc/cache_capture.py`).
9. **Light rig (`.krsx`)** — create/read in Blender and Houdini (`tests/dcc/light_roundtrip.py`).
   Blender has no dome light object: imported domes use its `AREA` adapter and read back as `area`.
10. **Tooling** — CLI (`hash`, `inspect`, `diff`, `verify`, `plan`, `assign`) complete.
11. **OpenPBR look profile** — done (`kur1ous.openpbr`, `tests/dcc/openpbr_look.py`).
12. **MaterialX adapter** — done (`kur1ous.materialx`, `tests/dcc/materialx_look.py`).
13. **Installable DCC plugins** — Blender add-on and Houdini shelf over the 17-action catalogue.
14. **USD-style reference layer (`.krsref`, `0x13`)** — done, with nested namespaces, byte pins,
    unloaded payloads, and cycle detection.

## Decisions that block work

1. **Layout bake semantics** — *settled*: object space plus layout-driven placement via
   `export_model(..., layout=True)`; `bake="world"` restores world-baked blobs.
2. **Camera fields** — *settled*: the v0.1 set stands in Blender and Houdini; later fields are a
   version bump.
3. **Skin weights** — *settled*: append-only section behind `.krsgeo` flag bit 2, joints by name.
4. **Animation exchange** — *settled*: baked samples in `.krsa`; `bezier` is sampled linearly.
5. **Cache compression and VDB** — *settled*: compression belongs to the store; volumes are
   referenced via `.krsvol` (`0x11`).
6. **Material store shape** — *settled*: `.krsmt` payloads plus `MaterialStore` / `TextureStore`,
   and KTX2 binary payloads as `.krstx` (`0x12`).
7. **Houdini shader backend** — *settled*: pluggable profiles, Principled by default, MaterialX and
   OpenPBR available per call.
8. **Plugin API stability** — keep `kur1ous.host` + `DccPlugin` as the shared extension point with
   `tests/test_plugin_conformance.py` guarding every registered host.
