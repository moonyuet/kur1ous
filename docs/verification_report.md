# kur1ous — verification report and follow-ups

> **Dated report.** Everything below was measured on 2026-10-04 against the applications listed.
> Behaviour verified since — animation, caches, combos, libraries, skinning — is covered by
> [`tests/README.md`](../tests/README.md) and [`roadmap.md`](roadmap.md), not by this document.

Date: 2026-10-04 · Applications: Maya 2027, Blender 5.2, 3ds Max 2027.2, Houdini 22.0.429
Scope: recursive selection export, Maya UV import, transform/space correctness across DCCs.

Everything below was **measured on the installed applications**, not inferred. Numbers
are reproducible with the suites listed in [How to re-run](#how-to-re-run).

---

## 1. Three things to know

### 1.1 `export_model()` now returns `list[Model]` (breaking change)

A `.krsm` holds exactly one geometry blob, so a selection that resolves to several
meshes now fans out to one model per mesh instead of silently exporting only the
first one.

| Situation | Files written | Return value |
|---|---|---|
| exactly one mesh found | `path` **verbatim** (+ `<stem>.krsgeo`) | `[model]` |
| several meshes found | `<dir>\<stem>_<mesh>.krsm` + `.krsgeo` each | `[model, ...]` in discovery order |

* The literal path is deliberately *not* written when the export fans out, so nothing
  is silently overwritten.
* Sanitised, collision-suffixed names: `hero.krsm` + meshes `arm L`, `arm/L`
  → `hero_arm_L.krsm`, `hero_arm_L_2.krsm`.
* Shared path/write logic lives in `python/kur1ous/dcc/_export.py`
  (`plan_output_paths`, `write_pair`).
* **Callers to migrate:** anything doing `model.name` / `model.geometry_size` must now
  do `models[0].name` or iterate. Already updated: `import_maya.py`, `import_max.py`,
  `import_houdini.py`. `nuke.py` was intentionally left returning a single `Model`
  (a Nuke ReadGeo selection has no parent hierarchy).

### 1.2 3ds Max containers: handled in code, **not executed** here

The recursive walk uses `node.children`, which is the one idiom that covers ordinary
parents, group heads and container content (Autodesk.Max SDK, `IContainerObject`:
"Content nodes of containers are all children of the container"). Group heads and
nested parents are **verified live**; they share the identical code path.

Containers could not be exercised because the container globals are not registered in
a batch session — measured:

```
isContainerNode != undefined  -> False
CreateContainer != undefined  -> False
loadDll "ContainerObject.dlo" -> RuntimeError
```

**Tomorrow (≈30 s):** open 3ds Max, put two boxes in a container, select *only* the
container, run `export_model("D:\\kur1ous\\tmp\\container.krsm")`; expect one model per
box. If it fails, the fix is localised to `_collect_geometry_nodes`.

### 1.3 3ds Max UV import may share the Maya symptom

Maya's UV bug was caused by giving every polygon corner its own UV index, which left
coincident UVs un-welded (one shell per face). `max.py::_apply_corner_uvs` writes
**one map vertex per polygon corner** — the same pattern. Not reported by you, so not
touched.

**Tomorrow:** import a multi-face mesh into Max and look at Edit UVWs (or count
connected map-vertex components). If shells are split, port `_weld_uv_corners`'s
`(mesh vertex, u, v)` key to map channel 1.

---

## 2. Two things we need to be careful about

### 2.1 Unit and space conventions are DCC-specific — this caused both real bugs

Each of these was measured, and each one silently produced wrong geometry:

| DCC | Fact that bit us | Rule going forward |
|---|---|---|
| **Maya** | `MFnMesh.getPoints` and `MDagPath.inclusiveMatrix` always work in Maya's **internal** unit (centimetres), never the scene's display unit | convert geometry with `_INTERNAL_METERS_PER_UNIT` (0.01); never use `_scene_unit_scale()` for API values — it describes the display unit only |
| **3ds Max** | `snapshotAsMesh` returns **world**-space geometry; `getVert <node>` is world space while `getVert <node>.mesh` is object space | apply exactly **one** transform: `_transform_matrix("Z", unit_scale, _IDENTITY)`; never `_world_matrix` on a snapshot |
| **3ds Max** | Euler `rotation` is **clockwise-positive about Z**; assigning `rotation` **after** `pos` rotates the position too (`R@T@S`) | author transforms `rotation` → `scale` → `pos` (last) |
| **Blender** | `matrix_world` is stale until the depsgraph is evaluated | call `view_layer.update()` before reading transforms |
| **Houdini** | `geo.createPolygon([points])` silently creates a **0-vertex** polygon | use `createPolygon()` then `addVertex()` |

**The lesson that matters most:** Maya→Maya round trips were *exact* in every unit,
because export and import shared the same wrong factor. The bug was only visible
against a physical expectation or a cross-DCC hand-off. **Per-DCC round-trip tests
alone cannot catch this class of error** — keep the canonical-space comparisons in CI.

**Asset consequence:** any `.krsm`/`.krsgeo` exported **before today** is suspect and
should be re-exported if it came from
* a Maya scene whose linear unit was **not** centimetres (off by the unit ratio:
  metres 100× too large, mm 0.1×), or
* 3ds Max (double transform + 90° rotation about canonical Y; imports landed 10× large).

Centimetre-scene Maya output is byte-identical before and after (0.01 ≡ 0.01).

### 2.2 The native encoder hides the cause of empty geometry

`encode_geometry` raises an opaque error when the topology is empty, which masks what
actually happened upstream:

```
BufferError: buffer contents are insufficiently aligned for i32
```

Isolated: valid 2-triangle input → OK (124 bytes); empty `indices`/`offsets` → the
`BufferError`. Reached in practice from a Houdini SOP whose polygons have no vertices,
where `_extract_geometry` silently yields `offsets = [0]`, `indices = []`.

**Tomorrow:** raise a clear error at the extractor (`no polygons found in <node>`) and/or
return a proper error from the binding instead of a buffer-alignment message.

---

## 3. The two boundaries of what is verified

### 3.1 Hierarchy is carried by `.krsly`, in both directions

The world transform is baked into the blob at export, so a placement survives the hand-off —
but parent/child structure does not: selecting a group exports flattened, independently
placed meshes. Hierarchy belongs to `.krsly` (`LayoutNode` has `name`, `model`, `parent`,
`transform`), and that is now wired in **both** directions, in all four DCCs.

**Capture** — `export_model(..., layout=True)` writes a `.krsly` beside the fan-out: one node
per mesh, `name` the DCC node name, `model` the `.krsm` stem (so the layout resolves beside
the file it points at), `parent` the parent's node name when that parent is also in the set,
and `transform` the **local** transform in canonical space. When a layout is asked for, the
placement is left out of the geometry and lives in the layout instead — with world-baked
blobs the only transform that does not double-count is the identity, which is why capture and
bake are one decision. `bake="world"` restores the old single-model behaviour and is the
default when no layout is requested.

**Apply** — `import_layout(path)` imports each node's model, parents it, then places it,
parents first, creating an empty for a node with no model (a Maya group, a Blender Empty, a
Max Dummy, an OBJ Null). `kur1ous.dcc._layout` holds the DCC-independent half: model lookup,
cycle-proof ordering, `canonical_matrix_to_scene` / `scene_matrix_to_canonical` for
transforms, and `capture_layout`, which derives each node's local transform as
`parent⁻¹ · child` from the world matrices every integration already computes.

**Verified** — `tests/dcc/cross_layout_roundtrip.py` captures a nested two-mesh hierarchy in
Maya (Y-up, centimetres) and applies it in Blender (Z-up, metres), checking that the root
lands at (0, 2, 0) m, the child at (1, 2, 0) m and stays parented to the node named as its
parent. Each DCC's own suite covers the empty-parent case, and capture → re-import was
verified live in all four (Maya, Blender, Houdini, 3ds Max). One caveat: an imported object
is named after its *model*, so node names do not survive a second capture — positions,
structure and the layout itself do.

### 3.2 Transform verification covers position / orientation / scale only

| Concern | State |
|---|---|
| Geometry placement, orientation, scale | verified across all 4 DCCs, all 5 cases, 2 unit settings each, and all 12 directed hand-offs |
| UVs | carried per polygon corner; Maya's weld bug fixed and tested (continuous → 1 shell, genuine seam → 2). **Not** cross-checked DCC-to-DCC |
| Material slots | exported as names only; no binding applied |
| Looks (`.krsz`) | `import_look` is `NotImplementedError` in every DCC (planned v0.2) |
| Lights (`.krsx`) | untouched today |
| Houdini unit coverage | metres only — `hou.hscript("units -s cm")` had no effect in the harness, so cm hips were not exercised |

---

## 4. Open items for tomorrow

Ordered by value. Each has an acceptance criterion.

- [ ] **Max container click-test** (§1.2). Accept: selecting only a container exports one
      model per contained mesh. **Needs an interactive session** — `CreateContainer` is
      not available in `3dsmaxbatch`, so this stays open.
- [x] **Max UV shell check** (§1.3). Done: the importer wrote one map vertex per triangle
      corner, so every triangle was its own island. Map vertices are now welded on
      `(mesh vertex, u, v)`. Measured on a 4-triangle strip: 12 map verts → 4 shells
      before, 6 → 1 shell (continuous) and 8 → 2 shells (seam) after — see §8.6.
- [x] **Clear error for face-less geometry** (§2.2). Done: all four DCCs now raise
      `no polygons found in '<node>' (nothing to export)` and write nothing, and the
      native binding tolerates empty buffers instead of raising `BufferError`.
- [x] **Blender + Houdini UV import** (your existing `todo_list.md` item). Done: both pass
      a corner-UV and shell-count round trip in both encodings, to the same standard as
      Maya's tests; no code change was needed — see §8.6.
- [x] **ASCII/binary encoding issue** and **encoder/decoder round trip**
      (`todo_list.md`). Both codecs validate identically (non-finite coordinates are
      rejected by both instead of ASCII writing an undecodable `null`), round trips are
      bit-exact, and the content address is now codec-independent — see §8.4.
- [x] **`.krsly` hierarchy hand-off** (§3.1). Done 2026-10-09: `import_layout(path, models=None)`
      in Maya, Blender, 3ds Max and Houdini places each layout node's `.krsm` model at its
      canonical transform under its parent, parents first. `kur1ous.dcc._layout` holds the
      DCC-independent half — model lookup (explicit mapping, then `<name>.krsm` beside the
      layout, reporting every absent name at once), parent-before-child ordering, and the
      canonical → scene conversion. That conversion has to **conjugate** the linear part with
      the axis change (`C·T·C⁻¹`); left-multiplying it made even an identity layout transform
      come out as a rotation, which tilted a parented child's offset in the Z-up DCCs.
      Covered by `tests/test_layout_apply.py` plus
      `tests/dcc/{maya,blender,max,houdini}_layout_apply.py`.
- [x] **Deploy script** so a code change reaches all four DCCs in one command. Done:
      `scripts/build_wheel.ps1` (Windows) and `scripts/build_wheel.sh` (macOS/Linux) build
      the abi3 wheel with maturin, then install and verify it in Maya, Blender, Houdini and
      3ds Max (Nuke excluded) — see `scripts/README.md`. Used throughout these rounds.
- [x] **Housekeeping:** `tmp/wheel_backup` deleted 2026-10-09. Still yours: re-export assets
      that predate the fixes — pre-fix Maya (engine-name slots, no face mapping), all 3ds Max
      assets, and pre-fix Houdini (`material_slots=[]`).

---

## 5. What was fixed and verified today

| Area | Change | Verification |
|---|---|---|
| Recursive selection | Maya groups/locators/`objectSet`s/display+render layers; Blender parent empties, collection empties, collections, mesh parents; 3ds Max group heads/containers/parents; Houdini subnets/geo objects. One `.krsm` per mesh | Maya 19 checks, Blender 19, Houdini 12, 3ds Max 17 (+2 skipped) |
| Maya UV import | `_weld_uv_corners` merges coincident UVs on `(vertex, u, v)`; genuine seams stay split | continuous → 1 shell, seamed → 2 shells, values delta 0; old path measured 2 shells for the same mesh |
| Maya units | geometry converts with the fixed internal centimetre factor, not the display unit | delta 0 in cm, m and mm scenes (was 100× / 0.1× off) |
| 3ds Max transform | single Z-up→Y-up conversion over the world-space snapshot; removed the vertex-rotation hack and the 10× import scale | all 5 cases × metres/inches, round trip 0 (was wrong for every case) |
| Blender transform | `view_layer.update()` before reading `matrix_world` | lost 5 m offset round-trips exactly |
| Cross-DCC hand-off | — | **all 12 directed pairs disagree by ≤ 4.44e-16 m** |

### Hand-off matrix (canonical metres, worst disagreement over 5 cases)

```
  source \ dest         maya    blender    houdini        max
  maya                   --   4.44e-16          0   4.44e-16
  blender          4.44e-16         --   4.44e-16          0
  houdini                 0   4.44e-16         --   4.44e-16
  max              4.44e-16          0   4.44e-16         --
```

---

## 6. Environment and deployment state

* The wheel was rebuilt (`maturin build --release`) and installed into
  `C:\Users\Kayla\AppData\Roaming\Python\Python313\site-packages\kur1ous` —
  **Maya, Houdini and 3ds Max load the fixed code** (verified by importing from each
  interpreter and exercising a metre scene / group export).
* **Blender's bundled Python is isolated and its own `…\python\lib\site-packages` is
  admin-only**, so a plain `pip install` falls back to the user site, which Blender
  ignores by default. `scripts\build_wheel.ps1` therefore installs into Blender's
  per-user add-on modules directory
  (`%APPDATA%\Blender Foundation\Blender\<ver>\scripts\addons\modules`), which Blender
  does put on `sys.path` — verified: a plain headless Blender imports kur1ous from
  there, installed by Blender's own bundled `pip`, with no flags and no admin rights.
  (The older route — install to the user site and launch Blender with
  `--python-use-system-env` — also works and remains a valid fallback.)
* **Trap:** all four DCCs load the *installed* copy, not the checkout. Every test
  harness pins the checkout ahead of `site-packages` and hard-fails if the wrong one is
  loaded. An un-rebuilt wheel means your DCC still runs the old code.
* The Houdini import phase rewrites `python/kur1ous/dcc/kur1ous_krsgeo.hda`. It was
  backed up and restored byte-for-byte (2746 bytes, 30 Sep) after the test.
* Nothing was committed to git: the repo has almost everything untracked (only
  `README.md` is in the initial commit), so the commit decision is yours.
* Rollback: `tmp/wheel_backup/kur1ous-0.1.0-cp311-abi3-win_amd64.whl` (the 25 Sep build).

---

## 7. How to re-run

```powershell
# interpreter paths (none of these are on PATH)
$mayapy    = "C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe"
$blender   = "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
$hython    = "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe"
$maxbatch  = "C:\Program Files\Autodesk\3ds Max 2027\3dsmaxbatch.exe"

# unit tests (no DCC required)
python tests\test_recursive_export.py
python tests\test_python_api.py

# recursive selection + UV weld, per DCC
& $mayapy   tests\dcc\maya_recursive_roundtrip.py
& $blender  -b --factory-startup --python tests\dcc\blender_recursive_roundtrip.py
& $hython   tests\dcc\houdini_recursive_roundtrip.py
& $maxbatch tests\dcc\max_recursive_roundtrip.py -v 1 -listenerlog tmp\max.log

# transforms in canonical space (Maya covers cm/m/mm, Blender two unit scales,
# 3ds Max metres/inches, Houdini metres)
& $mayapy   tests\dcc\maya_transforms.py
& $blender  -b --factory-startup --python tests\dcc\blender_transforms.py
& $hython   tests\dcc\houdini_transforms.py
& $maxbatch tests\dcc\max_transforms.py -v 1 -listenerlog tmp\max_xform.log
python tests\dcc\compare_transforms.py

# cross-DCC hand-off: run every transform harness twice, then compare
$env:KUR1OUS_HANDOFF_DIR  = "D:\kur1ous\tmp\handoff"
$env:KUR1OUS_HANDOFF_MODE = "export"     # all four harnesses above
$env:KUR1OUS_HANDOFF_MODE = "import"     # all four harnesses again
python tests\dcc\compare_handoff.py

# deploy a code change to the DCCs
& $mayapy -m maturin build --release -o dist
& $mayapy -m pip install --force-reinstall --no-deps dist\kur1ous-0.1.0-cp311-abi3-win_amd64.whl
```

Suites added today:

* recursive selection — `tests\dcc\maya_recursive_roundtrip.py`,
  `tests\dcc\blender_recursive_roundtrip.py`, `tests\dcc\houdini_recursive_roundtrip.py`,
  `tests\dcc\max_recursive_roundtrip.py`
* transforms and hand-off — `tests\dcc\_transform_probe.py` (shared probe + maths),
  `tests\dcc\maya_transforms.py`, `tests\dcc\blender_transforms.py`,
  `tests\dcc\houdini_transforms.py`, `tests\dcc\max_transforms.py`,
  `tests\dcc\compare_transforms.py`, `tests\dcc\compare_handoff.py`
* DCC-free unit tests — `tests\test_recursive_export.py` (`test_python_api.py` was already there)

Conventions, per-DCC quirks and expected outputs are documented in `tests\README.md`.

---

## 8. Follow-up round (2026-10-06): codec and unit-length fixes

Driven by the §4 list. All changes are deployed to the four DCCs and every suite is green.

### 8.1 `ascii` could write geometry that would not decode

`serde_json` serialises non-finite floats as `null`, so a mesh containing NaN or
Infinity **exported successfully as ASCII and then failed to import**:

```
nan  ascii  -> encode ok, decode: ValueError: invalid geometry JSON: invalid type: null, expected f32
nan  binary -> ok (83 bytes), decoded x=nan
```

The two codecs therefore disagreed about what was storable. `Geometry::validate` now runs
in **both** encoders, so the same geometry is either accepted by both or rejected by both,
with a message that names the offender:

```
ValueError: vertex 0 is not finite (NaN or Infinity); geometry must be finite to encode
```

Corner UVs are validated the same way, and the UV count must be exactly one pair per
polygon index (the binary layout assumed that; the Rust API silently truncated before).

### 8.2 Degenerate topology raised an opaque buffer error

Empty index/offset/vertex buffers made PyO3's `PyBuffer` extraction fail before any of our
code ran:

```
no polygons  ascii -> BufferError: buffer contents are insufficiently aligned for i32
no verts     ascii -> BufferError: buffer contents are insufficiently aligned for f32
```

The binding now reads buffers through a helper that treats a zero-length input as empty
(and gives a clear `TypeError` for wrong types), so empty geometry encodes and decodes. In
the DCC context a face-less mesh is a user error rather than empty geometry, so all four
integrations call `require_polygons()` first and raise
`no polygons found in 'pointShape' (nothing to export)` — verified live in Maya, Blender,
Houdini and 3ds Max, each writing no file.

### 8.3 Houdini: every hip file was treated as metres

Re-running the transform suite left its long-standing "cm" row red:

```
[FAIL] cm: exporter unit factor is metres per unit :: got 1.0, expected 0.01
```

That was not a harness artefact. `_scene_unit_scale()` asked for `units -q length`, which
**does not exist** in Houdini 22 — `hou.hscript` returns `Unknown command` in the stderr
half instead of raising, so the lookup always fell through to 1.0. A centimetre hip file
therefore exported **100x too large**: exactly the class of bug fixed in Maya (§2.1). The
generated HDA decoder contained the same query, so import was wrong by the same factor in
the opposite direction.

Fixed by reading `unitlength` (its reply is `Unit Length: 0.01 meters`) in one shared
helper, and by having the generated HDA call that helper instead of duplicating the
lookup. Verified end to end: a 1 m box exported from a hip with unit length 1.0 arrives in
a hip with unit length 0.01 as 100 units = **1.0 m**. The harness now sets the unit length
with `unitlength <metres>` after every `hipFile.clear`, so both settings are genuinely
exercised (22/22 checks pass).

**Asset consequence:** any `.krsgeo`/`.krsm` exported from a Houdini hip whose unit length
was not metres is off by that factor and should be re-exported. Metre hips are unaffected.

### 8.4 Geometry address is codec-independent (decided and implemented)

Same geometry, both encodings, before and after:

```
before:  ascii sha256=9917ce8e…   binary sha256=c18055a3…   two addresses
after:   ascii sha256=10e20a90…   binary sha256=10e20a90…   one address (631 / 439 bytes)
```

`encode_geometry` used to hash the payload it wrote (`sha256(&encoded)`), so one geometry
had two addresses and dedupe, plus any cache keyed on `geometry_hash`, depended on the
`encoding` setting. The address is now the SHA-256 of the **canonical binary form**,
whatever encoding is written:

* ASCII and binary copies of one mesh share a single `geometry.hash`;
* for a binary payload the address is still the blob's own SHA-256, so a tool can verify a
  `.krsgeo` against its `.krsm`, while an ASCII payload's bytes deliberately hash to
  something else (the address describes the geometry, not the file);
* `geometry.size` still reports the size of the file actually written.

Verified through a real export: one Maya cube written both ways hashes identically and
both files re-import with the same topology. Documented in `docs/krsgeo_spec.md`
("Content address") and asserted in `tests/test_geometry_codec.py`.

**Asset consequence:** every existing `.krsm` carries a payload-based address, so
re-export to pick up the canonical one. This is metadata only — old `.krsgeo` files still
decode.

### 8.5 Still open

* **Max container click-test** (§1.2) — needs an interactive 3ds Max session;
  `CreateContainer`/`isContainerNode` are not registered in `3dsmaxbatch`.
* `.krsly` hierarchy hand-off (§3.1) — design first, not started.

### 8.6 UV round trips: Blender and Houdini pass, Max welds its map vertices

Three new suites hold every DCC to the Maya standard. Each builds the same two-quad
fixture twice — matching UVs across the shared edge (one shell) and different UVs there
(a genuine seam, two shells) — exports it, decodes the `.krsgeo`, and imports it again.
`tests/dcc/_uv_probe.py` holds the fixture and the shell maths.

| Suite | Checks | Result |
|---|---|---|
| `blender_uv_roundtrip.py` | 20 | all pass, UV delta 0.0, 1/2 shells preserved in both codecs |
| `houdini_uv_roundtrip.py` | 20 | all pass, UV delta 0.0, 1/2 shells preserved in both codecs |
| `max_uv_roundtrip.py` | 12 | all pass after the weld fix below |

Blender stores UVs per loop and Houdini per vertex, so their shells are inherently
coordinate-based and both already round-tripped exactly — worth having measured rather
than assumed. Houdini's suite goes through the generated HDA, and backs the shipped
`kur1ous_krsgeo.hda` up and restores it because importing regenerates it.

**Max was the one with a real defect.** `_apply_corner_uvs` wrote one map vertex per
triangle corner, so every triangle arrived as its own UV island — Maya's unsewn-shells
symptom. It also made the *measurement* matter: a coordinate-based shell count scores one
either way, because the values were correct; only map-vertex ids expose the split.
Measured on the 4-triangle fixture:

```
continuous: expected 1 shell      seamed: expected 2 shells
  old writer: 12 map verts -> 4     old writer: 12 map verts -> 4
  new writer:  6 map verts -> 1     new writer:  8 map verts -> 2
```

The importer now shares a map vertex between corners that reference the same mesh vertex
with the same UV value, which welds the islands either side of a seam while keeping
genuine seams split. `_uv_probe.py` therefore has two counters: `uv_shell_count`
(coordinates — Blender and Houdini) and `map_shell_count` (map-vertex ids — Maya and Max).

---

## 9. Assign-look logic (2026-10-07)

### 9.1 What was built

`kur1ous.assigner` (the `kur1ous.assign` layer in `architecture.md`) is now the real
DCC-independent half of applying a look. It matches a `.krsz` look against a `.krsm`
model's material slots and reports everything that does not line up, so an integration
can apply the result — or refuse to — without guessing:

* **exact** slot match always wins, and is the only rule when `case_insensitive` is off;
* **case-insensitive** fallback (strip + lowercase) applies only when exactly one
  binding matches; several matches are a reported conflict and the slot stays
  unassigned rather than guessed at;
* **first binding wins** when a look binds one slot twice, reported as a duplicate;
* per-target `missing` / `unused` / `conflicts` / `duplicates`, an `unassigned` list, a
  `complete` flag, a readable `format()` and a JSON-serialisable `to_dict()`;
* `plan_assignments(look, models)` and `plan_for_layout(look, layout, models)`, the
  latter fanning one look across `.krsly` placements keyed by node name and reporting
  nodes whose model was not supplied;
* `MatchPolicy(strict=True)` raises `AssignmentError` listing every problem, so a look
  can never be half-applied.

`Assigner(model, look).assigned()` / `.missing()` keep exactly their previous
behaviour. Covered by `tests/test_assigner.py` (12 cases over the real fixtures plus
synthetic edge cases) and `tests/test_look_plan.py` (the DCC seam, DCC-free). The rules
and the plan shape are documented in `docs/krsz_spec.md` under "Assignment".

### 9.2 The DCC seam

Each integration exposes `plan_look(look)` for the current selection — Maya reads its
shading engines, Blender its material slots, 3ds Max its materials — and returns the
report, so "does this look fit this scene, and what would go where?" is answerable
today, headlessly or in the GUI.

`import_look(look)` still cannot assign, but now says why instead of
`NotImplementedError("planned for v0.2")`: a binding carries content addresses
(`material_hash`, per-channel `texture_hash`) and no shader or parameter values, so
there is nothing to build a material from. Houdini's message adds that Houdini geometry
does not export material slots yet, so a look has nothing to match against either.

### 9.3 Three slot-fidelity bugs found on the way

Slot names are what a look matches against, so the assignment work immediately exposed
places where slots did not survive:

1. **Maya's import never assigned what it created.** `import_model` made a placeholder
   shading engine per slot and left every one unattached: `engines on shape: NONE`,
   `plan_look` slots `[]`, and a round trip re-exported `[]` — every slot lost. The
   first slot is now assigned to the mesh and the rest are created for later use.
   (A `.krsm` records slot names but no face-to-slot mapping, so a multi-slot mesh gets
   slot 1 across it; that mapping is a format question, not a bug fix.)
2. **Maya's slot names drifted.** Engines were named `<slot>SG` while an export records
   engine names verbatim, and duplicating one of Maya's default nodes makes Maya rename
   it — so `initialShadingGroup` came back as `initialShadingGroup1` and a look
   authored against the `.krsm` stopped matching. Engines are now named exactly as
   recorded, and an existing engine with that name is reused:
   `['initialShadingGroup'] -> ['initialShadingGroup']`, lossless.
3. **3ds Max lost the slots of every multi-material object.** `numsubs` reports one
   entry more than `materialList` holds, reading past the end raised `IndexError`, and
   the reader's bare `except: return []` turned that into "no slots":
   `_material_slots` returned `[]` and every multi-material export recorded none. The
   loop now stops where the list ends: `['skin', 'cloth', 'eyes']` in, out and back.

Both suites assert this now: `maya_recursive_roundtrip.py` checks that recorded slots
reach the scene and keep their names, and `max_recursive_roundtrip.py` gained a
material-slot round trip (`multi-material export records three slots`, `slot names
survive a round trip`).

### 9.4 Applying a look: the resolver (decided and implemented)

The blocker described in the first draft of this section is resolved. A binding carries
content addresses and no parameters, so the caller supplies the missing half through a
**resolver** — a mapping of hex material address to definition, or a callable — and
nothing about the file format changes:

```python
from kur1ous.dcc._look import MaterialDef

result = import_look(look, {
    "2222…22": MaterialDef(
        shader="standardSurface",
        values={"color": (0.8, 0.2, 0.2), "roughness": 0.35, "metallic": 1.0},
        textures={"color": "/tex/skin_albedo.png"},
        name="skin_mat",
    ),
})
print(result.format())
```

`MaterialDef` is deliberately small and DCC-agnostic: a shader preset, canonical channel
values (`color`, `roughness`, `metallic`, `specular`, `emission`, `opacity`) and texture
paths per channel. Each integration maps those onto its own shader — Maya
`standardSurface`/`lambert` attributes (type-driven, so a scalar colour becomes grey),
Principled BSDF sockets, 3ds Max PhysicalMaterial properties replacing the sub-material
in place — and takes a texture's colour for colour channels and its alpha for scalars. A
channel the chosen shader lacks is a *note* (a fidelity gap that does not fail the
apply); a material the resolver does not cover is a *skip*, which `strict=True` turns
into a `ValueError`. `import_look(look)` with no resolver still raises the format-gap
error, so nothing applies silently.

Verified live in all three DCCs with the fixture look against `hero.krsm`:

| DCC | result |
|---|---|
| Maya | the `skin` engine's shader became `skin_mat_shader` (`standardSurface`) with `baseColor [0.8, 0.2, 0.2]`, roughness 0.35, metallic 1.0; two `file` nodes created and connected (colour → `outColor`, roughness → `outAlpha`); the caller's selection was restored afterwards |
| Blender | material `skin` drove the Principled BSDF to base colour `[0.8, 0.2, 0.2, 1.0]`, roughness 0.35, metallic 1.0, no notes |
| 3ds Max | sub-material 1 of the multi-material was replaced in place by a `PhysicalMaterial` named `skin_mat`, no notes |

The same call is the seam for a format change later: a store-backed resolver reading a
material payload addressed by `material_hash` replaces the hand-written mapping without
touching any integration.

### 9.5 Still open

Tracked as the open items at the top of `python/kur1ous/dcc/todo_list.md`, each with its
acceptance criteria:

* **Houdini material slots** — Houdini geometry exports none, so Houdini's
  `plan_look`/`import_look` have nothing to match; its `import_look` still refuses. This
  is the user's research item.

### 9.6 Per-face slots, apply suites and slot naming (2026-10-09)

The other three items from §9.5 are done.

**Per-face material mapping.** A `.krsm` records slot *names*; the assignment now travels
with the geometry, which is where the polygons are — `Geometry.face_slots` in `.krsgeo`,
one slot index per polygon. It is **append-only** (after the corner-UV section, behind
binary flag bit 1), so version-1 readers ignore it, no version bump was needed, and older
sidecars read as "every face uses slot 0". An all-zero array is normalised away, so
recording "every face uses slot 0" hashes like recording nothing. The binding gained
`encode_geometry(..., face_slots=...)` and `decode_geometry_full` (5 values); the 3- and
4-value entry points are untouched, which is why DCCs that do not record a mapping kept
passing unchanged. 17 crate tests cover it, including one that decodes a blob through a
"legacy" view (bit 1 cleared, trailing section removed) to prove the compatibility claim.

All four DCCs consume it now — verified live on two-material meshes:

| DCC | export | import |
|---|---|---|
| Maya | slots `['cloth','skin']`, `face_slots [1,1,1,0,0,0]` | `skin_SG -> f[0:2]`, `cloth_SG -> f[3:5]`; round trip per-face preserved |
| Blender | slots `['skin','cloth']`, `face_slots [0,1]` | polygons come back as `skin`, `cloth` |
| 3ds Max | slots `['skin','cloth']`, `face_slots [0,1]` | multi-material with face ids `[1,2]` → `skin`, `cloth` |
| Houdini | slots `['skin','cloth']`, `face_slots [0,0,0,1,1,1]` | Material SOP restores `/mat/skin` ×3, `/mat/cloth` ×3 |

**Slot naming.** A slot is a material, not a shading group. Maya read the shading-engine
name, so a default cube recorded `initialShadingGroup`; it now reads the shader driving
the group (`openPBR_shader1`), matching Blender and 3ds Max. Verifying that exposed a
related bug: Maya keeps a shape wired to the default group after every face is
reassigned, so `listConnections` reported a **phantom slot** — slots are now derived from
the faces actually in use, via `getConnectedShaders`. Cross-DCC acceptance measured: the
same three-material scene records `['cloth', 'eyes', 'skin']` from all three.

**Look-apply suites.** The §9.4 probes are permanent:
`tests/dcc/{maya,blender,max}_look_apply.py` (9, 7 and 9 checks). Writing them found two
more real bugs, both in *applying* a material rather than reading one: Maya's `setAttr`
failed outright when a texture already drove the channel (a second apply now replaces it,
by disconnecting first), and 3ds Max silently accepted a `Point3` for a colour property
and kept its default — colour assignments now use `rt.color` on the 0..255 scale and are
**read back** before being counted, so a property that ignores a value can no longer pass
as applied.

Every suite is green and the wheel is deployed to all four DCCs.

### 9.7 Houdini materials (2026-10-09)

The last open item: Houdini geometry exported `material_slots=[]`, so its looks had
nothing to match. Researched against the Houdini 22 docs ([using
materials](https://www.sidefx.com/docs/houdini/shade/basics.html), [building
materials](https://www.sidefx.com/docs/houdini/shade/build.html)) plus a live probe, which
corrected one assumption: SHOPs are gone as a *network type* since Houdini 16 — "all
shading work is done in VOP networks" — but the assignment **attribute keeps the legacy
name**. A Material SOP writes a per-primitive string attribute `shop_materialpath` holding
the material's path (`/mat/cloth`); there is no `material` prim attribute in 22.0.429.
Object-level assignment is the OBJ's own `shop_materialpath` parm, which never reaches the
geometry, so export reads the attribute and falls back to that parm.

The design that follows, and what was implemented:

* **a slot is the material node name** — `skin` from `/mat/skin` — matching Maya, Blender
  and 3ds Max, so one look binds across all four;
* **the face mapping is the per-primitive attribute**, which the `face_slots` field
  carries exactly (Houdini prims are the polygons the exporter already writes);
* **import rebuilds the assignment with a Material SOP** downstream of the decoded
  geometry — Houdini's documented way to put several materials on one piece of geometry,
  and visible in the network rather than hidden in an attribute — with a Principled Shader
  (`principledshader::2.0`, the docs' recommended über-shader) per slot in `/mat`;
* `plan_look` reads the scene's slots the same way, and `import_look` drives the Principled
  Shader's channels (`basecolorr/g/b`, `rough`, `metallic`, `emitcolor*`, `opaccolor*`)
  plus `basecolor_texture` and its use flag.

Verified live: a box with three materials exports slots `['skin','cloth','eyes']` and
`face_slots [0,0,1,1,2,2]`; import restores `/mat/skin` ×2, `/mat/cloth` ×2, `/mat/eyes`
×2; applying the fixture look sets `/mat/skin` to base colour `0.8/0.2/0.2`, roughness
`0.35`, metallic `1.0` and wires the albedo texture, leaving the assignment intact. One
bug found on the way: applying a look to an existing Material SOP fed it into itself (its
geometry became `None`) — it now steps upstream to the geometry it reads.
`tests/dcc/houdini_look_apply.py` covers all of it (14 checks), and every look-apply suite
in the other three DCCs still passes.

### 9.8 Layout hand-off and the camera layer (2026-10-09)

**`.krsly` in the DCCs.** `import_layout(path, models=None)` now exists in Maya, Blender,
3ds Max and Houdini: each layout node's `.krsm` is imported, parented under its parent and
placed at the node's transform, parents first. `kur1ous.dcc._layout` holds the
DCC-independent half — model lookup (an explicit mapping, then `<name>.krsm` beside the
layout, with every absent name reported at once), cycle-proof parent-before-child ordering,
and the canonical → scene transform conversion.

That conversion had a real bug, of the kind a translation-only test cannot see. The axis
change has to **conjugate** the linear part (`C·T·C⁻¹`); left-multiplying it (`C·T`) made even
an *identity* layout transform come out as a rotation in the Z-up DCCs. The parent then
carried a spurious orientation, which rotated its child's local offset — Blender and 3ds Max
placed a child at (1, 0, 0.5) m instead of (1, 0, 2.5) m. Maya and Houdini were unaffected
because their `C` is the identity. The DCC-free suite now pins that a canonical rotation
about the up axis becomes a rotation about the *scene's* up axis, and that an identity stays
the identity in a Z-up centimetre scene.

Wiring also surfaced two API traps, both now commented in the code: Blender's `matrix_world`
is stale until a depsgraph update (the importer sets `location`/`rotation_quaternion`/`scale`,
which are unambiguously local), and Max's `node.transform` is its **world** matrix rather than
its local one, so the parent's world has to be composed in. Max's `Matrix3` also takes four
row vectors, not zero arguments.

**`.krscam`, the camera layer.** A new member, format-only like `.krsx`: crate
`kur1ous-camera`, kind code `0x08`, PyO3 `encode_camera`/`decode_camera`,
`kur1ous.camera.CameraRig`/`Camera`, spec `docs/krscam_spec.md` and fixture
`tests/fixtures/hero_cams.krscam`. A camera carries `kind`, `focal_length`, `sensor_width`,
`near_clip`, `far_clip` and a canonical placement that uses *the same field and convention* as
`LayoutNode.transform`, which is what lets a layout position a camera for free. Encoding
refuses non-finite or non-positive shot parameters, naming the field. DCC import/export is
deliberately out of scope, matching `.krsx`.

**A family-wide bug found on the way.** Python's `json.dumps` writes `NaN`/`Infinity` by
default and `serde_json` refuses those tokens, so a bad number surfaced as
`expected value at line 1 column 107` from inside the parser instead of naming the field —
affecting **every** member, not just cameras. `kur1ous._json.payload` now dumps with
`allow_nan=False` and explains the failure, and all five Python APIs (`camera`, `light`,
`look`, `layout`, `model`) use it.

**Cross-language agreement.** `hero_cams.krscam` is written by the Rust crate, then loaded by
the Python test and compared against the rig the Python API builds — the two must agree
exactly, which they do (505 bytes).





