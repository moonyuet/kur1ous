"""Base host controller extending ``DccPlugin`` with declarative ``HostConfig``."""

from __future__ import annotations

from typing import Optional

from kur1ous.dcc._plugin import DccPlugin, axis_matrix, plugin_for, register as register_plugin

from .dataclass import HostConfig

__all__ = [
    "BaseHostController",
    "axis_matrix",
    "plugin_for",
    "register_plugin",
]


class BaseHostController(DccPlugin):
    """Shared base controller for DCC host plugins.

    Subclasses may declare ``config = HostConfig(...)`` to populate ``name``,
    ``up_axis`` and ``row_vector`` in one place while keeping full compatibility
    with :class:`kur1ous.dcc._plugin.DccPlugin` and its registry.
    """

    config: Optional[HostConfig] = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        config = cls.__dict__.get("config")
        if config is not None:
            cls.name = config.name
            cls.up_axis = config.up_axis
            cls.row_vector = config.row_vector
