"""The camera layer: ``.krscam`` encode/decode and its guard rails.

    python tests/test_camera.py

Mirrors the light layer's shape — one container holds a rig — but with real shot
parameters, so the round trip has to keep numbers exact and refuse ones that cannot be
used. The placement uses the same canonical convention as ``.krsly``, which the last
check pins.
"""

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.camera import Camera, CameraRig  # noqa: E402
from kur1ous.layout import IDENTITY, LayoutNode  # noqa: E402
from kur1ous.light import Light, LightRig  # noqa: E402

OUT = tempfile.mkdtemp(prefix="kur1ous_camera_")

atexit.register(shutil.rmtree, OUT, ignore_errors=True)


def sample_rig():
    hero = Camera("hero_shot", focal_length=35.0, sensor_width=36.0, near_clip=0.05)
    hero.transform[3] = 2.0
    hero.transform[11] = -3.5
    return CameraRig("hero_cams", [hero, Camera("insert_shot", kind="orthographic")])


def test_round_trip_is_exact():
    rig = sample_rig()
    decoded = CameraRig.decode(rig.encode())
    assert decoded == rig, decoded
    # Every number survives, including the awkward ones.
    hero = decoded.cameras[0]
    assert hero.focal_length == 35.0 and hero.sensor_width == 36.0
    assert hero.near_clip == 0.05 and hero.far_clip == 1000.0
    assert (hero.transform[3], hero.transform[11]) == (2.0, -3.5)


def test_defaults_are_a_usable_camera():
    camera = Camera("shot")
    assert camera.kind == "perspective"
    assert (camera.focal_length, camera.sensor_width) == (50.0, 36.0)
    assert camera.transform == IDENTITY


def test_transform_convention_matches_the_layout():
    """A camera and a layout node use the same canonical placement convention."""
    camera = Camera("shot")
    assert camera.transform == IDENTITY
    camera.transform[3] = 1.0
    node = LayoutNode(name="shot", model="hero", transform=list(camera.transform))
    assert node.transform == camera.transform
    assert LayoutNode(name="shot", model="hero").transform == IDENTITY


def test_save_and_load(tmp_path=None):
    path = os.path.join(OUT, "hero_cams.krscam")
    rig = sample_rig()
    rig.save(path)
    assert os.path.getsize(path) > 0
    # The container is content-addressed and self-describing: size, kind and hash.
    assert CameraRig.load(path) == rig


def test_bad_shot_parameters_are_refused():
    # A value JSON cannot represent (NaN) is caught by the payload guard before it
    # reaches Rust; the rest are caught by the format's own validation, which names the
    # field.
    for label, mutate, expected in (
        ("focal_length", lambda c: setattr(c, "focal_length", 0.0), "focal_length"),
        ("sensor_width", lambda c: setattr(c, "sensor_width", float("nan")), "JSON"),
        ("near_clip", lambda c: setattr(c, "near_clip", -0.5), "near_clip"),
    ):
        camera = Camera("shot")
        mutate(camera)
        try:
            CameraRig("rig", [camera]).encode()
        except ValueError as exc:
            assert expected in str(exc), f"{label}: {exc}"
        else:
            raise AssertionError(f"a bad {label} was accepted")


def test_a_light_rig_is_not_a_camera_rig():
    rig = LightRig("studio", lights=[Light(name="key", kind="area")])
    try:
        CameraRig.decode(rig.encode())
    except ValueError:
        pass
    else:
        raise AssertionError("a .krsx container decoded as a camera rig")


def test_the_fixture_loads():
    """The canonical fixture is part of the contract, not just a test input."""
    path = os.path.join(os.path.dirname(__file__), "fixtures", "hero_cams.krscam")
    assert CameraRig.load(path) == sample_rig()


def test_fov_and_focal_length_agree():
    """The pair 3ds Max needs, and the number every host should agree on."""
    from kur1ous.dcc import camera as cam

    assert round(cam.fov_from_focal(50.0), 1) == 39.6
    assert round(cam.focal_from_fov(39.6), 1) == 50.0
    for focal in (18.0, 35.0, 50.0, 85.0, 200.0):
        assert abs(cam.focal_from_fov(cam.fov_from_focal(focal)) - focal) < 1e-9
    assert cam.fov_from_focal(50.0, 24.89) < cam.fov_from_focal(50.0, 36.0)
    for bad in (0.0, -1.0):
        try:
            cam.fov_from_focal(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"a focal length of {bad} was accepted")


def test_film_back_units():
    """Inches on the way in and out: Maya and Houdini state a film back that way."""
    from kur1ous.dcc import camera as cam

    assert round(cam.inches_to_mm(1.417), 1) == 36.0
    assert round(cam.mm_to_inches(36.0), 3) == 1.417
    assert cam.film_back_mm(Camera("shot", sensor_width=36.0)) == 36.0
    assert round(cam.camera_fov(Camera("shot", focal_length=50.0)), 1) == 39.6


def test_a_layout_node_can_reference_a_camera():
    """The layout carries the reference; placing it is the host's camera integration."""
    from kur1ous.layout import Layout, LayoutNode

    node = LayoutNode(name="hero_shot", camera="hero_cams")
    assert node.model is None and node.camera == "hero_cams"
    reloaded = Layout.decode(Layout("set", [node]).encode())
    assert reloaded.nodes[0].camera == "hero_cams", reloaded.nodes[0]
    assert reloaded.nodes[0].model is None
    assert "camera" not in LayoutNode(name="plain").to_dict()


if __name__ == "__main__":
    test_round_trip_is_exact()
    test_defaults_are_a_usable_camera()
    test_transform_convention_matches_the_layout()
    test_save_and_load()
    test_bad_shot_parameters_are_refused()
    test_a_light_rig_is_not_a_camera_rig()
    test_the_fixture_loads()
    test_fov_and_focal_length_agree()
    test_film_back_units()
    test_a_layout_node_can_reference_a_camera()
    print("camera tests: ok")
