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
| `color_map`         | string / null     | omitted         | colour-map texture reference: content address or path |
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

## Host light kinds

The canonical kinds are `area`, `directional`, `point`, `spot` and `dome`. There is **no separate
`ambient` kind**: `dome` is the environment/ambient light kind, and the DCCs' ambient/sky lights map
to it.

| canonical kind | Maya 2027 | Blender 5.2 | Houdini 22 | 3ds Max 2027 |
|---|---|---|---|---|
| `directional` | `directionalLight` | `SUN` | `hlight` (`light_type=distant`) | `DirectionalLight` / `TargetDirectionalLight` |
| `point` | `pointLight` | `POINT` | `hlight` (`light_type=point`) | `OmniLight` |
| `area` | `areaLight` (`width`, `height`) | `AREA` (`width`, `height`, `spread`) | `hlight` (`light_type=grid`/`disk`/`sphere`/`tube`/`line`, `width`, `height`) | `Free_Area` / `Target_Area` (`width`, `length`) |
| `spot` | `spotLight` (`coneAngle`, `penumbraAngle`) | `SPOT` (`cone_angle`, `penumbra_angle`) | `hlight` with `coneenable` (`coneangle`, `conedelta`) | `FreeSpot` / `TargetSpot` (`falloff`, `hotspot`) |
| `dome` | `ambientLight`, or `aiSkyDomeLight` when mtoa is loaded | imported as `AREA` — Blender has no dome/ambient **light object**, and a World environment is not captured, so an imported dome reads back as `area` | `envlight` | `Skylight` |

Exported dimensions are canonical metres (`area` `width`/`height`); each host converts at its own
scene units. `spread` is carried by Blender's `AREA` light; Maya's `areaLight` has no `spread`
attribute, and Houdini and 3ds Max export `None` for it. `tests/dcc/light_roundtrip.py` verifies
spot, directional, point, area and dome in all four hosts (Blender's dome as its AREA adapter).

### Colour, colour maps and colour temperature

`color` — the flat linear RGB tint — exports and imports in all four hosts (`tests/dcc/light_roundtrip.py`
checks it for every configured light).

`color_map` is the optional colour-map reference (a texture content address or path, like the
`textures` references in `.krsmt`). Each host maps it to its own colour map:

| canonical | Maya 2027 | Blender 5.2 | Houdini 22 | 3ds Max 2027 |
|---|---|---|---|---|
| `color_map` | a `file` texture wired to the light's `.color` | an Image Texture wired to Emission `Color` in the light's node tree | `light_texture` (`hlight`), `env_map` (`envlight`) | `projectorMap`; `Skylight` uses `sky_color_map` |

When a map drives the colour, `color` is exported as the flat tint (Maya reads a driven
attribute as black, so it exports neutral white there).

`color_temperature` exports/imports where the host exposes a light-temperature property:
Blender (`use_temperature` + `temperature`) and 3ds Max area lights (`useKelvin` + `kelvin`).
Maya and Houdini light nodes have no such property, so the field is omitted on export there.
An empty `color_map` string is refused on encoding; a Kelvin value must be positive when present.
