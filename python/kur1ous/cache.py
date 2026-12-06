"""Python API for ``.krsf`` — an FX cache: geometry over time, stored once per distinct shape.

A cache is a **manifest**: each frame names a `.krsgeo` payload by content address and gives its
uncompressed size, and the blobs themselves live in a store keyed by that address. Repetition across
frames is the point rather than an accident — a hundred-frame cache of a mostly-static object stores
one payload — and `unique_geometry`, `authored_bytes`, `stored_bytes` and `dedupe_factor` make that
saving checkable instead of asserted.

Times are **canonical seconds** and must strictly increase: a cache is a sequence, and two entries at
one instant are not one. The manifest is the authority on the range, so a reader never derives it from
a scene's timeline — a host whose playback range is wider than what was cached would otherwise report
a longer clip than exists.

Compression belongs to the store, not the payload: the address is the hash of the *uncompressed*
form, so a container may compress a blob on disk as long as it decompresses before hashing, and every
cache hash stays stable while caches shrink.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ._member import MemberFile
from . import _ensure_native

#: An unset reference. The core refuses one, because an all-zero address names nothing.
EMPTY_ADDRESS = b"\x00" * 32


@dataclass
class Frame:
    """One frame: when it happens, which payload, and what that payload costs uncompressed."""

    time: float = 0.0
    geometry: bytes = EMPTY_ADDRESS
    size: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"time": float(self.time), "geometry": list(self.geometry), "size": int(self.size)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Frame":
        return cls(
            time=float(data.get("time", 0.0)),
            geometry=bytes(data.get("geometry") or EMPTY_ADDRESS),
            size=int(data.get("size", 0)),
        )


@dataclass
class Cache(MemberFile):
    """A cache: geometry over time, sampled."""

    @staticmethod
    def native_functions(native):
        """The `.cache` pair from the compiled extension."""
        return native.encode_cache, native.decode_cache

    name: str
    frames: List[Frame] = field(default_factory=list)

    def is_ordered(self) -> bool:
        """Whether every time is finite and strictly greater than the one before."""
        previous: Optional[float] = None
        for frame in self.frames:
            if frame.time != frame.time or frame.time in (float("inf"), float("-inf")):
                return False
            if previous is not None and frame.time <= previous:
                return False
            previous = frame.time
        return True

    def span(self) -> Optional[tuple]:
        """The covered span in canonical seconds, as ``(start, end)``."""
        if not self.frames:
            return None
        return (self.frames[0].time, self.frames[-1].time)

    def frame_at(self, time: float) -> Optional[Frame]:
        """The frame authored exactly at ``time``, if there is one."""
        for frame in self.frames:
            if frame.time == time:
                return frame
        return None

    def unique_geometry(self) -> int:
        """How many distinct payloads the cache names — the number of blobs a store must hold."""
        return len({frame.geometry for frame in self.frames})

    def authored_bytes(self) -> int:
        """What the frames cost if every one is stored: the naive total."""
        return sum(frame.size for frame in self.frames)

    def stored_bytes(self) -> int:
        """What they cost once identical payloads are stored once."""
        seen = set()
        total = 0
        for frame in self.frames:
            if frame.geometry in seen:
                continue
            seen.add(frame.geometry)
            total += frame.size
        return total

    def saved_bytes(self) -> int:
        """The bytes dedupe saves."""
        return max(0, self.authored_bytes() - self.stored_bytes())

    def dedupe_factor(self) -> float:
        """``authored / stored`` — ``1.0`` when nothing repeats, higher when payloads are shared."""
        stored = self.stored_bytes()
        if stored == 0:
            return 1.0
        return self.authored_bytes() / stored

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"name": self.name, "frames": [frame.to_dict() for frame in self.frames]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Cache":
        return cls(
            name=data["name"],
            frames=[Frame.from_dict(raw) for raw in data.get("frames", [])],
        )

    def bundle(self, payloads: Dict[str, bytes]) -> bytes:
        """One container: the manifest record, then each distinct payload once.

        ``payloads`` maps a hex address to its bytes. The core verifies each one against the address
        the manifest names and the size its frame declared, and refuses a missing or mismatched
        payload - so a bundle cannot carry something the manifest does not describe.
        """
        native = _ensure_native()
        return bytes(
            native.bundle_cache(
                self.encode(),
                [(bytes.fromhex(address), bytes(data)) for address, data in payloads.items()],
            )
        )

    @classmethod
    def unpack(cls, data: bytes) -> Tuple["Cache", Dict[str, bytes]]:
        """Read a bundle back as ``(cache, {hex address: payload})``, verified against the manifest."""
        native = _ensure_native()
        manifest, payloads = native.unpack_cache(bytes(data))
        return cls.decode(bytes(manifest)), {
            bytes(address).hex(): bytes(payload) for address, payload in payloads
        }

    def save_bundle(self, path: str, payloads: Dict[str, bytes]) -> None:
        """Write a bundled cache: the manifest and its payloads in one file."""
        with open(path, "wb") as handle:
            handle.write(self.bundle(payloads))

    @classmethod
    def load_bundle(cls, path: str) -> Tuple["Cache", Dict[str, bytes]]:
        """Read a bundled cache written by :meth:`save_bundle`."""
        with open(path, "rb") as handle:
            return cls.unpack(handle.read())
