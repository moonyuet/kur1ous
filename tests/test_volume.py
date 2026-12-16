"""Volume reference tests: the member, its validation, and resolving a moved file.

Run: python tests/test_volume.py
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.volume import (  # noqa: E402
    EMPTY_ADDRESS,
    VolumeReference,
    VolumeSet,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def sample() -> VolumeSet:
    return VolumeSet(
        "hero_volumes",
        [
            VolumeReference("smoke", "volumes/smoke.vdb", b"\x01" * 32, 4096),
            VolumeReference("dust", "volumes/dust.vdb", b"\x02" * 32, 1024),
        ],
    )


def test_a_volume_set_round_trips():
    volumes = sample()
    assert VolumeSet.decode(volumes.encode()) == volumes
    assert volumes.names() == ["smoke", "dust"]
    assert volumes.volume("dust").size == 1024
    assert volumes.volume("missing") is None


def test_the_shipped_fixture_loads():
    volumes = VolumeSet.load(os.path.join(FIXTURES, "hero_volumes.krsvol"))
    assert volumes.name == "hero_volumes"
    assert volumes.names() == ["smoke", "dust"]
    assert volumes.volume("smoke").path == "volumes/smoke.vdb"


def test_duplicate_names_and_zero_hashes_are_refused():
    duplicate = VolumeSet(
        "dup",
        [
            VolumeReference("smoke", "a.vdb", b"\x01" * 32, 1),
            VolumeReference("smoke", "b.vdb", b"\x02" * 32, 2),
        ],
    )
    try:
        duplicate.encode()
    except Exception as exc:
        assert "smoke" in str(exc), str(exc)
    else:
        raise AssertionError("a set with duplicate names was written")

    zero = VolumeSet("zero", [VolumeReference("a", "a.vdb", EMPTY_ADDRESS, 1)])
    try:
        zero.encode()
    except Exception as exc:
        assert "content hash" in str(exc), str(exc)
    else:
        raise AssertionError("a zero hash reference was written")


def test_a_reference_resolves_and_a_moved_file_is_detected():
    with tempfile.TemporaryDirectory() as root:
        recorded = os.path.join("volumes", "smoke.vdb")
        source = os.path.join(root, recorded)
        os.makedirs(os.path.dirname(source))
        with open(source, "wb") as handle:
            handle.write(b"vdb payload " * 16)
        reference = VolumeReference.from_file("smoke", source, recorded=recorded)
        assert reference.hash == hashlib.sha256(open(source, "rb").read()).digest()
        assert reference.size == os.path.getsize(source)

        volumes = VolumeSet("smoke_set", [reference])
        (resolution,) = volumes.resolve(root)
        assert resolution.status == "ok", resolution
        assert resolution.path == source

        # Move the file elsewhere in the directory: the hash still finds it, and the move shows.
        moved = os.path.join(root, "archive", "smoke_renamed.vdb")
        os.makedirs(os.path.dirname(moved))
        shutil.move(source, moved)
        (resolution,) = volumes.resolve(root)
        assert resolution.status == "moved", resolution
        assert resolution.path == moved, resolution
        assert resolution.found

        # Different bytes at the recorded path: the reference no longer matches there.
        with open(source, "wb") as handle:
            handle.write(b"other bytes")
        (resolution,) = volumes.resolve(root)
        assert resolution.status == "changed", resolution

        # Nothing left that hashes to the reference: missing.
        os.remove(moved)
        os.remove(source)
        (resolution,) = volumes.resolve(root)
        assert resolution.status == "missing", resolution
        assert resolution.path is None
        assert not resolution.found


if __name__ == "__main__":
    test_a_volume_set_round_trips()
    test_the_shipped_fixture_loads()
    test_duplicate_names_and_zero_hashes_are_refused()
    test_a_reference_resolves_and_a_moved_file_is_detected()
    print("volume tests: ok")
