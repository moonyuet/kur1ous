# kur1ous tests

Two layers: DCC-free unit tests, and end-to-end suites that drive the real
applications installed on this machine.

## Unit tests (no DCC required)

Every gather function takes its DCC module handle as an argument, so the
recursion, de-duplication and error paths are covered by fakes:

```
python tests/test_geometry_codec.py       # .krsgeo ascii/binary codec + content address
python tests/test_assigner.py             # look -> model slot assignment rules
python tests/test_look_plan.py            # DCC look seam: planning, and the apply gap
python tests/test_recursive_export.py     # recursive selection + output paths + UV weld
python tests/test_python_api.py           # schema / transform smoke tests
python tests/test_animation.py            # .krsa clip, tracks, sampling, rate and span
python tests/test_blend.py                # .krsb shapes and the vertex-count check
python tests/test_plugin_conformance.py  # every registered plugin implements the contract
python tests/test_plugins.py           # installable DCC plugin artifacts (Blender/Maya/Houdini/Max)
python tests/test_cache.py               # .krsf frames, the range and the dedupe maths
python tests/test_camera.py               # .krscam fields, conversions and the fixture
python tests/test_combo.py                # .krsc manifest, bundle and unpack verification
python tests/test_openpbr.py               # OpenPBR profile: mapping, notes, document, look workflow
python tests/test_materialx.py             # .mtlx adapter: profiles, textures, notes, round trips
python tests/test_pointcloud.py       # .krspt points, validation and the 0x0C kind
python tests/test_volume.py           # .krsvol references and move detection
python tests/test_reference.py        # .krsref references: pins, nested namespaces, payloads, cycles
python tests/test_texture.py          # .krstx KTX2 payloads and bundle embedding
python tests/test_layout_apply.py         # layout -> placements: ordering and transforms
python tests/test_library.py              # .krsl presets: names, kinds and addresses
python tests/test_material_store.py       # .krsmt payloads and the store resolver
python tests/test_rig.py                  # .krsr joints, hierarchy and transforms
```

`test_geometry_codec.py` needs the native module and pins the same entry points the DCC
integrations use, so it covers real export/import behaviour: both encodings must decode to
the same geometry, round-trip awkward `f32` values bit-exactly, reject non-finite
coordinates (ASCII used to write an undecodable `null`), handle degenerate topology
without the old `BufferError`, and give one geometry **one** content address regardless of
the encoding chosen.

## End-to-end tests

Each script pins the checkout ahead of any installed copy of `kur1ous` and fails
loudly if it loads the wrong one, so a stale install cannot produce a false pass.

| DCC | command |
|-----|---------|
| Maya 2027 | `& "C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe" tests\dcc\maya_recursive_roundtrip.py` |
| Blender 5.2 | `& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python tests\dcc\blender_recursive_roundtrip.py` |
| Houdini 22 | `& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe" tests\dcc\houdini_recursive_roundtrip.py` |
| 3ds Max 2027 | see below |

`3dsmaxbatch.exe` runs a Python script directly, but Python's `stdout` only
reaches the listener log, so capture that and read it back:

```powershell
& "C:\Program Files\Autodesk\3ds Max 2027\3dsmaxbatch.exe" `
    tests\dcc\max_recursive_roundtrip.py -v 1 -listenerlog tmp\max.log
