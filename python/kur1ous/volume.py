"""Python API for ``.krsvol`` — volume references.

A volume is **referenced, not embedded**: the file stays on disk (OpenVDB and the host own its
bytes), and the member carries a name, the path the file had when the reference was written, and
the SHA-256 and size of its bytes. The **hash is the identity** — a moved file still resolves by
content, while a file whose bytes changed no longer matches.

``VolumeSet.resolve(directory)`` resolves every reference against a directory of volume files and
reports, per reference, whether it is still ``ok`` at its recorded path, was ``moved`` (found
elsewhere by hash), ``changed`` (the recorded path holds different bytes) or ``missing``.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ._member import MemberFile

#: An unset reference. The core refuses one, because an all-zero hash names nothing.
EMPTY_ADDRESS = b"\x00" * 32


def _hash_file(path: str) -> bytes:
    """SHA-256 of a file's bytes, streamed so a large VDB is not read into memory at once."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


@dataclass
class VolumeReference:
    """One referenced volume: its name, where it was, and what its bytes hash to."""

    name: str
    path: str = ""
    hash: bytes = EMPTY_ADDRESS
    size: int = 0

    @classmethod
    def from_file(cls, name: str, path: str, recorded: Optional[str] = None) -> "VolumeReference":
        """A reference to the file at ``path``, hashed and sized now.

        ``recorded`` is the path written into the reference (default: ``path`` as given); the
        hash is the identity, the path only a hint.
        """
        return cls(
            name=name,
            path=path if recorded is None else recorded,
            hash=_hash_file(path),
            size=os.path.getsize(path),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "hash": list(self.hash),
            "size": int(self.size),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VolumeReference":
        return cls(
            name=data["name"],
            path=data.get("path", ""),
            hash=bytes(data.get("hash") or EMPTY_ADDRESS),
            size=int(data.get("size", 0)),
        )


@dataclass
class VolumeResolution:
    """How one reference resolved: ``ok``, ``moved``, ``changed`` or ``missing``."""

    name: str
    status: str
    path: Optional[str]
    recorded: str

    @property
    def found(self) -> bool:
        return self.status in ("ok", "moved")


@dataclass
class VolumeSet(MemberFile):
    """A set of volume references: a name and the volumes a scene points at."""

    @staticmethod
    def native_functions(native):
        return native.encode_volume, native.decode_volume

    name: str
    volumes: List[VolumeReference] = field(default_factory=list)

    def names(self) -> List[str]:
        """Every referenced volume's name, in order."""
        return [volume.name for volume in self.volumes]

    def volume(self, name: str) -> Optional[VolumeReference]:
        """The reference called ``name``, if there is one."""
        for volume in self.volumes:
            if volume.name == name:
                return volume
        return None

    def resolve(self, directory: str) -> List[VolumeResolution]:
        """Resolve each reference against the files under ``directory``.

        The recorded path is checked first. When it no longer exists the directory is walked and
        the file is found **by hash**, which is how a move is detected; when the recorded path
        exists but holds other bytes the status is ``changed``.
        """
        directory = os.path.abspath(directory)
        by_hash: Dict[bytes, str] = {}
        for root, _dirs, names in os.walk(directory):
            for name in sorted(names):
                full = os.path.join(root, name)
                try:
                    by_hash.setdefault(_hash_file(full), full)
                except OSError:
                    continue

        results: List[VolumeResolution] = []
        for reference in self.volumes:
            recorded = ""
            if reference.path:
                recorded = (
                    reference.path
                    if os.path.isabs(reference.path)
                    else os.path.join(directory, reference.path)
                )
            if recorded and os.path.isfile(recorded):
                try:
                    same = _hash_file(recorded) == reference.hash
                except OSError:
                    same = False
                results.append(
                    VolumeResolution(
                        name=reference.name,
                        status="ok" if same else "changed",
                        path=recorded,
                        recorded=reference.path,
                    )
                )
                continue
            found = by_hash.get(reference.hash)
            if found is not None:
                results.append(
                    VolumeResolution(
                        name=reference.name, status="moved", path=found, recorded=reference.path
                    )
                )
            else:
                results.append(
                    VolumeResolution(
                        name=reference.name, status="missing", path=None, recorded=reference.path
                    )
                )
        return results

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "volumes": [volume.to_dict() for volume in self.volumes]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VolumeSet":
        return cls(
            name=data["name"],
            volumes=[VolumeReference.from_dict(raw) for raw in data.get("volumes", [])],
        )
