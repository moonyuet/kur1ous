"""Python API for ``.krsmt`` — a material definition.

A look records *addresses* (``MaterialBinding.material_hash``), and until this member existed
nothing in the family could produce one: applying a look meant handing the importer a map of
invented hashes to definitions. A material's content address **is** the hash a look binds,
which is what makes :mod:`kur1ous.store` possible.

A :class:`Material` is deliberately shaped like the DCC layer's ``MaterialDef`` — the same
``shader``, ``values``, ``textures`` and ``name`` attributes — so one can be handed straight
to an integration with no adapter, and :meth:`Material.from_def` goes the other way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from . import _ensure_native
from ._member import MemberFile


@dataclass
class Material(MemberFile):
    """A material: canonical channel values plus texture references."""
    @staticmethod
    def native_functions(native):
        """The `.material` pair from the compiled extension."""
        return native.encode_material, native.decode_material

    name: str
    shader: str = ""
    values: Dict[str, Any] = field(default_factory=dict)
    textures: Dict[str, str] = field(default_factory=dict)
    colorspaces: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        data: Dict[str, Any] = {
            "name": self.name,
            "shader": self.shader,
            "textures": dict(self.textures),
            "values": dict(self.values),
        }
        if self.colorspaces:
            data["colorspaces"] = dict(self.colorspaces)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Material":
        return cls(
            name=data.get("name", ""),
            shader=data.get("shader", "") or "",
            values=dict(data.get("values") or {}),
            textures=dict(data.get("textures") or {}),
            colorspaces=dict(data.get("colorspaces") or {}),
        )

    @classmethod
    def from_def(cls, definition: Any, name: Optional[str] = None) -> "Material":
        """Adapt a DCC-layer ``MaterialDef`` — or anything shaped like one."""
        return cls(
            name=name if name is not None else (getattr(definition, "name", "") or ""),
            shader=getattr(definition, "shader", "") or "",
            values=dict(getattr(definition, "values", {}) or {}),
            textures=dict(getattr(definition, "textures", {}) or {}),
            colorspaces=dict(getattr(definition, "colorspaces", {}) or {}),
        )





    @property
    def address(self) -> str:
        """The content address a look's ``material_hash`` carries, as hex.

        It is the SHA-256 of the member's canonical payload, so the same material always has
        the same address — including when it was built with its dictionaries in a different
        order, which is why the payload uses sorted maps.
        """
        # `encode()` is the *container* (header, record, payload); `container_hash` is the payload's
        # SHA-256, which is the address every member and every look binding means.
        return _ensure_native().container_hash(self.encode())
