"""The light layer: ``.krsx`` encode/decode, validation, and the fixture.

    python tests/test_light.py
"""

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.camera import Camera, CameraRig  # noqa: E402
from kur1ous.layout import IDENTITY  # noqa: E402
from kur1ous.light import Light, LightRig  # noqa: E402

OUT = tempfile.mkdtemp(prefix="kur1ous_light_")

atexit.register(shutil.rmtree, OUT, ignore_errors=True)


def sample_rig() -> LightRig:
    key = Light(
        name="key",
        kind="area",
        intensity=2.5,
        exposure=1.0,
        width=1.2,
        height=0.8,
    )
    key.transform[3] = 2.0
    key.transform[7] = 3.0
    key.transform[11] = 2.0

    rim = Light(
        name="rim",
        kind="directional",
        intensity=1.0,
        color=(0.85, 0.92, 1.0),
    )
    rim.transform[3] = -2.0
    rim.transform[7] = 2.0
    rim.transform[11] = -3.0

    return LightRig("studio_soft", hdri=bytes([0x77] * 32), lights=[key, rim])


def test_round_trip_is_exact():
    rig = sample_rig()
    decoded = LightRig.decode(rig.encode())
    assert decoded == rig, decoded
    key = decoded.lights[0]
    assert key.intensity == 2.5 and key.exposure == 1.0
    assert (key.width, key.height) == (1.2, 0.8)
    assert (key.transform[3], key.transform[7], key.transform[11]) == (2.0, 3.0, 2.0)


def test_color_map_and_temperature_round_trip():
    light = Light(
        "warm",
        kind="area",
        color_temperature=4000.0,
        color_map="textures/warm.png",
        width=1.0,
        height=1.0,
    )
    decoded = LightRig.decode(LightRig("r", lights=[light]).encode())
    assert decoded.lights[0] == light
    assert decoded.lights[0].color_map == "textures/warm.png"
    assert decoded.lights[0].color_temperature == 4000.0
    payload = light.to_dict()
    assert payload["color_map"] == "textures/warm.png"
    assert payload["color_temperature"] == 4000.0


def test_defaults_and_spot_parameters():
    light = Light("spot1", kind="spot", cone_angle=45.0, penumbra_angle=5.0, spread=90.0)
    assert light.intensity == 1.0
    assert light.color == (1.0, 1.0, 1.0)
    assert light.transform == IDENTITY
    decoded = LightRig.decode(LightRig("r", lights=[light]).encode())
    assert decoded.lights[0] == light


def test_save_and_load():
    path = os.path.join(OUT, "studio.krsx")
    rig = sample_rig()
    rig.save(path)
    assert os.path.getsize(path) > 0
    assert LightRig.load(path) == rig


def test_invalid_parameters_are_refused():
    for label, mutate, expected in (
        ("intensity", lambda l: setattr(l, "intensity", -1.0), "intensity"),
        ("exposure", lambda l: setattr(l, "exposure", float("nan")), "JSON"),
        ("color", lambda l: setattr(l, "color", (1.0, -0.2, 1.0)), "color"),
        ("width", lambda l: setattr(l, "width", 0.0), "width"),
        ("cone_angle", lambda l: setattr(l, "cone_angle", 210.0), "cone_angle"),
        ("color_map", lambda l: setattr(l, "color_map", " "), "color_map"),
        ("penumbra_angle", lambda l: setattr(l, "penumbra_angle", -2.0), "penumbra_angle"),
    ):
        light = Light("bad", kind="spot")
        mutate(light)
        try:
            LightRig("rig", lights=[light]).encode()
        except ValueError as exc:
            assert expected in str(exc), f"{label}: {exc}"
        else:
            raise AssertionError(f"bad {label} was accepted")


def test_a_camera_rig_is_not_a_light_rig():
    rig = CameraRig("cams", [Camera("shot")])
    try:
        LightRig.decode(rig.encode())
    except ValueError:
        pass
    else:
        raise AssertionError("a .krscam container decoded as a light rig")


def test_the_fixture_loads():
    path = os.path.join(os.path.dirname(__file__), "fixtures", "studio_soft.krsx")
    loaded = LightRig.load(path)
    expected = sample_rig()
    assert loaded.name == expected.name
    assert loaded.hdri == expected.hdri
    assert len(loaded.lights) == 2
    assert loaded.lights[0].name == "key" and loaded.lights[1].name == "rim"
    assert abs(loaded.lights[1].color[0] - 0.85) < 1e-6


if __name__ == "__main__":
    test_round_trip_is_exact()
    test_defaults_and_spot_parameters()
    test_save_and_load()
    test_invalid_parameters_are_refused()
    test_a_camera_rig_is_not_a_light_rig()
    test_the_fixture_loads()
    print("light tests: ok")
