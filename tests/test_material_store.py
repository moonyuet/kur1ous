"""The material store: ``.krsmt`` payloads, addressed and resolved by content.

    python tests/test_material_store.py

The point of this suite is the seam: a look binds addresses, the store answers them, and the
DCC integrations already accept exactly this shape of resolver, so nothing needed adapting.
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.dcc._look import MaterialDef, resolve_material  # noqa: E402
from kur1ous.look import Look, MaterialBinding  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.store import MaterialStore  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="kur1ous_material_")


def sample(name="skin", roughness=0.35):
    return Material(
        name=name,
        shader="principled",
        values={"color": [0.8, 0.2, 0.2], "roughness": roughness, "metallic": 1.0},
        textures={"color": "skin_albedo.png"},
    )


def test_round_trip_and_address_stability():
    material = sample()
    assert Material.decode(material.encode()) == material

    # Same material, dictionaries built in the opposite order: the address must not move,
    # because it is what a look binds.
    reordered = Material(
        name="skin",
        shader="principled",
        values={"metallic": 1.0, "roughness": 0.35, "color": [0.8, 0.2, 0.2]},
        textures={"color": "skin_albedo.png"},
    )
    assert reordered.address == material.address, "the address depends on dict order"

    # And a different material is a different address.
    assert sample(roughness=0.4).address != material.address


def test_a_store_writes_reads_and_resolves():
    directory = os.path.join(ROOT, "looks")
    store = MaterialStore(directory)
    skin = store.add(sample())
    eyes = store.add(Material(name="eyes", values={"color": [0.1, 0.2, 0.9]}))
    assert skin != eyes
    assert len(store) == 2

    # A store rebuilt from the directory finds the same two materials.
    reopened = MaterialStore(directory)
    assert reopened.addresses() == sorted([skin, eyes])
    assert reopened.resolve(skin) == sample()
    assert reopened.by_name("eyes").values["color"] == [0.1, 0.2, 0.9]
    assert reopened.names() == ["eyes", "skin"]

    # Bytes addresses work as well as hex, since a binding carries bytes.
    assert reopened.resolve(bytes.fromhex(skin)) == sample()
    assert reopened.missing([skin, "ff" * 32]) == ["ff" * 32]


def test_the_store_is_the_resolver_the_integrations_take():
    """No adapter: the seam takes a mapping or a callable, and this is both.

    What comes back is normalised into the DCC layer's ``MaterialDef``, which is what every
    integration applies — so a store hands over a payload and the adapter never sees it.
    """
    store = MaterialStore()
    address = store.add(sample())

    found = resolve_material(store, address, "skin")
    assert isinstance(found, MaterialDef), type(found)
    assert found.name == "skin" and found.shader == "principled"
    assert found.values["roughness"] == 0.35
    assert found.values["color"] == [0.8, 0.2, 0.2]
    assert found.textures["color"] == "skin_albedo.png"

    assert resolve_material(store, "ff" * 32, "skin") is None
    assert resolve_material(None, address, "skin") is None


def test_a_look_can_bind_a_real_address():
    """The whole point: a look's binding refers to a material that actually exists."""
    store = MaterialStore(os.path.join(ROOT, "bound"))
    address = store.add(sample())

    look = Look(
        name="hero_day",
        bindings=[MaterialBinding(slot="skin", material_hash=bytes.fromhex(address))],
    )
    binding = look.bindings[0]
    assert binding.material_hash.hex() == address
    assert store.missing([binding.material_hash.hex()]) == []
    resolved = resolve_material(store, binding.material_hash.hex(), binding.slot)
    assert resolved is not None and resolved.values["roughness"] == 0.35

    # A look through a file round trip keeps the address it binds.
    reloaded = Look.decode(look.encode())
    assert reloaded.bindings[0].material_hash.hex() == address


def test_the_committed_fixture_look_resolves():
    """The fixture look binds real addresses, so a store over tests/fixtures answers it.

    This is the point of the pair: `hero_day.krsz` and the `.krsmt` payloads beside it are one
    coherent thing, and every DCC look-apply suite reads its addresses from it rather than
    hard-coding them.
    """
    fixtures = os.path.join(os.path.dirname(__file__), "fixtures")
    look = Look.load(os.path.join(fixtures, "hero_day.krsz"))
    store = MaterialStore(fixtures)

    assert sorted(store.names()) == ["cloth", "eyes", "skin"], store.names()
    bound = [binding.material_hash.hex() for binding in look.bindings]
    assert store.missing(bound) == [], store.missing(bound)
    for binding in look.bindings:
        resolved = resolve_material(store, binding.material_hash.hex(), binding.slot)
        assert resolved is not None, binding.slot
        assert resolved.name == binding.slot, (resolved.name, binding.slot)
    assert store.by_name("skin").values["roughness"] == 0.35


if __name__ == "__main__":
    try:
        test_round_trip_and_address_stability()
        test_a_store_writes_reads_and_resolves()
        test_the_store_is_the_resolver_the_integrations_take()
        test_a_look_can_bind_a_real_address()
        test_the_committed_fixture_look_resolves()
        print("material store tests: ok")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
