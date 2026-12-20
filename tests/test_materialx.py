"""MaterialX adapter tests: import, content-addressed textures, unmapped/unsupported reporting,
canonical ``.krsmt`` round trips, and emission from / back into ``.mtlx``.

Run: python tests/test_materialx.py
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import materialx  # noqa: E402
from kur1ous.dcc._plugin import DccPlugin  # noqa: E402
from kur1ous.look import Look, MaterialBinding  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.store import MaterialStore, TextureStore  # noqa: E402

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)


def write_assets(root: str) -> dict:
    assets = {
        "color.png": TINY_PNG,
        "normal.png": TINY_PNG + b"normal",
        "spec.png": TINY_PNG + b"spec",
    }
    paths = {}
    for name, data in assets.items():
        path = os.path.join(root, name)
        with open(path, "wb") as handle:
            handle.write(data)
        paths[name] = (path, hashlib.sha256(data).hexdigest())
    return paths


def open_pbr_document(assets: dict, extra_inputs: str = "") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<materialx version="1.39">
  <image type="filename" name="color_image">
    <input name="file" type="filename" value="{assets['color.png'][0]}"/>
  </image>
  <image type="filename" name="normal_image">
    <input name="file" type="filename" value="{assets['normal.png'][0]}"/>
  </image>
  <image type="filename" name="spec_image">
    <input name="file" type="filename" value="{assets['spec.png'][0]}"/>
  </image>
  <normalmap name="normal_map" type="vector3">
    <input name="in" type="color3" nodename="normal_image"/>
    <input name="space" type="string" value="tangent"/>
  </normalmap>
  <open_pbr_surface type="surfaceshader" name="open_pbr_surface1">
    <input name="base_color" type="color3" nodename="color_image"/>
    <input name="specular_roughness" type="float" nodename="spec_image"/>
    <input name="base_metalness" type="float" value="0.2"/>
    <input name="specular_weight" type="float" value="0.6"/>
    <input name="emission_color" type="color3" value="1.0, 0.25, 0.1"/>
    <input name="emission_luminance" type="float" value="1.0"/>
    <input name="geometry_opacity" type="float" value="0.9"/>
    <input name="geometry_normal" type="vector3" nodename="normal_map"/>
    {extra_inputs}
  </open_pbr_surface>
  <surfacematerial name="skin_mtl" type="material">
    <input name="surfaceshader" type="surfaceshader" nodename="open_pbr_surface1"/>
  </surfacematerial>
</materialx>
"""


def test_open_pbr_surface_imports_with_content_addressed_textures():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        source = os.path.join(root, "skin.mtlx")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(open_pbr_document(assets))
        store = TextureStore(os.path.join(root, "textures"))

        result = materialx.import_mtlx(source, texture_store=store)
        assert len(result.materials) == 1, result.materials
        item = result.materials[0]
        material = item.material
        assert item.name == "skin_mtl", item.name
        assert item.surface == "open_pbr_surface"
        assert material.shader == "openpbr"
        assert material.values == {
            "metallic": 0.2,
            "specular": 0.6,
            "emission": [1.0, 0.25, 0.1],
            "opacity": 0.9,
        }, material.values
        assert item.textures["base_color"] == assets["color.png"][1]
        assert item.textures["specular_roughness"] == assets["spec.png"][1]
        assert item.textures["geometry_normal"] == assets["normal.png"][1]
        assert material.textures == {
            "color": assets["color.png"][1],
            "roughness": assets["spec.png"][1],
            "normal": assets["normal.png"][1],
        }
        for address in material.textures.values():
            resolved = store.resolve(address)
            assert resolved is not None and os.path.isfile(resolved), resolved
        assert item.unmapped == []
        assert item.unknown == []
        assert item.unsupported_nodes == []
        assert item.references["base_color"] == assets["color.png"][0]
        assert item.references["specular_roughness"] == assets["spec.png"][0]
        assert item.references["geometry_normal"] == assets["normal.png"][0]
        assert item.unresolved == []
        assert item.notes == [], item.notes
        # Canonical .krsmt bytes round-trip with a stable address.
        decoded = Material.decode(material.encode())
        assert decoded == material
        assert decoded.address == material.address


