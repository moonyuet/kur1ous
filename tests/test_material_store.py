"""The material store: ``.krsmt`` payloads, addressed and resolved by content.

    python tests/test_material_store.py

The point of this suite is the seam: a look binds addresses, the store answers them, and the
DCC integrations already accept exactly this shape of resolver, so nothing needed adapting.
"""

import hashlib
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous.dcc._look import MaterialDef, resolve_material  # noqa: E402
from kur1ous.look import Look, MaterialBinding  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.store import MaterialStore, TextureStore  # noqa: E402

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


#: A 1x1 transparent PNG — small, valid, and enough to prove a texture can be addressed.
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)


def test_textures_travel_as_addresses_and_arrive_as_paths():
    """A material carries a texture's address; a store turns it back into a path for a host."""
    textures_dir = os.path.join(ROOT, "textures")
    os.makedirs(textures_dir, exist_ok=True)
    source = os.path.join(ROOT, "skin_albedo.png")
    with open(source, "wb") as handle:
        handle.write(TINY_PNG)

    textures = TextureStore(textures_dir)
    address = textures.add(source)
    expected_stored = os.path.join(textures_dir, f"skin_albedo_{address[:12]}.png")
    assert address == hashlib.sha256(TINY_PNG).hexdigest()
    assert textures.resolve(address) == expected_stored
    assert os.path.exists(expected_stored)
    # The stored copy inside the store survives even if the original source moves or is deleted.
    os.remove(source)
    assert os.path.exists(textures.resolve(address))

    # The same bytes under another name are the same texture.
    copy = os.path.join(ROOT, "another_name.png")
    with open(copy, "wb") as handle:
        handle.write(TINY_PNG)
    assert textures.add(copy, save=False) == address
    assert textures.missing([address, "ff" * 32]) == ["ff" * 32]

    store = MaterialStore(os.path.join(ROOT, "looks_textured"), textures=textures)
    store.add(Material(name="skin", values={"roughness": 0.35}, textures={"color": address}))

    raw = store.raw(store.addresses()[0])
    assert raw.textures["color"] == address, "the payload keeps the address"

    ready = store.resolve(store.addresses()[0])
    assert ready.textures["color"] == expected_stored, "the host gets the stored copy path"

    # A texture the store cannot answer stays an address rather than vanishing.
    store.add(Material(name="ghost", textures={"color": "ff" * 32}))
    ghost = store.by_name("ghost")
    assert ghost.textures["color"] == "ff" * 32


def test_a_captured_look_writes_its_materials_beside_it():
    """The export side: a look written from captured materials resolves in a fresh store.

    This is what a host's export-side capture will call — it supplies `(slot, material)` pairs
    read out of its scene, and gets back a look that a store elsewhere can answer.
    """
    directory = os.path.join(ROOT, "captured")
    textures = TextureStore(os.path.join(ROOT, "captured_textures"))
    image = os.path.join(ROOT, "captured_albedo.png")
    with open(image, "wb") as handle:
        handle.write(TINY_PNG)
    texture_address = textures.add(image)

    store = MaterialStore(directory, textures=textures)
    look = store.write_look(
        os.path.join(directory, "hero_day.krsz"),
        [
            (
                "skin",
                Material(
                    name="skin",
                    shader="principled",
                    values={"roughness": 0.35},
                    textures={"color": image},
                ),
            ),
            ("eyes", Material(name="eyes", values={"roughness": 0.15})),
        ],
        textures=textures,
    )
    assert [binding.slot for binding in look.bindings] == ["skin", "eyes"]
    # The captured path became an address in the payload, since a store was given.
    skin_payload = store.by_name("skin")
    assert skin_payload.textures["color"] == texture_address

    # A host opening that directory gets the materials back, textures resolved to paths.
    reopened_textures = TextureStore(os.path.join(ROOT, "captured_textures"))
    reopened = MaterialStore(directory, textures=reopened_textures)
    reloaded = Look.load(os.path.join(directory, "hero_day.krsz"))
    bound = [binding.material_hash.hex() for binding in reloaded.bindings]
    assert reopened.missing(bound) == [], reopened.missing(bound)
    skin = resolve_material(reopened, bound[0], "skin")
    assert skin is not None and skin.values["roughness"] == 0.35
    assert skin.textures["color"] == textures.resolve(texture_address), skin.textures


def test_texture_store_reuses_stat_cache_and_rehashes_on_change():
    import kur1ous.store as store_mod

    cache_dir = os.path.join(ROOT, "cached_textures")
    os.makedirs(cache_dir, exist_ok=True)
    source = os.path.join(ROOT, "stat_albedo.png")
    with open(source, "wb") as handle:
        handle.write(TINY_PNG)

    textures = TextureStore(cache_dir)
    addr = textures.add(source)
    stored_path = textures.resolve(addr)
    assert os.path.isfile(os.path.join(cache_dir, ".kur1ous_textures.json"))

    # Reloading with matching (size, mtime_ns) must not call _hash_file.
    orig_hash = store_mod._hash_file
    calls = []

    def counting_hash(path):
        calls.append(path)
        return orig_hash(path)

    store_mod._hash_file = counting_hash
    try:
        reloaded = TextureStore(cache_dir)
        assert reloaded.resolve(addr) == stored_path
        assert calls == [], f"expected stat cache hit without hashing, got {calls}"

        # Modifying the file size/contents forces a re-hash on reload.
        with open(stored_path, "ab") as handle:
            handle.write(b"\x00")
        reloaded_after = TextureStore(cache_dir)
        new_addr = orig_hash(stored_path)
        assert len(calls) == 1
        assert reloaded_after.resolve(new_addr) == stored_path
    finally:
        store_mod._hash_file = orig_hash


