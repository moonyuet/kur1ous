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
    assert native.container_payload(compressed) == native.container_payload(plain)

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


if __name__ == "__main__":
    test_compress_and_decompress_preserve_hash_and_shrink()
    test_corruption_of_compressed_container_is_refused()
    test_material_store_compress_flag_saves_compressed_and_reloads()
    print("compression tests: ok")
