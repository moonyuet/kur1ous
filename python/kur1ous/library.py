"""Python API for ``.krsl`` — a named collection of presets.

A library is a **manifest**: it names each preset by content address and says which kind of member it
is, so one file can list a project's palettes while the payloads stay in a store. Everything else — a
palette's order, unique names, and kinds checked against the members a library collects — is a format
rule, refused on writing rather than discovered on reading.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import _ensure_native
from ._member import MemberFile

#: An unset reference. The core refuses one, because an all-zero address names nothing.
EMPTY_ADDRESS = b"\x00" * 32

#: The member extensions a library may name — the three things it collects today.
KNOWN_KINDS = (".krsz", ".krsx", ".krsmt")


@dataclass
class Preset:
    """One preset: a name, the kind of member, and its content address."""

    name: str
    kind: str = ".krsz"
    address: bytes = EMPTY_ADDRESS

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"name": self.name, "kind": self.kind, "address": list(self.address)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Preset":
        return cls(
            name=data["name"],
            kind=data.get("kind", ".krsz"),
            address=bytes(data.get("address") or EMPTY_ADDRESS),
        )


@dataclass
class Library(MemberFile):
    """A named collection of presets, in authored order."""

    @staticmethod
    def native_functions(native):
        """The `.library` pair from the compiled extension."""
        return native.encode_library, native.decode_library

    name: str
    presets: List[Preset] = field(default_factory=list)

    def names(self) -> List[str]:
        """Every preset name, in authored order."""
        return [preset.name for preset in self.presets]

    def preset(self, name: str) -> Optional[Preset]:
        """The preset called ``name``, if there is one."""
        for preset in self.presets:
            if preset.name == name:
                return preset
        return None

    def of_kind(self, kind: str) -> List[Preset]:
        """The presets of one member kind, in order — what a host builds its palette from."""
        return [preset for preset in self.presets if preset.kind == kind]

    def is_consistent(self) -> bool:
        """Whether the library can be used: presets, unique names, known kinds, real addresses."""
        if not self.presets:
            return False
        seen = set()
        for preset in self.presets:
            if not preset.name.strip() or preset.name in seen:
                return False
            seen.add(preset.name)
            if preset.kind not in KNOWN_KINDS:
                return False
            if not any(preset.address):
                return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"name": self.name, "presets": [preset.to_dict() for preset in self.presets]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Library":
        return cls(
            name=data["name"],
            presets=[Preset.from_dict(raw) for raw in data.get("presets", [])],
        )

    def bundle(self, payloads: Dict[str, bytes]) -> bytes:
        """One container: the manifest record, then each distinct payload once, in preset order.

        ``payloads`` maps a hex address to its bytes. The core checks each payload against the address
        its preset declares and refuses a missing, mismatched or foreign payload.
        """
        native = _ensure_native()
        return bytes(
            native.bundle_library(
                self.encode(),
                [(bytes.fromhex(address), bytes(data)) for address, data in payloads.items()],
            )
        )

    @classmethod
    def unpack(cls, data: bytes) -> Tuple["Library", Dict[str, bytes]]:
        """Read a bundle back as ``(library, {hex address: payload})``, verified against the presets."""
        native = _ensure_native()
        manifest, payloads = native.unpack_library(bytes(data))
        return cls.decode(bytes(manifest)), {
            bytes(address).hex(): bytes(payload) for address, payload in payloads
        }

    def save_bundle(self, path: str, payloads: Dict[str, bytes]) -> None:
        """Write a bundled library: the manifest and its payloads in one file."""
        with open(path, "wb") as handle:
            handle.write(self.bundle(payloads))

    @classmethod
    def load_bundle(cls, path: str) -> Tuple["Library", Dict[str, bytes]]:
        """Read a bundled library written by :meth:`save_bundle`."""
        with open(path, "rb") as handle:
            return cls.unpack(handle.read())
