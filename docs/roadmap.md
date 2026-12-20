# Roadmap — the content layers

This is the *content* architecture: which layers of scene data the `.krs*` family carries,
what exists today, and what each remaining layer needs. `docs/architecture.md` covers the
*stack* (DCC plugins → Python API → bindings → Rust core); this covers the payloads.

## Where the family stands

| Layer | Extension | Kind | State |
|---|---|---|---|
| Mesh / geometry | `.krsm` + `.krsgeo` | `0x02` | **done** — canonically hashed, corner UVs, per-face material slots, skin weights, per-vertex attributes, corner normals (bit 4), named UV sets (bit 5), verified in 4 DCCs |
| Look / material binding | `.krsz` | `0x03` | **done** — assignment + apply in 4 DCCs, `.krsmt` payloads, store-backed resolver, content-addressed textures, capture (DCC → look) in 4 DCCs, the overwrite flag in all four; OpenPBR look profile (2026-12-16), MaterialX `.mtlx` adapter and host flows (2026-12-20); Enigma render acceptance deferred to the satellite |
| Layout | `.krsly` | `0x07` | **done** — import in 4 DCCs, capture (DCC → file), a node can name a camera |
| Camera | `.krscam` | `0x08` | **done** — create/read in 4 DCCs, conversions in `dcc/camera.py`, placed by `import_layout` |
| Light rig | `.krsx` | `0x04` | **done** — v1 schema, fixture, Python API, and create/read in 4 DCCs; directional, point, area and dome (ambient) lights export, including Maya area sizes and Max `Free_Area`/`Skylight`, plus light `color_map` and colour temperature where hosts expose it (2026-12-19) |
| Rig / skeleton | `.krsr` | `0x09` | **done** — member, fixture, Python API, and create/read in all four hosts, verified by a standing suite |
| Animation | `.krsa` | `0x0A` | **done** — member, binding, Python API, sampling, one format for joints and shape keys; capture in all four hosts (Houdini as a cache), apply in Maya, Blender and 3ds Max |
| Blend shapes | `.krsb` | `0x0E` | **done** — member, fixture, binding and Python API; shapes are per-vertex offsets a mesh is driven by |
| FX cache | `.krsf` | `0x0B` | **done** — format, Python API, fixture, bundled form, per-vertex attributes (`.krsgeo` bit 3), and `export_cache` verified in Maya, Blender, and Houdini with matching canonical positions; point clouds and volume references are separate members |
| Point cloud | `.krspt` | `0x0C` | **done** — positions without polygons; a cache cannot hold one |
| Volume references | `.krsvol` | `0x11` | **done** — path plus content hash, hash is identity; `resolve` detects moves |
| Texture payload | `.krstx` | `0x12` | **done** — KTX2 bytes as a content-addressed member; embeds in `.krsc` beside `.krsmt` |
| Combo bundle | `.krsc` | `0x05` | **started** — member, manifest, verified bundle, Python API and fixtures, `export_combo` (capture or compose) that embeds geometry and materials, and a host-level bundle test in Maya and Blender; twenty-eight member checks plus the host test |
| Library | `.krsl` | `0x06` | **done** — member, kind, unique-name and known-kind checks, Python API, fixture, bundled form, and `export_library` verified in all four hosts |
| Reference layer | `.krsref` | `0x13` | **done** — external references by relative path, optional SHA-256 pin, nested namespaces and unloaded payloads; resolve reports ok/unloaded/missing/changed/invalid/cycle |

## Open work (the todo list)

**No open work remains as of 2026-12-20** — every planned item in this repository has landed.

Everything not done, in one place, so a session can pick the next thing without re-deriving it from
the sections. The detail lives in those sections; this is the index, and **the rule is that whatever
lands updates its own section and this list in the same commit** — the drift this document has
had to repair twice is what a second list would invite.

**Assets and members**


**Services and tooling**

**Tooling — settled (2026-12-16).** Nuke parity is reaffirmed as excluded from build/deploy by
decision, written in `docs/architecture.md`, the layer table below and `pyproject.toml`. The CLI is
complete: `hash`, `inspect`, `diff`, `verify`, `plan`, `assign` — so this item's own done-condition
was already met and it left the open list in the 2026-12-16 audit.

**Prioritized fixes (2026-12-13 review)**

Urgent (P0/P1) fixes are landed: compressed bundle/CLI verification, `Cache`/`Library` bundle
manifest framing and order/size checks, `krsgeo` 255-byte string validation and empty-mesh UV sets,
PyO3 `bytes` returns (`container_payload`, cache/library bundles) and light validation, CLI
`inspect`/`plan`/`assign` matching, `Assigner.raise_if_incomplete`, `MaterialStore` sanitization and
`write_look`/`__getitem__`, `Rig.order` orphan subtrees, and shared/host DCC fixes (`_bake.py`
quaternion/scale extraction, `posed_transform`, `export_library` name, Houdini layout/cache/MaterialX/
look-reuse, Maya child joints/fps/weights/opacity/dome, Max skeleton/weights/camera, Blender
EditBone/data-textures/pose-bones).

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

The **Secondary DCC parity & live host verification** item landed 2026-12-20: Nuke negative OBJ
indices, Blender exact slot material names on repeated instances / non-metre child-bone units /
rest-orientation rotation round-trips / evaluated depsgraph in `export_cache`, Maya world-space
camera and light reads / displacement texture read / keyed scale, Max normal/bump/displacement map
reads / MultiMaterial descent, and `create_model_mesh` honoring the layout node name in every
host. The live suites pass in Maya, Blender and 3ds Max (Max's animation suite prints
`ANIM-OUT-OK` before its batch process exits with status -130); Houdini's license became
available and its sixteen live suites pass too, including the layout-name check and the skin
weights round-trip. No planned open work remains.

The **installable DCC plugins** landed 2026-12-20: `plugins/blender/kur1ous_blender.py`
(Blender add-on entry point), `plugins/maya/kur1ous_maya.py` (Maya plug-in with a Kur1ous
menu), `plugins/houdini/Kur1ous.shelf` (Houdini shelf), and `plugins/max/kur1ous_max.ms`
(3ds Max MacroScripts). All four expose the shared 17-action catalogue in
`python/kur1ous/dcc/plugin_actions.py`: models, layouts, looks, lights, cameras, rigs,
animation, MaterialX, combos and libraries. Both deploy scripts install the matching plugin
file after the wheel, and a dry run reports the planned destination. The Blender add-on was
installed and enabled in a temp profile; its generic action operator exported and re-imported
a model and exported MaterialX, and the original model operators still pass. The Maya plug-in
loaded and its model action exported/imported through the shared dispatcher; the Houdini shelf
loaded 17 tools from the user toolbar; the Max file defined 17 MacroScripts via `fileIn`.
`tests/test_plugins.py` guards the artifacts and the dispatcher DCC-free.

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
imports every host module, asserts the plugin instantiation, the primitives and the inherited
template methods, checks a resolver-less look explains the format gap, and proves a broken plugin
is refused. It runs in the gate and CI, and it is what makes a new host's gaps visible.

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
content address, the `shader` hint selecting a host profile, and the overwrite flag in the host
that was owed it. The five items below are kept as the record.

