"""Shared base layer for DCC host packages."""

from __future__ import annotations

from .controller import BaseHostController, axis_matrix, plugin_for, register_plugin
from .dataclass import HostConfig, ShaderProfile, SkinWeights
from .facade import bind_host_api
from .geometry import BaseGeometryAdapter, group_ranges, require_host_module
from .material import BaseMaterialAdapter, is_raw_colorspace, normalize_colorspace
from .optics import ComboImportResult

__all__ = [
    "BaseGeometryAdapter",
    "BaseHostController",
    "BaseMaterialAdapter",
    "ComboImportResult",
    "HostConfig",
    "ShaderProfile",
    "SkinWeights",
    "axis_matrix",
    "bind_host_api",
    "group_ranges",
    "is_raw_colorspace",
    "normalize_colorspace",
    "plugin_for",
    "register_plugin",
    "require_host_module",
]
