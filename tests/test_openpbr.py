"""OpenPBR look profile tests: the canonical mapping, unmapped reporting, and the look workflow.

Run: python tests/test_openpbr.py

No DCC is imported. The host side is a fake plugin: capturing a material, exporting the look
(textures resolved to content addresses), and resolving the payload back into a MaterialDef the
DCC integrations apply.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import openpbr  # noqa: E402
from kur1ous.dcc._look import CANONICAL_CHANNELS, MaterialDef, resolve_material  # noqa: E402
from kur1ous.dcc._plugin import DccPlugin  # noqa: E402
from kur1ous.look import Look  # noqa: E402
from kur1ous.material import Material  # noqa: E402

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)


def inputs():
    return {
        "base_color": (0.8, 0.3, 0.2),
        "specular_roughness": 0.35,
        "base_metalness": 0.2,
        "specular_weight": 0.6,
        "geometry_opacity": 0.9,
        "emission_color": (1.0, 0.25, 0.1),
        "emission_luminance": 1.0,
        "coat_weight": 0.4,
        "transmission_weight": 0.0,
        "specular_ior": 1.5,
        "unknown_knob": 7,
    }


def test_mapping_is_the_canonical_channel_set():
    assert tuple(CANONICAL_CHANNELS) == openpbr.CANONICAL_CHANNELS
    assert set(openpbr.CANONICAL_TO_OPENPBR) <= set(CANONICAL_CHANNELS)
    assert openpbr.CANONICAL_UNMAPPED == ("bump", "displacement")
    assert all(
        input_name in openpbr.OPENPBR_INPUTS
        for input_name in openpbr.CANONICAL_TO_OPENPBR.values()
    )
    assert set(openpbr.OPENPBR_TO_CANONICAL) == set(openpbr.CANONICAL_TO_OPENPBR.values())
    assert "coat_weight" in openpbr.UNMAPPED_OPENPBR_INPUTS
    assert "emission_color" not in openpbr.UNMAPPED_OPENPBR_INPUTS


def test_capture_maps_supported_inputs_and_reports_unmapped():
    capture = openpbr.from_openpbr(inputs(), {"base_color": "skin.png"}, name="skin")
    material = capture.material
    assert material.name == "skin"
    assert material.shader == "openpbr"
    # A texture wins over the base colour value, as it does in every host.
    assert material.textures == {"color": "skin.png"}
    assert material.values == {
        "roughness": 0.35,
        "metallic": 0.2,
        "specular": 0.6,
        "opacity": 0.9,
        "emission": [1.0, 0.25, 0.1],
    }
    # Present but untouched values (transmission_weight 0, specular_ior 1.5) are not reported;
    # the changed/unknown ones are.
    assert capture.unmapped == ["coat_weight", "unknown_knob"], capture.unmapped
    assert capture.unknown == ["unknown_knob"]
    assert any("coat_weight" in note for note in capture.notes), capture.notes
    assert any("unknown_knob" in note for note in capture.notes), capture.notes


def test_emission_follows_luminance():
    off = openpbr.from_openpbr({"emission_color": [1.0, 0.0, 0.0], "emission_luminance": 0.0})
    assert "emission" not in off.material.values
    assert off.unmapped == []

    neutral = openpbr.from_openpbr(
        {"emission_color": [1.0, 0.0, 0.0], "emission_luminance": 1.0}
    )
    assert neutral.material.values["emission"] == [1.0, 0.0, 0.0]
    assert neutral.unmapped == []

    factor = openpbr.from_openpbr(
        {"emission_color": [1.0, 0.0, 0.0], "emission_luminance": 2.5}
    )
    assert factor.material.values["emission"] == [1.0, 0.0, 0.0]
    assert "emission_luminance" in factor.unmapped
    assert any("emission_luminance" in note for note in factor.notes), factor.notes


def test_material_to_openpbr_and_document_round_trip():
    material = Material(
        name="skin",
        shader="openpbr",
        values={
            "color": [0.8, 0.3, 0.2],
            "roughness": 0.35,
            "metallic": 0.2,
            "specular": 0.6,
            "emission": [0.5, 0.2, 0.1],
            "bump": 0.4,
        },
        textures={"normal": "skin_normal.png", "displacement": "displacement.exr"},
        colorspaces={"normal": "raw", "displacement": "raw"},
    )
    surface = openpbr.to_openpbr(material)
    assert surface.inputs == {
        "base_color": [0.8, 0.3, 0.2],
        "specular_roughness": 0.35,
        "base_metalness": 0.2,
        "specular_weight": 0.6,
        "emission_color": [0.5, 0.2, 0.1],
        "emission_luminance": 1.0,
    }, surface.inputs
    assert surface.textures == {"geometry_normal": "skin_normal.png"}
    assert surface.unmapped == ["bump", "displacement"], surface.unmapped
    assert any("bump" in note for note in surface.notes), surface.notes

    document = openpbr.document(material)
    back = openpbr.from_document(json.dumps(document))
    assert back.material.shader == "openpbr"
    assert back.material.name == "skin"
    assert back.material.values == {
        "color": [0.8, 0.3, 0.2],
        "roughness": 0.35,
        "metallic": 0.2,
        "specular": 0.6,
        "emission": [0.5, 0.2, 0.1],
    }
    assert back.material.textures == {"normal": "skin_normal.png"}
    assert back.material.colorspaces == {"normal": "raw"}
    assert back.unmapped == []


class FakeHost(DccPlugin):
    """A DCC-free host: captures one OpenPBR material, and reports its unmapped inputs."""

    name = "fake"
    up_axis = "Y"

    def __init__(self, material, report):
        self._material = material
        self._report = list(report)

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
        self._applied = (slot, definition)
        return "material", []

    def read_materials(self, selection=None, notes=None):
        if notes is not None:
            notes.extend(("skin", note) for note in self._report)
        return [("skin", self._material)]


def test_the_look_workflow_resolves_textures_by_address():
    with tempfile.TemporaryDirectory() as root:
        image = os.path.join(root, "skin_albedo.png")
        with open(image, "wb") as handle:
            handle.write(TINY_PNG)

        capture = openpbr.from_openpbr(
            {
                "base_color": [0.8, 0.3, 0.2],
                "specular_roughness": 0.35,
                "base_metalness": 0.2,
                "specular_weight": 0.6,
                "geometry_opacity": 0.9,
                "coat_weight": 0.4,
            },
            {"base_color": image},
            name="skin",
        )
        assert "coat_weight" in capture.unmapped
        host = FakeHost(capture.material, capture.notes)

        look_path = os.path.join(root, "openpbr.krsz")
        notes = []
        store = host.export_look(
            look_path,
            texture_directory=os.path.join(root, "textures"),
            notes=notes,
        )
        assert any("coat_weight" in note for _slot, note in notes), notes

        look = Look.load(look_path)
        assert len(look.bindings) == 1
        address = look.bindings[0].material_hash.hex()

        # The payload keeps the content address; resolving turns it back into a path the host can set.
        raw = store.raw(address)
        assert raw is not None
        assert raw.shader == "openpbr"
        assert raw.textures["color"] == hashlib.sha256(TINY_PNG).hexdigest()
        resolved = store.resolve(address)
        assert resolved is not None
        assert resolved.textures["color"] != image
        assert os.path.isfile(resolved.textures["color"])
        assert os.path.basename(resolved.textures["color"]).startswith("skin_albedo_")
        assert resolved.values == {
            "roughness": 0.35,
            "metallic": 0.2,
            "specular": 0.6,
            "opacity": 0.9,
        }

        # The DCC seam: a store is a resolver, and it hands the host a MaterialDef with the hint.
        definition = resolve_material(store, address, "skin")
        assert isinstance(definition, MaterialDef)
        assert definition.shader == "openpbr"
        assert definition.values == resolved.values
        assert definition.textures == resolved.textures

        # Reopening the store from disk finds the same payload and texture.
        from kur1ous.store import MaterialStore, TextureStore

        reopened = MaterialStore(
            store.directory,
            textures=TextureStore(os.path.join(root, "textures")),
        )
        assert reopened.resolve(address) == resolved


if __name__ == "__main__":
    test_mapping_is_the_canonical_channel_set()
    test_capture_maps_supported_inputs_and_reports_unmapped()
    test_emission_follows_luminance()
    test_material_to_openpbr_and_document_round_trip()
    test_the_look_workflow_resolves_textures_by_address()
    print("openpbr profile tests: ok")
