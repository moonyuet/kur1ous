"""Tests for transparent zlib container compression in kur1ous._native and MaterialStore."""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.store import EXTENSION, MaterialStore  # noqa: E402


def _sample_material(name: str = "oak_bark") -> Material:
    return Material(
        name=name,
        shader="principled",
        textures={
            "base_color": f"/studio/textures/{name}/albedo_" + ("01" * 30) + ".png",
            "roughness": f"/studio/textures/{name}/roughness_" + ("ab" * 30) + ".exr",
            "normal": f"/studio/textures/{name}/normal_" + ("cd" * 30) + ".png",
        },
        values={"roughness": 0.42, "metallic": 0.0, "coat": 0.15},
    )


def test_compress_and_decompress_preserve_hash_and_shrink() -> None:
    native = _ensure_native()
    mat = _sample_material()
    plain = mat.encode()
    compressed = native.compress_container(plain)

    assert len(compressed) < len(plain)
    assert native.container_hash(compressed) == native.container_hash(plain) == mat.address
    assert Material.decode(compressed) == mat
    payload = native.container_payload(compressed)
    assert isinstance(payload, bytes)
    assert payload == native.container_payload(plain)

    # Re-compressing is idempotent and decompressing restores the uncompressed container.
    assert native.compress_container(compressed) == compressed
    restored = native.decompress_container(compressed)
    assert restored == plain


def test_corruption_of_compressed_container_is_refused() -> None:
    native = _ensure_native()
    compressed = native.compress_container(_sample_material().encode())
    tampered = bytearray(compressed)
    tampered[-1] ^= 0x55
    for fn in (native.decompress_container, Material.decode, native.compress_container):
        try:
            fn(bytes(tampered))
        except ValueError:
            pass
        else:
            raise AssertionError(f"{fn.__name__} accepted corrupted compressed payload")


def test_material_store_compress_flag_saves_compressed_and_reloads() -> None:
    mat = _sample_material("birch_bark")
    plain_len = len(mat.encode())

    with tempfile.TemporaryDirectory() as tmpdir:
        store = MaterialStore(tmpdir, compress=True)
        address = store.add(mat)
        assert address == mat.address

        written = [f for f in os.listdir(tmpdir) if f.endswith(EXTENSION)]
        assert len(written) == 1
        on_disk_len = os.path.getsize(os.path.join(tmpdir, written[0]))
        assert on_disk_len < plain_len

        reloaded = MaterialStore(tmpdir)
        assert len(reloaded) == 1
        assert reloaded[address] == mat


def test_compressed_bundles_and_container_payload_tamper_refusal() -> None:
    import hashlib
    from kur1ous.cache import Cache, Frame
    from kur1ous.combo import Combo
    from kur1ous.library import Library, Preset
    from kur1ous.model import Model

    native = _ensure_native()

    # container_payload refuses tampered uncompressed containers.
    plain = _sample_material().encode()
    tampered = bytearray(plain)
    tampered[-2] ^= 0xFF
    try:
        native.container_payload(bytes(tampered))
    except ValueError:
        pass
    else:
        raise AssertionError("container_payload accepted corrupted container")

    # Compressed Combo, Cache, and Library bundles unpack cleanly.
    geo = b"repetitive_geo_bytes_" * 12
    geo_hash = hashlib.sha256(geo).digest()
    model = Model("hero", ["skin"], geo_hash, len(geo))
    combo_bytes = Combo.bundle("hero_combo", model, geometry=geo)
    unpacked_combo, unpacked_model, _, _, unpacked_geo, _, _ = Combo.unpack(
        native.compress_container(combo_bytes)
    )
    assert unpacked_combo.name == "hero_combo" and unpacked_model == model and unpacked_geo == geo

    cache = Cache("c", [Frame(0.0, geo_hash, len(geo))])
    cache_bytes = cache.bundle({geo_hash.hex(): geo})
    unpacked_cache, cache_payloads = Cache.unpack(native.compress_container(cache_bytes))
    assert unpacked_cache.name == "c" and cache_payloads == {geo_hash.hex(): geo}

    mat_bytes = _sample_material("compressed_lib").encode()
    mat_payload = native.container_payload(mat_bytes)
    mat_addr = hashlib.sha256(mat_payload).digest()
    lib = Library("lib", [Preset("oak", ".krsmt", mat_addr)])
    lib_bytes = lib.bundle({mat_addr.hex(): mat_payload})
    unpacked_lib, lib_payloads = Library.unpack(native.compress_container(lib_bytes))
    assert unpacked_lib == lib and lib_payloads == {mat_addr.hex(): mat_payload}


if __name__ == "__main__":
    test_compress_and_decompress_preserve_hash_and_shrink()
    test_corruption_of_compressed_container_is_refused()
    test_material_store_compress_flag_saves_compressed_and_reloads()
    test_compressed_bundles_and_container_payload_tamper_refusal()
    print("compression tests: ok")
