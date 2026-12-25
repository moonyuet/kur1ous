"""Python API for ``.krsref`` — reference layers.

A reference layer names external kur1ous files by path and does not embed them. Paths resolve
relative to the file that holds them (absolute paths stay absolute), so editing a referenced
file is picked up on the next resolve — the USD referencing idea applied to the ``.krs*`` family.

A reference can stay **live** (path only) or be **pinned** to the SHA-256 and size of the target's
bytes; a pinned reference still resolves by path, but reports ``changed`` when the bytes no longer
match. Setting ``load=False`` marks an **unloaded payload**: resolution reports it without opening
the target, mirroring an unloaded USD payload. A reference to another ``.krsref`` nests, and each
reference is exposed under a slash-separated namespace path; cycles are reported as ``cycle``.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import _ensure_native
from ._member import MemberFile

#: The record kind for a reference layer (``.krsref``).
REFERENCE_KIND = 0x13

#: Kind codes a reference may land on, named as their canonical extension.
KIND_EXTENSIONS = {
    0x01: ".krs",
    0x02: ".krsm",
    0x03: ".krsz",
    0x04: ".krsx",
    0x05: ".krsc",
    0x06: ".krsl",
    0x07: ".krsly",
    0x08: ".krscam",
    0x09: ".krsr",
    0x0A: ".krsa",
    0x0B: ".krsf",
    0x0C: ".krspt",
    0x0D: ".krsmt",
    0x0E: ".krsb",
    0x0F: ".krsgeo",
    0x10: ".krse",
    0x11: ".krsvol",
    0x12: ".krstx",
    0x13: ".krsref",
}


def _hash_file(path: str) -> bytes:
    """SHA-256 of a file's bytes, streamed so a large referenced file is not loaded at once."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _absolute_path(directory: str, recorded: str) -> str:
    if os.path.isabs(recorded):
        return os.path.normpath(recorded)
    return os.path.normpath(os.path.join(directory, recorded))


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


@dataclass
class Reference:
    """One external reference: a name, a path, an optional content pin, and its load state."""

    name: str
    path: str
    hash: Optional[bytes] = None
    size: Optional[int] = None
    load: bool = True

    @classmethod
    def from_file(
        cls,
        name: str,
        path: str,
        recorded: Optional[str] = None,
        pin: bool = True,
    ) -> "Reference":
        """A reference to the file at ``path``.

        ``recorded`` is the path written into the layer (default: ``path`` as given). With
        ``pin=True`` the SHA-256 and size are recorded now; with ``pin=False`` the reference is
        live and follows the file's current bytes.
        """
        recorded_path = path if recorded is None else recorded
        if not pin:
            return cls(name=name, path=recorded_path)
        return cls(
            name=name,
            path=recorded_path,
            hash=_hash_file(path),
            size=os.path.getsize(path),
        )

    @property
    def pinned(self) -> bool:
        """Whether this reference records a content hash."""
        return self.hash is not None

    def with_load(self, load: bool) -> "Reference":
        """Return this reference with its payload load state changed."""
        return Reference(self.name, self.path, self.hash, self.size, load)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"name": self.name, "path": self.path}
        if self.hash is not None:
            out["hash"] = list(self.hash)
        if self.size is not None:
            out["size"] = int(self.size)
        if not self.load:
            out["load"] = False
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Reference":
        raw_hash = data.get("hash")
        return cls(
            name=data["name"],
            path=data["path"],
            hash=bytes(raw_hash) if raw_hash is not None else None,
            size=int(data["size"]) if data.get("size") is not None else None,
            load=bool(data.get("load", True)),
        )


@dataclass
class ReferenceResolution:
    """How one reference resolved against the files on disk."""

    namespace: str
    path: str
    absolute: Optional[str]
    status: str
    kind: Optional[str]
    reference: Reference

    @property
    def pinned(self) -> bool:
        return self.reference.pinned

    def load(self, optics=None):
        """Load the referenced member when this resolution is ``ok`` (or ``locked`` with optics).

        Uses :func:`load_member`, so a resolved reference can be opened without the caller
        mapping its extension to a Python class first.
        """
        if self.status not in ("ok", "locked"):
            raise ValueError(f"reference {self.namespace!r} is {self.status}, not ok")
        return load_member(self.absolute, optics=optics)


@dataclass
class ReferenceSet(MemberFile):
    """A reference layer: a name and the external files it mounts, in authored order."""

    @staticmethod
    def native_functions(native):
        return native.encode_reference, native.decode_reference

    name: str
    references: List[Reference] = field(default_factory=list)

    def names(self) -> List[str]:
        """Every mounted reference's name, in order."""
        return [reference.name for reference in self.references]

    def reference(self, name: str) -> Optional[Reference]:
        """The reference mounted as ``name``, if there is one."""
        for reference in self.references:
            if reference.name == name:
                return reference
        return None

    def resolve(
        self,
        base_directory: Optional[str] = None,
        recursive: bool = True,
        source_path: Optional[str] = None,
    ) -> List[ReferenceResolution]:
        """Resolve this layer's references against ``base_directory``.

        Relative paths are resolved against ``base_directory`` (default: the current directory).
        Pass ``source_path`` — the file this layer was loaded from — to detect a direct reference
        back to itself; nested layers always know their own path. With ``recursive=True`` a
        loaded reference to another ``.krsref`` contributes its own references under the parent's
        namespace. Each resolved entry reports ``kind`` (the target's canonical extension),
        ``status`` and the absolute target path when one could be computed.
        """
        directory = os.path.abspath(base_directory or os.getcwd())
        stack = [_path_key(source_path)] if source_path else []
        results: List[ReferenceResolution] = []
        _resolve_into(self, directory, "", recursive, stack, results)
        return results

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "references": [reference.to_dict() for reference in self.references],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReferenceSet":
        return cls(
            name=data["name"],
            references=[
                Reference.from_dict(raw) for raw in data.get("references", [])
            ],
        )


