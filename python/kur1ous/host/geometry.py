"""Shared geometry utilities and base adapter for DCC hosts."""

from __future__ import annotations

import importlib
from abc import ABC, abstractmethod
from typing import Any, Dict, Iterable, List, Optional, Tuple

from kur1ous.dcc._export import weld_uv_corners
from kur1ous.dcc._layout import transpose_4x4

from .dataclass import SkinWeights


def require_host_module(
    module_name: str, host_label: str, attr: Optional[str] = None
) -> Any:
    """Import a host SDK module lazily, raising a clear ``RuntimeError`` outside the host."""
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:  # pragma: no cover - only inside the host
        raise RuntimeError(f"{module_name} is only available inside {host_label}") from exc
    if attr is None:
        return module
    try:
        return getattr(module, attr)
    except AttributeError as exc:  # pragma: no cover - unexpected host API
        raise RuntimeError(f"{module_name}.{attr} is only available inside {host_label}") from exc


def group_ranges(indices: Iterable[int]) -> List[Tuple[int, int]]:
    """Collapse sorted integer indices into inclusive ``(start, end)`` ranges."""
    ranges: List[Tuple[int, int]] = []
    start: Optional[int] = None
    previous: Optional[int] = None
    for index in sorted(indices):
        if start is None:
            start = previous = index
        elif index == previous + 1:
            previous = index
        else:
            ranges.append((start, previous))
            start = previous = index
    if start is not None and previous is not None:
        ranges.append((start, previous))
    return ranges


class BaseGeometryAdapter(ABC):
    """Base contract and shared helpers for per-host geometry adapters."""

    weld_uv_corners = staticmethod(weld_uv_corners)
    transpose_4x4 = staticmethod(transpose_4x4)
    group_ranges = staticmethod(group_ranges)

    @staticmethod
    def empty_weights(joints: Iterable[str] = ()) -> Dict[str, Any]:
        return SkinWeights.empty(joints).to_dict()

    @staticmethod
    def pack_weights(
        joints: List[str],
        indices: List[int],
        weights: List[float],
        influences: int,
    ) -> Dict[str, Any]:
        return SkinWeights(
            joints=joints,
            indices=indices,
            weights=weights,
            influences=influences,
        ).to_dict()

    @abstractmethod
    def require_runtime(self) -> Any:
        """Return the host runtime module (e.g. ``maya.cmds``, ``bpy``, ``hou``, ``rt``)."""

    @abstractmethod
    def scene_unit_scale(self, runtime: Any) -> float:
        """Return metres per host scene unit."""
