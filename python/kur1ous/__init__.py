"""Kur1ous — look development system.

A family of content-addressed, mmap-friendly binary formats for models
(``.krsm``), looks (``.krsz``), lights (``.krsx``), cameras (``.krscam``) and
layouts (``.krsly``) and reference layers (``.krsref``). The heavy lifting lives in the Rust core; this package
provides the Python API and DCC integrations.
"""

from __future__ import annotations

__version__ = "0.2.0"
__all__ = [
    "animation",
    "blend",
    "assigner",
    "cache",
    "camera",
    "combo",
    "layout",
    "library",
    "light",
    "look",
    "material",
    "materialx",
    "model",
    "openpbr",
    "optics",
    "texture",
    "volume",
    "pointcloud",
    "reference",
    "rig",
    "sim_cache",
    "store",
    "__version__",
]

try:
    from . import _native  # compiled by maturin
except ImportError:  # pragma: no cover - native module not built yet
    _native = None  # type: ignore[assignment]


def _ensure_native():
    """Return the compiled Rust extension, raising if it is not importable."""
    if _native is None:
        raise ImportError(
            "kur1ous._native is not built; run `maturin develop` (or `pip install -e .`) first"
        )
    return _native


# Import submodules last: they import `_ensure_native` from this package.
from . import (  # noqa: E402
    animation,
    assigner,
    blend,
    cache,
    camera,
    combo,
    layout,
    library,
    light,
    look,
    material,
    materialx,
    model,
    openpbr,
    optics,
    pointcloud,
    reference,
    rig,
    sim_cache,
    store,
    texture,
    volume,
)