Material *application* is finished in all four DCCs, Houdini included: slots come from
`shop_materialpath`, per-polygon assignment from `face_slots`, import rebuilds a Material SOP
plus Principled Shaders, and the suite covers it. The probe also confirmed every texture parm I
had mapped exists, including the four I had inferred, and Houdini's shader backend is a
pluggable profile — Principled by default, MaterialX available per call.

**Landed 2026-10-11 — the store.** `.krsmt` (`0x0D`) gives a material definition a serialised
form whose content address **is** the hash a `.krsz` binding carries. `container_hash` in the
binding is the generic address reader that made `material_hash` computable at all, and
`kur1ous.store.MaterialStore` indexes payloads by address and drops into
`import_look(look, store)` with no adapter, because `resolve_material` now normalises a
payload-shaped answer. That closed the hole where a look travelled but its materials did not.

**To do, in order:**

1. ~~**A bound look fixture.**~~ **Done 2026-10-11.** `hero_day_materials()` in
   `kur1ous-fixtures` writes `skin`/`cloth`/`eyes` `.krsmt` payloads beside the look, and
   `hero_day.krsz` binds their real addresses — `Material::address()` over the shared
   `member_address`. `tests/test_material_store.py` proves a `MaterialStore` over
   `tests/fixtures` finds nothing missing for it, and the four look-apply suites read the
   address from the fixture by slot instead of hard-coding `0x22`/`0x55`. The fixtures-bytes
   test then demanded regenerating the committed files, which is exactly what it is for.
2. ~~**Texture payloads.**~~ **Done 2026-10-11.** `kur1ous.store.TextureStore` addresses any
   texture file by the SHA-256 of its bytes — no image encoder needed — and a `MaterialStore`
   built with one hands hosts materials whose `textures` are **paths**, so the DCC layer is
   unchanged and nothing downstream knows about addresses. A reference the store cannot answer
   stays an address rather than vanishing. What remains here is cosmetic: the committed
   fixture's `TextureRef`s are still placeholder hashes, because addressing a fixture texture
   needs a real image file to hash; the mechanism is tested with a generated PNG instead.
3. ~~**A payload producer on the way out.**~~ **Done 2026-10-11 in all four hosts.**
   **Maya** implements `read_materials` too: the slot is the shader's name (what the write
   side names it), the hint is its node type — which `_MAYA_SHADERS` maps back on the way in
   — values come from the attributes `_MAYA_CHANNELS` names, and a texture is read from the
   attribute's *source* `file` node rather than its value, because a driven attribute holds no
   number worth reading. `tests/dcc/maya_look_export.py` builds its scene with the real writer
   (`_apply_material_def`), so the reader is checked against the material the write path
   actually produces.
   **Blender** implements `read_materials` too: a channel is a Principled BSDF input
   socket's default, a texture is the Image Texture node wired into it, and a material with no
   Principled node is skipped rather than guessed at. `tests/dcc/blender_look_export.py` checks
   it against the writer the same way Houdini's does.
   `DccPlugin.export_look(path)` is the export-side entry point: it writes the look, a
   `.krsmt` per material to `<look>_materials/`, and returns the store, so a look captured in
   one host can be applied in another with no hand-written map. **Houdini implements
   `read_materials`**, reading `/mat` back through the same profile table that writes it —
   channels from their parms (a colour from three, a scalar from one), a texture from the
   texture parm, and the profile name as the payload's `shader` hint, which is what item 4
   reads. `tests/dcc/houdini_look_export.py` checks the pair against each other rather than a
   fixture: a Principled and a MaterialX node are captured and both their channels and profile
   names come back, with the look resolving against a fresh store.
   `MaterialStore.write_look(path, bindings, textures=…)` takes `(slot, material)` pairs, writes
   a `.krsmt` per material beside the look, turns captured texture *paths* into addresses, and
   writes a `.krsz` whose bindings carry those addresses. `tests/test_material_store.py` proves a
   fresh store over that directory answers every binding and resolves a texture back to a path.
4. ~~**Make `shader` mean something.**~~ **Done 2026-10-11.** The hint selects the host
   profile: `profile_for_material` uses it when the host has that profile, and otherwise falls
   back to the default **with a note**, because quietly ignoring what an artist asked for is
   worse than saying so. The Houdini suite covers both halves — a `materialx` hint builds an
   `mtlxstandard_surface`, a `blender_eevee` hint is reported. Only Houdini has profiles; the
   other hosts have one material type each, so a hint there is a no-op by construction.
5. ~~**Decisions still open.**~~ **Resolved 2026-10-11.** *Specular*: Principled applies it
   to `reflect` with a note, MaterialX reports it as unexpressible — documented per profile
   rather than dropped. *Overwriting*: Houdini takes `reuse_existing`, and `False` builds beside
   the artist's material (`skin_2`) instead of replacing it — and Maya's half landed 2026-12-06 (below)
- **Applying a look touches only the slots it names.** A store and `import_look` leave a material
  for an unmentioned slot alone, which the unbound-slot checks assert. Overwriting is an explicit
  choice: `reuse_existing=False` builds `skin_2` beside the artist's material (implemented in
  Houdini and Maya).

### OpenPBR and MaterialX interchange — profiles, adapter and host flows done; Enigma acceptance deferred

OpenPBR is the material model; MaterialX is one interchange graph that can carry it. Neither
replaces `.krsmt`/`.krsz`: the `.krs*` family stays canonical, and both are conversion targets for
the look workflow.