def test_standard_surface_maps_to_canonical_and_reports_unsupported():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        document = f"""<?xml version="1.0" encoding="UTF-8"?>
<materialx version="1.39">
  <image type="filename" name="normal_image">
    <input name="file" type="filename" value="{assets['normal.png'][0]}"/>
  </image>
  <standard_surface type="surfaceshader" name="std_surface1">
    <input name="base_color" type="color3" value="0.8, 0.3, 0.2"/>
    <input name="specular_roughness" type="float" value="0.35"/>
    <input name="metalness" type="float" value="0.2"/>
    <input name="specular" type="float" value="0.6"/>
    <input name="emission_color" type="color3" value="1.0, 0.25, 0.1"/>
    <input name="emission" type="float" value="1.0"/>
    <input name="opacity" type="color3" value="0.9, 0.9, 0.9"/>
    <input name="normal" type="vector3" nodename="normal_image"/>
    <input name="coat" type="float" value="0.4"/>
    <input name="specular_rotation" type="float" value="0.2"/>
  </standard_surface>
  <surfacematerial name="standard_mtl" type="material">
    <input name="surfaceshader" type="surfaceshader" nodename="std_surface1"/>
  </surfacematerial>
</materialx>
"""
        store = TextureStore(os.path.join(root, "textures"))
        result = materialx.import_mtlx(document, texture_store=store, base_directory=root)
        item = result.materials[0]
        assert item.surface == "standard_surface"
        assert item.name == "standard_mtl"
        material = item.material
        assert material.shader == "openpbr"
        assert material.values["color"] == [0.8, 0.3, 0.2]
        assert material.values["roughness"] == 0.35
        assert material.values["metallic"] == 0.2
        assert material.values["specular"] == 0.6
        assert material.values["emission"] == [1.0, 0.25, 0.1]
        assert material.values["opacity"] == 0.9
        assert material.textures == {"normal": assets["normal.png"][1]}
        assert "coat_weight" in item.unmapped, item.unmapped
        assert "specular_rotation" in item.unknown, item.unknown
        assert any("coat_weight" in note for note in item.notes), item.notes
        assert any("specular_rotation" in note for note in item.notes), item.notes


def test_unsupported_node_and_unresolved_texture_are_explicit():
    with tempfile.TemporaryDirectory() as root:
        document = """<?xml version="1.0" encoding="UTF-8"?>
<materialx version="1.39">
  <image type="filename" name="missing_image">
    <input name="file" type="filename" value="missing.png"/>
  </image>
  <mix name="roughness_mix" type="float">
    <input name="fg" type="float" value="0.5"/>
    <input name="bg" type="float" value="0.2"/>
  </mix>
  <open_pbr_surface type="surfaceshader" name="surface1">
    <input name="base_color" type="color3" nodename="missing_image"/>
    <input name="specular_roughness" type="float" nodename="roughness_mix"/>
    <input name="base_metalness" type="float" value="0.2"/>
  </open_pbr_surface>
</materialx>
"""
        store = TextureStore(os.path.join(root, "textures"))
        result = materialx.import_mtlx(document, texture_store=store, base_directory=root)
        item = result.materials[0]
        assert item.unresolved == ["base_color"], item.unresolved
        assert item.material.textures["color"] == "missing.png"
        assert "roughness" not in item.material.values
        assert item.material.values["metallic"] == 0.2
        assert any("mix" in name and "roughness_mix" in name for name in item.unsupported_nodes), item.unsupported_nodes
        assert any("missing.png" in note for note in item.notes), item.notes
        assert any("roughness_mix" in note for note in item.notes), item.notes


def test_open_pbr_and_standard_export_round_trip_through_mtlx_and_krsmt():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        source = os.path.join(root, "skin.mtlx")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(open_pbr_document(assets))
        store = TextureStore(os.path.join(root, "textures"))
        material = materialx.import_mtlx(source, texture_store=store).material

        open_export = materialx.export_mtlx(material, texture_store=store)
        assert open_export.surface == "open_pbr_surface"
        assert open_export.unresolved == []
        assert open_export.unmapped == []
        assert "open_pbr_surface" in open_export.text
        assert open_export.text.startswith("<?xml")
        # Deterministic: exporting the same material twice gives identical bytes.
        assert materialx.export_mtlx(material, texture_store=store).text == open_export.text

        back = materialx.import_mtlx(open_export.text, texture_store=store, base_directory=root)
        assert len(back.materials) == 1
        assert back.materials[0].material == material
        assert back.materials[0].material.name == material.name == "skin_mtl"
        assert back.materials[0].unresolved == []
        assert back.materials[0].unsupported_nodes == []

        standard_export = materialx.export_mtlx(
            material, surface="standard_surface", texture_store=store
        )
        assert standard_export.surface == "standard_surface"
        assert standard_export.unresolved == []
        assert "standard_surface" in standard_export.text
        standard_back = materialx.import_mtlx(
            standard_export.text, texture_store=store, base_directory=root
        )
        assert standard_back.materials[0].material == material, standard_back.materials[0].material.values
        assert standard_back.materials[0].unmapped == []


