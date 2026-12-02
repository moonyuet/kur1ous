"""Python API for ``.krsc`` — combo bundles.

A combo names a model by content address, and optionally the look and light that finish it. As a
**manifest-only** file that is enough to point at parts living in a store; as a **bundle** the parts
travel inside the file, one record each after the manifest, and `unpack` verifies every payload
against its reference before handing back the members' own objects.

`Combo.bundle` builds the manifest from the members themselves, so a caller cannot name an address
that is not what the payload hashes to — the two are derived from the same bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import _ensure_native
from ._member import MemberFile

#: An unset reference. The core refuses one, because an all-zero address names nothing.
EMPTY_ADDRESS = b"\x00" * 32

#: The record kind a bundle's manifest carries, and the kinds of the parts after it.
COMBO_KIND = 0x05
MODEL_KIND = 0x02
LOOK_KIND = 0x03
LIGHT_KIND = 0x04


@dataclass
class Combo(MemberFile):
    """A model, and optionally the look and light that complete it."""

    @staticmethod
    def native_functions(native):
        """The `.combo` pair from the compiled extension."""
        return native.encode_combo, native.decode_combo

    name: str
    model: bytes = EMPTY_ADDRESS
    look: Optional[bytes] = None
    light: Optional[bytes] = None

    def references(self) -> List[Tuple[str, bytes]]:
        """The named parts and their content addresses, the required part first.

        The order is the format's: model, then look, then light. A bundle stores its records in it,
        so anything reading a combo can rely on it rather than on a map's ordering.
        """
        parts: List[Tuple[str, bytes]] = [("model", self.model)]
        if self.look is not None:
            parts.append(("look", self.look))
        if self.light is not None:
            parts.append(("light", self.light))
        return parts

    def names(self) -> List[str]:
        """Every part this combo names, in bundle order."""
        return [name for name, _address in self.references()]

    def is_complete(self) -> bool:
        """Whether every reference names something, rather than a placeholder."""
        return all(any(address) for _name, address in self.references())

    @staticmethod
    def bundle(name: str, model, look=None, light=None) -> bytes:
        """Build a `.krsc` bundle from member objects; returns the container bytes.

        The addresses are derived inside the core from the payloads being written, so a manifest and
        its bundle cannot disagree about what the parts hash to.
        """
        native = _ensure_native()
        return bytes(
            native.bundle_combo(
                name,
                json.dumps(model.to_dict()),
                json.dumps(look.to_dict()) if look is not None else None,
                json.dumps(light.to_dict()) if light is not None else None,
            )
        )

    @staticmethod
    def unpack(data: bytes) -> Tuple["Combo", Any, Optional[Any], Optional[Any]]:
        """Read a bundle back as ``(combo, model, look, light)`` member objects.

        Every payload is verified against the manifest before anything is returned, so a bundle
        whose bytes are not what it says raises rather than handing back the wrong look.
        """
        from .light import LightRig
        from .look import Look
        from .model import Model

        native = _ensure_native()
        manifest, model_json, look_json, light_json = native.unpack_combo(bytes(data))
        return (
            Combo.from_dict(json.loads(manifest)),
            Model.from_dict(json.loads(model_json)),
            Look.from_dict(json.loads(look_json)) if look_json is not None else None,
            LightRig.from_dict(json.loads(light_json)) if light_json is not None else None,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        data: Dict[str, Any] = {"name": self.name, "model": list(self.model)}
        if self.look is not None:
            data["look"] = list(self.look)
        if self.light is not None:
            data["light"] = list(self.light)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Combo":
        def address(key: str) -> Optional[bytes]:
            raw = data.get(key)
            return bytes(raw) if raw is not None else None

        return cls(
            name=data["name"],
            model=address("model") or EMPTY_ADDRESS,
            look=address("look"),
            light=address("light"),
        )