Select-String -Path tmp\max.log -Pattern '\[ok|\[FAIL|\[skip|passed'
```

Notes on what these suites can and cannot reach:

- **Maya** — the full set: groups, nested groups, locators, sets, sets of sets,
  intermediate shapes, the single-mesh path, and UV shell counts before/after a
  round trip (a continuous 2-quad mesh must come back as 1 shell, a genuinely
  seamed one as 2).
- **Blender** — parent empties, collection empties, collections, mesh parents,
  round trip, and the add-on operators. Calling `view_layer.update()` in the
  exporter is what makes a world offset set through the API survive.
- **Houdini** — subnets and geo objects, the enclosing OBJ transform, and node
  paths. The recursion suite decodes the `.krsgeo` directly rather than importing,
  to keep a read-only run; `houdini_uv_roundtrip.py` *does* exercise `import_model`
  (it installs the digital asset and rewrites `kur1ous_krsgeo.hda`), so it backs
  that tracked file up and restores it.
- **3ds Max** — group heads and parent objects are verified live; **containers
  are skipped**, because the container globals (`CreateContainer`,
  `isContainerNode`) are not registered in a batch session. Containers use the
  same `node.children` idiom as the verified group path (Autodesk.Max SDK,
  `IContainerObject`: "Content nodes of containers are all children of the
  container").

## UV round-trip tests

The same fixture everywhere — two quads sharing an edge, built twice: matching UVs
across that edge (one shell) and different ones (a genuine seam, two shells) —
exported and re-imported in both encodings:

| DCC | command | checks |
|-----|---------|--------|
| Maya 2027 | part of `tests\dcc\maya_recursive_roundtrip.py` | UV ids + shells |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\blender_uv_roundtrip.py` | 20 |
| Houdini 22 | `hython tests\dcc\houdini_uv_roundtrip.py` | 20 |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\max_uv_roundtrip.py -v 1 -listenerlog tmp\max_uv.log` | 12 |

`_uv_probe.py` holds the fixture, the corner-UV maths and two shell counters:
`uv_shell_count` works from UV *coordinates* (Blender and Houdini store UVs per
corner, so coordinates are all there is to go on) and `map_shell_count` works from
map-vertex *ids* (Maya and 3ds Max). The distinction matters: a writer that gives
every corner its own map vertex still scores one shell under the coordinate-based
counter, because the values are right — only the id-based count shows the split.
That is exactly how Max's unseamed import hid until it was measured by id.

## Look-apply tests

`import_look(look, resolver)` builds real materials from a resolver's `MaterialDef`s,
and each suite drives that end to end on a mesh with three slots named after the
fixture look's bindings (`skin`, `cloth`, `eyes` — so the look's unbound `cloth` slot and
a resolver missing a hash are both exercised):

| DCC | command | checks |
|-----|---------|--------|
| Maya 2027 | `mayapy tests\dcc\maya_look_apply.py` | 9 |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\blender_look_apply.py` | 7 |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\max_look_apply.py -v 1 -listenerlog tmp\max_look.log` | 9 |
| Houdini 22 | `hython tests\dcc\houdini_look_apply.py` | 14 |

Each asserts the applied slots, the channel values the resolver asked for, the
DCC-specific behaviour worth protecting (Maya restores the caller's selection and wires
the texture to the colour channel; Blender drives the Principled BSDF sockets; Max
replaces the sub-material in place and leaves unbound slots alone), the skip when a
resolver does not cover a hash, and that `strict=True` refuses a partial resolver.

## OpenPBR look profile test

`python tests\test_openpbr.py` is DCC-free: the mapping tables, unmapped reporting, emission
luminance handling, the JSON document form, and the look workflow with textures resolved to
content addresses. `tests/dcc/openpbr_look.py` drives the same round trip in each live host:
build the OpenPBR material on apply, change one unmapped input (coat weight), capture with
`export_look(..., notes=...)`, resolve the texture, and build the material from the payload.

| DCC | command |
|-----|---------|
| Maya 2027 | `mayapy tests\dcc\openpbr_look.py` |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\openpbr_look.py` |
| Houdini 22 | `hython tests\dcc\openpbr_look.py` |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\openpbr_look.py -v 1 -listenerlog tmp\max_openpbr.log` |

## MaterialX adapter tests (`.mtlx`)

`python tests\test_materialx.py` is DCC-free. It imports `.mtlx` and in-memory ElementTree graphs
for `open_pbr_surface` and `standard_surface`, checks that `<image>` / `<normalmap>` references
become content addresses in a `TextureStore`, exercises `.krsmt` round trips, reports unsupported
nodes and unresolved textures explicitly, emits deterministic `.mtlx` per material and per `.krsz`
look (`export_mtlx`, `export_look_mtlx`, `write_look_mtlx`), and checks look export with a missing
binding. It also covers the plugin-level `DccPlugin.import_mtlx` / `DccPlugin.export_mtlx` flows
with a fake host.

The host-side hand-off is `tests/dcc/materialx_look.py`: import `.mtlx` with
`module.import_mtlx(..., texture_directory=..., notes=...)`, capture the built host material
with `read_materials`, export the scene as `.mtlx` with `module.export_mtlx(directory, notes=...)`,
and re-import the emitted document to check the values and texture address.

| DCC | command |
|-----|---------|
| Maya 2027 | `mayapy tests\dcc\materialx_look.py` |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\materialx_look.py` |
| Houdini 22 | `hython tests\dcc\materialx_look.py` |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\materialx_look.py -v 1 -listenerlog tmp\max_materialx.log` |

## What a slot name is

A slot is a **material**, not a shading group: Maya records the shader driving the group
(a default cube exports `openPBR_shader1`, not `initialShadingGroup`), Blender and 3ds Max
record material names, and Houdini records the material node name from the per-primitive
`shop_materialpath` attribute (`skin` from `/mat/skin`) — so an equivalent scene exports
the same slot names from all four. Which faces use which slot travels in the geometry
payload as `face_slots` (`docs/krsgeo_spec.md`); a sidecar without it means every face
uses slot 0, which is what sidecars written before 2026-10 mean.

## Material store tests (`.krsmt`)

`python tests\test_material_store.py` — the payload round trip, address stability across
dictionary order, a store written to a directory and reopened, and the seam itself: a look
binding a real content address resolves through `resolve_material` with no adapter.

## Camera tests (`.krscam`)

The camera layer is format-only, mirroring `.krsx`: a rig of cameras with shot parameters and
a canonical placement that matches `.krsly`'s convention exactly, so a layout can position a
camera with no further conversion.

| Command | Checks |
|---------|--------|
| `cargo test -p kur1ous-camera` | 4 — round trip, kind check, parameter validation, identity defaults |
| `python tests\test_camera.py` | 7 — round trip, defaults, layout-convention agreement, save/load, refusals, a light rig is not a camera rig, the fixture |

The fixture check doubles as a **cross-language agreement test**: `tests/fixtures/hero_cams.krscam`
is written by the Rust crate (`cargo run -p kur1ous-fixtures --bin gen-fixtures`) and then
loaded and compared against the rig the Python API builds, so the two implementations must
agree exactly.

## Light tests (`.krsx`)

`tests/dcc/light_roundtrip.py` builds a rig with spot, directional, point, area and dome lights,
imports it into the host, exports the created lights, and checks kinds, intensity, colour, area
`width`/`height`, the spot cone and canonical positions. Dome is the canonical ambient/environment
kind: Maya `ambientLight`, Houdini `envlight` and 3ds Max `Skylight` map to it; Blender has no dome
light object and reads its imported dome back as its `AREA` adapter (`area`). 3ds Max
`Free_Area`/`Target_Area` map to `area` and `Skylight` to `dome`; Maya's `areaLight`
`width`/`height` are exported.
It also checks a light's `color_map` (Maya file colour, Blender light node tree, Houdini
`light_texture`, Max `projectorMap`) and `color_temperature` where the host has a light
temperature property (Blender, 3ds Max area).

## Layout tests (`.krsly` hand-off)

`import_layout(path, models=None)` places each layout node's model at its canonical
transform under its parent, parents first. The fixture translates the *parent* as well, so a
local-vs-world mix-up cannot hide: the child's world must be (1, 0, 2.5) m against the
parent's (0, 0, 2) m, while the offset between them stays the local (1, 0, 0.5) m.

| DCC | command | checks |
|-----|---------|--------|
| all | `python tests\test_layout_apply.py` | lookup, ordering, transform conversion |
| Maya 2027 | `mayapy tests\dcc\maya_layout_apply.py` | 6 |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\blender_layout_apply.py` | 6 |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\max_layout_apply.py -v 1 -listenerlog tmp\max_layout.log` | 6 |
| Houdini 22 | `hython tests\dcc\houdini_layout_apply.py` | 6 |

The DCC-free suite is the one that pins conventions: a canonical rotation about the up axis
must become a rotation about the *scene's* up axis (the linear part is conjugated with the
axis change, not merely axis-swapped), and an identity layout transform must stay the
identity in a Z-up centimetre scene. Getting that wrong is invisible in a translation-only
test and tilts every parented child.

## Combo tests (`.krsc` bundle)

`python tests\test_combo.py` holds the member to its format. The bundle's **flow** is checked in a
host, because capturing is a host's job:

```
mayapy tests\dcc\library_palette.py   # a palette derived from the scene, then bundled
blender -b --factory-startup --python tests\dcc\library_palette.py
mayapy tests\dcc\combo_bundle.py
blender -b --factory-startup --python tests\dcc\combo_bundle.py
```

One file, any host, like the rig round trip: it captures a cube through `export_combo`, reads the
result back with `Combo.unpack` and checks the parts against the files that went in, then composes a
second bundle from parts exported beforehand - so capture and composition are both covered.

Two things a bundle does **not** carry: the model's geometry and the look's materials are addressed
rather than embedded, so they travel beside the file (`<stem>.krsgeo`, `<stem>_materials/`) exactly
as they travel beside a `.krsm` and a `.krsz`. The test checks the `.krsgeo` travels with the bundle
and decodes to the cube that was captured.

## Cache capture (`.krsf`)

`python tests\test_cache.py` holds the frame format, its strictly-increasing times and the dedupe
maths. Capture is a host's job:

```
mayapy tests\dcc\cache_capture.py
blender -b --factory-startup --python tests\dcc\cache_capture.py
```

It captures a one-metre cube twice: still, where all thirteen frames must name one payload and the
store must hold exactly one blob, and moved per frame through `export_cache`'s `animate` hook, where
every frame must name its own. It then decodes a blob and writes the canonical positions beside a
summary, so the gate can check the same cube came out of every host — the acceptance the roadmap
asked for: range, vertex counts, per-frame positions, and the dedupe.

## Transform tests (canonical-space agreement)

Separate from the suites above, because they answer a different question: does
the same physical object survive the trip? Each harness authors the **same
physical object** (a 1x2x3 m tetrahedron) under the **same physical transform**
in metres — zero transform, translate (2, 3, 4) m, rotate 90 deg about the up
axis, uniform scale 2, and all three combined — and checks both directions:

- **canonical export** — `decode_geometry_uv(data, "Y", 1.0)` must equal the
  physical world positions in metres, so a unit or axis mistake cannot cancel
  itself out between the expectation and the code under test;
- **round trip** — re-importing must reproduce the original world positions.

| DCC | command | unit settings covered |
|-----|---------|----------------------|
| Maya 2027 | `mayapy tests\dcc\maya_transforms.py` | cm, m, mm scenes |
| Blender 5.2 | `blender -b --factory-startup --python tests\dcc\blender_transforms.py` | `scale_length` 1.0, 0.01 |
| Houdini 22 | `hython tests\dcc\houdini_transforms.py` | hip unit length m, cm |
| 3ds Max 2027 | `3dsmaxbatch.exe tests\dcc\max_transforms.py -v 1 -listenerlog tmp\max_xform.log` | metres, inches |
| all four | `python tests\dcc\compare_transforms.py` | — |

Each harness writes its raw numbers to `%TEMP%\kur1ous_transform_<dcc>.json`,
which `compare_transforms.py` reads back. Only DCCs sharing an up axis are
compared directly: identical object-space numbers describe a *different*
physical object in a Y-up DCC than in a Z-up one, so the per-DCC check is the
conversion test and the pairwise check catches a wrong axis map.

### Cross-DCC hand-off (A exports, B imports)

The transform suites above prove each DCC converts *to* canonical space
correctly. This proves the other half — that geometry exported by one DCC
arrives correctly in another. Each harness authors the same physical probe,
exports it, and records its own world positions in metres; every other DCC then
imports those files and records what it read back. Both sides are converted into
canonical space with their own up axis, so a Y-up destination and a Z-up source
are directly comparable.

```powershell
$env:KUR1OUS_HANDOFF_DIR  = "$PWD\tmp\handoff"
$env:KUR1OUS_HANDOFF_MODE = "export"   # run all four harnesses (commands above)
$env:KUR1OUS_HANDOFF_MODE = "import"   # run all four harnesses again
python tests\dcc\compare_handoff.py
```

Each destination uses its **own default scene unit** (Maya cm, Blender m,
Houdini m, 3ds Max inches), which is what a user gets out of the box. Expected
result — all twelve directed pairs agree in canonical space:

```
  source \ dest         maya    blender    houdini        max
  maya                   --   4.44e-16          0   4.44e-16
  blender          4.44e-16         --   4.44e-16          0
  houdini                 0   4.44e-16         --   4.44e-16
  max              4.44e-16          0   4.44e-16         --
