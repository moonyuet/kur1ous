"""FX cache tests: the manifest, the dedupe it exists for, and what it refuses to write.

Run: python tests/test_cache.py
"""

from __future__ import annotations

import hashlib
import os
import sys
import shutil
import atexit
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.cache import Cache, Frame  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def address(byte: int) -> bytes:
    return bytes([byte]) * 32


def same(left: Cache, right: Cache) -> bool:
    """Two caches match: times are f32 in the file, so they compare with a tolerance."""
    return left.name == right.name and len(left.frames) == len(right.frames) and all(
        abs(a.time - b.time) <= 1e-6 and a.geometry == b.geometry and a.size == b.size
        for a, b in zip(left.frames, right.frames)
    )


def hero_cache() -> Cache:
    """Four frames over two payloads: the mostly-static cache the format exists for."""
    return Cache(
        "hero_cache",
        [
            Frame(0.0, address(1), 100),
            Frame(1.0 / 24.0, address(2), 120),
            Frame(2.0 / 24.0, address(2), 120),
            Frame(3.0 / 24.0, address(1), 100),
        ],
    )


def test_a_cache_round_trips():
    cache = hero_cache()
    assert same(Cache.decode(cache.encode()), cache)


def test_the_shipped_cache_covers_a_quarter_second_over_two_payloads():
    cache = Cache.load(os.path.join(FIXTURES, "hero_cache.krsf"))
    assert len(cache.frames) == 4
    start, end = cache.span()
    assert start == 0.0
    assert abs(end - 3.0 / 24.0) < 1e-6
    assert cache.unique_geometry() == 2, "two payloads serve four frames"
    assert cache.dedupe_factor() == 2.0
    assert cache.authored_bytes() == cache.stored_bytes() * 2
    assert cache.frames[0].geometry == cache.frames[1].geometry
    assert cache.frames[2].geometry == cache.frames[3].geometry
    assert cache.frames[0].size > 0


def test_a_static_object_over_many_frames_costs_one_payload():
    frames = [Frame(index / 24.0, address(7), 500) for index in range(100)]
    cache = Cache("static", frames)
    assert cache.unique_geometry() == 1
    assert cache.stored_bytes() == 500
    assert cache.authored_bytes() == 50_000
    assert abs(cache.dedupe_factor() - 100.0) < 1e-3
    assert cache.encode()


def test_the_span_is_the_authored_range_and_lookups_are_exact():
    cache = hero_cache()
    start, end = cache.span()
    assert start == 0.0 and abs(end - 3.0 / 24.0) <= 1e-6
    assert cache.frame_at(cache.frames[2].time) is not None
    assert cache.frame_at(0.25) is None, "no frame was authored there"


def test_times_must_increase():
    cache = Cache("bad", [Frame(0.2, address(1), 10), Frame(0.1, address(1), 10)])
    assert not cache.is_ordered()
    try:
        cache.encode()
    except Exception as exc:  # noqa: BLE001
        assert "must increase" in str(exc), str(exc)
    else:
        raise AssertionError("a cache with backwards times was written")


def test_a_repeated_time_is_refused():
    cache = Cache("bad", [Frame(0.0, address(1), 10), Frame(0.0, address(2), 10)])
    assert not cache.is_ordered()
    try:
        cache.encode()
    except Exception as exc:  # noqa: BLE001
        assert "must increase" in str(exc), str(exc)
    else:
        raise AssertionError("a cache with two frames at one time was written")


def test_an_empty_cache_is_refused():
    cache = Cache("empty", [])
    assert cache.span() is None
    try:
        cache.encode()
    except Exception as exc:  # noqa: BLE001
        assert "at least one frame" in str(exc), str(exc)
    else:
        raise AssertionError("a cache with no frames was written")


def test_the_address_is_the_manifest_hash_and_follows_the_frames():
    cache = hero_cache()
    assert _ensure_native().container_hash(cache.encode()) == _ensure_native().container_hash(
        hero_cache().encode()
    )
    other = hero_cache()
    other.frames[2].size = 121
    assert _ensure_native().container_hash(cache.encode()) != _ensure_native().container_hash(
        other.encode()
    )


def test_a_cache_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_cache_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_cache.krsf")
    cache = hero_cache()
    cache.save(path)
    assert same(Cache.load(path), cache)



def test_a_bundle_carries_each_payload_once():
    still, moved = b"still-geometry", b"moved-geometry"
    still_address = hashlib.sha256(still).digest()
    moved_address = hashlib.sha256(moved).digest()
    cache = Cache(
        name="bundle",
        frames=[
            Frame(0.0, still_address, len(still)),
            Frame(0.5, moved_address, len(moved)),
            Frame(1.0, still_address, len(still)),
        ],
    )
    bundled = cache.bundle({still_address.hex(): still, moved_address.hex(): moved})
    assert same(Cache.decode(bundled), cache), "bundle record 0 decodes directly as Cache"
    read, payloads = Cache.unpack(bundled)
    assert same(read, cache), "the manifest survived"
    assert payloads == {still_address.hex(): still, moved_address.hex(): moved}
    # Record 0 hashes to the manifest's own address.
    assert _ensure_native().container_hash(bundled) == _ensure_native().container_hash(
        cache.encode()
    )


def test_a_bundle_refuses_a_missing_or_tampered_payload():
    still = b"still-geometry"
    still_address = hashlib.sha256(still).digest()
    cache = Cache(name="bundle", frames=[Frame(0.0, still_address, len(still))])
    for payloads in ({}, {still_address.hex(): b"wrong"}):
        try:
            cache.bundle(payloads)
        except ValueError:
            pass
        else:
            raise AssertionError("a bundle with " + repr(payloads) + " should be refused")


def test_a_bundle_can_be_written_and_read_back():
    still = b"still-geometry"
    still_address = hashlib.sha256(still).digest()
    cache = Cache(name="bundle", frames=[Frame(0.0, still_address, len(still))])
    directory = tempfile.mkdtemp(prefix="kur1ous_bundle_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_cache.krsf")
    cache.save_bundle(path, {still_address.hex(): still})
    read, payloads = Cache.load_bundle(path)
    assert same(read, cache) and payloads == {still_address.hex(): still}


if __name__ == "__main__":
    test_a_cache_round_trips()
    test_the_shipped_cache_covers_a_quarter_second_over_two_payloads()
    test_a_static_object_over_many_frames_costs_one_payload()
    test_the_span_is_the_authored_range_and_lookups_are_exact()
    test_times_must_increase()
    test_a_repeated_time_is_refused()
    test_an_empty_cache_is_refused()
    test_the_address_is_the_manifest_hash_and_follows_the_frames()
    test_a_cache_file_can_be_written_and_read_back()
    test_a_bundle_carries_each_payload_once()
    test_a_bundle_refuses_a_missing_or_tampered_payload()
    test_a_bundle_can_be_written_and_read_back()
    print("cache tests: ok")
