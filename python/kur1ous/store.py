"""A store of material payloads, addressed by content.

The resolver seam in :mod:`kur1ous.dcc._look` already accepts "a mapping or a callable" from a
material's address to its definition, so a store needs no adapter at all: it indexes ``.krsmt``
files by content address and answers with the material itself, which is shaped exactly like
the ``MaterialDef`` the integrations already apply::

    store = MaterialStore("looks/hero_day")
    import_look(look, store)          # instead of a hand-written {hash: MaterialDef}

That is what closes the material layer — a look carries addresses, the store carries the
materials, and no caller has to invent a hash or write a map by hand.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from . import _ensure_native
from .look import Look, MaterialBinding
from .material import Material

#: The extension a stored material is written with.
EXTENSION = ".krsmt"

#: Stat cache written beside stored textures so reopening a directory avoids re-hashing.
_TEXTURE_INDEX = ".kur1ous_textures.json"

_UDIM_TOKEN = "<UDIM>"
_UDIM_TILE_RE = re.compile(r"^(1\d{3})$")


def _hash_file(path: str) -> str:
    """Stream-hash a file without loading its full contents into memory."""
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _udim_tiles(pattern: str) -> List[Tuple[str, str]]:
    """Return sorted ``(tile_id, file_path)`` pairs matching a ``<UDIM>`` pattern."""
    if _UDIM_TOKEN not in pattern:
        return []
    directory = os.path.dirname(pattern) or "."
    if not os.path.isdir(directory):
        return []
    prefix, suffix = os.path.basename(pattern).split(_UDIM_TOKEN, 1)
    tiles: List[Tuple[str, str]] = []
    for entry in os.listdir(directory):
        if not (entry.startswith(prefix) and entry.endswith(suffix)):
            continue
        middle = entry[len(prefix) : len(entry) - len(suffix) if suffix else None]
        if _UDIM_TILE_RE.match(middle):
            tiles.append((middle, os.path.join(directory, entry)))
    tiles.sort(key=lambda item: item[0])
    return tiles


def _hash_udim(tiles: List[Tuple[str, str]]) -> str:
    """Deterministic SHA-256 over a UDIM sequence in sorted tile order."""
    digest = hashlib.sha256()
    for tile_id, tile_path in tiles:
        digest.update(tile_id.encode("ascii"))
        digest.update(b":")
        with open(tile_path, "rb") as handle:
            digest.update(hashlib.file_digest(handle, "sha256").digest())
    return digest.hexdigest()


def _hex(address) -> str:
    """A material address as lowercase hex, from bytes or a string."""
    if isinstance(address, (bytes, bytearray)):
        return bytes(address).hex()
    return str(address).lower()


class TextureStore:
    """A directory of texture files, indexed by the SHA-256 of their bytes.

    A texture's content address is the hash of the file, so the same image is the same address
    wherever it came from and however it was named. That is what lets a material's ``textures``
    map carry an address instead of a path, and this turns the address back into a path — which
    is all a DCC integration needs in order to set a texture.

    Deliberately not a KTX2 codec: any file can be addressed, so a look can refer to the
    textures an artist already has, and a KTX2 member can land later without changing this.
    """

    #: What a store will index by default. Addressing is content-based, so the list only
    #: decides what to *look* at, never what is valid.
    EXTENSIONS = (
        ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".tx",
        ".ktx2", ".hdr", ".tga", ".bmp", ".psd",
    )

    def __init__(self, directory: Optional[str] = None) -> None:
        self.directory = directory
        self._by_address: Dict[str, str] = {}
        self._index: Dict[str, Dict[str, Any]] = {}
        if directory:
            self.load(directory)

    def add(self, path: str, save: bool = True) -> str:
        """Index a texture file (or ``<UDIM>`` tile pattern) and return its content address."""
        if _UDIM_TOKEN in path:
            tiles = _udim_tiles(path)
            if not tiles:
                raise FileNotFoundError(f"no UDIM tiles found matching {path!r}")
            address = _hash_udim(tiles)
            stored_pattern = path
            if save and self.directory:
                os.makedirs(self.directory, exist_ok=True)
                stem, extension = os.path.splitext(os.path.basename(path))
                pattern_name = stem.replace(_UDIM_TOKEN, f"{address[:12]}.{_UDIM_TOKEN}") + extension
                if not self._inside_directory(path):
                    for tile_id, tile_path in tiles:
                        dest_name = pattern_name.replace(_UDIM_TOKEN, tile_id)
                        dest = os.path.join(self.directory, dest_name)
                        if not os.path.exists(dest):
                            shutil.copyfile(tile_path, dest)
                    stored_pattern = os.path.join(self.directory, pattern_name)
                existing = self._by_address.get(address)
                if existing is None or not self._inside_directory(existing):
                    self._by_address[address] = stored_pattern
            else:
                self._by_address.setdefault(address, stored_pattern)
            return address

        address = _hash_file(path)
        stored_path = path
        if save and self.directory:
            if not self._inside_directory(path):
                os.makedirs(self.directory, exist_ok=True)
                stem, extension = os.path.splitext(os.path.basename(path))
                dest = os.path.join(self.directory, f"{stem}_{address[:12]}{extension}")
                if not os.path.exists(dest):
                    shutil.copyfile(path, dest)
                stored_path = dest
            existing = self._by_address.get(address)
            if existing is None or not self._inside_directory(existing):
                self._by_address[address] = stored_path
            st = os.stat(stored_path)
            self._index[os.path.basename(stored_path)] = {
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "address": address,
            }
            self._write_index()
        else:
            # First one wins: identical bytes are the same texture, wherever they came from.
            self._by_address.setdefault(address, stored_path)
        return address

    def load(self, directory: Optional[str] = None) -> int:
        """Index every texture-like file (including UDIM sequences) in ``directory``."""
        directory = directory or self.directory
        if not directory or not os.path.isdir(directory):
            return 0
        self.directory = directory
        cached = self._read_index(directory)
        found = 0
        udim_groups: Dict[str, List[Tuple[str, str]]] = {}
        for name in sorted(os.listdir(directory)):
            if os.path.splitext(name)[1].lower() not in self.EXTENSIONS:
                continue
            # UDIM tiles are written either dot-separated (armor.1001.png) or
            # underscore-separated (armor_1001.png); both group under the same pattern.
            udim_match = re.match(r"^(.+[._])(1\d{3})(\.[^.]+)$", name)
            if udim_match:
                pattern_name = f"{udim_match.group(1)}{_UDIM_TOKEN}{udim_match.group(3)}"
                udim_groups.setdefault(pattern_name, []).append(
                    (udim_match.group(2), os.path.join(directory, name))
                )
            entry_path = os.path.join(directory, name)
            st = os.stat(entry_path)
            entry = cached.get(name)
            if (
                isinstance(entry, dict)
                and entry.get("size") == st.st_size
                and entry.get("mtime_ns") == st.st_mtime_ns
                and isinstance(entry.get("address"), str)
            ):
                address = entry["address"]
            else:
                address = _hash_file(entry_path)
            self._by_address.setdefault(address, entry_path)
            self._index[name] = {
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "address": address,
            }
            found += 1
        for pattern_name, tiles in sorted(udim_groups.items()):
            tiles.sort(key=lambda item: item[0])
            self._by_address.setdefault(
                _hash_udim(tiles), os.path.join(directory, pattern_name)
            )
        return found

    @staticmethod
    def _read_index(directory: str) -> Dict[str, Any]:
        index_path = os.path.join(directory, _TEXTURE_INDEX)
        try:
            with open(index_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_index(self) -> None:
        if not self.directory:
            return
        os.makedirs(self.directory, exist_ok=True)
        index_path = os.path.join(self.directory, _TEXTURE_INDEX)
        with open(index_path, "w", encoding="utf-8") as handle:
            json.dump(self._index, handle, sort_keys=True)

    def resolve(self, address) -> Optional[str]:
        """The path holding ``address``, or ``None`` when this store does not have it."""
        return self._by_address.get(_hex(address))

    def __getitem__(self, address) -> str:
        return self._by_address[_hex(address)]

    def get(self, address, default=None):
        return self._by_address.get(_hex(address), default)

    def __call__(self, address) -> Optional[str]:
        return self.resolve(address)

    def __contains__(self, address) -> bool:
        return _hex(address) in self._by_address

    def __len__(self) -> int:
        return len(self._by_address)

    def addresses(self) -> List[str]:
        """Every address held, sorted."""
        return sorted(self._by_address)

    def paths(self) -> List[str]:
        """Every path held, sorted."""
        return sorted(self._by_address.values())

    def missing(self, addresses: Iterable) -> List[str]:
        """Which of ``addresses`` this store cannot answer, as hex."""
        return [hexed for hexed in map(_hex, addresses) if hexed not in self._by_address]

    def _inside_directory(self, path: str) -> bool:
        """Whether ``path`` already lives in this store's directory."""
        if not self.directory:
            return False
        return os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(
            os.path.abspath(self.directory)
        )


