"""Python API for ``.krsr`` — the rig layer.

A skeleton is named joints with **local** transforms, which is ``.krsly``’s placement one level
down: the same canonical convention (row-major 4x4, translation in the fourth column, right-handed
Y-up metres), the same parent-by-name rule — a joint naming a parent the rig does not contain
belongs to that name rather than becoming a root — and so the same parents-first iteration,
which :meth:`Rig.order` provides.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .layout import IDENTITY
from ._member import MemberFile


@dataclass
class Joint:
    """One joint: a name, the joint it hangs from, and its local transform."""

    name: str
    parent: Optional[str] = None
    transform: List[float] = field(default_factory=lambda: list(IDENTITY))

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        out: Dict[str, Any] = {"name": self.name, "transform": list(self.transform)}
        if self.parent is not None:
            out["parent"] = self.parent
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Joint":
        transform = data.get("transform")
        return cls(
            name=data["name"],
            parent=data.get("parent"),
            transform=list(transform) if transform is not None else list(IDENTITY),
        )


@dataclass
class Rig(MemberFile):
    """A skeleton: an ordered list of joints."""
    @staticmethod
    def native_functions(native):
        """The `.rig` pair from the compiled extension."""
        return native.encode_rig, native.decode_rig

    name: str
    joints: List[Joint] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {"name": self.name, "joints": [joint.to_dict() for joint in self.joints]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Rig":
        return cls(name=data["name"], joints=[Joint.from_dict(raw) for raw in data.get("joints", [])])

    def joint(self, name: str) -> Optional[Joint]:
        """The joint called `name`, if there is one."""
        for joint in self.joints:
            if joint.name == name:
                return joint
        return None

    def roots(self) -> List[Joint]:
        """The joints with no parent."""
        return [joint for joint in self.joints if joint.parent is None]

    def children_of(self, name: Optional[str] = None) -> List[Joint]:
        """Joints whose parent is `name`, or the roots when it is None."""
        return [joint for joint in self.joints if joint.parent == name]

    def order(self) -> List[Joint]:
        """Every joint once, parents before children.

        Depth-first from the roots and from any orphan subtree roots (joints whose named parent is
        not present in this rig), then any remaining cyclic joints in file order, so a partial
        skeleton yields parents before children without dropping a limb.
        """
        ordered: List[Joint] = []
        seen = set()
        known = {joint.name for joint in self.joints}

        def visit(joint: Joint) -> None:
            if joint.name in seen:
                return
            seen.add(joint.name)
            ordered.append(joint)
            for child in self.children_of(joint.name):
                visit(child)

        for root in self.roots():
            visit(root)
        for joint in self.joints:
            if joint.parent is not None and joint.parent not in known:
                visit(joint)
        for joint in self.joints:
            visit(joint)
        return ordered




