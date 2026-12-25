"""The shared tail of every member's Python API.

Each member's module knows two things the others do not: how its fields become a dict and come
back, and which native functions read and write its container. Everything else — `encode`, `save`,
`decode`, `load` — is the same four methods across every member, so it lives here once.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Dict, Tuple

from . import _ensure_native
from ._json import payload


class MemberFile(ABC):
    """A member that lives in its own container, with the file plumbing shared.

    A subclass provides :meth:`to_dict`, :meth:`from_dict` and :meth:`native_functions`; this
    class provides the four methods that turn those into a file. The native pair is looked up
    through a function rather than named as a class attribute so a subclass states it in one
    place, next to the dict shape it belongs with.
    """

    @abstractmethod
    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        raise NotImplementedError

    @classmethod
    @abstractmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemberFile":
        """Rebuild from the JSON interchange form."""
        raise NotImplementedError

    @staticmethod
    @abstractmethod
    def native_functions(native) -> Tuple[Any, Any]:
        """This member's `(encode, decode)` from the compiled extension."""
        raise NotImplementedError

    def encode(self) -> bytes:
        """Encode into this member's container (bytes)."""
        encode, _decode = type(self).native_functions(_ensure_native())
        return encode(payload(self.to_dict()))

    def save(self, path: str) -> None:
        """Write this member to its file."""
        with open(path, "wb") as fh:
            fh.write(self.encode())

    @classmethod
    def decode(cls, data: bytes) -> "MemberFile":
        """Decode a container into this member."""
        _encode, decode = cls.native_functions(_ensure_native())
        return cls.from_dict(json.loads(decode(data)))

    @classmethod
    def load(cls, path: str) -> "MemberFile":
        """Read this member's file."""
        with open(path, "rb") as fh:
            return cls.decode(fh.read())
