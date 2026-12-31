"""Python API for ``.krsc`` — combo bundles.

A combo names a model by content address, and optionally its geometry and the look, light and
materials that finish it. As a **manifest-only** file that is enough to point at parts living in a
store; as a **bundle** the parts travel inside the file, one record each after the manifest in the
manifest's order, and `unpack` verifies every payload against its reference before handing back the
members' own objects.

**Geometry and materials can be embedded.** A `.krsgeo` payload makes a bundle self-contained
instead of relying on a sidecar, and a look's `.krsmt` payloads are kept in the look's **binding
order** so slots pair without guessing. Both are addressed by the hash of the encoded payload in the
bundle; for geometry that is the model's canonical address only when the payload is binary.

`Combo.bundle` builds the manifest from the members themselves, so a caller cannot name an address
that is not what the payload hashes to — the two are derived from the same bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import _ensure_native
from ._json import payload
from ._member import MemberFile

#: An unset reference. The core refuses one, because an all-zero address names nothing.
EMPTY_ADDRESS = b"\x00" * 32

#: The record kind a bundle's manifest carries, and the kinds of the parts after it.
COMBO_KIND = 0x05
MODEL_KIND = 0x02
LOOK_KIND = 0x03
LIGHT_KIND = 0x04
GEOMETRY_KIND = 0x0F
MATERIAL_KIND = 0x0D
TEXTURE_KIND = 0x12
LAYOUT_KIND = 0x07
CAMERA_KIND = 0x08


@dataclass
class Combo(MemberFile):
    """A model, its geometry, and optionally the look, light and materials that complete it."""

    @staticmethod
    def native_functions(native):
        """The `.combo` pair from the compiled extension."""
        return native.encode_combo, native.decode_combo

    name: str
    model: bytes = EMPTY_ADDRESS
    geometry: Optional[bytes] = None
    look: Optional[bytes] = None
    light: Optional[bytes] = None
    materials: List[bytes] = field(default_factory=list)
    textures: List[bytes] = field(default_factory=list)
    layout: Optional[bytes] = None
    camera: Optional[bytes] = None

    def references(self) -> List[Tuple[str, bytes]]:
        """The named parts and their content addresses, the required part first.

        The order is the format's: model, geometry, look, light, then the materials in the look's
        binding order. A bundle stores its records in it, so anything reading a combo can rely on it
        rather than on a map's ordering.
        """
        parts: List[Tuple[str, bytes]] = [("model", self.model)]
        if self.geometry is not None:
            parts.append(("geometry", self.geometry))
        if self.look is not None:
            parts.append(("look", self.look))
        if self.light is not None:
            parts.append(("light", self.light))
        for address in self.materials:
            parts.append(("material", address))
        for address in self.textures:
            parts.append(("texture", address))
        if self.layout is not None:
            parts.append(("layout", self.layout))
        if self.camera is not None:
            parts.append(("camera", self.camera))
        return parts

    def names(self) -> List[str]:
        """Every part this combo names, in bundle order."""
        return [name for name, _address in self.references()]

    def is_complete(self) -> bool:
        """Whether every reference names something, rather than a placeholder."""
        return all(any(address) for _name, address in self.references())

    @staticmethod
    def bundle(name: str, model, look=None, light=None, geometry=None, materials=None, textures=None,
               layout=None, camera=None) -> bytes:
        """Build a `.krsc` bundle from member objects; returns the container bytes.

        The addresses are derived inside the core from the payloads being written, so a manifest and
        its bundle cannot disagree about what the parts hash to. ``geometry`` is the raw `.krsgeo`
        payload; ``materials`` are material objects in the look's binding order.
        """
        native = _ensure_native()
        return bytes(
            native.bundle_combo(
                name,
                payload(model.to_dict()),
                payload(look.to_dict()) if look is not None else None,
                payload(light.to_dict()) if light is not None else None,
                bytes(geometry) if geometry is not None else None,
                [payload(material.to_dict()) for material in (materials or [])],
                [bytes(item) for item in (textures or [])],
                payload(layout.to_dict()) if layout is not None else None,
                payload(camera.to_dict()) if camera is not None else None,
            )
        )

    @staticmethod
    def unpack(data: bytes):
        """Read a bundle back as ``(combo, model, look, light, geometry, materials, textures)``.

        Every payload is verified against the manifest before anything is returned, so a bundle whose
        bytes are not what it says raises rather than handing back the wrong look or geometry.
        ``geometry`` is the raw payload bytes and ``materials`` are material objects, in the look's
        binding order; both are absent (``None``, ``[]``) when the bundle does not carry them.
        """
        from .light import LightRig
        from .look import Look
        from .material import Material
        from .model import Model

        native = _ensure_native()
        (
            manifest,
            model_json,
            look_json,
            light_json,
            geometry,
            material_json,
            texture_payloads,
            _layout_json,
            _camera_json,
        ) = native.unpack_combo(bytes(data))
        return (
            Combo.from_dict(json.loads(manifest)),
            Model.from_dict(json.loads(model_json)),
            Look.from_dict(json.loads(look_json)) if look_json is not None else None,
            LightRig.from_dict(json.loads(light_json)) if light_json is not None else None,
            bytes(geometry) if geometry is not None else None,
            [Material.from_dict(json.loads(text)) for text in material_json],
            [bytes(item) for item in texture_payloads],
        )

    @staticmethod
    def unpack_scene(data: bytes):
        """Read a bundle including its embedded layout and camera rig, when present.

        Returns ``(combo, model, look, light, geometry, materials, textures, layout, camera)``.
        The historical :meth:`unpack` tuple stays seven items for compatibility.
        """
        from .camera import CameraRig
        from .layout import Layout
        from .light import LightRig
        from .look import Look
        from .material import Material
        from .model import Model

        native = _ensure_native()
        (
            manifest,
            model_json,
            look_json,
            light_json,
            geometry,
            material_json,
            texture_payloads,
            layout_json,
            camera_json,
        ) = native.unpack_combo(bytes(data))
        return (
            Combo.from_dict(json.loads(manifest)),
            Model.from_dict(json.loads(model_json)),
            Look.from_dict(json.loads(look_json)) if look_json is not None else None,
            LightRig.from_dict(json.loads(light_json)) if light_json is not None else None,
            bytes(geometry) if geometry is not None else None,
            [Material.from_dict(json.loads(text)) for text in material_json],
            [bytes(item) for item in texture_payloads],
            Layout.from_dict(json.loads(layout_json)) if layout_json is not None else None,
            CameraRig.from_dict(json.loads(camera_json)) if camera_json is not None else None,
        )

    @staticmethod
    def unpack_with_optics(data: bytes, optics=None):
        """Read a possibly sealed ``.krsc`` bundle, returning locked layer metadata.

        Returns ``(combo, model, look, light, geometry, materials, textures, locked)``.
        When every layer is unsealed or authorized, this delegates to :meth:`unpack`
        and returns an empty ``locked`` list. When some layers stay sealed under a
        non-strict optics policy, unlocked records are decoded normally and locked
        records are returned as ``None`` / omitted with their :class:`LockedLayer`
        descriptors in ``locked``.
        """
        from .light import LightRig
        from .look import Look
        from .material import Material
        from .model import Model
        from .optics import (
            RECORD_KIND_SEALED,
            build_container_records,
            read_container_records,
            resolve_context,
        )

        ctx = resolve_context(optics)
        result = ctx.open_bytes(bytes(data))
        if not result.has_locked:
            return (*Combo.unpack(result.data), [])

        records = read_container_records(result.data, verify_hashes=True)
        combo_obj = None
        model_obj = None
        look_obj = None
        light_obj = None
        geometry_bytes = None
        materials: List[Material] = []
        textures: List[bytes] = []

        for rec in records:
            kind = rec["kind_code"]
            if kind == RECORD_KIND_SEALED:
                continue
            ver = rec["version"]
            blob = rec["payload"]
            if kind == COMBO_KIND:
                combo_obj = Combo.decode(build_container_records([(kind, ver, blob)]))
            elif kind == MODEL_KIND:
                model_obj = Model.decode(build_container_records([(kind, ver, blob)]))
            elif kind == LOOK_KIND:
                look_obj = Look.decode(build_container_records([(kind, ver, blob)]))
            elif kind == LIGHT_KIND:
                light_obj = LightRig.decode(build_container_records([(kind, ver, blob)]))
            elif kind == GEOMETRY_KIND:
                geometry_bytes = blob
            elif kind == MATERIAL_KIND:
                materials.append(Material.decode(build_container_records([(kind, ver, blob)])))
            elif kind == TEXTURE_KIND:
                textures.append(blob)

        return (
            combo_obj,
            model_obj,
            look_obj,
            light_obj,
            geometry_bytes,
            materials,
            textures,
            list(result.locked),
        )

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        data: Dict[str, Any] = {"name": self.name, "model": list(self.model)}
        if self.geometry is not None:
            data["geometry"] = list(self.geometry)
        if self.look is not None:
            data["look"] = list(self.look)
        if self.light is not None:
            data["light"] = list(self.light)
        if self.materials:
            data["materials"] = [list(address) for address in self.materials]
        if self.textures:
            data["textures"] = [list(address) for address in self.textures]
        if self.layout is not None:
            data["layout"] = list(self.layout)
        if self.camera is not None:
            data["camera"] = list(self.camera)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Combo":
        def address(key: str) -> Optional[bytes]:
            raw = data.get(key)
            return bytes(raw) if raw is not None else None

        return cls(
            name=data["name"],
            model=address("model") or EMPTY_ADDRESS,
            geometry=address("geometry"),
            look=address("look"),
            light=address("light"),
            materials=[bytes(raw) for raw in data.get("materials", [])],
            textures=[bytes(raw) for raw in data.get("textures", [])],
            layout=address("layout"),
            camera=address("camera"),
        )
