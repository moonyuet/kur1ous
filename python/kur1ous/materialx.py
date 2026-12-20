"""MaterialX (``.mtlx``) adapter for the kur1ous look workflow.

MaterialX is an interchange graph, not the canonical format: this adapter reads ``.mtlx``
documents (or in-memory ElementTree graphs) whose surface shaders are ``open_pbr_surface`` or
``standard_surface`` into canonical ``.krsmt`` materials through :mod:`kur1ous.openpbr`, and emits
deterministic ``.mtlx`` documents from canonical materials or an existing ``.krsz`` look.  The
``.krs*`` wire format never depends on MaterialX.

Textures are content-addressed through :class:`kur1ous.store.TextureStore`. An image reference
that cannot be resolved (missing file, URL, or a content address with no store) is kept as written
and reported in ``unresolved`` / ``notes``; an unsupported MaterialX node driving a surface input
is reported in ``unsupported_nodes`` / ``notes``. Nothing is guessed silently.

Only the Python standard library is used (XML via :mod:`xml.etree.ElementTree`); no MaterialX
runtime is required.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from . import openpbr
from .material import Material
from .store import TextureStore

__all__ = [
    "MTLX_VERSION",
    "SHADER_OPENPBR",
    "SHADER_STANDARD",
    "STANDARD_SURFACE_TO_OPENPBR",
    "OPENPBR_TO_STANDARD_SURFACE",
    "MaterialXMaterial",
    "MaterialXImport",
    "MaterialXExport",
    "MaterialXLookExport",
    "export_look_mtlx",
    "export_mtlx",
    "file_name",
    "import_mtlx",
    "write_look_mtlx",
]

MTLX_VERSION = "1.39"

SHADER_OPENPBR = "open_pbr_surface"
SHADER_STANDARD = "standard_surface"

#: Standard-surface input (lower-case) -> OpenPBR surface input.
STANDARD_SURFACE_TO_OPENPBR: Dict[str, str] = {
    "base": "base_weight",
    "base_color": "base_color",
    "diffuse_roughness": "base_diffuse_roughness",
    "metalness": "base_metalness",
    "specular": "specular_weight",
    "specular_color": "specular_color",
    "specular_roughness": "specular_roughness",
    "specular_ior": "specular_ior",
    "specular_anisotropy": "specular_roughness_anisotropy",
    "transmission": "transmission_weight",
    "transmission_color": "transmission_color",
    "transmission_depth": "transmission_depth",
    "transmission_scatter": "transmission_scatter",
    "transmission_scatter_anisotropy": "transmission_scatter_anisotropy",
    "transmission_dispersion": "transmission_dispersion",
    "subsurface": "subsurface_weight",
    "subsurface_color": "subsurface_color",
    "subsurface_radius": "subsurface_radius_scale",
    "subsurface_scale": "subsurface_radius",
    "subsurface_anisotropy": "subsurface_scatter_anisotropy",
    "coat": "coat_weight",
    "coat_color": "coat_color",
    "coat_roughness": "coat_roughness",
    "coat_anisotropy": "coat_roughness_anisotropy",
    "coat_ior": "coat_ior",
    "sheen": "fuzz_weight",
    "sheen_color": "fuzz_color",
    "sheen_roughness": "fuzz_roughness",
    "thin_film_thickness": "thin_film_thickness",
    "thin_film_ior": "thin_film_ior",
    "emission": "emission_luminance",
    "emission_color": "emission_color",
    "thin_walled": "geometry_thin_walled",
    "opacity": "geometry_opacity",
    "normal": "geometry_normal",
    "tangent": "geometry_tangent",
}

#: OpenPBR surface input -> standard_surface input (the inverse of the table above).
OPENPBR_TO_STANDARD_SURFACE: Dict[str, str] = {
    openpbr_input: standard_input
    for standard_input, openpbr_input in STANDARD_SURFACE_TO_OPENPBR.items()
}

#: OpenPBR inputs that carry a colour / a vector on the wire.
_COLOR_INPUTS = frozenset(
    {
        "base_color",
        "specular_color",
        "emission_color",
        "transmission_color",
        "subsurface_color",
        "transmission_scatter",
        "coat_color",
        "fuzz_color",
    }
)
_VECTOR_INPUTS = frozenset(
    {
        "subsurface_radius_scale",
        "geometry_normal",
        "geometry_tangent",
        "geometry_coat_normal",
        "geometry_coat_tangent",
    }
)

#: MaterialX node element tags that can be mapped through the OpenPBR profile.
_SHADER_TAGS = (SHADER_OPENPBR, SHADER_STANDARD)
_IMAGE_TAGS = ("image", "tiledimage")
_SURFACE_MATERIAL_TAGS = ("surfacematerial", "material")

_HEX_ADDRESS = re.compile(r"^[0-9a-fA-F]{64}$")
_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


@dataclass
class MaterialXMaterial:
    """One surface shader from a MaterialX document, read as a canonical material."""

    name: str
    surface: str
    material: Material
    inputs: Dict[str, Any] = field(default_factory=dict)
    textures: Dict[str, str] = field(default_factory=dict)
    references: Dict[str, str] = field(default_factory=dict)
    unmapped: List[str] = field(default_factory=list)
    unknown: List[str] = field(default_factory=list)
    unsupported_nodes: List[str] = field(default_factory=list)
    unresolved: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "surface": self.surface,
            "material": self.material.to_dict(),
            "inputs": dict(self.inputs),
            "textures": dict(self.textures),
            "references": dict(self.references),
            "unmapped": list(self.unmapped),
            "unknown": list(self.unknown),
            "unsupported_nodes": list(self.unsupported_nodes),
            "unresolved": list(self.unresolved),
            "notes": list(self.notes),
        }


@dataclass
class MaterialXImport:
    """What :func:`import_mtlx` read: the materials and any document-level notes."""

    source: str
    materials: List[MaterialXMaterial] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def material(self) -> Optional[Material]:
        """The first material, for the common single-shader document."""
        return self.materials[0].material if self.materials else None

    @property
    def textures(self) -> Dict[str, str]:
        return dict(self.materials[0].textures) if self.materials else {}

    @property
    def unmapped(self) -> List[str]:
        return sorted({name for item in self.materials for name in item.unmapped})

    @property
    def unknown(self) -> List[str]:
        return sorted({name for item in self.materials for name in item.unknown})

    @property
    def unsupported_nodes(self) -> List[str]:
        return sorted({name for item in self.materials for name in item.unsupported_nodes})

    @property
    def unresolved(self) -> List[str]:
        return sorted({name for item in self.materials for name in item.unresolved})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "materials": [material.to_dict() for material in self.materials],
            "notes": list(self.notes),
        }


@dataclass
class MaterialXExport:
    """A deterministic ``.mtlx`` document emitted from one canonical material."""

    name: str
    surface: str
    text: str
    path: Optional[str] = None
    unmapped: List[str] = field(default_factory=list)
    unresolved: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def save(self, path: str) -> str:
        """Write the document to ``path`` and return the path."""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(self.text)
        self.path = path
        return path


@dataclass
class MaterialXLookExport:
    """The ``.mtlx`` documents emitted from a ``.krsz`` look."""

    name: str
    exports: List[MaterialXExport] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------- helpers


def _local(tag: Any) -> str:
    """The local name of an XML tag (namespace-tolerant)."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _xml_name(text: str, fallback: str) -> str:
    """A deterministic, valid MaterialX node/file name from arbitrary text."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(text or ""))
    if not cleaned or not cleaned[0].isalpha() and cleaned[0] != "_":
        cleaned = "_" + cleaned if cleaned else fallback
    return cleaned or fallback


def file_name(text: str) -> str:
    """A deterministic filesystem name for an emitted look material."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", str(text or ""))
    return cleaned or "material"


