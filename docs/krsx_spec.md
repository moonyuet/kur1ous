# KRSX — Light Format (draft)

Extension: `.krsx`
Kind code: `0x04`
Status: **reserved** — field list provisional, not produced or consumed before v0.2

## Purpose

The lighting rig / HDRI / render context that completes a look. Lighting is
intentionally divorced from the look so rigs can be swapped independently.

## Logical model (provisional)

| Field    | Type      | Notes                                   |
|----------|-----------|-----------------------------------------|
| `name`   | string    | display name                            |
| `hdri`   | bytes[32] | content address of the environment       |
| `lights` | list      | `{ name, kind }` — list of light sources |

```json
{
  "name": "studio_soft",
  "hdri": "…",
  "lights": [
    { "name": "key", "kind": "area" },
    { "name": "rim", "kind": "directional" }
  ]
}
```

## Notes

- `kur1ous_light::LightRig` is a compile-time stub; `VERSION` is `0` to mark
  the format as reserved.
- `.krsc` (v0.3) will bundle a `.krsx` rig with a model and look.
