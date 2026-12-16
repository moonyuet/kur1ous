"""KTX2 texture payload tests: the member, its validation, and embedding beside `.krsmt`.

Run: python tests/test_texture.py
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.combo import Combo  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.model import Model  # noqa: E402
from kur1ous.texture import Texture  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

KTX2_MAGIC = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])


def ktx2(width: int = 64, height: int = 64) -> bytes:
    """A minimal KTX2 file: the identifier plus the 80-byte header."""
    header = bytearray(80)
    header[:12] = KTX2_MAGIC
    header[20:24] = width.to_bytes(4, "little")
    header[24:28] = height.to_bytes(4, "little")
    return bytes(header)


def test_a_texture_round_trips_and_is_addressed_by_its_bytes():
    data = ktx2()
    texture = Texture(data)
    assert Texture.decode(texture.encode()) == texture
    assert texture.address == hashlib.sha256(data).digest()
    assert len(texture) == len(data)


def test_the_shipped_fixture_loads():
    texture = Texture.load(os.path.join(FIXTURES, "hero_texture.krstx"))
    assert texture.data.startswith(KTX2_MAGIC)
    assert Texture.decode(texture.encode()) == texture


def test_non_ktx2_and_short_headers_are_refused():
    for bad, message in ((b"not a texture", "KTX2 identifier"), (ktx2()[:40], "80 bytes")):
        try:
            Texture(bad).encode()
        except Exception as exc:
            assert message in str(exc), str(exc)
        else:
            raise AssertionError("bad texture bytes were written")


def test_save_and_load_round_trip():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "skin.krstx")
        Texture(ktx2()).save(path)
        assert Texture.load(path) == Texture(ktx2())


def test_a_ktx2_payload_embeds_in_a_combo_bundle_beside_its_material():
    model = Model.load(os.path.join(FIXTURES, "hero.krsm"))
    data = ktx2()
    address = hashlib.sha256(data).hexdigest()
    material = Material(name="skin", textures={"color": address})
    bundle = Combo.bundle("textured", model, materials=[material], textures=[data])

    combo, back_model, _look, _light, _geometry, materials, textures = Combo.unpack(bundle)
    assert back_model == model
    assert combo.names() == ["model", "material", "texture"], combo.names()
    assert combo.textures == [bytes.fromhex(address)], "the manifest names the payload's SHA-256"
    assert materials == [material]
    assert materials[0].textures["color"] == address
    assert textures == [data], "the KTX2 payload came back byte for byte"


def test_a_bundle_refuses_a_non_ktx2_texture_payload():
    model = Model.load(os.path.join(FIXTURES, "hero.krsm"))
    try:
        Combo.bundle("bad", model, textures=[b"not a texture"])
    except Exception as exc:
        assert "KTX2" in str(exc), str(exc)
    else:
        raise AssertionError("a non-KTX2 texture payload was bundled")


if __name__ == "__main__":
    test_a_texture_round_trips_and_is_addressed_by_its_bytes()
    test_the_shipped_fixture_loads()
    test_non_ktx2_and_short_headers_are_refused()
    test_save_and_load_round_trip()
    test_a_ktx2_payload_embeds_in_a_combo_bundle_beside_its_material()
    test_a_bundle_refuses_a_non_ktx2_texture_payload()
    print("texture tests: ok")
