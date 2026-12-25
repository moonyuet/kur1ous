"""Optional ``kur1ous-optics`` integration (``0x10`` sealed envelopes & layer fallbacks).

This module has **zero cryptographic dependencies**. Reading, inspecting and checking
whether a ``.krs*`` container carries ``0x10`` sealed envelopes works everywhere with
pure Python stdlib. Decryption and sealing lazily import the optional ``kur1ous_optics``
package only when needed.

Security boundary:
    - Fallbacks apply **only** when ``kur1ous_optics`` is not installed, no role grant
      or view transcript is configured, or a role lacks authorization for a sealed layer
      (``UnauthorizedLayer`` / ``MissingSlot``).
    - Tampered ciphertext, mismatched view transcripts, invalid AEAD tags, bad record
      hashes, and malformed ``KRSE`` headers **always** fail closed with
      :class:`OpticsSecurityError`.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import importlib
import importlib.util
import json
import os
import struct
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

#: Reserved container record kind for ``kur1ous-optics`` sealed envelopes.
RECORD_KIND_SEALED = 0x10

#: Container header and index record constants (mirrors ``kur1ous-index``).
CONTAINER_MAGIC = b"KRSC"
RECORD_MAGIC = b"KRS1"
HEADER_SIZE = 16
RECORD_SIZE = 64
FLAG_COMPRESSED_ZLIB = 0x01

#: Sealed envelope wire constants (mirrors ``kur1ous-optics/docs/sealed_envelope.md``).
ENVELOPE_MAGIC = b"KRSE"
ENVELOPE_FORMAT_VERSION = 1
ENVELOPE_PREFIX_SIZE = 12
PAYLOAD_NONCE_SIZE = 12
AEAD_TAG_SIZE = 16

#: Canonical fallback policy names.
FALLBACK_POLICIES = ("fallback", "strict", "skip")

#: Map every member ``RecordKind`` byte to its canonical ``kur1ous-optics`` layer name.
KIND_TO_LAYER: Dict[int, str] = {
    0x02: "geometry",     # .krsm model
    0x0F: "geometry",     # .krsgeo geometry
    0x07: "layout",       # .krsly layout
    0x03: "look",         # .krsz look
    0x0D: "materials",    # .krsmt material
    0x12: "materials",    # .krstx texture
    0x04: "light",        # .krsx light rig
    0x08: "cameras",      # .krscam camera rig
    0x09: "rig",          # .krsr skeleton
    0x0A: "animation",    # .krsa animation clip
    0x0E: "blend_shapes", # .krsb blend shapes
    0x0B: "cache",        # .krsf FX cache
    0x0C: "pointcloud",   # .krspt point cloud
    0x11: "volume",       # .krsvol volume references
    0x13: "reference",    # .krsref reference layer
}

#: Record kinds representing bundle/index manifests (left unsealed by default).
MANIFEST_KINDS = frozenset({0x01, 0x05, 0x06})

_ADDRESSING_NAMES = {
    0: "plaintext_hash",
    1: "ciphertext_hash",
}


class OpticsError(RuntimeError):
    """Base exception for ``kur1ous-optics`` operations."""


class OpticsLockedError(OpticsError):
    """Raised when a sealed layer cannot be opened under ``strict`` policy."""

    def __init__(self, message: str, locked: Sequence["LockedLayer"] = ()) -> None:
        super().__init__(message)
        self.locked: Tuple[LockedLayer, ...] = tuple(locked)


class OpticsUnavailableError(OpticsLockedError):
    """Raised when ``kur1ous_optics`` is required but not installed."""


class OpticsSecurityError(OpticsError):
    """Raised on integrity, authentication, transcript, or wire-format failure.

    Always fails closed regardless of fallback policy.
    """


@dataclass(frozen=True)
class EnvelopeInfo:
    """Cleartext metadata parsed from a ``0x10`` ``KRSE`` sealed envelope header."""

    workspace_id: str
    layer: str
    inner_kind: int
    inner_version: int
    addressing_mode: str
    plaintext_address: Optional[str]
    plaintext_size: int
    roles: Tuple[str, ...]
    cipher_suite: int = 1
    format_version: int = ENVELOPE_FORMAT_VERSION

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "layer": self.layer,
            "inner_kind": self.inner_kind,
            "inner_version": self.inner_version,
            "addressing_mode": self.addressing_mode,
            "plaintext_address": self.plaintext_address,
            "plaintext_size": self.plaintext_size,
            "roles": list(self.roles),
            "cipher_suite": self.cipher_suite,
            "format_version": self.format_version,
        }


@dataclass
class LockedLayer:
    """Record describing one sealed layer left locked (or substituted with a fallback)."""

    layer: str
    inner_kind: int
    roles: Tuple[str, ...] = ()
    reason: str = ""
    path: Optional[str] = None
    workspace_id: str = ""
    record_index: int = 0
    plaintext_address: Optional[str] = None
    fallback_action: str = "none"
    fallback_node: Any = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "layer": self.layer,
            "inner_kind": self.inner_kind,
            "roles": list(self.roles),
            "reason": self.reason,
            "path": self.path,
            "workspace_id": self.workspace_id,
            "record_index": self.record_index,
            "plaintext_address": self.plaintext_address,
            "fallback_action": self.fallback_action,
        }

    def format(self) -> str:
        roles_text = ", ".join(self.roles) if self.roles else "none"
        location = f" ({self.path})" if self.path else ""
        return (
            f"locked layer '{self.layer}'{location} [roles: {roles_text}, "
            f"fallback: {self.fallback_action}]: {self.reason}"
        )


@dataclass
class OpenResult:
    """Outcome of opening a ``KRSC`` container (or raw ``.krsgeo``) with optics."""

    data: bytes
    opened_count: int = 0
    locked: List[LockedLayer] = field(default_factory=list)
    was_sealed: bool = False

    @property
    def has_locked(self) -> bool:
        return bool(self.locked)

    @property
    def all_locked(self) -> bool:
        return self.was_sealed and self.opened_count == 0 and bool(self.locked)

    @property
    def locked_layers(self) -> Tuple[str, ...]:
        return tuple(item.layer for item in self.locked)


# ---------------------------------------------------------------------------
# Optional dependency detection
# ---------------------------------------------------------------------------


def is_available() -> bool:
    """Return ``True`` when the optional ``kur1ous_optics`` package can be imported."""
    if "kur1ous_optics" in sys.modules:
        return sys.modules["kur1ous_optics"] is not None
    try:
        return importlib.util.find_spec("kur1ous_optics") is not None
    except (ImportError, ValueError):
        return False


def _import_optics_module():
    """Lazily import ``kur1ous_optics`` or raise :class:`OpticsUnavailableError`."""
    if "kur1ous_optics" in sys.modules:
        mod = sys.modules["kur1ous_optics"]
        if mod is None:
            raise OpticsUnavailableError(
                "kur1ous_optics is not available; install kur1ous-optics to open or seal 0x10 layers"
            )
        return mod
    try:
        return importlib.import_module("kur1ous_optics")
    except ImportError as exc:
        raise OpticsUnavailableError(
            "kur1ous_optics is not installed; install kur1ous-optics to open or seal 0x10 layers"
        ) from exc


# ---------------------------------------------------------------------------
# Pure-Python zero-crypto KRSC container & 0x10 KRSE envelope parser
# ---------------------------------------------------------------------------


def _as_bytes_and_path(data_or_path: Union[bytes, bytearray, memoryview, str, os.PathLike]) -> Tuple[bytes, Optional[str]]:
    if isinstance(data_or_path, (str, os.PathLike)):
        path_str = os.fspath(data_or_path)
        return Path(path_str).read_bytes(), path_str
    return bytes(data_or_path), None


def inspect_envelope(data: bytes) -> EnvelopeInfo:
    """Parse the cleartext header of a ``0x10`` ``KRSE`` sealed envelope without keys.

    Raises :class:`OpticsSecurityError` if the envelope prefix or JSON header is malformed.
    """
    raw = bytes(data)
    if len(raw) < ENVELOPE_PREFIX_SIZE:
        raise OpticsSecurityError(
            f"truncated sealed envelope ({len(raw)} bytes < {ENVELOPE_PREFIX_SIZE})"
        )
    if raw[:4] != ENVELOPE_MAGIC:
        raise OpticsSecurityError(
            f"invalid sealed envelope magic {raw[:4]!r}; expected {ENVELOPE_MAGIC!r}"
        )
    format_version, cipher_suite, addressing_byte, header_len = struct.unpack_from("<HBBI", raw, 4)
    if format_version != ENVELOPE_FORMAT_VERSION:
        raise OpticsSecurityError(
            f"unsupported sealed envelope format_version {format_version}; "
            f"expected {ENVELOPE_FORMAT_VERSION}"
        )
    header_end = ENVELOPE_PREFIX_SIZE + header_len
    if header_end > len(raw):
        raise OpticsSecurityError(
            f"sealed envelope header_json_len {header_len} exceeds payload length {len(raw)}"
        )
    min_total = header_end + PAYLOAD_NONCE_SIZE + AEAD_TAG_SIZE
    if len(raw) < min_total:
        raise OpticsSecurityError(
            f"sealed envelope truncated before nonce/tag ({len(raw)} bytes < {min_total})"
        )
    try:
        header = json.loads(raw[ENVELOPE_PREFIX_SIZE:header_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpticsSecurityError(f"malformed sealed envelope JSON header: {exc}") from exc
    if not isinstance(header, dict):
        raise OpticsSecurityError("sealed envelope JSON header must be an object")

    for required in ("workspace_id", "layer", "inner_kind", "inner_version", "plaintext_size", "slots"):
        if required not in header:
            raise OpticsSecurityError(f"sealed envelope header missing required field {required!r}")

    slots = header.get("slots")
    if not isinstance(slots, list):
        raise OpticsSecurityError("sealed envelope 'slots' field must be a list")
    roles: List[str] = []
    for slot in slots:
        if not isinstance(slot, dict) or not isinstance(slot.get("role"), str):
            raise OpticsSecurityError("sealed envelope slot missing string 'role'")
        roles.append(slot["role"])

    addr_mode = _ADDRESSING_NAMES.get(addressing_byte, f"unknown({addressing_byte})")
    plaintext_addr = header.get("plaintext_address")
    if plaintext_addr is not None and not isinstance(plaintext_addr, str):
        raise OpticsSecurityError("sealed envelope 'plaintext_address' must be a string or null")

    return EnvelopeInfo(
        workspace_id=str(header["workspace_id"]),
        layer=str(header["layer"]),
        inner_kind=int(header["inner_kind"]),
        inner_version=int(header["inner_version"]),
        addressing_mode=addr_mode,
        plaintext_address=plaintext_addr,
        plaintext_size=int(header["plaintext_size"]),
        roles=tuple(roles),
        cipher_suite=int(cipher_suite),
        format_version=int(format_version),
    )


def read_container_records(data: bytes, *, verify_hashes: bool = True) -> List[Dict[str, Any]]:
    """Parse every record in a ``KRSC`` container, inflating zlib payloads when flagged."""
    raw = bytes(data)
    if len(raw) < HEADER_SIZE or raw[:4] != CONTAINER_MAGIC:
        raise OpticsSecurityError("not a valid KRSC container")
    _version, header_size, record_count, _reserved = struct.unpack_from("<HHII", raw, 4)
    if header_size < HEADER_SIZE:
        raise OpticsSecurityError(f"invalid KRSC header_size {header_size}")
    table_end = header_size + record_count * RECORD_SIZE
    if table_end > len(raw):
        raise OpticsSecurityError("KRSC record table extends beyond container bounds")

    records: List[Dict[str, Any]] = []
    for idx in range(record_count):
        pos = header_size + idx * RECORD_SIZE
        magic = raw[pos : pos + 4]
        if magic != RECORD_MAGIC:
            raise OpticsSecurityError(f"invalid KRS1 record magic at index {idx}")
        kind_code, flags, rec_version, offset, size = struct.unpack_from("<BBHQQ", raw, pos + 4)
        declared_hash = raw[pos + 24 : pos + 56]
        end = offset + size
        if end > len(raw):
            raise OpticsSecurityError(f"record {idx} payload extends beyond container bounds")
        stored = raw[offset:end]
        if flags == 0:
            payload = stored
        elif flags == FLAG_COMPRESSED_ZLIB:
            try:
                payload = zlib.decompress(stored)
            except zlib.error as exc:
                raise OpticsSecurityError(f"record {idx} failed zlib decompression: {exc}") from exc
        else:
            raise OpticsSecurityError(f"record {idx} uses unsupported flags 0x{flags:02x}")

        digest = hashlib.sha256(payload).digest()
        hash_ok = digest == declared_hash
        if verify_hashes and not hash_ok:
            raise OpticsSecurityError(f"record {idx} failed SHA-256 verification")

        records.append(
            {
                "index": idx,
                "kind_code": int(kind_code),
                "flags": int(flags),
                "version": int(rec_version),
                "size": int(size),
                "declared_hash": declared_hash.hex(),
                "hash_verified": hash_ok,
                "payload": payload,
            }
        )
    return records


def build_container_records(records: Sequence[Tuple[int, int, bytes]]) -> bytes:
    """Build a valid uncompressed ``KRSC`` container from ``(kind_code, version, payload)`` tuples."""
    count = len(records)
    header = struct.pack("<4sHHII", CONTAINER_MAGIC, 1, HEADER_SIZE, count, 0)
    offset = HEADER_SIZE + count * RECORD_SIZE
    table_parts: List[bytes] = []
    payload_parts: List[bytes] = []
    for kind_code, version, payload in records:
        blob = bytes(payload)
        digest = hashlib.sha256(blob).digest()
        table_parts.append(
            struct.pack(
                "<4sBBHQQ32s8s",
                RECORD_MAGIC,
                int(kind_code) & 0xFF,
                0,
                int(version) & 0xFFFF,
                offset,
                len(blob),
                digest,
                b"\x00" * 8,
            )
        )
        payload_parts.append(blob)
        offset += len(blob)
    return b"".join([header, *table_parts, *payload_parts])


def inspect_container(
    data_or_path: Union[bytes, bytearray, memoryview, str, os.PathLike],
    *,
    verify_hashes: bool = True,
) -> List[Dict[str, Any]]:
    """Inspect every record in a ``KRSC`` container, parsing ``0x10`` envelopes with zero crypto."""
    raw, _path = _as_bytes_and_path(data_or_path)
    records = read_container_records(raw, verify_hashes=verify_hashes)
    reports: List[Dict[str, Any]] = []
    for rec in records:
        envelope: Optional[EnvelopeInfo] = None
        error: Optional[str] = None
        if rec["kind_code"] == RECORD_KIND_SEALED:
            try:
                envelope = inspect_envelope(rec["payload"])
            except OpticsSecurityError as exc:
                error = str(exc)
        reports.append(
            {
                "index": rec["index"],
                "kind_code": rec["kind_code"],
                "version": rec["version"],
                "flags": rec["flags"],
                "size": rec["size"],
                "declared_hash": rec["declared_hash"],
                "hash_verified": rec["hash_verified"],
                "envelope": envelope,
                "error": error,
            }
        )
    return reports


def is_sealed(data_or_path: Union[bytes, bytearray, memoryview, str, os.PathLike]) -> bool:
    """Return ``True`` if ``data_or_path`` is a ``KRSC`` container with any ``0x10`` record.

    Non-container files (such as raw ``.krsgeo`` blobs) and unsealed containers return ``False``.
    """
    if isinstance(data_or_path, (str, os.PathLike)):
        path_str = os.fspath(data_or_path)
        if not os.path.isfile(path_str):
            return False
        with open(path_str, "rb") as handle:
            head = handle.read(HEADER_SIZE)
            if len(head) < HEADER_SIZE or head[:4] != CONTAINER_MAGIC:
                return False
            _version, header_size, record_count, _reserved = struct.unpack_from("<HHII", head, 4)
            if header_size < HEADER_SIZE:
                return False
            if header_size > HEADER_SIZE:
                handle.seek(header_size)
            table = handle.read(record_count * RECORD_SIZE)
            if len(table) < record_count * RECORD_SIZE:
                return False
            for idx in range(record_count):
                pos = idx * RECORD_SIZE
                if table[pos : pos + 4] == RECORD_MAGIC and table[pos + 4] == RECORD_KIND_SEALED:
                    return True
            return False

    raw = bytes(data_or_path)
    if len(raw) < HEADER_SIZE or raw[:4] != CONTAINER_MAGIC:
        return False
    _version, header_size, record_count, _reserved = struct.unpack_from("<HHII", raw, 4)
    if header_size < HEADER_SIZE or header_size + record_count * RECORD_SIZE > len(raw):
        return False
    for idx in range(record_count):
        pos = header_size + idx * RECORD_SIZE
        if raw[pos : pos + 4] == RECORD_MAGIC and raw[pos + 4] == RECORD_KIND_SEALED:
            return True
    return False


def sealed_layers(data_or_path: Union[bytes, bytearray, memoryview, str, os.PathLike]) -> List[EnvelopeInfo]:
    """Return :class:`EnvelopeInfo` entries for every ``0x10`` record in ``data_or_path``."""
    if not is_sealed(data_or_path):
        return []
    out: List[EnvelopeInfo] = []
    for rec in inspect_container(data_or_path):
        if rec["kind_code"] == RECORD_KIND_SEALED:
            if rec["error"]:
                raise OpticsSecurityError(rec["error"])
            if rec["envelope"] is not None:
                out.append(rec["envelope"])
    return out


def locked_material_def(slot: str, locked: Optional[LockedLayer] = None):
    """Build the neutral matte fallback :class:`MaterialDef` for a locked material slot."""
    from kur1ous.dcc._look import MaterialDef

    del locked  # Reserved for future per-layer/role tinting while keeping names stable.
    label = f"kur1ous_locked_{slot}" if slot else "kur1ous_locked"
    return MaterialDef(
        name=label,
        shader="open_pbr_surface",
        values={
            "color": (0.38, 0.35, 0.42),
            "roughness": 0.85,
            "metallic": 0.0,
        },
    )


def _locked_from_inspection(
    reports: Sequence[Mapping[str, Any]],
    reason: str,
    path: Optional[str] = None,
) -> List[LockedLayer]:
    locked: List[LockedLayer] = []
    for rec in reports:
        if rec["kind_code"] != RECORD_KIND_SEALED:
            continue
        if rec["error"]:
            raise OpticsSecurityError(f"record {rec['index']} malformed envelope: {rec['error']}")
        env: EnvelopeInfo = rec["envelope"]
        locked.append(
            LockedLayer(
                layer=env.layer,
                inner_kind=env.inner_kind,
                roles=env.roles,
                reason=reason,
                path=path,
                workspace_id=env.workspace_id,
                record_index=int(rec["index"]),
                plaintext_address=env.plaintext_address,
            )
        )
    return locked


def _validate_policy(policy: str) -> str:
    if policy not in FALLBACK_POLICIES:
        raise ValueError(
            f"invalid optics policy {policy!r}; expected one of {FALLBACK_POLICIES}"
        )
    return policy


# ---------------------------------------------------------------------------
# OpticsContext and session management
# ---------------------------------------------------------------------------


@dataclass
class OpticsContext:
    """Optional session configuration for opening and sealing ``0x10`` layers."""

    grant: Any = None
    transcript: Any = None
    keystore: Any = None
    master_passphrase: Optional[str] = None
    seal_roles: Sequence[str] = ()
    role_transcripts: Mapping[str, str] = field(default_factory=dict)
    addressing: str = "plaintext"
    seal_layers: Optional[Sequence[str]] = None
    policy: str = "fallback"

    def __post_init__(self) -> None:
        self.policy = _validate_policy(self.policy)
        self.seal_roles = tuple(self.seal_roles)
        self.role_transcripts = dict(self.role_transcripts)
        if self.seal_layers is not None:
            self.seal_layers = tuple(self.seal_layers)

    @property
    def can_open(self) -> bool:
        """True when a grant and transcript are configured and ``kur1ous_optics`` is available."""
        return is_available() and self.grant is not None and self.transcript is not None

    @property
    def can_seal(self) -> bool:
        """True when keystore + passphrase + roles + role transcripts are configured for sealing."""
        return (
            self.keystore is not None
            and self.master_passphrase is not None
            and bool(self.seal_roles)
            and bool(self.role_transcripts)
        )

    @classmethod
    def disabled(cls, policy: str = "fallback") -> "OpticsContext":
        """Return an unconfigured context that leaves sealed layers to ``policy``."""
        return cls(policy=policy)

    @classmethod
    def from_grant_file(
        cls,
        grant_path: Union[str, os.PathLike],
        passphrase: str,
        transcript: Any,
        *,
        policy: str = "fallback",
    ) -> "OpticsContext":
        """Load a standalone ``.krsgrant`` JSON file using ``kur1ous_optics``."""
        optics_mod = _import_optics_module()
        wrapped_json = Path(grant_path).read_text(encoding="utf-8")
        grant = optics_mod.Keystore.unwrap_grant(wrapped_json, passphrase)
        return cls(grant=grant, transcript=transcript, policy=policy)

    @classmethod
    def from_keystore(
        cls,
        keystore_path: Union[str, os.PathLike],
        principal: str,
        role: str,
        grant_passphrase: str,
        transcript: Any,
        *,
        policy: str = "fallback",
        master_passphrase: Optional[str] = None,
        seal_roles: Sequence[str] = (),
        role_transcripts: Mapping[str, str] = (),
        addressing: str = "plaintext",
        seal_layers: Optional[Sequence[str]] = None,
    ) -> "OpticsContext":
        """Open a role grant from a ``<project>.krskeystore`` (and optionally enable sealing)."""
        optics_mod = _import_optics_module()
        keystore = optics_mod.Keystore.load(keystore_path)
        grant = keystore.open_grant(principal, role, grant_passphrase)
        return cls(
            grant=grant,
            transcript=transcript,
            keystore=keystore if master_passphrase is not None else None,
            master_passphrase=master_passphrase,
            seal_roles=seal_roles,
            role_transcripts=dict(role_transcripts) if role_transcripts else {},
            addressing=addressing,
            seal_layers=seal_layers,
            policy=policy,
        )

    @classmethod
    def from_env(cls) -> "OpticsContext":
        """Construct an :class:`OpticsContext` from ``KUR1OUS_OPTICS_*`` environment variables."""
        raw_policy = os.environ.get("KUR1OUS_OPTICS_POLICY", "fallback").strip() or "fallback"
        policy = _validate_policy(raw_policy)
        grant_path = os.environ.get("KUR1OUS_OPTICS_GRANT", "").strip()
        keystore_path = os.environ.get("KUR1OUS_OPTICS_KEYSTORE", "").strip()
        passphrase = os.environ.get("KUR1OUS_OPTICS_PASSPHRASE")
        transcript = os.environ.get("KUR1OUS_OPTICS_TRANSCRIPT", "").strip() or None
        principal = os.environ.get("KUR1OUS_OPTICS_PRINCIPAL", "").strip()
        role = os.environ.get("KUR1OUS_OPTICS_ROLE", "").strip()

        if not is_available() or passphrase is None or transcript is None:
            return cls(transcript=transcript, policy=policy)
        if grant_path:
            return cls.from_grant_file(grant_path, passphrase, transcript, policy=policy)
        if keystore_path and principal and role:
            return cls.from_keystore(
                keystore_path, principal, role, passphrase, transcript, policy=policy
            )
        return cls(transcript=transcript, policy=policy)

    def resolve_transcript(self) -> Optional[str]:
        """Resolve ``self.transcript`` to a 64-char lowercase hex SHA-256 digest."""
        if self.transcript is None:
            return None
        if isinstance(self.transcript, str):
            digest = self.transcript.strip().lower()
            if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise OpticsSecurityError(
                    f"invalid view transcript hex digest {self.transcript!r}"
                )
            return digest
        if hasattr(self.transcript, "digest_hex"):
            return str(self.transcript.digest_hex()).lower()
        optics_mod = _import_optics_module()
        return str(optics_mod.ViewTranscript(list(self.transcript)).digest_hex()).lower()

    def open_bytes(
        self,
        data: bytes,
        *,
        path: Optional[str] = None,
        policy: Optional[str] = None,
    ) -> OpenResult:
        """Open ``0x10`` records in a ``KRSC`` container according to ``policy``.

        Integrity errors and decryption/transcript failures always raise
        :class:`OpticsSecurityError`.
        """
        raw = bytes(data)
        effective_policy = _validate_policy(self.policy if policy is None else policy)
        if not is_sealed(raw):
            return OpenResult(data=raw, opened_count=0, locked=[], was_sealed=False)

        # Always verify container hashes and cleartext KRSE headers first (zero crypto).
        reports = inspect_container(raw, verify_hashes=True)
        env_by_index: Dict[int, EnvelopeInfo] = {}
        for rec in reports:
            if rec["kind_code"] == RECORD_KIND_SEALED:
                if rec["error"]:
                    raise OpticsSecurityError(
                        f"record {rec['index']} malformed envelope: {rec['error']}"
                    )
                env_by_index[int(rec["index"])] = rec["envelope"]

        if not is_available():
            locked = _locked_from_inspection(
                reports,
                "kur1ous_optics is not installed",
                path=path,
            )
            if effective_policy == "strict":
                raise OpticsUnavailableError(
                    "cannot open sealed 0x10 container: kur1ous_optics is not installed",
                    locked=locked,
                )
            return OpenResult(data=raw, opened_count=0, locked=locked, was_sealed=True)

        transcript_hex = self.resolve_transcript()
        if self.grant is None or transcript_hex is None:
            reason = (
                "no kur1ous-optics role grant configured"
                if self.grant is None
                else "no kur1ous-optics view transcript configured"
            )
            locked = _locked_from_inspection(reports, reason, path=path)
            if effective_policy == "strict":
                raise OpticsLockedError(f"cannot open sealed 0x10 container: {reason}", locked=locked)
            return OpenResult(data=raw, opened_count=0, locked=locked, was_sealed=True)

        optics_mod = _import_optics_module()
        try:
            opened_bytes, opened_count, locked_dicts = optics_mod.open_container_partial(
                raw, self.grant, transcript_hex
            )
        except OpticsError:
            raise
        except Exception as exc:
            # Any failure from open_container_partial (tampered ciphertext, wrong transcript,
            # wrong workspace, bad AEAD tag) is a security error and ALWAYS fails closed.
            raise OpticsSecurityError(f"sealed container failed verification: {exc}") from exc

        locked_layers: List[LockedLayer] = []
        for entry in locked_dicts:
            idx = int(entry.get("index", 0))
            env = env_by_index.get(idx)
            roles = tuple(entry.get("roles") or (env.roles if env else ()))
            locked_layers.append(
                LockedLayer(
                    layer=str(entry.get("layer") or (env.layer if env else "unknown")),
                    inner_kind=int(entry.get("inner_kind", env.inner_kind if env else 0)),
                    roles=roles,
                    reason=str(entry.get("reason") or "unauthorized layer"),
                    path=path,
                    workspace_id=env.workspace_id if env else "",
                    record_index=idx,
                    plaintext_address=env.plaintext_address if env else None,
                )
            )

        if locked_layers and effective_policy == "strict":
            names = ", ".join(item.layer for item in locked_layers)
            raise OpticsLockedError(
                f"role grant cannot open sealed layer(s): {names}",
                locked=locked_layers,
            )

        return OpenResult(
            data=bytes(opened_bytes),
            opened_count=int(opened_count),
            locked=locked_layers,
            was_sealed=True,
        )

    def open_file(
        self,
        path: Union[str, os.PathLike],
        *,
        policy: Optional[str] = None,
    ) -> OpenResult:
        """Read ``path`` and open any ``0x10`` sealed records."""
        path_str = os.fspath(path)
        return self.open_bytes(Path(path_str).read_bytes(), path=path_str, policy=policy)

    def open_geometry_bytes(
        self,
        data: bytes,
        *,
        path: Optional[str] = None,
        policy: Optional[str] = None,
    ) -> OpenResult:
        """Open a possibly sealed ``.krsgeo`` blob.

        Unsealed ``.krsgeo`` files are raw ``KRSG``/JSON payloads and pass through unchanged.
        When sealed, they are wrapped as a single-record ``KRSC`` envelope whose inner
        ``0x0F`` payload is unwrapped back to raw ``.krsgeo`` bytes on success.
        """
        raw = bytes(data)
        if raw[:4] != CONTAINER_MAGIC or not is_sealed(raw):
            return OpenResult(data=raw, opened_count=0, locked=[], was_sealed=False)
        result = self.open_bytes(raw, path=path, policy=policy)
        if result.has_locked:
            return result
        records = read_container_records(result.data, verify_hashes=True)
        for rec in records:
            if rec["kind_code"] == 0x0F:
                return OpenResult(
                    data=rec["payload"],
                    opened_count=result.opened_count,
                    locked=[],
                    was_sealed=True,
                )
        raise OpticsSecurityError("sealed geometry container did not hold an inner 0x0F record")

    def open_geometry_file(
        self,
        path: Union[str, os.PathLike],
        *,
        policy: Optional[str] = None,
    ) -> OpenResult:
        """Read a possibly sealed ``.krsgeo`` file and unwrap it when authorized."""
        path_str = os.fspath(path)
        return self.open_geometry_bytes(Path(path_str).read_bytes(), path=path_str, policy=policy)

    def seal_bytes(self, data: bytes, *, layer_override: Optional[str] = None) -> bytes:
        """Seal eligible records in a ``KRSC`` container when sealing is configured.

        Returns ``data`` unchanged when :attr:`can_seal` is ``False``.
        """
        raw = bytes(data)
        if not self.can_seal:
            return raw
        optics_mod = _import_optics_module()
        allowed_layers = set(self.seal_layers) if self.seal_layers is not None else None

        if allowed_layers is not None and layer_override is not None:
            if layer_override not in allowed_layers:
                return raw

        # When filtering specific layers on a multi-record container, seal matching records
        # individually and leave non-matching records in cleartext so partial policies work.
        if allowed_layers is not None and layer_override is None:
            records = read_container_records(raw, verify_hashes=True)
            out_records: List[Tuple[int, int, bytes]] = []
            changed = False
            for rec in records:
                kind_code = rec["kind_code"]
                layer = KIND_TO_LAYER.get(kind_code)
                if kind_code in MANIFEST_KINDS or layer is None or layer not in allowed_layers:
                    out_records.append((kind_code, rec["version"], rec["payload"]))
                    continue
                single = build_container_records([(kind_code, rec["version"], rec["payload"])])
                sealed_single = optics_mod.seal_container(
                    single,
                    self.keystore,
                    self.master_passphrase,
                    list(self.seal_roles),
                    dict(self.role_transcripts),
                    addressing=self.addressing,
                    layer_override=layer,
                )
                sealed_rec = read_container_records(sealed_single, verify_hashes=True)[0]
                out_records.append((sealed_rec["kind_code"], sealed_rec["version"], sealed_rec["payload"]))
                changed = True
            return build_container_records(out_records) if changed else raw

        return bytes(
            optics_mod.seal_container(
                raw,
                self.keystore,
                self.master_passphrase,
                list(self.seal_roles),
                dict(self.role_transcripts),
                addressing=self.addressing,
                layer_override=layer_override,
            )
        )

    def seal_file(
        self,
        path: Union[str, os.PathLike],
        *,
        layer_override: Optional[str] = None,
    ) -> bool:
        """Seal ``path`` in place when sealing is configured; returns ``True`` if modified."""
        if not self.can_seal:
            return False
        target = Path(path)
        raw = target.read_bytes()
        sealed = self.seal_bytes(raw, layer_override=layer_override)
        if sealed != raw:
            target.write_bytes(sealed)
            return True
        return False

    def seal_geometry_bytes(self, data: bytes) -> bytes:
        """Wrap raw ``.krsgeo`` bytes in a ``KRSC`` ``0x0F`` record and seal as ``geometry``."""
        raw = bytes(data)
        if not self.can_seal:
            return raw
        if self.seal_layers is not None and "geometry" not in self.seal_layers:
            return raw
        wrapped = build_container_records([(0x0F, 1, raw)])
        return self.seal_bytes(wrapped, layer_override="geometry")

    def seal_geometry_file(self, path: Union[str, os.PathLike]) -> bool:
        """Seal a ``.krsgeo`` file in place when sealing is configured; returns ``True`` if modified."""
        if not self.can_seal:
            return False
        if self.seal_layers is not None and "geometry" not in self.seal_layers:
            return False
        target = Path(path)
        raw = target.read_bytes()
        sealed = self.seal_geometry_bytes(raw)
        if sealed != raw:
            target.write_bytes(sealed)
            return True
        return False

    def status_dict(self) -> Dict[str, Any]:
        """Structured description of the current optics availability and configuration."""
        available = is_available()
        grant = self.grant
        return {
            "available": available,
            "policy": self.policy,
            "has_grant": grant is not None,
            "role": getattr(grant, "role", None) if grant is not None else None,
            "principal": getattr(grant, "principal", None) if grant is not None else None,
            "workspace_id": getattr(grant, "workspace_id", None) if grant is not None else None,
            "authorized_layers": list(getattr(grant, "layers", ()) or ()) if grant is not None else [],
            "has_transcript": self.transcript is not None,
            "can_open": self.can_open,
            "can_seal": self.can_seal,
        }

    def status_summary(self) -> str:
        """One-line human-readable summary suitable for DCC UI panels."""
        info = self.status_dict()
        if not info["available"]:
            return f"Optics: unavailable (policy: {info['policy']})"
        if info["has_grant"]:
            role = info["role"] or "unknown"
            mode = "open+seal" if info["can_seal"] else ("open" if info["can_open"] else "no transcript")
            return f"Optics: {role} ({mode}, policy: {info['policy']})"
        if info["can_seal"]:
            return f"Optics: seal-only (policy: {info['policy']})"
        return f"Optics: no grant (policy: {info['policy']})"


_ACTIVE_CONTEXT: contextvars.ContextVar[Optional[OpticsContext]] = contextvars.ContextVar(
    "kur1ous_optics_context", default=None
)


def get_active_context() -> OpticsContext:
    """Return the active :class:`OpticsContext`, falling back to :meth:`OpticsContext.from_env`."""
    ctx = _ACTIVE_CONTEXT.get()
    if ctx is not None:
        return ctx
    return OpticsContext.from_env()


def set_active_context(ctx: Optional[OpticsContext]) -> contextvars.Token:
    """Set the active :class:`OpticsContext` for the current context."""
    return _ACTIVE_CONTEXT.set(ctx)


@contextlib.contextmanager
def optics_session(ctx: Optional[OpticsContext]) -> Iterator[OpticsContext]:
    """Temporarily activate ``ctx`` for all ``kur1ous`` and DCC operations inside the block."""
    token = _ACTIVE_CONTEXT.set(ctx)
    try:
        yield resolve_context(ctx)
    finally:
        _ACTIVE_CONTEXT.reset(token)


def resolve_context(optics: Optional[OpticsContext] = None) -> OpticsContext:
    """Return ``optics`` when supplied, otherwise the active context."""
    return optics if optics is not None else get_active_context()


def status(optics: Optional[OpticsContext] = None) -> Dict[str, Any]:
    """Return status metadata for ``optics`` or the active context."""
    return resolve_context(optics).status_dict()


__all__ = [
    "AEAD_TAG_SIZE",
    "CONTAINER_MAGIC",
    "ENVELOPE_FORMAT_VERSION",
    "ENVELOPE_MAGIC",
    "ENVELOPE_PREFIX_SIZE",
    "EnvelopeInfo",
    "FALLBACK_POLICIES",
    "FLAG_COMPRESSED_ZLIB",
    "HEADER_SIZE",
    "KIND_TO_LAYER",
    "LockedLayer",
    "MANIFEST_KINDS",
    "OpticsContext",
    "OpticsError",
    "OpticsLockedError",
    "OpticsSecurityError",
    "OpticsUnavailableError",
    "OpenResult",
    "PAYLOAD_NONCE_SIZE",
    "RECORD_KIND_SEALED",
    "RECORD_MAGIC",
    "RECORD_SIZE",
    "build_container_records",
    "get_active_context",
    "inspect_container",
    "inspect_envelope",
    "is_available",
    "is_sealed",
    "locked_material_def",
    "optics_session",
    "read_container_records",
    "resolve_context",
    "sealed_layers",
    "set_active_context",
    "status",
]
