"""Camera conventions: the conversions no host agrees on.

A `.krscam` camera is canonical — focal length and film back in millimetres, clipping in metres,
placement in canonical space. Every host stores some of that differently, so this module holds the
arithmetic and the table, and each integration only reads and writes its own parms:

| Host    | focal                     | film back                         | clipping                            |
|---------|---------------------------|-----------------------------------|-------------------------------------|
| Maya    | `focalLength` (mm)        | `horizontalFilmAperture` (inches) | `near/farClipPlane` (linear units)  |
| Blender | `lens` (mm)               | `sensor_width` (mm)               | `clip_start/end` (scene units)      |
| 3ds Max | `fov` (degrees, no focal) | a 36 mm back unless set           | `nearrange/farrange` (system units) |
| Houdini | `focal` (mm)              | `aperture` (inches)               | `near/far` (scene units)            |

Max is the odd one out: it drives field of view rather than focal length, which is why that pair
lives here rather than in that integration.

A camera's transform is *not* here: it uses the same canonical convention as `.krsly`, so
`canonical_matrix_to_scene` converts it like any other placement. Only the shot parameters need a
table.
"""

from __future__ import annotations

import math

__all__ = [
    "FULL_FRAME_MM",
    "MM_PER_INCH",
    "camera_fov",
    "film_back_mm",
    "focal_from_fov",
    "fov_from_focal",
    "inches_to_mm",
    "mm_to_inches",
]

#: Millimetres in an inch — Maya and Houdini state a film back in inches.
MM_PER_INCH = 25.4

#: The 36 mm back a "full frame" camera uses, and 3ds Max's default.
FULL_FRAME_MM = 36.0


def fov_from_focal(focal_mm: float, film_back_mm: float = FULL_FRAME_MM) -> float:
    """Horizontal field of view in degrees, for a focal length on a film back."""
    if focal_mm <= 0.0 or film_back_mm <= 0.0:
        raise ValueError("focal length and film back must be positive")
    return math.degrees(2.0 * math.atan(film_back_mm / (2.0 * focal_mm)))


def focal_from_fov(fov_degrees: float, film_back_mm: float = FULL_FRAME_MM) -> float:
    """The focal length in millimetres that gives a horizontal field of view."""
    if not 0.0 < fov_degrees < 180.0:
        raise ValueError("field of view must be between 0 and 180 degrees")
    return film_back_mm / (2.0 * math.tan(math.radians(fov_degrees) / 2.0))


def inches_to_mm(inches: float) -> float:
    """Millimetres from inches — the film-back unit in Maya and Houdini."""
    return inches * MM_PER_INCH


def mm_to_inches(millimetres: float) -> float:
    """Inches from millimetres, for the hosts that state a film back in inches."""
    return millimetres / MM_PER_INCH


def film_back_mm(camera) -> float:
    """The film back a `.krscam` camera implies, in millimetres.

    `sensor_width` is already millimetres, so this names the concept rather than converting: a
    host that stores it in inches uses `mm_to_inches` on the way out.
    """
    return float(camera.sensor_width)


def camera_fov(camera) -> float:
    """The horizontal field of view a `.krscam` camera implies — what 3ds Max needs."""
    return fov_from_focal(camera.focal_length, camera.sensor_width)
