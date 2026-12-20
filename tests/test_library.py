"""Library tests: the collection format, its lookup rules, and what it refuses to write.

Run: python tests/test_library.py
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
from kur1ous.library import KNOWN_KINDS, Library, Preset  # noqa: E402
from kur1ous.light import LightRig  # noqa: E402
from kur1ous.look import Look  # noqa: E402
from kur1ous.material import Material  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def address(member) -> bytes:
    """A member's content address: the hash of its canonical payload, as bytes."""
    return bytes.fromhex(_ensure_native().container_hash(member.encode()))


def hero_library() -> Library:
    look = Look.load(os.path.join(FIXTURES, "hero_day.krsz"))
    light = LightRig.load(os.path.join(FIXTURES, "studio_soft.krsx"))
    material = Material.load(os.path.join(FIXTURES, "skin.krsmt"))
    return Library(
        "hero_library",
        [
            Preset("hero_day", ".krsz", address(look)),
            Preset("studio_soft", ".krsx", address(light)),
            Preset("skin", ".krsmt", address(material)),
        ],
    )


def test_a_library_round_trips():
    library = hero_library()
    assert Library.decode(library.encode()) == library


def test_presets_keep_their_order_and_their_lookups():
    library = hero_library()
    assert library.names() == ["hero_day", "studio_soft", "skin"]
    assert library.preset("studio_soft") is not None
    assert library.preset("studio_soft").kind == ".krsx"
    assert library.preset("missing") is None
    assert [preset.name for preset in library.of_kind(".krsmt")] == ["skin"]
    assert KNOWN_KINDS == (".krsz", ".krsx", ".krsmt")


def test_the_shipped_library_matches_the_members_beside_it():
    library = Library.load(os.path.join(FIXTURES, "hero_library.krsl"))
    assert library.names() == ["hero_day", "studio_soft", "skin"]
    assert library.preset("hero_day").address == address(Look.load(os.path.join(FIXTURES, "hero_day.krsz")))
    assert library.preset("studio_soft").address == address(
        LightRig.load(os.path.join(FIXTURES, "studio_soft.krsx"))
    )
    assert library.preset("skin").address == address(Material.load(os.path.join(FIXTURES, "skin.krsmt")))


def test_an_empty_library_is_refused():
    library = Library("empty", [])
    assert not library.is_consistent()
    try:
        library.encode()
    except Exception as exc:  # noqa: BLE001
        assert "at least one preset" in str(exc), str(exc)
    else:
        raise AssertionError("a library with no presets was written")


def test_duplicate_names_are_refused():
    library = Library(
        "dupes",
        [Preset("hero", ".krsz", b"\x01" * 32), Preset("hero", ".krsx", b"\x02" * 32)],
    )
    assert not library.is_consistent()
    try:
        library.encode()
    except Exception as exc:  # noqa: BLE001
        assert "unique" in str(exc), str(exc)
    else:
        raise AssertionError("two presets with one name were written")


def test_an_unknown_kind_is_refused():
    library = Library("odd", [Preset("thing", ".krsq", b"\x01" * 32)])
    assert not library.is_consistent()
    try:
        library.encode()
    except Exception as exc:  # noqa: BLE001
        assert ".krsq" in str(exc), str(exc)
        assert ".krsz" in str(exc), "the error says what is allowed: " + str(exc)
    else:
        raise AssertionError("a preset of an unknown kind was written")


def test_a_placeholder_address_is_refused():
    library = Library("nothing", [Preset("empty", ".krsz", b"\x00" * 32)])
    assert not library.is_consistent()
    try:
        library.encode()
    except Exception as exc:  # noqa: BLE001
        assert "all-zero" in str(exc), str(exc)
    else:
        raise AssertionError("a preset pointing at nothing was written")


def test_a_library_file_can_be_written_and_read_back():
    directory = tempfile.mkdtemp(prefix="kur1ous_library_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_library.krsl")
    library = hero_library()
    library.save(path)
    assert Library.load(path) == library



def test_a_bundle_carries_each_preset_payload_once():
    look, light, material = b"look payload", b"light payload", b"material payload"
    addresses = {name: hashlib.sha256(data).digest() for name, data in (("look", look), ("light", light), ("material", material))}
    library = Library(
        name="bundle",
        presets=[
            Preset("day", ".krsz", addresses["look"]),
            Preset("soft", ".krsx", addresses["light"]),
            Preset("skin", ".krsmt", addresses["material"]),
            Preset("day_again", ".krsz", addresses["look"]),
        ],
    )
    bundled = library.bundle({address.hex(): data for address, data in zip(addresses.values(), (look, light, material))})
    assert Library.decode(bundled) == library, "bundle record 0 decodes directly as Library"
    from kur1ous import _ensure_native
    assert _ensure_native().container_hash(bundled) == _ensure_native().container_hash(
        library.encode()
    )
    read, payloads = Library.unpack(bundled)
    assert read == library, "the manifest survived"
    assert payloads == {address.hex(): data for address, data in zip(addresses.values(), (look, light, material))}


def test_a_bundle_refuses_a_missing_or_tampered_payload():
    look = b"look payload"
    address = hashlib.sha256(look).digest()
    library = Library(name="bundle", presets=[Preset("day", ".krsz", address)])
    for payloads in ({}, {address.hex(): b"wrong"}):
        try:
            library.bundle(payloads)
        except ValueError:
            pass
        else:
            raise AssertionError("a bundle with " + repr(payloads) + " should be refused")


def test_a_bundle_can_be_written_and_read_back():
    look = b"look payload"
    address = hashlib.sha256(look).digest()
    library = Library(name="bundle", presets=[Preset("day", ".krsz", address)])
    directory = tempfile.mkdtemp(prefix="kur1ous_library_bundle_")
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    path = os.path.join(directory, "hero_library.krsl")
    library.save_bundle(path, {address.hex(): look})
    read, payloads = Library.load_bundle(path)
    assert read == library and payloads == {address.hex(): look}


if __name__ == "__main__":
    test_a_library_round_trips()
    test_presets_keep_their_order_and_their_lookups()
    test_the_shipped_library_matches_the_members_beside_it()
    test_an_empty_library_is_refused()
    test_duplicate_names_are_refused()
    test_an_unknown_kind_is_refused()
    test_a_placeholder_address_is_refused()
    test_a_library_file_can_be_written_and_read_back()
    test_a_bundle_carries_each_preset_payload_once()
    test_a_bundle_refuses_a_missing_or_tampered_payload()
    test_a_bundle_can_be_written_and_read_back()
    print("library tests: ok")
