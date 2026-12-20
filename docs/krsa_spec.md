# .krsa — animation (`0x0A`)

Status: v1. A clip is tracks, and a track is one channel of one **target named by a string** — so one member
carries skeleton animation (`"hip"`, `"tx"`) and shape-key animation (`"jaw_open"`, `"weight"`) instead of
two formats differing only in what the target names.

## Payload

```json
{
  "name": "hero_walk",
  "tracks": [
    { "target": "hip", "channel": "tx",
      "keys": [ { "time": 0.0, "value": 0.0, "interpolation": "linear" },
                { "time": 0.5, "value": 0.25, "interpolation": "held" } ] }
  ],
  "fps": 24.0, "start": 0.0, "end": 0.5
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the clip's name |
| `tracks` | array | channels keyed over time |
| `tracks[].target` | string | a joint name or a shape name |
| `tracks[].channel` | string | the host's own channel name (`tx`, `ry`, `weight`) |
| `tracks[].keys` | array | ordered samples: `time` (seconds), `value` (scalar), `interpolation` |
| `fps` | number, optional | the rate the clip was authored at |
| `start` / `end` | number, optional | the range, in canonical seconds |

## Container and address

One record, kind `0x0A`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_walk.krsa`.

## Rules

- **Times are canonical seconds**, strictly ordered per track; values are scalars, so a translation
  is three channels and a rotation however the host keys it. The format takes no position on
  quaternion order or Euler convention. Encoding refuses a non-finite key time or value, a
  non-finite `fps`/`start`/`end` (or a non-positive `fps`), and key times that do not strictly
  increase after the previous key; sampling at a non-finite time returns nothing.
- **Channels are the host's own vocabulary** (`tx`, `ry`, `weight`, ...), carried as strings: the
  format does not invent a channel language.
- **Beyond the keys** a sample holds before the first and after the last, and a `held` key holds until
  the next.
- **`bezier` is carried as a name and sampled linearly**, decided 2026-12-06: a canonical curve would
  import one host's auto-tangent law into another. `INTERPOLATIONS` is `linear`, `held`, `bezier`.
- **`fps`, `start` and `end` are optional** but are the authority on the clip's range when present.

## Tests

The crate's own tests (tracks, ordering, sampling, rate and span) plus the Python suite `tests/test_animation.py`; `tests/dcc/animation_roundtrip.py` runs in the hosts.
