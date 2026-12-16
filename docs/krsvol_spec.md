# `.krsvol` — volume references

Volumes are **referenced, not embedded**: OpenVDB and the host own the bytes. The member carries a
name, the path a file had when the reference was written, and the SHA-256 and size of its bytes.
The **hash is the identity** — a moved file still resolves by content, and a file whose bytes
changed no longer matches. The path is a hint for the reader, not a promise.

## Payload

Canonical JSON, `VERSION 1` (kind `0x11`):

| Field | Type | Meaning |
|---|---|---|
| `name` | string | what the set is called |
| `volumes` | array | the references, in order |
| `volumes[].name` | string | the volume's name — unique and non-empty |
| `volumes[].path` | string, optional | the recorded path, relative to the scene; a hint |
| `volumes[].hash` | 32 bytes | SHA-256 of the volume file's bytes — the identity |
| `volumes[].size` | u64 | size of the file in bytes |

```json
{
  "name": "hero_volumes",
  "volumes": [
    {"name": "smoke", "path": "volumes/smoke.vdb", "hash": [17, "...32 bytes"], "size": 4096},
    {"name": "dust", "path": "volumes/dust.vdb", "hash": [34, "...32 bytes"], "size": 1024}
  ]
}
```

No volume bytes are ever embedded.

## Rules

- Names are unique and non-empty; an all-zero hash is refused with the reference's name.
- `size` is carried so a resolver can skip candidates without hashing them; the hash still decides.
- A path may be absent or stale: resolution finds the file by hash, not by the recorded path.

## Resolving

`kur1ous.volume.VolumeSet.resolve(directory)` classifies every reference:

| Status | Meaning |
|---|---|
| `ok` | the recorded path exists and its bytes hash to the reference |
| `moved` | the recorded path is missing, the file was found elsewhere in `directory` by hash |
| `changed` | the recorded path exists but now holds different bytes |
| `missing` | no file under `directory` hashes to the reference |

`VolumeReference.from_file(name, path, recorded=...)` hashes and sizes a file on disk.

## Tests

- Fixture: `tests/fixtures/hero_volumes.krsvol`.
- Crate: `kur1ous-volume` (round trip; duplicate/empty names and a zero hash are refused).
- Python: `tests/test_volume.py` (resolution, move detection, change and missing).
