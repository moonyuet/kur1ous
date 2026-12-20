# .krsr — rig / skeleton (`0x09`)

Status: v1. A rig is structure rather than payload: names, parents by name, and one **local** transform per
joint. It is `.krsly`'s `LayoutNode` one level down.

## Payload

```json
{
  "name": "hero_rig",
  "joints": [
    { "name": "hip",   "parent": null,    "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0.95, 0, 1] },
    { "name": "spine", "parent": "hip",   "transform": [ ... ] }
  ]
}
```

| field | type | meaning |
|---|---|---|
| `name` | string | the rig's name |
| `joints` | array | every joint; order is not significant |
| `joints[].name` | string | the joint's identity, unique within the rig |
| `joints[].parent` | string or null | the parent joint's name; a name not in the rig is still its parent |
| `joints[].transform` | 16 floats | local to the parent, canonical space |

## Container and address

One record, kind `0x09`, version `1`, payload the JSON above. The member's **address** is the
SHA-256 of that canonical payload, which is what a binding or a manifest stores to point at it. The
`.krs` form carries the same payload with provenance. The canonical fixture is `tests/fixtures/hero_rig.krsr`.

## Rules

- **Transforms are canonical:** row-major 4x4, translation in the **fourth column** (`[3]`, `[7]`,
  `[11]`), right-handed, Y-up, metres.
- **Parent by name.** A parent the rig does not contain is still that joint's parent, so a partial
  skeleton is a valid rig and readers still reach every joint exactly once; the same rule layouts use.
- **A bind pose is a transform like any other**, so nothing assumes a rest array exists.
  Encoding refuses a non-finite transform element.
- **Names identify joints**; readers walk parents before children.

## Tests

The crate's own tests (payload round trip, hierarchy, transforms) plus the Python suite `tests/test_rig.py`; `tests/dcc/rig_roundtrip.py` runs in the hosts.
