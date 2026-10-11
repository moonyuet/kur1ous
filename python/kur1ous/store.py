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

import os
from typing import Dict, Iterable, Iterator, List, Optional

from .material import Material

#: The extension a stored material is written with.
EXTENSION = ".krsmt"


def _hex(address) -> str:
    """A material address as lowercase hex, from bytes or a string."""
    if isinstance(address, (bytes, bytearray)):
        return bytes(address).hex()
    return str(address).lower()


class MaterialStore:
    """A directory of materials, indexed by content address.

    A store with no ``directory`` is in memory only, which is what tests and one-off builds
    want; give it a directory and every added material is written beside the rest.
    """

    def __init__(self, directory: Optional[str] = None) -> None:
        self.directory = directory
        self._by_address: Dict[str, Material] = {}
        self._by_name: Dict[str, str] = {}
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
            stem = material.name or "material"
            material.save(os.path.join(self.directory, f"{stem}_{address[:12]}{EXTENSION}"))
        return address

    def load(self, directory: Optional[str] = None) -> int:
        """Index every ``.krsmt`` in ``directory``; returns how many were read."""
        directory = directory or self.directory
        if not directory or not os.path.isdir(directory):
            return 0
        self.directory = directory
        found = 0
        for name in sorted(os.listdir(directory)):
            if not name.endswith(EXTENSION):
                continue
            material = Material.load(os.path.join(directory, name))
            address = material.address
            self._by_address[address] = material
            if material.name:
                self._by_name.setdefault(material.name, address)
            found += 1
        return found

    # ------------------------------------- resolving: every form the seam accepts

    def resolve(self, address) -> Optional[Material]:
        """The material at ``address``, or ``None`` — the seamless "not found" answer."""
        return self._by_address.get(_hex(address))

    def __getitem__(self, address) -> Material:
        return self._by_address[_hex(address)]

    def get(self, address, default=None):
        return self._by_address.get(_hex(address), default)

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
