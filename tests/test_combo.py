"""Combo bundle tests: the manifest, the bundle, and the verification between them.

Run: python tests/test_combo.py
"""

from __future__ import annotations

import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.combo import (  # noqa: E402
    COMBO_KIND,
    GEOMETRY_KIND,
    LIGHT_KIND,
    LOOK_KIND,
    MATERIAL_KIND,
    MODEL_KIND,
    Combo,
)
from kur1ous.light import LightRig  # noqa: E402
from kur1ous.look import Look, MaterialBinding  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.model import Model  # noqa: E402
from kur1ous.camera import CameraRig  # noqa: E402
from kur1ous.layout import Layout  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def hero_model() -> Model:
    return Model.load(os.path.join(FIXTURES, "hero.krsm"))


def hero_look() -> Look:
    return Look.load(os.path.join(FIXTURES, "hero_day.krsz"))


def studio_soft() -> LightRig:
    return LightRig.load(os.path.join(FIXTURES, "studio_soft.krsx"))


def skin() -> Material:
    return Material.load(os.path.join(FIXTURES, "skin.krsmt"))


def geometry() -> bytes:
    with open(os.path.join(FIXTURES, "hero.krsgeo"), "rb") as handle:
        return handle.read()


def address(member) -> bytes:
    """A member's content address: the hash of its canonical payload, as bytes."""
    return bytes.fromhex(_ensure_native().container_hash(member.encode()))


def model_look() -> Look:
    """A one-binding look for the skin material, so embedding can be checked in order."""
    return Look("skin_only", [MaterialBinding(slot="skin", material_hash=address(skin()))])


def hero_combo() -> Combo:
    return Combo(
        "hero_combo",
        address(hero_model()),
        look=address(hero_look()),
        light=address(studio_soft()),
    )


def test_a_manifest_round_trips():
    combo = hero_combo()
    assert Combo.decode(combo.encode()) == combo
    assert combo.names() == ["model", "look", "light"]
    assert combo.is_complete()


def test_the_shipped_manifest_matches_the_members_beside_it():
    combo = Combo.load(os.path.join(FIXTURES, "hero_combo.krsc"))
    assert combo.names() == ["model", "look", "light"]
    assert combo.model == address(hero_model())
    assert combo.look == address(hero_look())
    assert combo.light == address(studio_soft())


def test_a_bundle_round_trips_through_its_parts():
    model, look, light = hero_model(), hero_look(), studio_soft()
    data = Combo.bundle("hero_combo", model, look, light)
    combo, back_model, back_look, back_light, embedded_geometry, materials, _textures = Combo.unpack(data)
    assert back_model == model
    assert back_look == look
    assert back_light == light
    assert embedded_geometry is None, "geometry is only embedded when it was given"
    assert materials == []
    assert combo.names() == ["model", "look", "light"]
    assert combo.model == address(model), "the core derived the address it wrote"


def test_geometry_and_materials_embed_in_binding_order():
    model, look, light = hero_model(), model_look(), studio_soft()
    data = Combo.bundle(
        "embedded", model, look, light, geometry=geometry(), materials=[skin()]
    )
    combo, back_model, back_look, back_light, embedded_geometry, materials, _textures = Combo.unpack(data)
    assert combo.names() == ["model", "geometry", "look", "light", "material"]
    assert back_model == model
    assert back_look == look
    assert back_light == light
    assert embedded_geometry == geometry(), "the geometry payload came back byte for byte"
    assert materials == [skin()], "the material came back, in the look's binding order"
    assert combo.geometry == bytes.fromhex(
        _ensure_native().sha256_hex(embedded_geometry)
    ), "the manifest names the hash of the embedded payload"
    assert combo.materials == [address(skin())]


def test_a_bundle_holds_the_manifest_first_then_each_part():
    data = Combo.bundle(
        "hero_combo", hero_model(), model_look(), studio_soft(), geometry=geometry(), materials=[skin()]
    )
    directory = tempfile.mkdtemp(prefix="kur1ous_combo_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_bundle.krsc")
    with open(path, "wb") as handle:
        handle.write(data)
    records = _ensure_native().read_records(path)
    assert [record[0] for record in records] == [
        COMBO_KIND,
        MODEL_KIND,
        GEOMETRY_KIND,
        LOOK_KIND,
        LIGHT_KIND,
        MATERIAL_KIND,
    ]


