# kur1ous — dev backlog

## Open

- **Layout-placed cameras are mispositioned in Maya and 3ds Max.** With camera item 1 done,
  `import_layout` placing a node's camera was implemented and reverted: Blender and Houdini put
  it at the node's transform, Maya and Max give the right focal length at the wrong position.
  `import_layout` applies the placement twice for a camera node — once inside `create_camera`
  from the camera's own transform, then again through `set_local_transform` — so the two must
  agree on the convention, and in Maya and Max they evidently do not. Either place it once, or
  create the camera at identity and let `set_local_transform` do it.
 — for your attention

- [ ] **Refactor the DCC integrations onto a plugin base class, and the Rust members onto
      one trait.** Goal: consistency, readability, and a base to optimise from.

      **Evidence (measured 2026-10-11).** Five DCC modules, 3,914 lines: `houdini.py` 1,102,
      `max.py` 958, `maya.py` 895, `blender.py` 742, `nuke.py` 217. Thirteen functions exist
      in two or more of them, and roughly **1,300 of those lines are copies** of a function
      that already exists in a sibling: `export_model` ×5 (34–111 lines each), `import_look`
      ×5, `import_model` ×5, `_transform_matrix` ×5, `import_layout` ×4, `plan_look` ×4,
      `_apply_material_def` ×4, `_extract_geometry` ×4, `_scene_unit_scale` ×4,
      `_world_matrix` ×3, `_assign_materials` ×2, `_node_name` ×2. One of them,
      `plan_look_for_layout`, is **byte-identical in all four** integrations.

      **Python design — a plugin contract plus template methods.**
      * `kur1ous/dcc/_plugin.py`: `DccPlugin`, an ABC whose *abstract* methods are only the
        primitives a host can provide — `name`, `up_axis`, `metres_per_unit()`,
        `iter_meshes(selection)`, `extract_geometry(mesh)`, `world_matrix(mesh)` (in the
        host's own convention), `parent_name(mesh)`, `create_empty(name)`,
        `set_local_transform(node, matrix)`, `set_parent(child, parent)`,
        `create_mesh(model)`, `material_slots(node)`, `apply_material(node, definition)`,
        `selection()`, `select(nodes)`.
      * The *concrete* methods are the shared orchestration, written once: `export_model`
        (including the `layout=` capture block), `import_model`, `import_layout`,
        `plan_look_for_layout`, `plan_look`, `import_look`, `_transform_matrix`, and the
        node-naming helper that currently differs per DCC.
      * Each DCC becomes a child class — `MayaPlugin`, `BlenderPlugin`, `MaxPlugin`,
        `HoudiniPlugin`, `NukePlugin` — holding only what is genuinely host-specific, plus a
        registry (`register`/`load`) that picks the plugin for the running host instead of
        callers importing four modules by name. Adding a DCC becomes one child class rather
        than a fifth copy.
      * The present module-level functions stay as thin wrappers over a singleton, so
        `kur1ous.dcc.maya.export_model(...)` and every existing test keep working.

      **What must stay in the child class** — the refactor must not paper these over: Max's
      world-space `snapshotAsMesh` and its world-matrix `.transform`; Blender's depsgraph
      staleness and Z-up axis; Houdini's HDA install, `shop_materialpath` and OBJ-input
      parenting, and its `/mat` shader profiles; Maya's centimetre internal units and
      selection-based API; and each host's own row- vs column-vector matrix convention.

      **Rust design — one trait, one error, one macro.**
      * `kur1ous-index`: a `Member` trait (`KIND`, `VERSION`, payload serialisation) with one
        `encode_member`/`decode_member` pair, so `.krsm`, `.krsz`, `.krsx`, `.krsly` and
        `.krscam` stop repeating `to_payload`/`encode`/`decode`.
      * One shared `DecodeError`/`EncodeError` instead of the **eight** near-identical
        `Display` + `Error` + `From<serde_json::Error>` blocks across six crates (`camera`
        and `geometry` have two each).
      * `kur1ous-py`: a macro for the `encode_X`/`decode_X` pairs — six of them today, all
        mechanically identical — leaving the geometry buffer functions as the special case
        they are.

      **Acceptance.** Every suite green after each step; nothing public removed
      (`kur1ous.dcc.<dcc>.<fn>` and the binding names unchanged); a new **conformance suite**
      (`tests/dcc/plugin_conformance.py`) running the same checks against every registered
      plugin, so a new DCC is verified by construction; and a measured drop in the DCC
      package (target: under 2,600 lines) with the duplicated-function count at zero.

      **Sequencing.** (1) Extract the identical pieces first — `plan_look_for_layout`, the
      capture block, the `_transform_matrix` axis branch — no API change, lowest risk.
      (2) Add `_plugin.py` and port **Maya** only, with the conformance suite.
      (3) Port Blender, Max, Houdini and Nuke one at a time, suites green after each.
      (4) Rust: the `Member` trait and shared error first, then the binding macro.
      (5) Document the contract as a plugin guide and update `docs/architecture.md`, whose
      stack diagram has no plugin layer at all today.

      **Progress (2026-10-11).** Landed: `kur1ous/dcc/_plugin.py` — the `DccPlugin` ABC, a
      registry (`register`/`plugin_for`/`load`), and the shared template methods: the export
      fan-out *with* the layout capture, `import_layout`, `plan_look_for_layout`, `plan_look`,
      `transform_matrix`, and a `bake_matrix` hook for hosts whose extraction is already in
      world space (3ds Max snapshots that way). Each of `maya.py`, `blender.py`, `max.py` and
      `houdini.py` now has one plugin class holding only its primitives, and the four
      `plan_look_for_layout` copies collapsed into one function in `_layout.py`. Every DCC suite
      passes (recursive, layout, look-apply, UV) and the wheel is rebuilt and deployed.

      The effect, measured with the same AST comparison that produced the numbers above:
      `export_model` went from 34–111 lines per host to 12–15 (stubs), `import_layout` from
      45–64 to 7–8, `plan_look` from 13–18 to 3–7, and `plan_look_for_layout` from four
      byte-identical copies to one shared function plus five-line stubs.

      Still open:
      * **The material-application layer is where the remaining duplication lives** —
        `import_look` (50–65 lines ×4), `import_model` (54–97 ×4) and `_apply_material_def`
        (27–54 ×4) are genuinely host-specific today and need the same treatment: a
        `create_mesh`/`apply_material` primitive pair with the plan-then-apply flow in the base.
        This is why the DCC package only fell from 3,914 to 3,655 lines: the plugin classes add
        back explicit primitives while the stubs removed only the orchestration.
      * **Nuke is unported** (216 lines, still its own shape).
      * **Dead `_transform_matrix` copies** in `maya.py`, `houdini.py` and `nuke.py` — the base
        owns `transform_matrix` now, so these want removing (Max still needs its own for
        `bake_matrix`).
      * **`tests/dcc/plugin_conformance.py`** is not written: a DCC-free suite that imports each
        plugin, asserts it has no abstract methods left, declares a name/axis/unit scale, and
        exposes the six public entry points. Cheap, and it is what makes a new host
        self-verifying.
      * **The acceptance wording above is wrong** and worth correcting: a stub per host is the
        *point* of the design — the public API stays per-host by name — so the target is
        duplicated *logic* at zero, not duplicate function names.

      **Rust side — landed 2026-10-11 by a delegated agent, verified independently.**
      `crates/kur1ous-index/src/member.rs` adds a `Member` trait (`KIND`, `VERSION`) with one
      `encode_member`/`decode_member` pair and one shared `MemberError`, replacing the eight
      near-identical error enums; the ten PyO3 functions became one `member_functions!` macro
      invoked five times. `cargo test --workspace` is 49 passing (was 44), the release extension
      builds, and a new fixtures test proves all five committed fixtures are reproduced byte for
      byte — so container bytes and content addresses are unchanged. `kur1ous-geometry`'s real
      validation and its binary layout were deliberately left alone.
      * the PyO3 payload path serialises twice (Python `json.dumps`, then a Rust re-encode)
        where the geometry path already uses the buffer protocol — give the JSON members the
        same treatment;
      * Houdini's `import_layout` decodes each sidecar a second time to recover `face_slots`,
        so one decode per model would do;
      * per-node host calls repeated inside loops (`listRelatives`, `view_layer.update()`,
        `worldTransform()`) collapse to one pass per export;
      * `_layout.py` re-loads and re-hashes each `.krsm` per node — cache by path;
      * the resolver seam still leaves the caller supplying a look's material payloads; the
        store-backed resolver (see `docs/roadmap.md`) removes that work entirely.

## Recently closed

Deferred to a later patch, by decision: a store-backed material resolver (a material
payload addressed by `material_hash` plus the KTX2 texture store, replacing the
hand-written resolver), Nuke parity, a CLI `assign`/`plan` command, and DCC integration
for the camera layer.

- [x] **Face-to-slot mapping** — DONE 2026-10-09 (this read "needs a format decision").
      `Model.material_slots` is a list of names with nothing saying which faces use
      which slot, so a multi-slot mesh cannot come back with its per-face materials: on
      import Maya assigns slot 1 to the whole mesh, Max keeps the multi-material but
      with no per-face ids, Blender sets a single material index — and a look applied to
      any other slot builds the material yet it never reaches the geometry.
      Fix shape: add a per-polygon slot index to the `.krsm` payload (parallel to the
      geometry polygons), bump the member version, and have export record it (Maya
      face -> shading engine, Max face material id, Blender `polygon.material_index`)
      with import consuming it.
      Accept: a 2+ slot mesh round-trips with per-face materials intact in Maya, Blender
      and 3ds Max, and applying a look to slot N lands on exactly the faces using slot N.
      Touches: `crates/kur1ous-model`, `docs/krsm_spec.md`, the three importers, and any
      existing `.krsm` (a missing field can default to "every face uses slot 1" so old
      files stay readable).
      PROGRESS 2026-10-09: the field landed in the *geometry* payload rather than the
      model, because that is where the polygons are — `Geometry.face_slots` in `.krsgeo`,
      one slot index per polygon, appended after the corner UVs behind binary flag bit 1
      so version-1 readers ignore it and old sidecars read as "all faces use slot 0".
      Exposed as `encode_geometry(..., face_slots=...)` plus `decode_geometry_full`
      (5 values; the older 3- and 4-value entry points are untouched). 17 crate tests and
      3 new codec tests cover it. **Maya is wired on both sides and verified** — a
      2-material cube keeps its exact per-face mapping out and back. Blender
      (`polygon.material_index`) and 3ds Max (`getFaceMatID` / `setFaceMatID`, both
      probed and confirmed) are next, then the specs and the sweep.

- [x] **Promote the look-apply probes into per-DCC suites** — DONE 2026-10-09.
      The Maya/Blender/3ds Max `import_look(look, resolver)` runs were one-off probes;
      only the DCC-free contract is permanent (`tests/test_look_plan.py`).
      Fix shape: `tests/dcc/{maya,blender,max}_look_apply.py` — import a fixture model,
      apply a look through a stub resolver, assert the shader and channel values, the
      texture connections, the missing-material skip and the `strict=True` error, plus
      each DCC's own quirk (Maya restores the caller's selection; Max replaces the
      sub-material in place; Blender drives the Principled BSDF sockets). List them in
      `tests/README.md`.
      Accept: each runs headlessly and fails if the apply path regresses.
      Numbers to encode: Maya `baseColor [0.8, 0.2, 0.2]`, roughness 0.35, metallic 1.0,
      two `file` nodes (colour -> `outColor`, roughness -> `outAlpha`); Blender
      `[0.8, 0.2, 0.2, 1.0]` / 0.35 / 1.0; Max sub-material 1 becomes a
      `PhysicalMaterial`.