def _resolve_into(
    references: ReferenceSet,
    directory: str,
    namespace: str,
    recursive: bool,
    stack: List[str],
    results: List[ReferenceResolution],
) -> None:
    for reference in references.references:
        current = f"{namespace}/{reference.name}" if namespace else reference.name
        absolute = _absolute_path(directory, reference.path)
        if not reference.load:
            results.append(
                ReferenceResolution(
                    current, reference.path, absolute, "unloaded", None, reference
                )
            )
            continue
        if _path_key(absolute) in stack:
            results.append(
                ReferenceResolution(current, reference.path, absolute, "cycle", None, reference)
            )
            continue
        if not os.path.isfile(absolute):
            results.append(
                ReferenceResolution(current, reference.path, absolute, "missing", None, reference)
            )
            continue
        try:
            records = _ensure_native().read_records(absolute)
        except (OSError, ValueError, RuntimeError):
            records = []
        if not records:
            results.append(
                ReferenceResolution(current, reference.path, absolute, "invalid", None, reference)
            )
            continue
        kind_code = records[0][0]
        kind = KIND_EXTENSIONS.get(kind_code, f"0x{kind_code:02x}")
        if kind_code == 0x10:
            from .optics import OpticsSecurityError, inspect_container

            try:
                inspected = inspect_container(absolute)
                env = inspected[0].get("envelope") if inspected else None
                if env is not None:
                    inner_ext = KIND_EXTENSIONS.get(env.inner_kind, "")
                    kind = f"sealed:{inner_ext}" if inner_ext else ".krse"
            except OpticsSecurityError:
                results.append(
                    ReferenceResolution(
                        current, reference.path, absolute, "invalid", ".krse", reference
                    )
                )
                continue
        if reference.hash is not None:
            try:
                matches = _hash_file(absolute) == reference.hash
                if matches and reference.size is not None:
                    matches = os.path.getsize(absolute) == reference.size
            except OSError:
                matches = False
            if not matches:
                results.append(
                    ReferenceResolution(current, reference.path, absolute, "changed", kind, reference)
                )
                continue

        if kind_code == 0x10:
            results.append(
                ReferenceResolution(current, reference.path, absolute, "locked", kind, reference)
            )
            continue

        if recursive and kind_code == REFERENCE_KIND:
            try:
                nested = ReferenceSet.load(absolute)
            except Exception:  # noqa: BLE001 - a malformed nested layer is an invalid target
                results.append(
                    ReferenceResolution(
                        current, reference.path, absolute, "invalid", kind, reference
                    )
                )
                continue
            results.append(
                ReferenceResolution(current, reference.path, absolute, "ok", kind, reference)
            )
            stack.append(_path_key(absolute))
            try:
                _resolve_into(
                    nested, os.path.dirname(absolute), current, recursive, stack, results
                )
            finally:
                stack.pop()
        else:
            results.append(
                ReferenceResolution(current, reference.path, absolute, "ok", kind, reference)
            )


def load_member(path: str, optics=None):
    """Load one typed member by reading its first index record's kind.

    Supports the single-record member types that have a Python class (models, looks, lights,
    cameras, rigs, animation, caches, point clouds, blend sets, volumes, textures, materials,
    libraries, layouts, combos and reference layers). Sealed ``0x10`` envelopes are opened via
    the supplied or active :class:`~kur1ous.optics.OpticsContext` (strictly: raises
    :class:`~kur1ous.optics.OpticsLockedError` when unauthorized).
    """
    records = _ensure_native().read_records(path)
    if not records:
        raise ValueError(f"{path}: not a valid kur1ous container")
    kind = records[0][0]
    raw_data = None
    if kind == 0x10:
        from .optics import read_container_records, resolve_context

        result = resolve_context(optics).open_file(path, policy="strict")
        raw_data = result.data
        inner = read_container_records(raw_data, verify_hashes=True)
        if not inner:
            raise ValueError(f"{path}: sealed container holds no records")
        kind = inner[0]["kind_code"]

    from . import (
        animation,
        blend,
        cache,
        camera,
        combo,
        layout,
        library,
        light,
        look,
        material,
        model,
        pointcloud,
        rig,
        texture,
        volume,
    )

    classes = {
        0x02: model.Model,
        0x03: look.Look,
        0x04: light.LightRig,
        0x05: combo.Combo,
        0x06: library.Library,
        0x07: layout.Layout,
        0x08: camera.CameraRig,
        0x09: rig.Rig,
        0x0A: animation.Clip,
        0x0B: cache.Cache,
        0x0C: pointcloud.PointCloud,
        0x0D: material.Material,
        0x0E: blend.BlendSet,
        0x11: volume.VolumeSet,
        0x12: texture.Texture,
        0x13: ReferenceSet,
    }
    cls = classes.get(kind)
    if cls is None:
        raise ValueError(f"{path}: no typed member loader for kind 0x{kind:02x}")
    if raw_data is not None:
        return cls.decode(raw_data)
    return cls.load(path)


def resolve(path: str, recursive: bool = True) -> List[ReferenceResolution]:
    """Load the ``.krsref`` at ``path`` and resolve its references (and nested layers).

    Relative paths are resolved against each layer's own directory. A direct or indirect
    reference back to a layer already being resolved is reported as ``cycle`` rather than
    followed again.
    """
    absolute = os.path.abspath(path)
    references = ReferenceSet.load(absolute)
    return references.resolve(
        os.path.dirname(absolute), recursive=recursive, source_path=absolute
    )
