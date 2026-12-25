"""Shared material colorspace helpers and template-method adapter for DCC hosts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

RAW_COLORSPACES = frozenset({"raw", "non-color", "linear"})


def is_raw_colorspace(colorspace: str) -> bool:
    """True when a texture colour space represents non-colour linear data."""
    return str(colorspace).lower() in RAW_COLORSPACES


def normalize_colorspace(colorspace: str) -> str:
    """Normalize a colour space label to canonical ``'raw'`` or ``'srgb'``."""
    return "raw" if is_raw_colorspace(colorspace) else "srgb"


class BaseMaterialAdapter(ABC):
    """Template method for applying canonical material definitions and capturing OpenPBR."""

    def apply(
        self, runtime: Any, slot: str, definition: Any, **options: Any
    ) -> Tuple[Any, List[str]]:
        shader, context, notes, skipped = self.prepare_material(
            runtime, slot, definition, **options
        )
        if shader is None:
            return None, notes

        for channel, value in definition.values.items():
            if channel in skipped:
                continue
            applied, channel_notes = self.apply_value(runtime, shader, channel, value, context)
            notes.extend(channel_notes)
            if applied:
                self.after_channel_applied(
                    runtime, shader, channel, context, notes, is_texture=False
                )

        self.after_values(runtime, shader, definition, context, notes)

        for channel, path in definition.textures.items():
            if channel in skipped:
                continue
            colorspace = definition.colorspace(channel)
            applied, channel_notes = self.apply_texture(
                runtime, shader, channel, path, colorspace, context
            )
            notes.extend(channel_notes)
            if applied:
                self.after_channel_applied(
                    runtime, shader, channel, context, notes, is_texture=True
                )

        return shader, notes

    @abstractmethod
    def prepare_material(
        self, runtime: Any, slot: str, definition: Any, **options: Any
    ) -> Tuple[Any, Any, List[str], Set[str]]:
        """Return ``(shader_or_none, context, initial_notes, skipped_channels)``."""

    @abstractmethod
    def apply_value(
        self, runtime: Any, shader: Any, channel: str, value: Any, context: Any
    ) -> Tuple[bool, List[str]]:
        """Apply one scalar/colour channel value; return ``(applied, notes)``."""

    @abstractmethod
    def apply_texture(
        self,
        runtime: Any,
        shader: Any,
        channel: str,
        path: str,
        colorspace: str,
        context: Any,
    ) -> Tuple[bool, List[str]]:
        """Wire one texture channel; return ``(applied, notes)``."""

    def after_values(
        self,
        runtime: Any,
        shader: Any,
        definition: Any,
        context: Any,
        notes: List[str],
    ) -> None:
        """Optional hook run after applying values and before wiring textures."""

    def after_channel_applied(
        self,
        runtime: Any,
        shader: Any,
        channel: str,
        context: Any,
        notes: List[str],
        *,
        is_texture: bool,
    ) -> None:
        """Optional hook run when a channel value or texture is applied (e.g. emission factor)."""

    @staticmethod
    def capture_openpbr(
        inputs: Mapping[str, Any],
        textures: Mapping[str, str],
        *,
        name: str = "",
        shader: str = "openpbr",
        colorspaces: Optional[Mapping[str, str]] = None,
        defaults: Optional[Mapping[str, Any]] = None,
        notes: Optional[List[Tuple[str, str]]] = None,
        extra_notes: Sequence[str] = (),
    ):
        """Convert OpenPBR inputs/textures into a canonical ``Material`` and forward notes."""
        from kur1ous import openpbr as openpbr_profile

        kwargs: Dict[str, Any] = {
            "name": name,
            "shader": shader,
            "colorspaces": colorspaces,
        }
        if defaults is not None:
            kwargs["defaults"] = defaults
        capture = openpbr_profile.from_openpbr(inputs, textures, **kwargs)
        if notes is not None:
            notes.extend((name, note) for note in list(capture.notes) + list(extra_notes))
        return capture.material
