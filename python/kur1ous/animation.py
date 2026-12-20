"""Python API for ``.krsa`` — the animation layer.

A clip is tracks, and a track is a channel of one **target**: a string, so the same format carries
skeleton animation (``target="hip"``) and shape-key animation (``target="jaw_open"``). Time is in
canonical seconds and values are scalars, so nothing here has to take a position on quaternion
order or Euler convention.

Sampling mirrors the Rust side exactly — hold before the first key, hold after the last, a
``held`` key holds until the next, and a ``bezier`` key is sampled linearly because the
tangents it would need are not stored.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ._member import MemberFile

#: What a key's ``interpolation`` may say. ``bezier`` is carried, not honoured; see the module note.
INTERPOLATIONS = ("linear", "held", "bezier")


@dataclass
class Key:
    """One keyed value at a time."""

    time: float
    value: float
    interpolation: str = "linear"

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "time": float(self.time),
            "value": float(self.value),
            "interpolation": self.interpolation,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Key":
        return cls(
            time=float(data["time"]),
            value=float(data["value"]),
            interpolation=data.get("interpolation", "linear"),
        )


@dataclass
class Track:
    """One channel of one target."""

    target: str
    channel: str
    keys: List[Key] = field(default_factory=list)

    def end(self) -> float:
        """The last key's time — zero for a track with no keys."""
        return float(self.keys[-1].time) if self.keys else 0.0

    def sample(self, time: float) -> Optional[float]:
        """The value at ``time``, or None for a track with no keys or a non-finite time."""
        if not math.isfinite(float(time)):
            return None
        if not self.keys:
            return None
        first = self.keys[0]
        if not math.isfinite(float(first.time)) or not math.isfinite(float(first.value)):
            return None
        if time <= first.time:
            return float(first.value)
        previous = first
        for key in self.keys[1:]:
            if not math.isfinite(float(key.time)) or not math.isfinite(float(key.value)):
                return None
            if time < key.time:
                if previous.interpolation == "held":
                    return float(previous.value)
                span = float(key.time) - float(previous.time)
                if span <= 0.0:
                    return float(key.value)
                ratio = (time - float(previous.time)) / span
                return float(previous.value) + (float(key.value) - float(previous.value)) * ratio
            previous = key
        return float(previous.value)

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "target": self.target,
            "channel": self.channel,
            "keys": [key.to_dict() for key in self.keys],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Track":
        return cls(
            target=data["target"],
            channel=data["channel"],
            keys=[Key.from_dict(raw) for raw in data.get("keys", [])],
        )


@dataclass
class Clip(MemberFile):
    """A clip: named tracks over a span of seconds."""
    @staticmethod
    def native_functions(native):
        """The `.animation` pair from the compiled extension."""
        return native.encode_animation, native.decode_animation

    name: str
    tracks: List[Track] = field(default_factory=list)
    #: What the clip was sampled at, and over what span - metadata, because the keys are in
    #: canonical seconds. USD calls these timeCodesPerSecond, StartTimeCode and EndTimeCode, and a
    #: host needs the first of them to turn a key's time into one of its own frames.
    fps: Optional[float] = None
    start: Optional[float] = None
    end: Optional[float] = None

    def frame_of(self, time: float) -> Optional[float]:
        """The frame a canonical time lands on, when the clip records its rate.

        `None` when the clip has no fps: a host cannot invent one, and guessing the scene's rate is
        how two hosts record different animation from the same clip.
        """
        return None if self.fps is None else time * float(self.fps)

    def duration(self) -> float:
        """The clip's span: the last key in any track."""
        return max((track.end() for track in self.tracks), default=0.0)

    def targets(self) -> List[str]:
        """Every target the clip animates, in first-seen order."""
        seen: List[str] = []
        for track in self.tracks:
            if track.target not in seen:
                seen.append(track.target)
        return seen

    def track(self, target: str, channel: str) -> Optional[Track]:
        """The track for ``target``/``channel``, if the clip has one."""
        for track in self.tracks:
            if track.target == target and track.channel == channel:
                return track
        return None

    def pose(self, time: float) -> Dict[Tuple[str, str], float]:
        """Every channel's value at ``time``, keyed by ``(target, channel)``."""
        return {
            (track.target, track.channel): value
            for track in self.tracks
            for value in [track.sample(time)]
            if value is not None
        }

    def to_dict(self) -> Dict[str, Any]:
        """Return the JSON interchange form expected by the Rust core."""
        return {
            "name": self.name,
            "tracks": [track.to_dict() for track in self.tracks],
            # Written only when set, so an untimed clip produces the same payload as before.
            **({"fps": self.fps} if self.fps is not None else {}),
            **({"start": self.start} if self.start is not None else {}),
            **({"end": self.end} if self.end is not None else {}),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Clip":
        return cls(
            name=data["name"],
            tracks=[Track.from_dict(raw) for raw in data.get("tracks", [])],
            fps=data.get("fps"),
            start=data.get("start"),
            end=data.get("end"),
        )




