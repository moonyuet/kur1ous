"""Reference-layer tests: the member, its fixture, pinning, payload state and nested cycles.

Run: python tests/test_reference.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.reference import Reference, ReferenceSet, load_member, resolve  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def test_a_reference_set_round_trips():
    references = ReferenceSet(
        "hero_scene",
        [
            Reference("model", "hero.krsm", b"\x01" * 32, 100),
            Reference("rig", "hero_rig.krsr").with_load(False),
        ],
    )
    assert ReferenceSet.decode(references.encode()) == references
    assert references.names() == ["model", "rig"]
    assert references.reference("model").pinned
    assert references.reference("model").size == 100
    assert references.reference("rig").load is False
    assert references.reference("absent") is None
    assert "load" not in references.to_dict()["references"][0]
    assert references.to_dict()["references"][1]["load"] is False


def test_the_shipped_fixture_resolves():
    path = os.path.join(FIXTURES, "hero_scene.krsref")
    references = ReferenceSet.load(path)
    assert references.name == "hero_scene"
    assert references.names() == ["model", "look", "light", "rig"]
    resolved = resolve(path)
    by_name = {item.namespace: item for item in resolved}
    assert by_name["model"].status == "ok" and by_name["model"].kind == ".krsm"
    assert by_name["look"].status == "ok" and by_name["look"].kind == ".krsz"
    assert by_name["light"].status == "ok" and by_name["light"].kind == ".krsx"
    assert by_name["rig"].status == "unloaded" and by_name["rig"].kind is None
    assert by_name["model"].pinned
    assert not by_name["light"].reference.pinned
    assert load_member(by_name["model"].absolute).name == "hero"
    assert by_name["light"].load().name == "studio_soft"
    try:
        by_name["rig"].load()
    except ValueError:
        pass
    else:
        raise AssertionError("an unloaded reference loaded a member")


def test_live_and_pinned_references_track_the_file():
    with tempfile.TemporaryDirectory() as root:
        asset = os.path.join(root, "asset.krsm")
        shutil.copyfile(os.path.join(FIXTURES, "hero.krsm"), asset)
        live = Reference("live", "asset.krsm")
        pinned = Reference.from_file("pinned", asset, recorded="asset.krsm")
        parent = os.path.join(root, "parent.krsref")
        ReferenceSet("parent", [live, pinned]).save(parent)

        resolved = resolve(parent)
        assert [item.status for item in resolved] == ["ok", "ok"]
        assert all(item.kind == ".krsm" for item in resolved)

        # Replace the file with another valid member: a live reference follows it, a pin reports it.
        shutil.copyfile(os.path.join(FIXTURES, "hero_day.krsz"), asset)
        resolved = resolve(parent)
        by_name = {item.namespace: item for item in resolved}
        assert by_name["live"].status == "ok" and by_name["live"].kind == ".krsz"
        assert by_name["pinned"].status == "changed" and by_name["pinned"].kind == ".krsz"

        # A non-container target is invalid, and a missing path is missing.
        with open(asset, "wb") as handle:
            handle.write(b"not a container")
        by_name = {item.namespace: item for item in resolve(parent)}
        assert by_name["live"].status == "invalid"
        os.remove(asset)
        by_name = {item.namespace: item for item in resolve(parent)}
        assert by_name["live"].status == "missing"


def test_nested_references_expose_namespaces_and_unloaded_payloads():
    with tempfile.TemporaryDirectory() as root:
        shutil.copyfile(os.path.join(FIXTURES, "hero.krsm"), os.path.join(root, "asset.krsm"))
        child_path = os.path.join(root, "child.krsref")
        ReferenceSet("child", [Reference("asset", "asset.krsm")]).save(child_path)
        with open(os.path.join(root, "bad.krsm"), "wb") as handle:
            handle.write(b"not a container")
        parent_path = os.path.join(root, "parent.krsref")
        ReferenceSet(
            "parent",
            [
                Reference("child", "child.krsref"),
                Reference("missing", "missing.krsm"),
                Reference("payload", "asset.krsm").with_load(False),
                Reference("bad", "bad.krsm"),
            ],
        ).save(parent_path)

        resolved = resolve(parent_path)
        by_name = {item.namespace: item for item in resolved}
        assert by_name["child"].status == "ok" and by_name["child"].kind == ".krsref"
        assert by_name["child/asset"].status == "ok"
        assert by_name["child/asset"].kind == ".krsm"
        assert by_name["missing"].status == "missing"
        assert by_name["payload"].status == "unloaded"
        assert by_name["bad"].status == "invalid"

        direct = resolve(parent_path, recursive=False)
        assert [item.namespace for item in direct] == ["child", "missing", "payload", "bad"]


def test_a_reference_cycle_is_reported_not_followed():
    with tempfile.TemporaryDirectory() as root:
        a = os.path.join(root, "a.krsref")
        b = os.path.join(root, "b.krsref")
        ReferenceSet("a", [Reference("b", "b.krsref")]).save(a)
        ReferenceSet("b", [Reference("a", "a.krsref")]).save(b)
        resolved = resolve(a)
        by_name = {item.namespace: item for item in resolved}
        assert by_name["b"].status == "ok"
        assert by_name["b/a"].status == "cycle"
        assert len(resolved) == 2


if __name__ == "__main__":
    test_a_reference_set_round_trips()
    test_the_shipped_fixture_resolves()
    test_live_and_pinned_references_track_the_file()
    test_nested_references_expose_namespaces_and_unloaded_payloads()
    test_a_reference_cycle_is_reported_not_followed()
    print("reference tests: ok")
