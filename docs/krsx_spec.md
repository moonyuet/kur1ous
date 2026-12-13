# KRSX — Light Format

Extension: `.krsx`
Kind code: `0x04`
Status: **v1** — produced and consumed by `kur1ous-light`, `kur1ous.light`, and the DCC plugins

## Purpose

The lighting rig / HDRI / render context that completes a look. Lighting is
intentionally divorced from the look so rigs can be swapped independently and
bundled into `.krsc` combos.

## Logical model

### `LightRig`

| Field    | Type              | Notes                               |
|----------|-------------------|-------------------------------------|
| `name`   | string            | rig display name                    |
| `hdri`   | `bytes[32]` / null| optional SHA-256 of the environment |
| `lights` | list of `Light`   | ordered light sources               |

### `Light`

| Field               | Type              | Default         | Notes                                               |
|---------------------|-------------------|-----------------|-----------------------------------------------------|
| `name`              | string            | required        | light node name                                     |
| `kind`              | string            | required        | `"area"`, `"directional"`, `"point"`, `"spot"`, `"dome"` |
| `intensity`         | float             | `1.0`           | linear multiplier (`>= 0`)                          |
| `exposure`          | float             | `0.0`           | exposure stops (`2^exposure`)                       |
| `color`             | `[float; 3]`      | `[1, 1, 1]`     | linear RGB tint (`>= 0`)                            |
| `color_temperature` | float / null      | omitted         | Kelvin (`> 0`)                                      |
| `width`             | float / null      | omitted         | emitter width in canonical metres (`> 0`)           |
| `height`            | float / null      | omitted         | emitter height in canonical metres (`> 0`)          |
| `cone_angle`        | float / null      | omitted         | spotlight outer cone angle in degrees `(0, 180]`    |
| `penumbra_angle`    | float / null      | omitted         | spotlight falloff angle in degrees (`>= 0`)         |
| `spread`            | float / null      | omitted         | area beam spread angle in degrees `(0, 180]`        |
| `transform`         | `[float; 16]`     | `identity()`    | canonical row-major 4×4, Y-up metres, col-4 trans   |

All new v1 fields carry serde defaults so v0 provisional `.krsx` payloads still decode.

## Validation & API

- Encoding validates every light (`non-finite`, negative intensity/color/penumbra, non-positive `width`/`height`/`color_temperature`, or out-of-range `cone_angle`/`spread` are refused before writing).
- **Rust**: `kur1ous_light::{Light, LightRig, identity}` (`VERSION = 1`).
- **Python**: `kur1ous.light.{Light, LightRig}` (`encode`, `decode`, `save`, `load`, `address`).
- **DCC**: `DccPlugin.{import_light, export_light}` and host primitives in `maya`, `blender`, `houdini`, `max`.