def test_export_reports_unresolved_texture_and_unmapped_channels():
    material = Material(
        name="broken",
        shader="openpbr",
        values={"roughness": 0.3, "bump": 0.5},
        textures={"color": "aa" * 32},
    )
    export = materialx.export_mtlx(material, texture_store=TextureStore())
    assert export.unresolved == ["base_color"], export.unresolved
    assert export.unmapped == ["bump"], export.unmapped
    assert any("bump" in note for note in export.notes), export.notes
    assert any("aa" * 32 in note for note in export.notes), export.notes
    assert "aa" * 32 in export.text


def test_in_memory_graph_and_missing_shader():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        store = TextureStore(os.path.join(root, "textures"))
        root_element = ET.fromstring(open_pbr_document(assets))
        result = materialx.import_mtlx(root_element, texture_store=store)
        assert result.source == "<element>"
        assert len(result.materials) == 1
        assert result.materials[0].material.name == "skin_mtl"

        empty = materialx.import_mtlx(
            '<materialx version="1.39"><mix name="only_a_mix"/></materialx>'
        )
        assert empty.materials == []
        assert any("open_pbr_surface" in note for note in empty.notes), empty.notes


def test_multiple_shaders_and_name_override():
    document = """<materialx version="1.39">
      <open_pbr_surface type="surfaceshader" name="one"><input name="base_color" type="color3" value="0.5, 0.5, 0.5"/></open_pbr_surface>
      <open_pbr_surface type="surfaceshader" name="two"><input name="base_color" type="color3" value="0.2, 0.2, 0.2"/></open_pbr_surface>
    </materialx>"""
    result = materialx.import_mtlx(document)
    assert [item.name for item in result.materials] == ["one", "two"]
    named = materialx.import_mtlx(
        '<materialx version="1.39"><open_pbr_surface type="surfaceshader" name="one"><input name="base_metalness" type="float" value="0.4"/></open_pbr_surface></materialx>',
        name="renamed",
    )
    assert named.material.name == "renamed"
    try:
        materialx.import_mtlx(document, name="renamed")
    except ValueError:
        pass
    else:
        raise AssertionError("name override was accepted for a multi-shader document")




class FakeHost(DccPlugin):
    """A DCC-free host for the plugin-level .mtlx import/export flows."""

    name = "fake"
    up_axis = "Y"

    def __init__(self, materials=None):
        self._materials = list(materials or [])
        self.definitions = {}

    def metres_per_unit(self):
        return 1.0

    def selection(self):
        return []

    def iter_meshes(self, selection=None):
        return []

    def mesh_name(self, mesh):
        return "hero"

    def node_name(self, mesh):
        return "hero"

    def parent_name(self, mesh):
        return None

    def extract_geometry(self, mesh):
        raise NotImplementedError

    def world_matrix(self, mesh):
        raise NotImplementedError

    def material_slots(self, mesh):
        return [], None

    def create_model_mesh(self, *args, **kwargs):
        raise NotImplementedError

    def create_empty(self, name):
        return name

    def set_parent(self, child, parent):
        return child

    def set_local_transform(self, node, matrix, parent=None):
        pass

    def look_material(self, slot, definition, **options):
        self.definitions[slot] = definition
        return (slot, definition), []

    def read_materials(self, selection=None, notes=None):
        return list(self._materials)