def test_colorspaces_and_udim_stores():
    mat = Material(
        name="armor",
        shader="principled",
        values={"metallic": 1.0},
        textures={"color": "armor.<UDIM>.png", "normal": "armor_nrm.<UDIM>.png"},
        colorspaces={"color": "srgb", "normal": "raw"},
    )
    decoded = Material.decode(mat.encode())
    assert decoded == mat
    assert decoded.colorspaces == {"color": "srgb", "normal": "raw"}

    udim_src = os.path.join(ROOT, "udim_src")
    udim_store_dir = os.path.join(ROOT, "udim_store")
    os.makedirs(udim_src, exist_ok=True)
    for tile in ("1001", "1002"):
        with open(os.path.join(udim_src, f"armor.{tile}.png"), "wb") as handle:
            handle.write(TINY_PNG + tile.encode("ascii"))

    pattern = os.path.join(udim_src, "armor.<UDIM>.png")
    textures = TextureStore(udim_store_dir)
    address = textures.add(pattern)
    resolved = textures.resolve(address)
    assert resolved is not None and "<UDIM>" in resolved
    assert os.path.dirname(resolved) == os.path.abspath(udim_store_dir)
    for tile in ("1001", "1002"):
        assert os.path.isfile(resolved.replace("<UDIM>", tile))

    # Deleting source tiles keeps stored UDIM tiles intact and reloadable.
    shutil.rmtree(udim_src)
    reopened = TextureStore(udim_store_dir)
    assert reopened.resolve(address) == resolved
    # Underscore-separated tile names (armor_1001.png) group under the same pattern.
    underscore_dir = os.path.join(ROOT, "udim_underscore")
    os.makedirs(underscore_dir, exist_ok=True)
    for tile in ("1001", "1002"):
        with open(os.path.join(underscore_dir, f"armor_{tile}.png"), "wb") as handle:
            handle.write(TINY_PNG + tile.encode("ascii"))
    underscore_pattern = os.path.join(underscore_dir, "armor_<UDIM>.png")
    expected_underscore = TextureStore().add(underscore_pattern, save=False)
    loaded = TextureStore(underscore_dir)
    resolved_underscore = loaded.resolve(expected_underscore)
    assert resolved_underscore is not None
    assert resolved_underscore.endswith("armor_<UDIM>.png"), resolved_underscore

    if os.name == "nt":
        case_dir = os.path.join(ROOT, "normcase_store")
        os.makedirs(case_dir, exist_ok=True)
        case_store = TextureStore(case_dir)
        assert case_store._inside_directory(os.path.join(case_dir.upper(), "tile.png"))


def test_store_sanitization_keyerror_and_write_look_defaults():
    store_dir = os.path.join(ROOT, "sanitized_store")
    textures_dir = os.path.join(ROOT, "sanitized_textures")
    img = os.path.join(ROOT, "albedo.png")
    with open(img, "wb") as handle:
        handle.write(TINY_PNG)

    tex_store = TextureStore(textures_dir)
    tex_addr = tex_store.add(img)

    # Unsanitized characters (Windows ':' / path traversal) must stay inside store_dir.
    store = MaterialStore(store_dir, textures=tex_store, compress=True)
    evil = Material(
        name="../hero:skin|v1",
        shader="principled",
        values={"roughness": 0.5},
        textures={"color": img, "bump": os.path.join(ROOT, "missing.<UDIM>.png")},
    )
    look_path = os.path.join(store_dir, "look.krsz")
    # write_look uses self.textures when textures= is omitted, leaves missing <UDIM> untouched,
    # and writes a compressed .krsz when compress=True.
    look = store.write_look(look_path, [("skin", evil)])
    assert len(look.bindings) == 1
    stored_files = [f for f in os.listdir(store_dir) if f.endswith(".krsmt")]
    assert len(stored_files) == 1 and ":" not in stored_files[0] and ".." not in stored_files[0]

    reopened = MaterialStore(store_dir, textures=tex_store)
    resolved = reopened[look.bindings[0].material_hash]
    assert resolved.textures["color"] == tex_store.resolve(tex_addr)
    assert resolved.textures["bump"].endswith("missing.<UDIM>.png")
    assert Look.load(look_path) == look

    try:
        _ = reopened["ff" * 32]
    except KeyError:
        pass
    else:
        raise AssertionError("MaterialStore.__getitem__ must raise KeyError on missing address")


if __name__ == "__main__":
    try:
        test_round_trip_and_address_stability()
        test_a_store_writes_reads_and_resolves()
        test_the_store_is_the_resolver_the_integrations_take()
        test_a_look_can_bind_a_real_address()
        test_the_committed_fixture_look_resolves()
        test_textures_travel_as_addresses_and_arrive_as_paths()
        test_a_captured_look_writes_its_materials_beside_it()
        test_texture_store_reuses_stat_cache_and_rehashes_on_change()
        test_colorspaces_and_udim_stores()
        test_store_sanitization_keyerror_and_write_look_defaults()
        print("material store tests: ok")
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
