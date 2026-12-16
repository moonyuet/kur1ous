# `.krspt` — point clouds

A point cloud is positions without polygons: no faces, no corners, no material slots. It is its
own member, kind `0x0C`, so a cache — whose frames name `.krsgeo` geometry — cannot hold one, and a
consumer of geometry never receives points by accident.

## Payload

Canonical JSON, `VERSION 1`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | what the cloud is called |
| `points` | `[x, y, z][]` | canonical positions — right-handed, Y-up, metres |

```json
{"name":"hero_points","points":[[0.0,0.0,0.0],[1.0,0.0,0.0],[0.0,1.0,0.0]]}
```

## Rules

- Every coordinate must be finite. A NaN or Infinity is refused with the point's index.
- An empty cloud is refused: a cloud that names nothing is not a cloud.
- There are no polygons: the payload has no `polys` and no material slots.
- A cache frame is a `.krsgeo` payload (`0x0F`) and `Cache::unpack` refuses any other kind with
  `RecordOrder`. A point cloud can be stored beside a cache but never **in** one as a frame.

## Address and container

- A `.krspt` member file is one record of kind `0x0C`; its address is the SHA-256 of the canonical
  JSON payload.
- Python: `kur1ous.pointcloud.PointCloud` — `name`, `points`, `encode` / `decode` / `save` /
  `load`.

## Tests

- Fixture: `tests/fixtures/hero_points.krspt`.
- Crate: `kur1ous-pointcloud` (round trip, empty and non-finite refusal, payload shape).
- Python: `tests/test_pointcloud.py`; the "a cache cannot hold one" check lives with the cache
  crate's tests.