- [x] **Slot naming normalisation** — DONE 2026-10-09, option A: Maya records the
      material (the shader driving the group), so all three DCCs agree.
      Slot names are DCC-native, so a look authored against one tool will not match
      another: Maya records the shading-**engine** name (a default cube exports
      `initialShadingGroup`), Blender and 3ds Max record the material name, Houdini
      records none. The matcher bridges case only, not naming schemes.
      Options:
        A. normalise at export — Maya records the shader/material name instead of the
           engine, so all three agree; existing `.krsm` slot names change, so re-export;
        B. keep names verbatim and let the resolver/matcher carry an alias table (no
           re-export, extra setup per project);
        C. pick a naming convention, document it, and require authors to follow it.
      Accept: exporting the equivalent scene from Maya, Blender and 3ds Max yields the
      same `material_slots`, and one look applies in all three.
      PROGRESS 2026-10-09: option A is implemented for **Maya** — slots are now the
      *material* (the shader driving the group, read from `surfaceShader`), not the
      shading engine, so a default cube records `openPBR_shader1` instead of
      `initialShadingGroup` and the three DCCs agree. This surfaced a related bug worth
      knowing about: Maya keeps a shape wired to the default group even when no face uses
      it, which had produced a phantom slot; slots are now derived from the faces
      actually in use (`getConnectedShaders`). Blender and 3ds Max already recorded
      material names, so what remains is the cross-DCC acceptance check.