def test_layout_and_camera_embed_with_the_scene():
    layout = Layout.load(os.path.join(FIXTURES, "hero_set.krsly"))
    camera = CameraRig.load(os.path.join(FIXTURES, "hero_cams.krscam"))
    data = Combo.bundle(
        "scene", hero_model(), geometry=geometry(), layout=layout, camera=camera
    )
    combo, model, look, light, embedded_geometry, materials, shapes, back_layout, back_camera = (
        Combo.unpack_scene(data)
    )
    assert combo.names() == ["model", "geometry", "layout", "camera"]
    # unpack is still the historical 7-tuple.
    legacy = Combo.unpack(data)
    assert len(legacy) == 7
    assert model == hero_model() and look is None and light is None
    assert embedded_geometry == geometry()
    assert materials == [] and shapes == []
    assert back_layout == layout
    assert back_camera == camera
    assert combo.layout is not None and combo.camera is not None


def test_the_shipped_bundle_unpacks():
    with open(os.path.join(FIXTURES, "hero_bundle.krsc"), "rb") as handle:
        data = handle.read()
    combo, model, look, light, embedded_geometry, materials, _textures = Combo.unpack(data)
    assert model == hero_model()
    assert look == hero_look()
    assert light == studio_soft()
    assert embedded_geometry is None, "the shipped bundle is the members-only form"
    assert materials == []
    # The first record is the same manifest the manifest-only fixture carries.
    assert Combo.decode(data) == Combo.load(os.path.join(FIXTURES, "hero_combo.krsc"))
    assert combo.model == address(hero_model())


def test_optional_parts_can_be_omitted():
    data = Combo.bundle("model_only", hero_model())
    combo, model, look, light, embedded_geometry, materials, _textures = Combo.unpack(data)
    assert model == hero_model()
    assert look is None and light is None
    assert embedded_geometry is None and materials == []
    assert combo.names() == ["model"]


def test_a_tampered_payload_is_refused():
    with open(os.path.join(FIXTURES, "hero_bundle.krsc"), "rb") as handle:
        data = bytearray(handle.read())
    data[-1] ^= 0xFF
    try:
        Combo.unpack(bytes(data))
    except Exception as exc:  # noqa: BLE001 - the core's message is the assertion
        assert "does not match" in str(exc), str(exc)
    else:
        raise AssertionError("a bundle whose payload changed was accepted")


def test_a_tampered_geometry_is_refused():
    data = bytearray(
        Combo.bundle("embedded", hero_model(), model_look(), geometry=geometry(), materials=[skin()])
    )
    # The geometry is the third record's payload; change one byte of it.
    data[-len(geometry()) - 100] ^= 0xFF
    try:
        Combo.unpack(bytes(data))
    except Exception as exc:  # noqa: BLE001
        assert "does not match" in str(exc), str(exc)
    else:
        raise AssertionError("a bundle whose geometry changed was accepted")


def test_a_placeholder_reference_is_refused_before_writing():
    try:
        Combo("nothing", b"\x00" * 32).encode()
    except Exception as exc:  # noqa: BLE001
        assert "zeroes" in str(exc), str(exc)
    else:
        raise AssertionError("a combo pointing at nothing was written")


def test_a_manifest_only_file_is_not_a_bundle():
    manifest = Combo.load(os.path.join(FIXTURES, "hero_combo.krsc"))
    try:
        Combo.unpack(manifest.encode())
    except Exception as exc:  # noqa: BLE001
        assert "no payload" in str(exc), str(exc)
    else:
        raise AssertionError("a manifest-only file was unpacked as a bundle")


def test_a_combo_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_combo_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_combo.krsc")
    combo = hero_combo()
    combo.save(path)
    assert Combo.load(path) == combo


def test_bundle_validates_light_rig():
    from kur1ous.light import Light, LightRig

    model = Model.load(os.path.join(FIXTURES, "hero.krsm"))
    bad_rig = LightRig("bad", lights=[Light("key", kind="spot", intensity=-1.0)])
    try:
        Combo.bundle("bad_combo", model, light=bad_rig)
    except ValueError as exc:
        assert "intensity" in str(exc), str(exc)
    else:
        raise AssertionError("Combo.bundle accepted an invalid LightRig")


if __name__ == "__main__":
    test_a_manifest_round_trips()
    test_the_shipped_manifest_matches_the_members_beside_it()
    test_a_bundle_round_trips_through_its_parts()
    test_geometry_and_materials_embed_in_binding_order()
    test_a_bundle_holds_the_manifest_first_then_each_part()
    test_the_shipped_bundle_unpacks()
    test_optional_parts_can_be_omitted()
    test_optional_parts_can_be_omitted()
    test_layout_and_camera_embed_with_the_scene()
    test_a_tampered_payload_is_refused()
    test_a_tampered_geometry_is_refused()
    test_a_placeholder_reference_is_refused_before_writing()
    test_a_manifest_only_file_is_not_a_bundle()
    test_a_combo_file_can_be_written_and_read_back()
    test_bundle_validates_light_rig()
    print("combo tests: ok")