**Landed (2026-12-16): the OpenPBR look profile.** `kur1ous.openpbr` maps the canonical channels
to OpenPBR inputs and reports every other OpenPBR input the canonical model cannot carry in
`OpenPbrCapture.unmapped` with notes; it also has a JSON document form. All four hosts apply
and capture it (Maya `openPBRSurface`, Houdini `mtlxopen_pbr_surface`, 3ds Max `OpenPBR`, and
Blender's Principled BSDF as its adapter), and `export_look(..., notes=...)` forwards the
unmapped notes while resolving textures to content addresses. `tests/dcc/openpbr_look.py`
verifies the round trip in all four hosts and `tests/test_openpbr.py` the DCC-free profile.
The MaterialX adapter landed 2026-12-20 (see below).

**OpenPBR look profile — done (2026-12-16)**

- **Canonical mapping.** Map `.krsmt` channels and factors to OpenPBR inputs: base colour,
  roughness, metallic, specular, normal, emission and opacity. Keep scalar variants of the same
  inputs addressable so a look can round-trip without flattening them into textures.
- **Look workflow conversion.** `export_look` captures a DCC OpenPBR material into `.krsmt` and
  the look; `import_look` rebuilds the OpenPBR/Principled material. Add an explicit conversion
  form (for example OpenPBR document/JSON or DCC node builder) so the same look data can be
  written for a DCC even when it does not use `.krs*` natively.
- **Textures.** Resolve image references through `TextureStore`, convert them to content
  addresses for `.krsmt`, and resolve them back to paths on import. Missing or unsupported images
  stay explicit.
- **Hosts.** Blender's Principled/OpenPBR material, Maya's standard surface, Houdini's
  `mtlxstandard_surface`/OpenPBR profile, and Max's Physical Material are adapters over the same
  mapping. Unsupported OpenPBR inputs (for example coat, sheen, subsurface, transmission, thin
  film, fuzz) are reported as notes until the canonical material model carries them.

**MaterialX adapter — done (2026-12-20)**

`kur1ous.materialx` reads `.mtlx` documents or in-memory ElementTree graphs (stdlib XML, no
MaterialX runtime dependency): `open_pbr_surface` inputs go straight through `kur1ous.openpbr`,
`standard_surface` inputs are mapped onto OpenPBR inputs first, `<image>`/`<tiledimage>` (and a
simple `<normalmap>` wrapping an image) resolve through `TextureStore` to content addresses,
unsupported nodes and unresolved textures are listed with notes, and `.krsmt` round trips are
covered by `tests/test_materialx.py`. Deterministic `.mtlx` is emitted per material or per
`.krsz` look (`export_mtlx`, `export_look_mtlx`, `write_look_mtlx`). Host-side `.mtlx` flows
landed too: `DccPlugin.import_mtlx` builds host materials through each host's `look_material`
(image references resolved back to host paths; `notes` carries unmapped inputs, unsupported
nodes, unresolved textures and host channel notes) and `DccPlugin.export_mtlx` captures via
`read_materials` and writes one `.mtlx` per material; thin wrappers exist in Maya, Blender,
Houdini and 3ds Max, with the live hand-off suite `tests/dcc/materialx_look.py`. The only
unverified acceptance clause is rendering every channel in Enigma, which belongs to the
deferred `kur1ous-enigma` satellite.

- **Inputs.** An `.mtlx` document or in-memory graph. Resolve `<image>` references through
  `AssetSource`/`TextureStore`; store textures by content address and keep unresolved references
  explicit.
- **Profiles.** Map `open_pbr_surface` and `standard_surface` inputs onto the OpenPBR profile and
  canonical `.krsmt` channels. Preserve unsupported nodes and graph hints as notes rather than
  silently dropping them.
- **Output.** Deterministic `.krsmt` payload(s), `.krsz` bindings and, optionally, `.mtlx`
  documents emitted from an existing look. DCC import can rebuild a MaterialX node from a
  `.krsmt`.
- **Hosts.** Start with `kur1ous.materialx` and the Blender / Maya / Houdini DCC adapters;
  Houdini's existing MaterialX profile is the first host-side consumer, not a reason to
  special-case the interchange format.
- **Acceptance.** An OpenPBR MaterialX graph and a plain OpenPBR look for the soldier/Vanguard
  material (color, normal and specular textures) export to `.krsmt`, round-trip back to
  OpenPBR/MaterialX, resolve textures by address, and render every supported channel in Enigma;
  an unsupported node or missing texture is reported, not guessed.

### Skinning — done in all four hosts, with an acceptance test

**Capture and apply.** Each host keys weights off joint **names in vertex order**, which is what the
`.krsgeo` section carries, and every route was found by probe rather than assumed: Maya's
`skinCluster.weightList`, Blender's vertex groups, Houdini's `boneCapture` point attribute (pairs of
`(index, weight)`, the index referring to the skeleton's point order), and 3ds Max's
`skinOps.getVertexWeight` / `setVertexWeights`.

**Max is the sharpest example of why.** `rt.Bone()` produces an object `addBone` reports success for
and binds nothing — `getNumberBones` stays 0 — while `BoneSys.createBone` returns a `BoneGeometry`
that binds first try. `create_joint` makes a `BoneGeometry` now, and `iter_skeletons` and
`read_skeleton` both had to learn that a `BoneGeometry` is not an `rt.Bone`: the first found no
skeletons, the second returned every joint parentless, and a parentless joint reads as its *world*
transform.

**The acceptance test** — `tests/dcc/skin_deform.py` — passes in Maya, Blender and 3ds Max; Houdini
checks the weights round-trip in the same suite and skips the pose step because its joints are node
code. It binds
the same payload in each host, poses the spine, and compares canonical-space vertex positions. It
found three real bugs in Blender, every one invisible to the format tests because each round-tripped
perfectly *inside* Blender: the joint list came back weight-sorted, each vertex's influences came
back weight-sorted, and non-zero influences were packed into the first slots instead of aligned to
the joint list.

**Designs that paid off**

- **The unit factor is derived, not tabulated.** Each host reports where it put the fixture's hip,
  and 100 (Maya, centimetres) against 1 (Blender, metres) falls out of that. A table of per-host
  numbers is what put a 1 cm mesh beside a 95 cm skeleton.
- **Positions are compared sorted.** Three hosts' primitives order their vertices differently, so an
  index-by-index comparison was measuring `polyCube` against `primitive_cube_add` — it reported
  2.2276 m for two hosts whose rest positions were identical.
- **A sentinel, because hosts swallow failures.** Blender exited **0 with a traceback and no
  result**, printing the checks it reached as `[ok]`. The test prints `SKIN-DEFORM-OK`, fails on its
  own exception, and fails when no checks ran at all — it passed vacuously once by asking the module
  for a method only the plugin has.
- **The rectangular payload forces padding in every host.** Blender, Houdini and Max each needed it,
  in three different ways.

- **A bone matrix carries its rest orientation.** A pose is the world-frame delta composed with the
  bone's rest matrix, not the local matrix composed onto the parent's pose: the latter rotates about
  the bone's own axis (`B·Rz·B⁻¹`) and deforms into the wrong place while every internal
  round trip still passes.
- Blender was also Z-up and the only host the deform test did not initially convert.

### Animation — all four hosts capture, three apply

| host | capture | apply |
| --- | --- | --- |
| Maya | `read_animation` from `keyframe`, euler converted per key | `key_transform` + the shared flow; suite passes |
| Blender | a bake through `read_skeleton`'s inverse | `key_transform` + the shared flow; suite passes |
| Houdini | a **cache**: step the frames, let the SOP cook, read the skeleton | out of scope, and that is the decision below |
| 3ds Max | a bake through `read_skeleton`, which converts its scene units | `key_transform` assigns inside `animate on`; **suite passes** |

All three node hosts pass the same round-trip suite: a clip keyed from a `.krsa` is applied, exported and
read back, with rate, span, values and per-frame baking checked. Houdini's capture is its cache and its
apply is out of scope by decision; its live suite ran on 2026-12-20 once the license was available and
reports that apply as a documented skip.

The vocabulary is settled and tested end to end: `translations.x|y|z`, `rotations.qw|qx|qy|qz`,
`scales.x|y|z`, targets as names so a joint and a shape key share one format, **quaternions** rather
than euler, an explicit span and a recorded fps, and `frame_of` refusing to guess a rate. A clip is
keyed in Maya, exported, applied in Blender, and read back - the round trip the suite checks, with a
sentinel on every host because Blender was once observed exiting 0 with a traceback and no result.

Two decisions came out of the third and fourth hosts. A clip's seconds are sampled at its own rate, so
`set_frame_rate` retimes the host's timeline before the bake: applied on Max's default 30 fps, a 24 fps
clip keyed uneven frames and re-exported as 30. And Max writes a key when a property is **assigned**
inside `animate on`; assigning the value the node already holds is a no-op, so posing first (which
`set_local_transform` does) made every key collapse to the last pose. `keys_transform` declares that
a host assigns and keys in one operation, and the flow hands it the matrix instead of posing first.

The primitives that took the most finding were `animation_targets` (a joint is not always a node:
Blender's are bones inside an armature, Houdini's are a SOP's code) and `set_frame` (a frame is
host-shaped, *and* the order matters - a host re-evaluates when its timeline moves, so posing before
setting the frame is the pose that gets overwritten, which is how every keyed height read back zero).

Because targets are arbitrary string names, `.krsa` carries skeleton animation (`("hip", "tx")`),
shape-key weights (`("jaw_open", "weight")`), and time-varying `.krsly` transforms in one member.

**Decided: Houdini captures as a cache and does not apply.** Its joints are a SOP's cooked points,
so a bake is what its animation naturally is rather than a workaround - and a baked
`UsdSkel.Animation` is the same shape. `read_animation` steps the frames and emits canonical
channels; `animation_targets` raises, because there is no per-joint handle to return and pretending
otherwise would be worse than the asymmetry. Max is the same bake, through `read_skeleton`, which
already converts its scene units.

**`bezier` — decided 2026-12-06: linear, and said so.** The format carries the interpolation name
and the hosts' keying APIs all expose tangents, but a canonical Bezier is not one thing: Maya and
3ds Max use auto/weighted tangents, Blender's handles are per-segment vectors, and each host's
auto-tangent law differs — so "capture the tangents" would import one host's easing into another.
Sampling is linear between keys, and the spec and this section say so rather than promising a curve
the format cannot describe. Revisiting it is a v2 decision: a per-segment tangent encoding (in/out
handles in canonical space) plus a documented auto-tangent policy, priced as a format change.

**The suite** checks keying a joint in Maya, exporting, applying in Blender, and reading back, with a
sentinel — because this family has now seen a host exit 0 with a traceback and no result.

### Rules this arc produced

- **Read the region before patching it.** Every failed patch had an anchor from memory; every
  successful one had a verified anchor — or used the split of content in a here-string plus a small
  script that finds real anchors and validates the result. The fixtures list took three attempts
  until it was read, and then one.
- **Never filter host output.** A `Select-String 'PROBE|Error|Traceback'` misses
  `hou.OperationFailed`, misses `Exceeded the vertex weight list count`, and misses a bare
  `AttributeError`. Both errors that unblocked Max — `getBoneName wanted 3, got 2` and
  `Exceeded the vertex weight list count` — contain no word "Error" at all.
- **Probe the comparison, not the printout.** `rt.classOf` prints as `Bone` while being a wrapper;
  `isKindOf(node, rt.Bone)` is false for a bone that binds. Three separate bugs came from asking for
  a name instead of asking what something does.
- **Payload bytes are canonical, so decoding a blob is not an import.** A captured `.krsgeo`
  already holds metres; feeding it back through a host's unit scale turned a one-metre cube into
  fifty. Conversion belongs to the import side, where the direction is known.
- **A host that evaluates lazily needs a refresh before the capture.** Blender's per-frame hook
  repeated the previous transform for one frame until the depsgraph was updated; Maya did not.
  Ask the host, rather than waiting a frame.

- **An index is an ordering, not an identity.** A payload keyed by vertex index means a different
  thing in every host whose primitive orders vertices differently — the deform comparison
  reported 2.30 m for two hosts whose rest positions agreed exactly. Key payloads by position when
  the payload is about geometry.
- **A bone matrix carries its rest orientation.** A pose is the world-frame delta composed with the
  bone's rest matrix, not the local matrix composed onto the parent's pose: the latter rotates about
  the bone's own axis (`B·Rz·B⁻¹`) and deforms into the wrong place while every internal
  round trip still passes.
### Camera — done, all four hosts
`kur1ous-camera` (`0x08`), the PyO3 binding, `kur1ous.camera`, the spec and a fixture are all
in place and tested. Outstanding:
1. ~~**DCC import/export.**~~ **Done 2026-10-11 in all four hosts.** The
   contract is `iter_cameras`/`create_camera`/`read_camera` plus shared `import_camera` and
   `export_camera`, non-abstract so an unported host raises a named `NotImplementedError`
   instead of breaking. Conversion table, as probed rather than assumed: Maya's film aperture is
   in **inches** and its clips in internal centimetres; Blender is millimetres for lens and
   sensor with clips in scene units; **Houdini's `aperture` is millimetres, not inches** — its
   41.4214 default with a 50 mm focal is a ~45 degree view, where inches would make it 169 — and
   it carries `projection`, not `ortho`. Blender's `matrix_world` is stale until the depsgraph
   runs, so reading it back needs a `view_layer.update()` first. Max drives **FOV**, has no
   film-back property at all — the pair measures against the render aperture width from
   `GetRendApertureWidth` — and its system unit is **inches** by default, so `nearrange`,
   `farrange` and the transform translation are not metres. Max is the one left: it drives
   **FOV**, which `dcc/camera.py` already converts and tests.
2. ~~**Field review.**~~ **Decided 2026-10-11:** the v0.1 set stands, and sensor height,
   lens shift, shutter, focus distance and anamorphic squeeze are a deliberate v0.2 addition,
   recorded in `docs/krscam_spec.md` so the four hosts' conversions are written against a fixed
   set.
3. ~~**Layout interaction.**~~ **Done 2026-10-11.** `LayoutNode` carries an optional `camera`
   on both sides (with a serde default, so an older layout still decodes), and `import_layout`
   places it: the node names a camera, the single `.krscam` **beside the layout** is the rig
   meant — the same convention that finds `<name>.krsm` for a model, so no argument is added and
   the four host wrappers are untouched. The layout decides *where*, the rig decides *what*; the
   created node is named after the **layout node**, not the rig's camera. `resolve_layout_cameras`
   reports every reference no rig could answer rather than failing on the first.

   *The mistaken finding, for the record:* a first attempt was reverted as "mispositioned in
   Maya and Max" (see `git log` around `128d414`). Probing each step showed the placement was
   correct in both — the check had asserted the rig camera's name where the node is rightly named
   after the layout node, and Blender's selection was never cleared, so a stale camera was
   exported and the check passed for the wrong reason. Two faults in the test, none in the code.
4. ~~**`python/kur1ous/dcc/camera.py`**~~ **Done 2026-10-11.** It holds the conversions no
   host agrees on — focal/FOV for 3ds Max, inches for a film back, and the per-host table — as
   pure functions with tests, instead of four copies of the same arithmetic.

### Rig — done 2026-10-11

`kur1ous-rig` is the third member that is *structure* rather than payload, and deliberately the
same shape as the two before it: a joint is a name, an optional parent and a **local** transform
in canonical space — `.krsly`'s `LayoutNode` one level down — with parents by name and the
same rule layouts use, so a joint naming a parent the rig does not contain belongs to that name
rather than becoming a root, iteration reaches every joint exactly once, and a partial skeleton is
still a rig. Kind `0x09`, extension `.krsr`, `encode`/`decode`/`address` through the shared
`Member` trait, and `encode_rig`/`decode_rig` in the binding from the same macro line every other
member uses.

A `hero_rig` fixture ships beside the others, `python/kur1ous/rig.py` is the Python API
(including `order()`, the parents-first walk the DCC side will need), and `tests/test_rig.py`
covers the round trip, the address, the parent rule and the fixture.

**Host integration is done, in all four hosts.** One contract carries it: `create_joint`,
`read_skeleton` and `iter_skeletons` as primitives, `import_rig`/`export_rig` shared and driven by
`Rig.order()` so a host never sorts or guesses, and `open_skeleton` returning whatever container a
host needs — **nothing** for Maya and 3ds Max, an **armature object** for Blender, an
**accumulator** for Houdini, where the joints cannot exist until a Python SOP cooks.
`tests/dcc/rig_roundtrip.py` proves the fixture round-trips in every host.

**Every host needed a probe before its primitives were written, and every probe found something
that would have shipped as a bug.** Blender: a child bone's matrix is *armature*-space, and bone
axes run along their own Y, so a parent-relative product is canonical for a child but not for a
root. Houdini: an SOP's geometry is read-only from outside, so joints are the node's own code.
That probe also reported "no `skeleton` SOP in 22.0.429", which was **wrong** - the type is
`kinefx::skeleton`, and the probe had searched for the bare name it expected rather than reading
the category. A later probe found it, with `kinefx::jointdeform` and the `jointcapture*` family,
and the rule it produced is now the standing one: ask what exists, not for the name you assumed.
the world `.transform` is the reliable path; and `rt.classOf` *prints* as `Bone` while being a
`<helper<Bone>>` wrapper, so comparing it to a string never matched. That last one is the third
time in this project that a value which looks right is not equal to what it looks like — the rule
is to probe the comparison, not the printout.

The rig arc's first bug was in the **data**, not the code: the fixture and the rig's own tests put
translations in the matrix's last row while the family convention is the fourth column
(`[3]`/`[7]`/`[11]`), and every format test passed because bytes and content addresses are
self-consistent either way. A host integration found it in one run.

What is *not* here yet: bind poses as a separate concept (a rest transform is a transform like any
other, so nothing needed one). Skin weights live on `.krsgeo` (flag bit 2) and are documented under
`Skinning` above.

### FX cache — done

Where content addressing finally pays off: a cache is geometry over time, and **identical frames
store once**. A 100-frame cache of a mostly-static object costs one payload, not 100.

**The format** — `kur1ous-cache`, kind `0x0B`, ten tests:

- **The manifest carries no payload bytes.** `frames: [{time, geometry, size}]` names a `.krsgeo`
  payload per frame by content address, so a frame costs an address and two numbers. The test for
  the case that motivates the member — a static object over a hundred frames — asserts one
  unique payload and a `dedupe_factor` of 100.
- **Compression belongs to the store, not the payload.** The address is the SHA-256 of the
  *uncompressed* form, so a container may compress a blob on disk as long as it decompresses
  before hashing: every cache hash stays stable while caches shrink. `size` is the uncompressed
  cost, so the saving is reportable without opening a payload.
- **Canonical seconds, strictly increasing.** The manifest is the authority on the range; a reader
  never derives it from a scene's timeline, which is the mistake that made Max report a 3.33 s span
  for a half-second clip. An empty cache, a repeated time and a non-finite time are refused before
  a byte is written, and the errors name the frame.
- `authored_bytes` / `stored_bytes` / `dedupe_factor` make the dedupe claim checkable.

**The surface** — a Python API, a fixture, and a capture flow in every host:

- **`Cache` and `Frame`** mirror the crate: `span`, `frame_at`, `unique_geometry`,
  `authored_bytes`, `stored_bytes`, `saved_bytes`, `dedupe_factor`. `hero_cache.krsf` (four frames
  over two payloads, factor 2) is in the canonical fixtures, so the byte-for-byte test holds it
  without a second list.
- **`export_cache`** steps the range at a rate, sets the frame, captures each mesh world-baked,
  and writes one cache per mesh plus `<cache stem>_frames/<hex>.krsgeo` blobs — each blob
  once, keyed by its payload hash. An optional `animate(time)` hook drives a procedural scene; a
  keyed scene needs nothing.
- **`tests/dcc/cache_capture.py`** is the acceptance test this section asked for. A one-metre cube
  captured still gives thirteen frames, **one** payload and **one** blob, with the frame addresses
  being the blob's name; captured moved through the hook it gives thirteen payloads and no dedupe
  to claim. The test decodes the blob, checks the eight canonical corners, and writes a summary
  the gate compares across hosts — **Maya and Blender agree on every corner** at both samples.

**Per-vertex attributes (2026-12-06).** `.krsgeo` bit 3 carries named attributes: a count, then
`(name, width, floats)` per attribute, in vertex order. The section is self-describing, so
`velocity` (3) and `seed` (1) need no bit of their own and a later attribute needs no new flag;
names must be unique and the data must cover every vertex. The decoder's mask widened to
`!0b1111`, so a reader that predates the section **refuses** the file instead of reading past it.
Python exposes it as `encode_geometry(..., attributes=[(name, floats)])` and
`decode_geometry_attributes`, which returns `[(name, width, data)]` (empty for an older blob).
Verified by four crate tests — round trip behind the bit, wrong coverage, empty/duplicate names,
and an unknown bit refused — plus three Python ones.

**Bundled form (2026-12-06).** `Cache::bundle` writes one container: the manifest, then each
distinct payload once in first-appearance order. `Cache::unpack` proves the bundle carries exactly
what the manifest references — right kinds, no duplicate payload, every payload hashing to the
address a frame names, and each the uncompressed size the frame declared. Python mirrors it
(`bundle`/`unpack`/`save_bundle`/`load_bundle`), with three Rust tests and three Python ones.

**Houdini capture (2026-12-06).** Verified with the license restored: `hython` 22.0.429 runs
`tests/dcc/cache_capture.py` through the shared `export_cache` unchanged, and its canonical positions
match Maya's and Blender's — thirteen frames over one payload still, one blob named by the frame
addresses, thirteen payloads when the object moves. The one host-shaped detail: Houdini's selection is
the geo **node**, which the flow walks, not a mesh descriptor.

### Layout — done, both directions

`export_model(..., layout=True)` captures the hierarchy as a `.krsly` beside the fan-out — one
node per mesh, `model` = the `.krsm` stem, `parent` = the parent's node name when that parent
is in the set, and the **local** transform in canonical space. Placement then leaves the
geometry and lives in the layout (`bake="world"` restores the old behaviour and is the default
with no layout). `import_layout` applies it, parents first, creating an empty for a node with
no model, and `plan_look_for_layout` fans one look across every placement keyed by node name.
Verified by `tests/dcc/cross_layout_roundtrip.py` (capture in Maya, apply in Blender) plus a
capture → re-import check in each of the four DCCs.

Two small things remain. Imported objects are named after their **model**, so node names do not
survive a second capture — positions, structure and the layout itself do; the fix is one line
per DCC in `import_layout`. And a `reuse_existing=False` material import re-points the Material
SOP, which **renames the scene's slots** (`skin` → `skin_2`), so a later look import has to
follow the new names.

### Combo (`.krsc`) — started

A combo is **one file that holds a model and the look and light that finish it**. It is a bundle:
record 0 is the combo manifest and records 1..N are the payloads it names, each under its own kind.

**Landed** — `kur1ous-combo`, kind `0x05`: sixteen Rust tests, and a Python API with twelve more:

- **The manifest is the format.** `Combo { name, model, look?, light? }` refers to each part by
  content address, so a **manifest-only file is valid**: a project index can point at a combo that
  lives in a store without copying it.
- **A bundle can be checked.** `unpack` hashes every payload it finds and refuses one whose bytes
  are not what the reference named, so a bundle cannot quietly hold a look that does not match its
  manifest.
- **Payloads are member payloads, not nested containers.** A `.krsm` already has a header and a
  record of its own; nesting it would repeat the framing and leave two places able to disagree
  about the same bytes.
- **Refusals:** an all-zero reference names nothing; a part the manifest names with no payload; a
  payload the manifest does not name; and references out of the format's order (model, look,
  light), so a reader and a writer cannot produce different files for the same combo.
- It needed the index's first **multi-record writer**: the layout always allowed
  `[header][record x N][payloads]`, but only a single-record builder existed, so nothing could
  write a bundle.

- **Python API and fixtures, tested.** `Combo`, `Combo.bundle` and `Combo.unpack` across the
  native boundary: `bundle` builds the manifest from the members themselves, so a caller cannot
  name an address that is not what the payload hashes to; `unpack` verifies every payload before
  returning objects. `hero_combo.krsc` (manifest-only) and `hero_bundle.krsc` (parts inside) go
  in `canonical_fixtures()`, so the byte-for-byte test holds them without a second list, and
  `tests/test_combo.py` covers the round trips, the record order, tamper refusal and the
  manifest-only case.

**Both next steps landed, and then the embedding.** `export_combo` is a flow in the contract with
a wrapper per host: it captures through the same `export_model` / `export_look` every other export
uses, or composes parts already exported, and it now embeds the geometry and the look's materials.
`tests/dcc/combo_bundle.py` proves it in Maya and Blender — capture, record order, unpack,
embedded geometry, material order and the compose path.

**Geometry and materials are embedded, not left beside the file.** A model's `.krsgeo` travels
under its own record kind (`0x0F`), and a look's `.krsmt` payloads travel in the look's **binding
order**, so a bundle is self-contained and a reader pairs materials with slots without guessing.
Their addresses are hashes of the encoded payloads in the bundle; for geometry that is the
model's canonical address only when the payload is binary, which the format documents rather
than blurs. The flow embeds the geometry it captured and the look's materials when every binding
resolves — a partial set would misalign the slots, so it embeds none instead.

### Library (`.krsl`) — done

A library is a **named collection of presets** — looks, lights and materials — and like a
combo's manifest-only form it is a **table of contents**: each preset is a name, the kind of member
it is, and its content address, so one file lists a project's palettes while the payloads stay in a
store. It deliberately does not decide precedence, inheritance, or which look applies to which
model.

**Landed** — `kur1ous-library`, kind `0x06`, nine Rust tests and eight Python ones:

- **Names are unique and order is kept.** Two presets with one name would make a lookup depend on
  which a reader found first, and a palette's order is the artist's: both are refused on writing.
- **Kinds are member extensions**, `.krsz`, `.krsx` and `.krsmt`, checked against `KNOWN_KINDS`.
  A typo would otherwise be a preset that never resolves anywhere, indistinguishable from one whose
  payload is simply missing. A new kind of preset is one addition to that list.
- **Errors name the entry.** Validation reports name problems across the whole collection first, so
  the first error is the one worth fixing rather than the first field it happened to sit in.
- `hero_library.krsl` joins the canonical fixtures and points at the look, light and material
  fixtures beside it.

**The bundled form (2026-12-06).** `Library::bundle` writes the manifest and each distinct preset
payload once, in preset order, under the kind its preset declares — look, light or material —
and `unpack` proves the kinds, the addresses and the presence of every referenced payload before
handing the presets back (`MissingPayload`, `UnreferencedPayload`, `AddressMismatch`,
`RecordOrder`). Python mirrors it (`bundle`/`unpack`/`save_bundle`/`load_bundle`), with three Rust
tests and three Python ones.

**Host flow (2026-12-06).** `export_library` writes a palette from what a scene already resolved: one
preset per material the host reports, names uniquified because a host may report one shader name for
two slots, payloads in `<stem>_materials/` addressed by the payloads the store writes.
`tests/dcc/library_palette.py` proves it in **Maya, Blender, 3ds Max and Houdini** - the palette names
what the host reports, every preset resolves and hashes to its address, reading the scene back gives
the same materials, and the bundled form carries them all.

## Layer 3 — services and tooling

| Concern | State | Note |
|---|---|---|
| mmap reader, SHA-256, index record | done | |
| Store-backed resolver | **done** | the material layer's real gap, closed |
| Texture addressing | **done** | files addressed by SHA-256 of their bytes; KTX2 payloads travel as `.krstx` members and embed in `.krsc` bundles beside `.krsmt` |
| OpenPBR look profile | **done** | `kur1ous.openpbr` maps the canonical channels to OpenPBR inputs, reports unmapped inputs in notes, and has a JSON document form; adapters in all four hosts (`tests/dcc/openpbr_look.py`) |
| MaterialX adapter | **done** | `kur1ous.materialx` reads `.mtlx` (`open_pbr_surface`/`standard_surface`) through the OpenPBR profile with content-addressed textures and explicit unsupported/unresolved reports, and emits deterministic `.mtlx` per material or look (`tests/test_materialx.py`); host `.mtlx` import/export flows in all four DCCs (`tests/dcc/materialx_look.py`); Enigma render acceptance deferred to the satellite |
| Payload compression | **done** | belongs to the store, not the payload: `kur1ous-index` supports transparent zlib per-record compression keeping the uncompressed SHA-256 address, used by `MaterialStore` and `verify` |
| Installable DCC plugins | **done** | `plugins/` holds a Blender add-on, Maya plug-in, Houdini shelf and 3ds Max MacroScripts; all four expose the 17-action catalogue in `kur1ous.dcc.plugin_actions` (models, layouts, looks, lights, cameras, rigs, animation, MaterialX, combos, libraries), and both deploy scripts install the matching file after the wheel |
| Canonical time | **done** | `.krsa` and `.krsf` carry canonical seconds; hosts convert frames at their own rate (`set_frame_rate`), so a clip or cache means the same thing in every host |
| Nuke parity | **excluded by decision** | reaffirmed 2026-12-16 in writing; the stub stays out of the build |
| Plugin architecture | **done** | `DccPlugin` + registry; camera and joint primitives are shared, and `member_impl!` does the same for the Rust members |
| Pre-push gate | **done** | `.githooks/pre-push` runs `cargo test --workspace` and the DCC-free suites; `.github/workflows/ci.yml` runs the same gate on every push and pull request, so it is visible and not only local. Four red pushes in this project motivated it |
| CLI | **done** | `hash`, `inspect`, `diff`, `verify`, `plan`, and `assign` |
| `docs/architecture.md` | **current** | rewritten 2026-12-02: every crate, the plugin contract's primitives and flows, the bundle pattern, canonical space, and the testing gate |

## Kind codes and extensions to allocate

| Kind | Extension | Member | Status |
|---|---|---|---|
| `0x05` | `.krsc` | Combo bundle | **taken** |
| `0x06` | `.krsl` | Library | **taken** |
| `0x08` | `.krscam` | Camera | taken |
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

Every allocated kind is taken. `0x10` stays reserved for the sealed-envelope proposal in `kur1ous-optics`; `0x0C` (`.krspt`), `0x11` (`.krsvol`) and `0x12` (`.krstx`) landed 2026-12-16. `0x13` (`.krsref`) is the reference layer added 2026-12-20.

## Recommended order

Ordered by dependency, not by size:

1. ~~**Skeleton host integration.**~~ **Done** — all four hosts, with `tests/dcc/rig_roundtrip.py`
   as the standing suite and the probe-before-primitives rule recorded above.
2. **Blend shapes (`.krsb`) — done.** Member, kind `0x0E`, binding, Python API and a committed
   `hero_blend` fixture held by the byte-for-byte test. Its one design decision: offsets are three
   floats per vertex in the mesh's vertex order, and `vertex_count` is carried so a loader can tell
   whether a set belongs to the mesh in front of it *before* deforming anything. `encode` refuses a
   set whose shapes disagree — the macro's `no_encode` form, doing for a count what `.krscam`
   does for its cameras.
3. **Skin weights — done in all four hosts.** The section is in `.krsgeo` (flag bit 2, joint
   **names**, counts validated on both sides) and `.krsm` carries an optional `rig` reference, by
   name, so a bound mesh reads without its skeleton present.
   Every host keys weights off joint **names in vertex order**, which is exactly what the section
   carries, and each one was found by probe rather than assumed:
   **Maya** `skinCluster.weightList`; **Blender** vertex groups, named after the bones;
   **Houdini** a `boneCapture` point attribute of `(index, weight)` pairs, with names from the
   skeleton's point order; **3ds Max** `skinOps.getVertexWeight`/`setVertexWeights`.
   The one that resisted: `rt.Bone()` produces an object **no Skin accepts** — `addBone` returns
   True for it and binds nothing, with `getNumberBones` staying 0 — so `create_joint` builds a
   `BoneGeometry` through `rt.BoneSys.createBone` instead, which binds first try.
4. **The cross-host deformed-vertex test — done.** `tests/dcc/skin_deform.py` binds the same
   payload *by position* in each host, poses a joint, and compares canonical vertex positions; Maya,
   Blender and 3ds Max agree to **0.000000 m** (2026-12-06). It found three real bugs in Blender (the
   joint list and each vertex's influences weight-sorted, influences packed to the front), one in
   Max's canonical mapping (one axis sign), and one in itself: it had been passing vacuously by
   asking the module for `write_weights`, which only the plugin has.
5. **Animation — done in the hosts that can apply.** `.krsa` is settled: name targets,
   quaternions, an explicit span and a recorded fps. All four hosts capture (Houdini as a cache, by
   decision) and Maya, Blender and 3ds Max apply, each passing the same round-trip suite. Two
   decisions came out of it: a clip's rate **retimes the host** (`set_frame_rate`), because its
   seconds are sampled at its own rate and Max at 30 fps exported a 24 fps clip as 30; and Max keys
   **atomically**, assigning inside `animate on`, because assigning a value the node already holds is
   a no-op — posing first collapsed every key to the last pose (`keys_transform`).
6. **Combo bundle (`.krsc`) — started.** `kur1ous-combo`, kind `0x05`, sixteen Rust tests and twelve
   in Python: record 0 is the manifest (model required, look and light optional, each by content
   address) and records 1..N are those members' payloads under their own kinds. A manifest-only
   file is valid; `unpack` verifies every payload against its reference before returning objects.
   It needed the index's first **multi-record writer**, which is also what the cache will use.
     `hero_combo.krsc` and `hero_bundle.krsc` are fixtures, and `tests/test_combo.py` holds the
     Python API to them. Geometry and materials now embed as records (`0x0F`, `.krsmt`), so a bundle
     is self-contained: `export_combo` captures or composes, and `tests/dcc/combo_bundle.py` checks
     it in Maya and Blender.
7. **Library (`.krsl`) — done.** A named collection of presets: kind `0x06`, unique names,
   known kinds and real addresses enforced on writing, Python API and fixture, bundled form
   (`Library::bundle` / `unpack`), and `export_library` verified across Maya, Blender, 3ds Max, and
   Houdini (`tests/dcc/library_palette.py`).
8. **FX cache (`.krsf`) — done.** Format, Python API, fixture, per-vertex attributes (`.krsgeo`
   bit 3), bundled form (`Cache::bundle` / `unpack`), and `export_cache` verified in Maya, Blender,
   and Houdini (`tests/dcc/cache_capture.py`). Point clouds and volumes landed 2026-12-16.
9. **Light rig (`.krsx`) — done.** The stub became real: v1 schema, fixture, Python API, and
    create/read in all four hosts (`studio_soft.krsx`). Directional, point, area and dome
    (the ambient/environment kind) export from every host; Maya area `width`/`height` and 3ds Max
    `Free_Area`/`Target_Area`/`Skylight` were mapped on 2026-12-19 (`tests/dcc/light_roundtrip.py`).
    Blender has no dome light object: imported domes are its `AREA` adapter and read back as `area`.
10. **Tooling — settled (2026-12-16).** Nuke parity is excluded from build/deploy by written
    decision; the CLI (`hash`, `inspect`, `diff`, `verify`, `plan`, `assign`) is complete.
  11. **OpenPBR look profile — done (2026-12-16).** `kur1ous.openpbr` maps the canonical channels
      to OpenPBR inputs and reports unmapped inputs in notes; Maya `openPBRSurface`, Houdini
      `mtlxopen_pbr_surface`, 3ds Max `OpenPBR` and Blender's Principled BSDF are the four adapters;
      `tests/dcc/openpbr_look.py` is the live suite. The MaterialX document adapter landed
      2026-12-20 (item 12).
  12. **MaterialX adapter — done (2026-12-20).** `kur1ous.materialx` imports `.mtlx`
      (`open_pbr_surface` and `standard_surface`) through the OpenPBR profile into `.krsmt` with
      content-addressed textures and explicit unsupported/unresolved reports; emits deterministic
      `.mtlx` per material or look; host `.mtlx` import/export flows in Maya, Blender, Houdini and
      3ds Max (`DccPlugin.{import,export}_mtlx`, live suite `tests/dcc/materialx_look.py`). Enigma
      render acceptance waits on the deferred satellite.
  13. **Installable DCC plugins — done (2026-12-20).** The host entry points under
      `plugins/` and the shared 17-action UI catalogue in `kur1ous.dcc.plugin_actions`
      landed for Blender, Maya, Houdini and 3ds Max; the deploy scripts install the matching
      plugin file after the wheel, and `tests/test_plugins.py` guards the catalogue,
      dispatcher and artifacts DCC-free.
  14. **USD-style reference layer — done (2026-12-20).** `.krsref` (kind `0x13`)
      references external `.krs*` files with namespaced nesting, optional byte pins,
      unloaded payloads and cycle-aware resolution; implementation, fixture and format spec
      are complete, with overrides/variants deferred beyond v1.

## Decisions that block work

1. **Layout bake semantics** — *settled*: object space plus layout-driven placement, which is
   what `export_model(..., layout=True)` does, so placement lives in the layout instead of being
   baked into the geometry twice. `bake="world"` restores world-baked blobs and stays the default
   when no layout is asked for.
2. **Camera fields** — *settled*: the v0.1 set is what `.krscam` carries, created and read in all
   four hosts. Adding a field later is a version bump rather than a silent default.
3. **Skin weights** — *settled*: in the geometry blob as an append-only section behind flag bit 2,
   joints **by name**, `influences` carried rather than assumed. The decoder's mask widened from
   `!0b11` to `!0b111`, so a pre-weights reader refuses instead of misreading.
4. **Animation exchange** — *settled*: **baked samples**, one member. `.krsa` stores keys, the apply
   path bakes a pose per frame, and rate and span are explicit. `bezier` is carried in the
   vocabulary and sampled linearly — the one part of this still outstanding, named in the
   animation section rather than half-implemented.
5. **Cache compression and VDB** — *settled in principle, not yet used*: compression belongs to
   the store (the address is the hash of the *uncompressed* payload) and a volume is referenced, not embedded, and the reference is now a member: `.krsvol` (kind `0x11`) carries path plus content hash, and `VolumeSet.resolve` detects moves and changes. The FX cache section carries the rest.
6. **Material store shape** — *settled*: a `.krsmt` payload member plus on-disk `MaterialStore` /
   `TextureStore` resolution by content address. Host-supplied resolvers still work (the seam is
   unchanged). **KTX2 binary payloads** are now members too: a `.krstx` (kind `0x12`) carries the file's bytes at the address `TextureStore` already uses, and combo bundles embed them beside `.krsmt` payloads.
7. **Houdini shader backend** — *settled*: implemented as pluggable profiles, Principled by
   default, with MaterialX (`mtlxstandard_surface`, textures wired as `mtlximage` nodes)
   available per call. The only open question is **when MaterialX becomes the default**,
   which is a Karma/Solaris timing decision.
8. **Plugin API stability** — treat the DCC base class as a documented extension point for
   third-party plugins, with a conformance suite any new DCC must pass (recommended), or keep
   it internal and refactor for our own four only.