class MaterialStore:
    """A directory of materials, indexed by content address.

    A store with no ``directory`` is in memory only, which is what tests and one-off builds
    want; give it a directory and every added material is written beside the rest.
    """

    def __init__(
        self,
        directory: Optional[str] = None,
        textures=None,
        compress: bool = False,
        optics=None,
    ) -> None:
        self.directory = directory
        self.compress = compress
        self._optics = optics
        self._by_address: Dict[str, Material] = {}
        self._by_name: Dict[str, str] = {}
        self.locked_materials: Dict[str, Any] = {}
        # A texture store, or a directory to make one from. Given one, `resolve` hands back
        # materials whose texture references have become paths, which is the only form a DCC
        # integration can use — so nothing downstream has to know about addresses.
        if isinstance(textures, TextureStore) or textures is None:
            self.textures = textures
        else:
            self.textures = TextureStore(textures)
        if directory:
            self.load(directory)

    # ------------------------------------------------------------------ building

    def add(self, material, save: bool = True) -> str:
        """Add a material (or anything ``Material.from_def`` accepts); returns its address."""
        if not isinstance(material, Material):
            material = Material.from_def(material)
        address = material.address
        self._by_address[address] = material
        if material.name:
            self._by_name[material.name] = address
        if save and self.directory:
            os.makedirs(self.directory, exist_ok=True)
            # The address is in the file name so a store survives being copied around, while
            # the name stays readable for the humans who ask for "skin".
            stem = re.sub(r"[^A-Za-z0-9._-]+", "_", (material.name or "").strip()).strip("._-") or "material"
            dest = os.path.join(self.directory, f"{stem}_{address[:12]}{EXTENSION}")
            if self.compress:
                with open(dest, "wb") as handle:
                    handle.write(_ensure_native().compress_container(material.encode()))
            else:
                material.save(dest)
        return address

    def load(self, directory: Optional[str] = None) -> int:
        """Index every ``.krsmt`` in ``directory``; returns how many were read.

        Sealed ``0x10`` ``.krsmt`` payloads are opened through the configured or active
        :class:`~kur1ous.optics.OpticsContext`. Unauthorized payloads are recorded in
        :attr:`locked_materials` instead of failing the whole store load.
        """
        from .optics import is_sealed, resolve_context

        directory = directory or self.directory
        if not directory or not os.path.isdir(directory):
            return 0
        self.directory = directory
        found = 0
        ctx = None
        for name in sorted(os.listdir(directory)):
            if not name.endswith(EXTENSION):
                continue
            entry_path = os.path.join(directory, name)
            if is_sealed(entry_path):
                if ctx is None:
                    ctx = resolve_context(self._optics)
                result = ctx.open_file(entry_path)
                if result.has_locked:
                    locked = result.locked[0]
                    locked.fallback_action = (
                        "fallback_material" if ctx.policy == "fallback" else ctx.policy
                    )
                    if locked.plaintext_address:
                        self.locked_materials[locked.plaintext_address.lower()] = locked
                    self.locked_materials[os.path.splitext(name)[0]] = locked
                    continue
                material = Material.decode(result.data)
            else:
                material = Material.load(entry_path)
            address = material.address
            self._by_address[address] = material
            if material.name:
                self._by_name.setdefault(material.name, address)
            found += 1
        return found


    def write_look(self, path: str, bindings, name: Optional[str] = None, textures=None):
        """Write a ``.krsz`` look, plus the ``.krsmt`` payloads it binds.

        ``bindings`` is ``(slot, material)`` pairs — what a host captured from its scene. Each
        material is added to this store, so its payload lands beside the look, and each binding
        carries that material's content address: which is what lets the look be resolved in
        another host with no hand-written map.

        ``textures`` is a :class:`TextureStore`; given one, texture references that name an
        existing file are replaced by the file's content address, so the images travel with the
        material as addresses rather than paths. A reference that is already an address, or a
        path that does not exist here, is carried through untouched.
        """
        tex_store = textures if textures is not None else self.textures
        entries = []
        for slot, material in bindings:
            if not isinstance(material, Material):
                material = Material.from_def(material)
            if not material.name:
                material = Material(
                    name=slot,
                    shader=material.shader,
                    values=dict(material.values),
                    textures=dict(material.textures),
                    colorspaces=dict(material.colorspaces),
                )
            if tex_store is not None and material.textures:
                addressed = dict(material.textures)
                for channel, reference in material.textures.items():
                    if (_UDIM_TOKEN in reference and _udim_tiles(reference)) or os.path.exists(reference):
                        addressed[channel] = tex_store.add(reference)
                material = Material(
                    name=material.name,
                    shader=material.shader,
                    values=dict(material.values),
                    textures=addressed,
                    colorspaces=dict(material.colorspaces),
                )
            address = self.add(material)
            entries.append((slot, address))

        look = Look(
            name=name or os.path.splitext(os.path.basename(path))[0],
            bindings=[
                MaterialBinding(slot=slot, material_hash=bytes.fromhex(address))
                for slot, address in entries
            ],
        )
        if self.compress:
            with open(path, "wb") as handle:
                handle.write(_ensure_native().compress_container(look.encode()))
        else:
            look.save(path)
        return look

    # ------------------------------------- resolving: every form the seam accepts

    def raw(self, address) -> Optional[Material]:
        """The material exactly as stored, with texture references left as addresses."""
        return self._by_address.get(_hex(address))

    def resolve(self, address) -> Optional[Material]:
        """The material at ``address``, ready for a host: ``None`` when it has nothing.

        With a texture store attached, every texture reference that resolves becomes a path, so
        a DCC integration receives something it can actually set. A reference the store cannot
        answer is left as it is rather than dropped, so a material never silently loses a
        channel — the application notes are where a gap should show up.
        """
        hex_addr = _hex(address)
        material = self._by_address.get(hex_addr)
        if material is None:
            locked = self.locked_materials.get(hex_addr)
            if locked is not None:
                from .optics import locked_material_def, resolve_context

                ctx = resolve_context(self._optics)
                if ctx.policy == "fallback":
                    fallback_def = locked_material_def(hex_addr[:8], locked)
                    return Material(
                        name=fallback_def.name,
                        shader=fallback_def.shader,
                        values=dict(fallback_def.values),
                        textures={},
                        colorspaces={},
                    )
            return None
        if self.textures is None or not material.textures:
            return material

        resolved = {}
        changed = False
        for channel, reference in material.textures.items():
            path = self.textures.resolve(reference)
            if path is None:
                resolved[channel] = reference
            else:
                resolved[channel] = path
                changed = True
        if not changed:
            return material
        return Material(
            name=material.name,
            shader=material.shader,
            values=dict(material.values),
            textures=resolved,
            colorspaces=dict(material.colorspaces),
        )

    def __getitem__(self, address) -> Material:
        found = self.resolve(address)
        if found is None:
            raise KeyError(address)
        return found

    def get(self, address, default=None):
        found = self.resolve(address)
        return default if found is None else found

    def __call__(self, address) -> Optional[Material]:
        return self.resolve(address)

    def __contains__(self, address) -> bool:
        return _hex(address) in self._by_address

    def __len__(self) -> int:
        return len(self._by_address)

    def __iter__(self) -> Iterator[str]:
        return iter(self._by_address)

    # ------------------------------------------------------------------ reporting

    def addresses(self) -> List[str]:
        """Every address held, sorted."""
        return sorted(self._by_address)

    def names(self) -> List[str]:
        """Every material name held, sorted."""
        return sorted(self._by_name)

    def by_name(self, name: str) -> Optional[Material]:
        """The most recently added material with ``name``, if any."""
        address = self._by_name.get(name)
        return self._by_address.get(address) if address else None

    def missing(self, addresses: Iterable) -> List[str]:
        """Which of ``addresses`` this store cannot answer, as hex — a look's blind spots."""
        return [hexed for hexed in map(_hex, addresses) if hexed not in self._by_address]
