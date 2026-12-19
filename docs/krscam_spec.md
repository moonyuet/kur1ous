# KRSCAM — Camera Format

Extension: `.krscam`
Kind code: `0x08`
Status: **v0.1** — produced and consumed by `kur1ous-camera` and `kur1ous.camera`

## Purpose

The camera layer: the shots a layout is viewed from. It sits beside `.krsly` and uses the
**same** canonical placement convention, so a camera can be positioned by a layout without
any further conversion. Like every member it is content-addressed and mmap-friendly, and its
payload is JSON inside the shared container (`docs/krs_spec.md`).

## Logical model

| Field     | Type   | Notes                     |
|-----------|--------|---------------------------|
| `name`    | string | display name of the rig   |
| `cameras` | list   | `Camera` records, below   |

`Camera`:

| Field          | Type     | Default         | Notes                                                     |
|----------------|----------|-----------------|-----------------------------------------------------------|
| `name`         | string   | —               | shot name; a DCC's camera name comes from here             |
| `kind`         | string   | `"perspective"` | free-form: `perspective`, `orthographic`, `vr`, …          |
| `focal_length` | f32      | `50.0`          | millimetres (perspective cameras)                          |
| `sensor_width` | f32      | `36.0`          | film back / sensor width, millimetres                      |
| `near_clip`    | f32      | `0.1`           | canonical metres                                           |
| `far_clip`     | f32      | `1000.0`        | canonical metres                                           |
| `transform`    | f32[16]  | identity        | canonical placement, row-major, translation in 4th column  |

```json
{
  "name": "hero_cams",
  "cameras": [
    {
      "name": "hero_shot",
      "kind": "perspective",
      "focal_length": 35.0,
      "sensor_width": 36.0,
      "near_clip": 0.05,
      "far_clip": 1000.0,
      "transform": [1, 0, 0, 2, 0, 1, 0, 0, 0, 0, 1, -3.5, 0, 0, 0, 1]
    }
  ]
}
```

## Camera frame

A `.krscam` transform is a **camera world placement** with the canonical local frame:

- local **+X** right
- local **+Y** up
- local **+Z** forward

The placement is a column-vector, row-major 4x4 (translation in the fourth column), like
`.krsly`. Most DCCs (Blender, Maya, 3ds Max, Houdini) look down camera-local **−Z**, so a host
exporter maps its local −Z forward to canonical +Z (a 180° rotation about local Y) and converts
its world axes with a **left-multiplied** change of basis. Camera conversion is therefore not the
same as mesh-instance conjugation used for `.krsly`: a mesh's local geometry axes are converted
with the scene basis, while a camera's local axes are a camera frame. `DccPlugin.camera_scene_transform`
/ `camera_canonical_transform` implement the conversions in both directions.

`.krscam` files written before this convention was implemented may point in the wrong direction;
re-export them from the source DCC.

## Conventions

- **Canonical space** — right-handed, Y-up, metres, exactly as `.krsly`. A DCC converts at
  its own boundary, never in the file.
- **Placement** — `transform` is the camera's placement in canonical space: row-major with
  translation in the fourth column. It is the same field with the same convention as
  `LayoutNode.transform`, so `kur1ous.dcc._layout.canonical_matrix_to_scene` converts both.
  That is what lets a layout position a camera for free.
- **Validation** — `CameraRig::encode()` refuses a non-finite or non-positive
  `focal_length`, `sensor_width`, `near_clip` or `far_clip`, naming the field, rather than
  writing a camera that cannot be used. Values JSON cannot represent (NaN, Infinity) are
  refused in Python before serialisation by `kur1ous._json.payload`, because `serde_json`
  rejects those tokens and the raw failure names a parser column instead of the field.

## API

- **Rust** — `kur1ous_camera::CameraRig` / `Camera`; `Camera::new(name)`,
  `Camera::validate()`, `CameraRig::encode() -> Vec<u8>`,
  `CameraRig::decode(&[u8]) -> Result<CameraRig, DecodeError>`
- **Python** — `kur1ous.camera.CameraRig` / `Camera`; `encode()`, `save(path)`,
  `decode(data)`, `load(path)`
- **Binding** — `_native.encode_camera(payload_json)`, `_native.decode_camera(data)`

## The field set (decided 2026-10-11)

The v0.1 set is **confirmed as it stands**: `kind`, `focal_length`, `sensor_width`, `near_clip`,
`far_clip` and the canonical transform. Deliberately excluded, and a v0.2 addition rather than an
oversight: sensor *height* (a non-16:9 or anamorphic back needs it), lens shift, shutter, focus
distance and anamorphic squeeze. Deciding now matters because adding a field is a version bump for
every reader, while the hosts' conversions get written against whatever set exists.

`kur1ous.dcc.camera` holds the conversions no host agrees on — focal/FOV, and inches for a film
back — plus the per-host table. A camera's *placement* needs nothing new: it is the same canonical
convention as `.krsly`.

A `.krsly` node may carry an optional `camera` naming a `.krscam` member, for a layout that places
a camera rather than a model. The layout carries the reference; placing it belongs to the host's
camera integration.

## Not in this version

- **DCC import/export.** `.krsx` has no DCC integration either: the camera layer is a file
  format for now, and `kur1ous/dcc/camera.py` is the 0-byte placeholder for the day a DCC
  needs to read or write one.
- Lens shift, sensor height, shutter, focus distance, anamorphic squeeze and other
  per-renderer parameters. `kind` is free-form so a DCC can carry its own through the format
  without a schema change; adding fields is a version bump.