- [x] **Houdini materials** — DONE 2026-10-09 (this read "research item, yours").
      `houdini.py` exports `material_slots=[]`, so `plan_look`/`import_look` have nothing
      to match and Houdini look application still refuses.

      RESEARCHED 2026-10-09 against the Houdini 22 docs and a live hython probe:
        * the docs' three assignment routes are: drag a material onto the object, the
          material palette's **Assign** button (both object level), and the **Material
          SOP** for "specific primitives (faces) at the geometry level".
        * SHOPs are gone as a network type as of Houdini 16 — "all shading work is done in
          VOP networks" — but the *attribute* keeps the legacy name: a live probe shows the
          Material SOP writes a per-primitive string attribute **`shop_materialpath`**
          holding the material's path (`/mat/cloth`). There is no `material` prim
          attribute in build 22.0.429.
        * the object-level route is the OBJ parm `shop_materialpath` (also a full path).
        * materials live in the `/mat` network (`principledshader::2.0` is the H22
          Principled Shader type); the docs recommend the Principled Shader unless the
          Classic Shader's extra controls are needed.
        * the Material SOP's params are `num_materials` + `group{N}` /
          `shop_materialpath{N}` (+ `style` = point/primitive/detail), so it can assign
          one material per group in a single node.

      So the answers the format needs are: **a slot is a material node name** (basename of
      the path, e.g. `skin` from `/mat/skin` — cross-DCC parity with Maya/Blender/Max), and
      **the face-to-slot mapping is the per-primitive `shop_materialpath` attribute**, which
      the new `Geometry.face_slots` field now carries exactly (Houdini prims are the
      polygons the exporter already writes). Export: read the prim attribute, falling back
      to the OBJ's `shop_materialpath` parm; distinct paths → `material_slots`, per-prim
      index → `face_slots`. Import: create/point a material per slot (Principled Shader)
      and set the attribute per prim — a Material SOP downstream of the decoded geometry is
      the documented, user-visible way.

      Two choices to make before coding: (1) slot name = node name vs full path
      (recommend the name, as above); (2) build materials in `/mat` vs beside the geometry
      (recommend `/mat`, Houdini's default material network).
      Accept (when it lands): a Houdini geo with two materials exports two slots and a
      look applies to them.

## Done

- [x] recursive selection export: Maya groups/locators/sets, Blender parent and
      collection empties, 3ds Max group heads/containers, Houdini subnets.
      one .krsm per mesh, `<stem>_<mesh>.krsm` naming, single mesh keeps its path.
- [x] Maya UV import weld: coincident UVs are merged so shells arrive sewn
      instead of one shell per face.
- [x] Houdini and blender UV import: both verified with new per-DCC suites
      (`tests/dcc/blender_uv_roundtrip.py`, `tests/dcc/houdini_uv_roundtrip.py`) — corner
      UVs round-trip bit-exactly (delta 0.0) and a continuous layout returns as one shell
      while a seam returns as two, in both encodings. No code change was needed.
      Houdini's suite drives the generated HDA, so it also covers the shipped decoder.
- [x] 3ds Max UV import (found while checking the same thing there): `_apply_corner_uvs`
      wrote one map vertex per triangle corner, so every triangle arrived as its own UV
      island — Maya's old unsewn-shells symptom. Map vertices are now welded on
      (mesh vertex, u, v): measured 12 map verts -> 4 shells before, 6 -> 1 (continuous)
      and 8 -> 2 (seam) after. `tests/dcc/max_uv_roundtrip.py` covers it.
- [x] ascii and binary encoding issue: ASCII wrote non-finite coordinates as JSON
      `null`, producing a blob that could not be decoded, while binary stored them —
      so the same geometry behaved differently per codec. Degenerate topology also
      surfaced as `BufferError: buffer contents are insufficiently aligned for i32`.
      Both encoders now validate identically (non-finite coordinates are rejected by
      both, naming the vertex), empty buffers are handled, and a face-less mesh
      raises `no polygons found in '<node>'` in every DCC.
      Covered by `tests/test_geometry_codec.py` and 13 tests in the geometry crate.
- [x] encoder and decoder (it can happen with both ascii and binary data): round trips
      are bit-exact for awkward f32 values (subnormals, f32::MAX, 1/3, 1e-30) and both
      codecs decode to the same geometry. NOTE: -0.0 arrives as +0.0 because the matrix
      baking adds the translation (-0.0 + 0.0 == +0.0) — correct, and now asserted.
      Content address decided: the hash is now the SHA-256 of the canonical binary form,
      so ascii and binary copies of one mesh share one address (it was payload-based, so
      the two encodings did not dedupe). Verified through a Maya export; existing .krsm
      files should be re-exported to pick up the canonical address.
- [x] Houdini unit length (found while running the transform suite): `_scene_unit_scale`
      queried `units -q length`, which does not exist in Houdini 22 ("Unknown command"),
      so every hip file was treated as metres and a centimetre hip exported 100x too
      large. The generated HDA decoder had the same bug. Both now read `unitlength` and
      share one helper. Verified: a 1 m box exported at unit length 1.0 arrives in a
      0.01 hip as 100 units = 1 m.
- [x] assign look logic: the DCC-independent half is in (`kur1ous.assigner` —
      matching rules, bound/missing/unused/conflict reporting, `.krsly` layout
      fan-out, strict mode, readable report; see `docs/krsz_spec.md` "Assignment",
      `tests/test_assigner.py`, `tests/test_look_plan.py`). Each DCC exposes
      `plan_look()` for the current selection.
      Fixed on the way there, because slot names are what a look matches against:
        * Maya's import never assigned the placeholder shading engines it created, so
          an imported mesh carried no material, a look had nothing to match, and a
          round trip lost every slot;
        * Maya named those engines `<slot>SG` and collided with Maya's default nodes,
          so slot names drifted (`initialShadingGroup` came back as
          `initialShadingGroup1`);
        * 3ds Max reported no slots for *any* multi-material object (`numsubs`
          overcounted, `materialList` raised `IndexError`, and a bare `except` turned
          that into "no slots"), so multi-material exports were empty.
      Both DCCs now round-trip their slot names; `maya_recursive_roundtrip.py` and
      `max_recursive_roundtrip.py` assert it.
      Applying a look works through an explicit resolver (decided 2026-10-07):
      `import_look(look, {hex_material: MaterialDef(...)})` builds real shaders in Maya,
      Blender and 3ds Max — verified live — and `import_look(look)` with no resolver
      still explains the format gap. A store-backed resolver can replace the hand-written
      mapping later without touching the integrations.
      The follow-ups this opened are the four items at the top of this file.
- [x] build + deploy scripts: `scripts/build_wheel.ps1` (Windows, verified end-to-end)
      and `scripts/build_wheel.sh` (macOS/Linux; `bash -n` + ShellCheck + dry-run
      validated). Builds the abi3 wheel with maturin, then installs and verifies it in
      Maya, Blender, Houdini and 3ds Max (Nuke excluded). See `scripts/README.md`.
      Remaining: spot-check the macOS/Linux interpreter paths with `--dry-run` on a box.