def test_plugin_import_mtlx_resolves_host_texture_paths_and_reports_notes():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        source = os.path.join(root, "skin.mtlx")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(
                open_pbr_document(
                    assets, '<input name="coat_weight" type="float" value="0.4"/>'
                )
            )
        host = FakeHost()
        notes = []
        textures = os.path.join(root, "textures")
        created = host.import_mtlx(source, texture_directory=textures, notes=notes)
        assert list(created) == ["skin_mtl"], created
        definition = host.definitions["skin_mtl"]
        assert definition.shader == "openpbr"
        assert definition.values["metallic"] == 0.2
        assert definition.values["opacity"] == 0.9
        host_texture = definition.textures["color"]
        assert os.path.isfile(definition.textures["roughness"]), definition.textures["roughness"]
        assert os.path.isfile(host_texture), host_texture
        assert os.path.dirname(os.path.abspath(host_texture)) == os.path.abspath(textures)
        assert hashlib.sha256(open(host_texture, "rb").read()).hexdigest() == assets["color.png"][1]
        assert any("coat_weight" in note for _slot, note in notes), notes
        # Without a texture store the original reference is resolved beside the .mtlx file.
        plain = FakeHost()
        created_plain = plain.import_mtlx(source)
        assert list(created_plain) == ["skin_mtl"]
        assert plain.definitions["skin_mtl"].textures["color"] == assets["color.png"][0]


def test_plugin_export_mtlx_writes_documents_and_forwards_notes():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        material = Material(
            name="skin",
            shader="openpbr",
            values={"roughness": 0.35, "bump": 0.5},
            textures={"color": assets["color.png"][0]},
        )
        host = FakeHost([("skin", material)])
        notes = []
        outdir = os.path.join(root, "mtlx")
        exports = host.export_mtlx(outdir, notes=notes)
        assert len(exports) == 1
        export = exports[0]
        assert export.name == "skin"
        assert export.path is not None and os.path.isfile(export.path)
        assert os.path.basename(export.path) == "skin.mtlx"
        assert "open_pbr_surface" in export.text
        assert any("bump" in note for _slot, note in notes), notes
        with open(export.path, encoding="utf-8") as handle:
            assert handle.read() == export.text


def test_look_emission_writes_one_document_per_slot():
    with tempfile.TemporaryDirectory() as root:
        assets = write_assets(root)
        source = os.path.join(root, "skin.mtlx")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(open_pbr_document(assets))
        texture_store = TextureStore(os.path.join(root, "textures"))
        material = materialx.import_mtlx(source, texture_store=texture_store).material

        materials = MaterialStore(
            os.path.join(root, "materials"), textures=texture_store
        )
        address = materials.add(material)
        look = Look(
            "soldier",
            bindings=[
                MaterialBinding(slot="skin", material_hash=bytes.fromhex(address)),
            ],
        )

        result = materialx.export_look_mtlx(look, materials, texture_store=texture_store)
        assert result.name == "soldier"
        assert result.missing == []
        assert len(result.exports) == 1
        export = result.exports[0]
        assert export.name == "skin"
        assert "open_pbr_surface" in export.text
        back = materialx.import_mtlx(
            export.text, texture_store=texture_store, base_directory=root
        ).materials[0].material
        assert back.name == "skin"
        assert back.values == material.values
        assert back.textures == material.textures

        output = os.path.join(root, "mtlx_out")
        written = materialx.write_look_mtlx(
            look, materials, output, texture_store=texture_store
        )
        path = written.exports[0].path
        assert path is not None and os.path.isfile(path)
        assert os.path.basename(path) == "skin.mtlx"
        with open(path, encoding="utf-8") as handle:
            assert handle.read() == export.text

        missing = materialx.export_look_mtlx(look, {})
        assert missing.exports == []
        assert missing.missing == ["skin"]
        assert any("skin" in note for note in missing.notes), missing.notes


if __name__ == "__main__":
    test_open_pbr_surface_imports_with_content_addressed_textures()
    test_standard_surface_maps_to_canonical_and_reports_unsupported()
    test_unsupported_node_and_unresolved_texture_are_explicit()
    test_open_pbr_and_standard_export_round_trip_through_mtlx_and_krsmt()
    test_export_reports_unresolved_texture_and_unmapped_channels()
    test_in_memory_graph_and_missing_shader()
    test_multiple_shaders_and_name_override()
    test_plugin_import_mtlx_resolves_host_texture_paths_and_reports_notes()
    test_plugin_export_mtlx_writes_documents_and_forwards_notes()
    test_look_emission_writes_one_document_per_slot()
    print("materialx adapter tests: ok")