def _format_number(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number == int(number) and abs(number) < 1e15:
        return str(int(number)) if abs(number) < 1 else repr(number)
    return repr(number)


def _format_value(value: Any, type_name: str) -> str:
    if type_name == "boolean":
        return "true" if bool(value) else "false"
    if type_name.startswith("color") or type_name.startswith("vector") or type_name == "matrix":
        if isinstance(value, (tuple, list)):
            numbers = list(value)
        else:
            numbers = [value]
        if type_name.startswith("color") and len(numbers) == 3:
            numbers = numbers + [1.0] if type_name == "color4" else numbers
        return ", ".join(_format_number(component) for component in numbers)
    if isinstance(value, str):
        return value
    return _format_number(value)


def _parse_numbers(text: str) -> Optional[List[float]]:
    pieces = [piece for piece in re.split(r"[, \t]+", text.replace("(", " ").replace(")", " ").strip()) if piece]
    numbers: List[float] = []
    for piece in pieces:
        if not _NUMBER.match(piece):
            return None
        numbers.append(float(piece))
    return numbers if numbers else None


def _parse_value(raw: str, type_hint: Optional[str], openpbr_input: str) -> Any:
    """Parse a MaterialX ``value`` attribute for an OpenPBR input."""
    text = raw.strip()
    hint = (type_hint or "").lower()
    if hint in {"string", "filename"}:
        return text
    if hint == "boolean" or (not hint and openpbr_input == "geometry_thin_walled"):
        if text.lower() in {"true", "1"}:
            return True
        if text.lower() in {"false", "0"}:
            return False
        return text
    if hint in {"float", "integer"}:
        try:
            return float(text) if hint == "float" else int(text)
        except ValueError:
            return text
    if hint.startswith("color") or hint.startswith("vector") or hint == "matrix":
        numbers = _parse_numbers(text)
        if numbers is None:
            return text
        if hint.startswith("color") and len(numbers) == 4:
            numbers = numbers[:3]
        return numbers
    # No type on the input: infer from the OpenPBR default.
    default = openpbr.DEFAULTS.get(openpbr_input)
    if isinstance(default, bool):
        return text.lower() in {"true", "1"}
    if isinstance(default, (tuple, list)):
        numbers = _parse_numbers(text)
        if numbers is not None:
            return numbers[:3] if len(numbers) == 4 and len(default) == 3 else numbers
    try:
        return float(text)
    except ValueError:
        return text


def _openpbr_input_type(input_name: str) -> str:
    if input_name == "geometry_thin_walled":
        return "boolean"
    if input_name in _COLOR_INPUTS:
        return "color3"
    if input_name in _VECTOR_INPUTS:
        return "vector3"
    return "float"


def _standard_input_type(input_name: str) -> str:
    if input_name == "thin_walled":
        return "boolean"
    if input_name in {"normal", "tangent"}:
        return "vector3"
    if input_name in {
        "base_color",
        "specular_color",
        "emission_color",
        "transmission_color",
        "subsurface_color",
        "subsurface_radius",
        "coat_color",
        "sheen_color",
        "opacity",
    }:
        return "color3"
    return "float"


def _surface_input_type(surface: str, input_name: str) -> str:
    if surface == SHADER_STANDARD:
        return _standard_input_type(input_name)
    return _openpbr_input_type(input_name)


def _dedupe(items: List[str]) -> List[str]:
    seen: List[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def _image_file(node: ET.Element) -> Tuple[Optional[str], Optional[str]]:
    """The file reference of an image/tiledimage node, or an error string."""
    for child in node:
        if _local(child.tag) == "input" and (child.get("name") or "").lower() == "file":
            value = child.get("value")
            if value:
                return value, None
            referenced = child.get("nodename")
            if referenced:
                return None, f"image file input is driven by node '{referenced}'"
            return None, "image node has no file value"
    for attribute in ("value", "filename", "file"):
        value = node.get(attribute)
        if value:
            return value, None
    return None, "image node has no file value"


def _texture_reference(
    node: ET.Element,
    name: str,
    input_name: str,
    nodes_by_name: Mapping[str, ET.Element],
    notes: List[str],
    unsupported: List[str],
    depth: int = 0,
) -> Optional[str]:
    """Resolve an input's ``nodename`` to an image reference, reporting unsupported nodes."""
    if depth > 8:
        notes.append(f"MaterialX node '{name}' nests too deeply; not mapped")
        unsupported.append(name)
        return None
    tag = _local(node.tag)
    if tag in _IMAGE_TAGS:
        reference, error = _image_file(node)
        if reference:
            return reference
        notes.append(f"MaterialX image node '{name}' has no readable file ({error})")
        unsupported.append(name)
        return None
    if tag == "normalmap":
        for child in node:
            if _local(child.tag) != "input":
                continue
            if (child.get("name") or "").lower() not in {"in", "source"}:
                continue
            referenced = child.get("nodename")
            if referenced:
                target = nodes_by_name.get(referenced)
                if target is None:
                    notes.append(f"MaterialX normalmap node '{name}' references missing node '{referenced}'")
                    unsupported.append(referenced)
                    return None
                return _texture_reference(
                    target, referenced, input_name, nodes_by_name, notes, unsupported, depth + 1
                )
            value = child.get("value")
            if value:
                notes.append(
                    f"MaterialX normalmap node '{name}' takes a constant value, not an image; not mapped"
                )
            else:
                notes.append(f"MaterialX normalmap node '{name}' has no input; not mapped")
            unsupported.append(name)
            return None
        notes.append(f"MaterialX normalmap node '{name}' has no 'in' input; not mapped")
        unsupported.append(name)
        return None
    notes.append(
        f"input '{input_name}' is driven by unsupported MaterialX node '{name}' ({tag}); not mapped"
    )
    unsupported.append(f"{tag}:{name}")
    return None


def _ensure_store(texture_store: Any) -> Optional[TextureStore]:
    if texture_store is None:
        return None
    if isinstance(texture_store, (str, os.PathLike)):
        return TextureStore(os.fspath(texture_store))
    return texture_store


def _resolve_texture(reference: str, base_directory: str, store: Optional[TextureStore]) -> Tuple[str, Optional[str]]:
    """Resolve one image reference to a content address; return (reference, error)."""
    reference = str(reference).strip()
    if not reference:
        return reference, "empty texture reference"
    if _HEX_ADDRESS.match(reference):
        return reference, None
    if "://" in reference or reference.startswith("op:"):
        return reference, f"texture reference '{reference}' is not a local file"
    path = reference
    if not os.path.isabs(path):
        path = os.path.normpath(os.path.join(base_directory, reference))
    if "<UDIM>" not in path and not os.path.isfile(path):
        return reference, f"unresolved texture '{reference}'"
    try:
        if store is not None:
            return str(store.add(path)), None
        return str(TextureStore().add(path, save=False)), None
    except Exception as exc:  # missing UDIM tiles, unreadable file, ...
        return reference, f"unresolved texture '{reference}': {exc}"


def _resolve_export_texture(
    reference: str, store: Optional[TextureStore]
) -> Tuple[str, Optional[str]]:
    """Turn a canonical texture reference into a MaterialX file reference."""
    reference = str(reference).strip()
    if _HEX_ADDRESS.match(reference):
        if store is None:
            return reference, f"texture address '{reference}' has no TextureStore to resolve it back to a file"
        path = store.resolve(reference)
        if path is None:
            return reference, f"texture address '{reference}' is not in the TextureStore"
        return path, None
    return reference, None


# ---------------------------------------------------------------------- import


def _source_root(
    source: Union[str, os.PathLike, ET.Element, ET.ElementTree]
) -> Tuple[ET.Element, str, Optional[str]]:
    if isinstance(source, ET.ElementTree):
        return source.getroot(), "<element>", None
    if isinstance(source, ET.Element):
        return source, "<element>", None
    if isinstance(source, os.PathLike) or (
        isinstance(source, str) and not source.lstrip().startswith("<")
    ):
        path = os.fspath(source)
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        return ET.fromstring(text), path, os.path.dirname(os.path.abspath(path))
    if isinstance(source, str):
        return ET.fromstring(source), "<string>", None
    raise TypeError(f"unsupported MaterialX source {type(source).__name__}")


def _wrapper_name(root: ET.Element, shader_name: Optional[str]) -> Optional[str]:
    for element in root.iter():
        if _local(element.tag) not in _SURFACE_MATERIAL_TAGS:
            continue
        for child in element:
            if _local(child.tag) != "input":
                continue
            if (child.get("name") or "").lower() != "surfaceshader":
                continue
            if child.get("nodename") == shader_name:
                return element.get("name") or None
    return None


def import_mtlx(
    source: Union[str, os.PathLike, ET.Element, ET.ElementTree],
    *,
    name: Optional[str] = None,
    texture_store: Union[TextureStore, str, os.PathLike, None] = None,
    base_directory: Optional[str] = None,
) -> MaterialXImport:
    """Read an ``.mtlx`` document (or in-memory ElementTree graph) into canonical materials.

    ``source`` may be a file path, XML text, an Element, or an ElementTree. ``texture_store`` may
    be a :class:`TextureStore` or a directory path; image references resolve through it to content
    addresses. A missing image stays as its original reference and is listed in ``unresolved``.
    ``open_pbr_surface`` and ``standard_surface`` shaders map through :mod:`kur1ous.openpbr`;
    unsupported MaterialX nodes, unknown inputs, and OpenPBR inputs the canonical material cannot
    carry are all reported explicitly in ``notes`` and the corresponding lists.
    """
    root, source_label, source_directory = _source_root(source)
    base = base_directory if base_directory is not None else (source_directory or os.getcwd())
    store = _ensure_store(texture_store)

    nodes_by_name: Dict[str, ET.Element] = {}
    for element in root.iter():
        element_name = element.get("name")
        if element_name:
            nodes_by_name.setdefault(element_name, element)

    shaders = [element for element in root.iter() if _local(element.tag) in _SHADER_TAGS]
    result = MaterialXImport(source=source_label)
    if name is not None and len(shaders) > 1:
        raise ValueError(
            f"name={name!r} requires a single shader node; the document has {len(shaders)}"
        )
    if not shaders:
        result.notes.append("no open_pbr_surface or standard_surface node found")
        return result

    for shader in shaders:
        surface = _local(shader.tag)
        shader_name = shader.get("name") or surface
        material_name = name or _wrapper_name(root, shader.get("name")) or shader_name
        inputs: Dict[str, Any] = {}
        textures: Dict[str, str] = {}
        unsupported: List[str] = []
        notes: List[str] = []
        unresolved: List[str] = []

        for element in shader:
            if _local(element.tag) != "input":
                continue
            input_name = element.get("name")
            if not input_name:
                continue
            if surface == SHADER_STANDARD:
                mapped = STANDARD_SURFACE_TO_OPENPBR.get(input_name.lower(), input_name)
            else:
                mapped = input_name
            referenced = element.get("nodename")
            if referenced:
                target = nodes_by_name.get(referenced)
                if target is None:
                    notes.append(
                        f"input '{input_name}' references missing MaterialX node '{referenced}'"
                    )
                    unsupported.append(referenced)
                    continue
                reference = _texture_reference(
                    target, referenced, input_name, nodes_by_name, notes, unsupported
                )
                if reference is not None:
                    textures[mapped] = reference
                continue
            raw_value = element.get("value")
            if raw_value is None:
                continue
            value = _parse_value(raw_value, element.get("type"), mapped)
            if mapped == "geometry_opacity" and isinstance(value, (list, tuple)) and len(value) >= 3:
                numbers = [float(component) for component in value[:3]]
                if max(numbers) - min(numbers) <= 1e-9:
                    value = numbers[0]
                else:
                    value = sum(numbers) / 3.0
                    notes.append(
                        f"colour opacity {numbers} reduced to its average {value:g} "
                        "(canonical opacity is scalar)"
                    )
            inputs[mapped] = value

        resolved_textures: Dict[str, str] = {}
        for input_name, reference in textures.items():
            resolved, error = _resolve_texture(reference, base, store)
            resolved_textures[input_name] = resolved
            if error is not None:
                unresolved.append(input_name)
                notes.append(f"{error} (input '{input_name}')")

        capture = openpbr.from_openpbr(
            inputs,
            resolved_textures,
            name=material_name,
            shader=openpbr.SHADER_HINT,
        )
        result.materials.append(
            MaterialXMaterial(
                name=material_name,
                surface=surface,
                material=capture.material,
                inputs=dict(inputs),
                textures=resolved_textures,
                references=dict(textures),
                unmapped=list(capture.unmapped),
                unknown=list(capture.unknown),
                unsupported_nodes=_dedupe(unsupported),
                unresolved=_dedupe(unresolved),
                notes=_dedupe(list(notes) + list(capture.notes)),
            )
        )
    return result


# ---------------------------------------------------------------------- export


def export_mtlx(
    material: Any,
    *,
    name: Optional[str] = None,
    surface: str = SHADER_OPENPBR,
    texture_store: Union[TextureStore, str, os.PathLike, None] = None,
) -> MaterialXExport:
    """Emit a deterministic ``.mtlx`` document for one canonical material.

    The material may be a :class:`~kur1ous.material.Material` or any ``MaterialDef``-like object
    with ``values`` and ``textures`` (what ``MaterialStore.resolve`` returns). ``surface`` is
    ``open_pbr_surface`` (default) or ``standard_surface``. Texture references that are content
    addresses are resolved through ``texture_store``; one that cannot be resolved stays as written
    and is reported in ``unresolved`` and ``notes``.
    """
    if surface not in _SHADER_TAGS:
        raise ValueError(f"unsupported MaterialX surface {surface!r}; use open_pbr_surface or standard_surface")
    store = _ensure_store(texture_store)
    openpbr_surface = openpbr.to_openpbr(material)
    notes = list(openpbr_surface.notes)
    unmapped = list(openpbr_surface.unmapped)
    inputs = dict(openpbr_surface.inputs)
    textures = dict(openpbr_surface.textures)

    if surface == SHADER_STANDARD:
        mapped_inputs: Dict[str, Any] = {}
        for input_name, value in inputs.items():
            standard_name = OPENPBR_TO_STANDARD_SURFACE.get(input_name)
            if standard_name is None:
                unmapped.append(input_name)
                notes.append(
                    f"OpenPBR input '{input_name}' has no standard_surface input; not emitted"
                )
                continue
            mapped_inputs[standard_name] = value
        mapped_textures: Dict[str, str] = {}
        for input_name, reference in textures.items():
            standard_name = OPENPBR_TO_STANDARD_SURFACE.get(input_name)
            if standard_name is None:
                unmapped.append(input_name)
                notes.append(
                    f"OpenPBR input '{input_name}' has no standard_surface input; not emitted"
                )
                continue
            mapped_textures[standard_name] = reference
        inputs, textures = mapped_inputs, mapped_textures

    resolved_textures: Dict[str, str] = {}
    unresolved: List[str] = []
    for input_name, reference in textures.items():
        resolved, error = _resolve_export_texture(reference, store)
        resolved_textures[input_name] = resolved
        if error is not None:
            unresolved.append(input_name)
            notes.append(f"{error} (input '{input_name}')")

    material_name = str(name or getattr(material, "name", "") or surface)
    wrapper_name = _xml_name(material_name, "material")
    shader_name = _xml_name(f"{wrapper_name}_surface", surface)
    root = ET.Element("materialx", {"version": MTLX_VERSION})

    image_names: Dict[str, str] = {}
    for index, input_name in enumerate(resolved_textures, start=1):
        base = _xml_name(f"{shader_name}_{input_name}_image", f"image_{index}")
        candidate = base
        suffix = 2
        while candidate in image_names.values():
            candidate = f"{base}_{suffix}"
            suffix += 1
        image_names[input_name] = candidate
        image = ET.SubElement(root, "image", {"type": "filename", "name": candidate})
        ET.SubElement(
            image,
            "input",
            {
                "name": "file",
                "type": "filename",
                "value": resolved_textures[input_name],
            },
        )

    shader = ET.SubElement(root, surface, {"type": "surfaceshader", "name": shader_name})
    for input_name, value in inputs.items():
        if input_name in resolved_textures:
            notes.append(f"input '{input_name}' has both a value and a texture; emitted the texture")
            continue
        input_type = _surface_input_type(surface, input_name)
        if surface == SHADER_STANDARD and input_name == "opacity" and not isinstance(value, (list, tuple)):
            value = [value, value, value]
        ET.SubElement(
            shader,
            "input",
            {"name": input_name, "type": input_type, "value": _format_value(value, input_type)},
        )
    for input_name, image_name in image_names.items():
        ET.SubElement(
            shader,
            "input",
            {
                "name": input_name,
                "type": _surface_input_type(surface, input_name),
                "nodename": image_name,
            },
        )

    wrapper = ET.SubElement(root, "surfacematerial", {"type": "material", "name": wrapper_name})
    ET.SubElement(
        wrapper,
        "input",
        {"name": "surfaceshader", "type": "surfaceshader", "nodename": shader_name},
    )

    ET.indent(root, space="  ")
    text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    return MaterialXExport(
        name=material_name,
        surface=surface,
        text=text,
        unmapped=_dedupe(unmapped),
        unresolved=unresolved,
        notes=_dedupe(notes),
    )


def export_look_mtlx(
    look: Any,
    resolver: Any,
    *,
    surface: str = SHADER_OPENPBR,
    texture_store: Union[TextureStore, str, os.PathLike, None] = None,
) -> MaterialXLookExport:
    """Emit one ``.mtlx`` document per bound material of a ``.krsz`` look.

    ``resolver`` is anything the DCC look seam accepts (a :class:`MaterialStore`, a mapping, or a
    callable from material hex address to a material-like object); missing bindings are reported
    in ``missing``/``notes`` rather than skipped silently.
    """
    from .dcc._look import resolve_material

    result = MaterialXLookExport(name=str(getattr(look, "name", "") or "look"))
    for binding in look.bindings:
        material = resolve_material(resolver, binding.material_hash.hex(), binding.slot)
        if material is None:
            result.missing.append(binding.slot)
            result.notes.append(
                f"slot '{binding.slot}' has no material for {binding.material_hash.hex()}"
            )
            continue
        result.exports.append(
            export_mtlx(material, name=binding.slot, surface=surface, texture_store=texture_store)
        )
    return result


def write_look_mtlx(
    look: Any,
    resolver: Any,
    directory: str,
    *,
    surface: str = SHADER_OPENPBR,
    texture_store: Union[TextureStore, str, os.PathLike, None] = None,
) -> MaterialXLookExport:
    """Emit and write ``<slot>.mtlx`` for every bound material of a look into ``directory``."""
    result = export_look_mtlx(
        look, resolver, surface=surface, texture_store=texture_store
    )
    os.makedirs(directory, exist_ok=True)
    for export in result.exports:
        filename = file_name(export.name) + ".mtlx"
        export.save(os.path.join(directory, filename))
    return result