```

Scope: this covers the geometry's position, orientation and scale (the world
transform is baked into the blob at export). Scene *hierarchy* is `.krsly`
layout's job and is not part of the mesh import path; UVs and material slots are
carried separately (Maya's UV weld is covered by
`maya_recursive_roundtrip.py`).

### Application quirks these harnesses encode (measured, not assumed)

- **Maya** — `MFnMesh.getPoints` and `MDagPath.inclusiveMatrix` always work in
  Maya's internal unit (centimetres), *never* the scene's display unit, so the
  exporter converts with a fixed 0.01 (`_INTERNAL_METERS_PER_UNIT`). Pairing the
  display unit with API values made a metre scene export 100x too large while
  Maya's own round trip still looked perfect.
- **3ds Max** — `snapshotAsMesh` returns **world**-space geometry, so the
  exporter applies only the Z-up -> Y-up conversion plus the unit scale;
  `getVert` on a node is world space while `getVert node.mesh` is object space.
  Its Euler `rotation` property is clockwise-positive about Z, and assigning
  `rotation` *after* `pos` rotates the position vector too (giving `R @ T @ S`),
  so authors should assign `pos` last.
- **Houdini** — `geo.createPolygon([points])` silently creates a 0-vertex
  polygon on Houdini 22; use `createPolygon()` then `addVertex()`. A geometry
  with no faces also makes the native encoder raise `BufferError` ("buffer
  contents are insufficiently aligned for i32") instead of a clear message.
- **Blender** — `matrix_world` is stale until the depsgraph is evaluated, which
  is why the exporter calls `view_layer.update()` before reading transforms.
