"""DCC-free tests for optional ``kur1ous-optics`` integration and per-host layer fallbacks.

Runs with zero cryptographic dependencies: real ``kur1ous_optics`` is never required.
Tests wire-format ``0x10`` ``KRSE`` inspection, missing-package and missing-grant fallbacks,
security fail-closed errors, ``MaterialStore`` / ``Combo`` / ``ReferenceSet`` integration,
and native fallback hooks for Blender, Houdini, and (when present locally) Maya, 3ds Max,
and Nuke.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import struct
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PYTHON = os.path.join(_ROOT, "python")
if _PYTHON in sys.path:
    sys.path.remove(_PYTHON)
sys.path.insert(0, _PYTHON)

import kur1ous  # noqa: E402
from kur1ous import optics  # noqa: E402
from kur1ous.camera import Camera, CameraRig  # noqa: E402
from kur1ous.combo import Combo  # noqa: E402
from kur1ous.dcc import plugin_actions  # noqa: E402
from kur1ous.layout import IDENTITY, Layout, LayoutNode  # noqa: E402
from kur1ous.light import Light, LightRig  # noqa: E402
from kur1ous.look import Look, MaterialBinding  # noqa: E402
from kur1ous.material import Material  # noqa: E402
from kur1ous.model import Model  # noqa: E402
from kur1ous.reference import Reference, ReferenceSet  # noqa: E402
from kur1ous.rig import Joint, Rig  # noqa: E402
from kur1ous.store import MaterialStore  # noqa: E402

_VALID_TX = "ab" * 32


def _has_host(name: str) -> bool:
    return importlib.util.find_spec(f"kur1ous.dcc.{name}") is not None


def _make_krse_payload(
    *,
    workspace_id: str = "show-test",
    layer: str = "geometry",
    inner_kind: int = 0x02,
    inner_version: int = 1,
    plaintext: bytes = b"{}",
    roles: tuple[str, ...] = ("modeler", "supervisor"),
    addressing: int = 0,
    tamper_tag: bool = False,
) -> bytes:
    header = {
        "workspace_id": workspace_id,
        "layer": layer,
        "inner_kind": inner_kind,
        "inner_version": inner_version,
        "plaintext_address": hashlib.sha256(plaintext).hexdigest() if addressing == 0 else None,
        "plaintext_size": len(plaintext),
        "slots": [
            {
                "role": role,
                "transcript_hash": _VALID_TX,
                "wrap_nonce": "00" * 12,
                "wrapped_dek": "11" * 48,
            }
            for role in roles
        ],
    }
    header_json = json.dumps(header, separators=(",", ":")).encode("utf-8")
    prefix = struct.pack("<4sHBBI", b"KRSE", 1, 1, addressing, len(header_json))
    nonce = b"\x02" * 12
    # Fake XOR mask so our mock kur1ous_optics module can round-trip without crypto deps.
    mask = b"\x5a"
    cipher = bytes(b ^ mask[0] for b in plaintext)
    tag = hashlib.sha256(prefix + header_json + nonce + cipher).digest()[:16]
    if tamper_tag:
        tag = bytes([tag[0] ^ 0xFF]) + tag[1:]
    return prefix + header_json + nonce + cipher + tag


def _seal_with_fake_optics(
    container_bytes: bytes,
    *,
    workspace_id: str = "show-test",
    roles_by_layer: dict[str, tuple[str, ...]] | None = None,
    layer_override: str | None = None,
    addressing: int = 0,
    tamper_tag: bool = False,
) -> bytes:
    records = optics.read_container_records(container_bytes, verify_hashes=True)
    out = []
    for rec in records:
        kind = rec["kind_code"]
        if kind in optics.MANIFEST_KINDS and layer_override is None:
            out.append((kind, rec["version"], rec["payload"]))
            continue
        layer = layer_override or optics.KIND_TO_LAYER.get(kind)
        if layer is None:
            out.append((kind, rec["version"], rec["payload"]))
            continue
        roles = (roles_by_layer or {}).get(layer, ("modeler", "supervisor"))
        env = _make_krse_payload(
            workspace_id=workspace_id,
            layer=layer,
            inner_kind=kind,
            inner_version=rec["version"],
            plaintext=rec["payload"],
            roles=roles,
            addressing=addressing,
            tamper_tag=tamper_tag,
        )
        out.append((optics.RECORD_KIND_SEALED, 1, env))
    return optics.build_container_records(out)


class _FakeGrant:
    def __init__(self, role: str, layers: tuple[str, ...], workspace_id: str = "show-test"):
        self.role = role
        self.layers = layers
        self.principal = "alice"
        self.workspace_id = workspace_id
        self.has_chain_key = role == "supervisor"


def _build_fake_optics_module():
    mod = types.ModuleType("kur1ous_optics")
    mod.RECORD_KIND_SEALED = 0x10

    class _FakeViewTranscript:
        def __init__(self, entries):
            self.entries = list(entries)

        def digest_hex(self):
            return _VALID_TX

    def _seal_container(
        container_bytes,
        keystore,
        master_passphrase,
        roles,
        role_transcripts,
        *,
        addressing="plaintext",
        layer_override=None,
        seal_manifests=False,
    ):
        del keystore, master_passphrase, role_transcripts, seal_manifests
        addr_byte = 1 if addressing in ("ciphertext", "ciphertext_hash") else 0
        roles_by_layer = {layer: tuple(roles) for layer in set(optics.KIND_TO_LAYER.values())}
        return _seal_with_fake_optics(
            container_bytes,
            roles_by_layer=roles_by_layer,
            layer_override=layer_override,
            addressing=addr_byte,
        )

    def _open_container_partial(container_bytes, grant, transcript_hex):
        if transcript_hex != _VALID_TX:
            raise ValueError("view transcript mismatch")
        records = optics.read_container_records(container_bytes, verify_hashes=True)
        out = []
        opened = 0
        locked = []
        for rec in records:
            if rec["kind_code"] != 0x10:
                out.append((rec["kind_code"], rec["version"], rec["payload"]))
                continue
            env = optics.inspect_envelope(rec["payload"])
            header_end = 12 + struct.unpack_from("<I", rec["payload"], 8)[0]
            nonce = rec["payload"][header_end : header_end + 12]
            body = rec["payload"][header_end + 12 :]
            cipher, tag = body[:-16], body[-16:]
            expected_tag = hashlib.sha256(rec["payload"][:header_end] + nonce + cipher).digest()[:16]
            if tag != expected_tag:
                raise ValueError("AEAD authentication tag mismatch")
            if grant.role not in env.roles or env.layer not in grant.layers:
                locked.append(
                    {
                        "index": rec["index"],
                        "layer": env.layer,
                        "inner_kind": env.inner_kind,
                        "roles": list(env.roles),
                        "reason": f"role '{grant.role}' not authorized for '{env.layer}'",
                    }
                )
                out.append((rec["kind_code"], rec["version"], rec["payload"]))
                continue
            plaintext = bytes(b ^ 0x5A for b in cipher)
            if len(plaintext) != env.plaintext_size:
                raise ValueError("plaintext size mismatch")
            opened += 1
            out.append((env.inner_kind, env.inner_version, plaintext))
        return optics.build_container_records(out), opened, json.dumps(locked)

    def _open_container_partial_py(container_bytes, grant, transcript_hex):
        data, count, locked_json = _open_container_partial(container_bytes, grant, transcript_hex)
        return data, count, json.loads(locked_json)

    mod.ViewTranscript = _FakeViewTranscript
    mod.seal_container = _seal_container
    mod.open_container_partial = _open_container_partial_py
    return mod


@contextmanager
def _with_sys_module(name: str, module):
    sentinel = object()
    previous = sys.modules.get(name, sentinel)
    sys.modules[name] = module
    try:
        yield module
    finally:
        if previous is sentinel:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous


def _simple_geometry_blob() -> bytes:
    native = kur1ous._ensure_native()
    from array import array

    verts = array("f", [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0])
    offsets = array("i", [0, 3])
    indices = array("i", [0, 1, 2])
    identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    encoded, _digest = native.encode_geometry(verts, identity, offsets, indices, "binary", None)
    return bytes(encoded)


def _sample_combo_parts():
    geo = _simple_geometry_blob()
    mat = Material(
        name="paint",
        shader="open_pbr_surface",
        values={"color": (0.8, 0.2, 0.1), "roughness": 0.4, "metallic": 0.0},
    )
    model = Model(
        name="cube",
        material_slots=["paint"],
        geometry_hash=hashlib.sha256(geo).digest(),
        geometry_size=len(geo),
    )
    look = Look(
        name="day",
        bindings=[MaterialBinding(slot="paint", material_hash=bytes.fromhex(mat.address))],
    )
    light_rig = LightRig(
        name="sun_rig",
        lights=[Light(name="key", kind="directional", intensity=2.0)],
    )
    return model, look, light_rig, geo, [mat]


def test_envelope_inspection_and_malformed_errors() -> None:
    payload = _make_krse_payload(
        workspace_id="proj-x",
        layer="look",
        inner_kind=0x03,
        inner_version=2,
        plaintext=b'{"name":"day"}',
        roles=("look-dev", "supervisor"),
    )
    info = optics.inspect_envelope(payload)
    assert info.workspace_id == "proj-x"
    assert info.layer == "look"
    assert info.inner_kind == 0x03
    assert info.inner_version == 2
    assert info.addressing_mode == "plaintext_hash"
    assert info.roles == ("look-dev", "supervisor")
    assert info.plaintext_size == len(b'{"name":"day"}')

    container = optics.build_container_records([(0x10, 1, payload)])
    assert optics.is_sealed(container)
    layers = optics.sealed_layers(container)
    assert len(layers) == 1 and layers[0].layer == "look"

    # Malformed envelopes must always raise OpticsSecurityError.
    for bad in (b"", b"NOPE" + b"\x00" * 40, b"KRSE" + struct.pack("<HBBI", 9, 1, 0, 0)):
        try:
            optics.inspect_envelope(bad)
        except optics.OpticsSecurityError:
            pass
        else:
            raise AssertionError(f"expected OpticsSecurityError for {bad!r}")


def test_unavailable_policies() -> None:
    raw = _seal_with_fake_optics(Model(name="hero").encode())
    assert optics.is_sealed(raw)

    with _with_sys_module("kur1ous_optics", None):
        assert not optics.is_available()
        fallback = optics.OpticsContext.disabled(policy="fallback").open_bytes(raw)
        assert fallback.was_sealed and fallback.all_locked
        assert fallback.locked_layers == ("geometry",)

        skipped = optics.OpticsContext.disabled(policy="skip").open_bytes(raw)
        assert skipped.has_locked and skipped.locked_layers == ("geometry",)

        try:
            optics.OpticsContext.disabled(policy="strict").open_bytes(raw)
        except optics.OpticsUnavailableError as exc:
            assert exc.locked and exc.locked[0].layer == "geometry"
        else:
            raise AssertionError("strict policy must raise OpticsUnavailableError")


def test_fail_closed_security_errors() -> None:
    tampered = _seal_with_fake_optics(Model(name="hero").encode(), tamper_tag=True)
    fake_mod = _build_fake_optics_module()
    with _with_sys_module("kur1ous_optics", fake_mod):
        ctx = optics.OpticsContext(
            grant=_FakeGrant("modeler", ("geometry",)),
            transcript=_VALID_TX,
            policy="fallback",
        )
        # Tampered AEAD tag MUST fail closed even in fallback mode.
        try:
            ctx.open_bytes(tampered)
        except optics.OpticsSecurityError:
            pass
        else:
            raise AssertionError("tampered envelope must fail closed with OpticsSecurityError")

        # Wrong view transcript MUST fail closed even in fallback mode.
        valid_sealed = _seal_with_fake_optics(Model(name="hero").encode())
        bad_tx_ctx = optics.OpticsContext(
            grant=_FakeGrant("modeler", ("geometry",)),
            transcript="cd" * 32,
            policy="fallback",
        )
        try:
            bad_tx_ctx.open_bytes(valid_sealed)
        except optics.OpticsSecurityError:
            pass
        else:
            raise AssertionError("wrong transcript must fail closed with OpticsSecurityError")


def test_store_combo_and_reference_integration() -> None:
    fake_mod = _build_fake_optics_module()
    model, look, light_rig, geo, mats = _sample_combo_parts()
    combo_bytes = Combo.bundle("hero", model, look, light_rig, geo, mats)

    # Seal geometry for modeler+supervisor, look/materials/light for look-dev/lighter only.
    sealed_combo = _seal_with_fake_optics(
        combo_bytes,
        roles_by_layer={
            "geometry": ("modeler", "supervisor"),
            "look": ("look-dev", "supervisor"),
            "materials": ("look-dev", "supervisor"),
            "light": ("lighter", "supervisor"),
        },
    )

    with _with_sys_module("kur1ous_optics", fake_mod):
        modeler_ctx = optics.OpticsContext(
            grant=_FakeGrant("modeler", ("geometry",)),
            transcript=_VALID_TX,
            policy="fallback",
        )
        combo, got_model, got_look, got_light, got_geo, got_mats, _tex, locked = (
            Combo.unpack_with_optics(sealed_combo, optics=modeler_ctx)
        )
        assert combo is not None and combo.name == "hero"
        assert got_model is not None and got_model.name == "cube"
        assert got_geo == geo
        assert got_look is None and got_light is None and got_mats == []
        assert {item.layer for item in locked} == {"look", "materials", "light"}

        # MaterialStore loads sealed .krsmt and falls back cleanly when unauthorized.
        with tempfile.TemporaryDirectory() as tmpdir:
            mat_path = os.path.join(tmpdir, "paint.krsmt")
            sealed_mat = _seal_with_fake_optics(
                mats[0].encode(), roles_by_layer={"materials": ("look-dev",)}
            )
            Path(mat_path).write_bytes(sealed_mat)

            store = MaterialStore(tmpdir, optics=modeler_ctx)
            assert len(store) == 0
            assert mats[0].address in store.locked_materials
            fallback_mat = store.resolve(mats[0].address)
            assert fallback_mat is not None and fallback_mat.name.startswith("kur1ous_locked_")

            lookdev_ctx = optics.OpticsContext(
                grant=_FakeGrant("look-dev", ("materials",)),
                transcript=_VALID_TX,
                policy="fallback",
            )
            store_ok = MaterialStore(tmpdir, optics=lookdev_ctx)
            assert len(store_ok) == 1
            assert store_ok.resolve(mats[0].address).name == "paint"

            # ReferenceSet reports locked status with inner extension & loads with grant.
            ref_path = os.path.join(tmpdir, "scene.krsref")
            ref_set = ReferenceSet(
                name="scene",
                references=[Reference.from_file("paint", mat_path, recorded="paint.krsmt")],
            )
            ref_set.save(ref_path)
            res = ref_set.resolve(tmpdir)[0]
            assert res.status == "locked"
            assert res.kind == "sealed:.krsmt"

            try:
                res.load(optics=modeler_ctx)
            except optics.OpticsLockedError:
                pass
            else:
                raise AssertionError("load_member must raise OpticsLockedError when unauthorized")
            loaded = res.load(optics=lookdev_ctx)
            assert isinstance(loaded, Material) and loaded.name == "paint"


def test_blender_optics_fallbacks_and_ui() -> None:
    from kur1ous.dcc import blender as blender_dcc

    created_objs = []
    created_mats = []

    class _FakeProps(dict):
        def __init__(self, name):
            super().__init__()
            self.name = name
            self.empty_display_type = "PLAIN_AXES"
            self.parent = None
            self.matrix_parent_inverse = None
            self.location = None
            self.rotation_mode = None
            self.rotation_quaternion = None
            self.scale = None
            self.matrix_basis = None
            self.data = None
            self.material_slots = []

    class _FakeMat(dict):
        def __init__(self, name):
            super().__init__()
            self.name = name
            self.use_nodes = True
            self.node_tree = types.SimpleNamespace(
                nodes=[types.SimpleNamespace(type="BSDF_PRINCIPLED", inputs={})]
            )

    class _FakeCollection:
        def __init__(self):
            self.objects = types.SimpleNamespace(link=lambda obj: created_objs.append(obj))

    def _new_obj(name, data=None):
        obj = _FakeProps(name)
        obj.data = data
        return obj

    def _new_mat(name):
        mat = _FakeMat(name)
        created_mats.append(mat)
        return mat

    fake_bpy = types.ModuleType("bpy")
    fake_bpy.data = types.SimpleNamespace(
        objects=types.SimpleNamespace(new=_new_obj),
        cameras=types.SimpleNamespace(
            new=lambda name: types.SimpleNamespace(
                name=name, lens=35.0, sensor_width=36.0, clip_start=0.1, clip_end=100.0, type="PERSP"
            )
        ),
        lights=types.SimpleNamespace(
            new=lambda name, type="POINT": types.SimpleNamespace(
                name=name, type=type, energy=1.0, color=(1.0, 1.0, 1.0)
            )
        ),
        materials=types.SimpleNamespace(get=lambda _n: None, new=_new_mat),
    )
    fake_bpy.context = types.SimpleNamespace(
        scene=types.SimpleNamespace(
            collection=_FakeCollection(),
            unit_settings=types.SimpleNamespace(scale_length=1.0),
        ),
        collection=_FakeCollection(),
        view_layer=types.SimpleNamespace(update=lambda: None),
        selected_objects=[],
        active_object=None,
    )

    class _FakeMatrix:
        def __init__(self, rows):
            self.rows = rows

        @staticmethod
        def Identity(_n):
            return _FakeMatrix([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])

        def decompose(self):
            return (0, 0, 0), (1, 0, 0, 0), (1, 1, 1)

    fake_mathutils = types.ModuleType("mathutils")
    fake_mathutils.Matrix = _FakeMatrix

    fake_mod = _build_fake_optics_module()
    with (
        _with_sys_module("bpy", fake_bpy),
        _with_sys_module("mathutils", fake_mathutils),
        _with_sys_module("kur1ous_optics", fake_mod),
        tempfile.TemporaryDirectory() as tmpdir,
    ):
        no_grant = optics.OpticsContext.disabled(policy="fallback")

        # Locked model -> CUBE empty tagged with custom props.
        krsm_path = os.path.join(tmpdir, "hero.krsm")
        Path(krsm_path).write_bytes(_seal_with_fake_optics(Model(name="hero").encode()))
        node = blender_dcc.import_model(krsm_path, optics=no_grant)
        assert node.empty_display_type == "CUBE"
        assert node["kur1ous_locked"] is True
        assert node["kur1ous_layer"] == "geometry"

        # Locked camera -> default Camera tagged with custom props.
        cam_path = os.path.join(tmpdir, "shot.krscam")
        Path(cam_path).write_bytes(
            _seal_with_fake_optics(CameraRig(name="shot", cameras=[Camera(name="main")]).encode())
        )
        cam_node = blender_dcc.import_camera(cam_path, optics=no_grant)
        assert cam_node["kur1ous_locked"] is True and cam_node["kur1ous_layer"] == "cameras"

        # Locked light -> Empty placeholder.
        light_path = os.path.join(tmpdir, "rig.krsx")
        Path(light_path).write_bytes(
            _seal_with_fake_optics(LightRig(name="rig", lights=[Light(name="key")]).encode())
        )
        light_node = blender_dcc.import_light(light_path, optics=no_grant)
        assert light_node["kur1ous_locked"] is True and light_node["kur1ous_layer"] == "light"

        # Locked layout -> Empty placeholder.
        layout_path = os.path.join(tmpdir, "set.krsly")
        Path(layout_path).write_bytes(
            _seal_with_fake_optics(Layout(name="set", nodes=[LayoutNode(name="a", transform=IDENTITY)]).encode())
        )
        placed = blender_dcc.import_layout(layout_path, optics=no_grant)
        assert "_locked_layout" in placed and placed["_locked_layout"]["kur1ous_layer"] == "layout"

        # Locked rig -> ARROWS empty.
        rig_path = os.path.join(tmpdir, "char.krsr")
        Path(rig_path).write_bytes(
            _seal_with_fake_optics(Rig(name="char", joints=[Joint(name="root", transform=IDENTITY)]).encode())
        )
        rig_node = blender_dcc.import_rig(rig_path, optics=no_grant)
        assert rig_node.empty_display_type == "ARROWS" and rig_node["kur1ous_layer"] == "rig"

        # Locked combo -> all three layers fall back cleanly.
        model, look, light_rig, geo, mats = _sample_combo_parts()
        combo_path = os.path.join(tmpdir, "hero.krsc")
        Path(combo_path).write_bytes(
            _seal_with_fake_optics(Combo.bundle("hero", model, look, light_rig, geo, mats))
        )
        result = blender_dcc.import_combo(combo_path, optics=no_grant)
        assert not result.complete
        assert set(result.fallback_layers) >= {"geometry", "look", "light"}
        assert "geometry" in result.placeholders and "light" in result.placeholders


def test_houdini_optics_fallbacks_and_temp_cache() -> None:
    from kur1ous.dcc import houdini as houdini_dcc

    nodes = {}

    class _FakeParm:
        def __init__(self, value=""):
            self.value = value

        def set(self, value):
            self.value = value

        def eval(self):
            return self.value

    class _FakeNode:
        def __init__(self, node_type, name, parent_path="/obj"):
            self._type = node_type
            self._name = name
            self._path = f"{parent_path.rstrip('/')}/{name}"
            self._parms = {}
            self._color = None
            nodes[self._path] = self

        def path(self):
            return self._path

        def name(self):
            return self._name

        def parm(self, key):
            return self._parms.get(key)

        def addSpareParmTuple(self, tpl):
            self._parms[tpl.name] = _FakeParm("")

        def setColor(self, color):
            self._color = color

        def setDisplayFlag(self, _v):
            pass

        def setRenderFlag(self, _v):
            pass

        def createNode(self, node_type, name):
            return _FakeNode(node_type, name, self._path)

    class _FakeObj:
        def createNode(self, node_type, name):
            return _FakeNode(node_type, name, "/obj")

    fake_hou = types.ModuleType("hou")
    fake_hou.node = lambda path: _FakeObj() if path == "/obj" else nodes.get(path)
    fake_hou.StringParmTemplate = lambda name, _label, _n: types.SimpleNamespace(name=name)
    fake_hou.Color = lambda rgb: rgb
    fake_hou.selectedNodes = lambda: []

    assert houdini_dcc._PLUGIN.persist_decrypted_geometry is True

    fake_mod = _build_fake_optics_module()
    with (
        _with_sys_module("hou", fake_hou),
        _with_sys_module("kur1ous_optics", fake_mod),
        tempfile.TemporaryDirectory() as tmpdir,
    ):
        no_grant = optics.OpticsContext.disabled(policy="fallback")
        krsm_path = os.path.join(tmpdir, "asset.krsm")
        Path(krsm_path).write_bytes(_seal_with_fake_optics(Model(name="asset").encode()))
        sop_path = houdini_dcc.import_model(krsm_path, optics=no_grant)
        assert sop_path.endswith("/locked_proxy")
        parent = nodes["/obj/locked_geometry_asset"]
        assert parent.parm("kur1ous_locked").eval() == "1"
        assert parent.parm("kur1ous_layer").eval() == "geometry"
        assert parent._color == (0.85, 0.35, 0.2)

        # Verify session temp cache writes readable files.
        cache = houdini_dcc._PLUGIN._optics_temp_cache()
        p_model, p_geo = cache.write_pair("sample", b"M", b"G")
        assert Path(p_model).read_bytes() == b"M"
        assert Path(p_geo).read_bytes() == b"G"
        cache.cleanup()


def test_local_optional_hosts_optics_fallbacks() -> None:
    fake_mod = _build_fake_optics_module()

    if _has_host("maya"):
        from kur1ous.dcc import maya as maya_dcc

        attrs = {}
        fake_cmds = types.ModuleType("maya.cmds")
        fake_cmds.polyCube = lambda name: [name, f"{name}Shape"]
        fake_cmds.attributeQuery = lambda attr, node, exists=True: (node, attr) in attrs
        fake_cmds.addAttr = lambda node, longName, **_kw: attrs.setdefault((node, longName), None)
        fake_cmds.setAttr = lambda spec, value, **_kw: attrs.__setitem__(tuple(spec.split(".", 1)), value)
        fake_maya = types.ModuleType("maya")
        fake_maya.cmds = fake_cmds
        with (
            _with_sys_module("maya", fake_maya),
            _with_sys_module("maya.cmds", fake_cmds),
            _with_sys_module("kur1ous_optics", fake_mod),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            krsm = os.path.join(tmpdir, "prop.krsm")
            Path(krsm).write_bytes(_seal_with_fake_optics(Model(name="prop").encode()))
            node = maya_dcc.import_model(krsm, optics=optics.OpticsContext.disabled())
            assert node == "locked_geometry_prop"
            assert attrs[(node, "kur1ous_locked")] is True
            assert attrs[(node, "kur1ous_layer")] == "geometry"

    if _has_host("max"):
        from kur1ous.dcc import max as max_dcc

        props = {}

        class _FakeMaxNode:
            def __init__(self, name):
                self.name = name

        fake_rt = types.SimpleNamespace(
            Box=lambda name: _FakeMaxNode(name),
            Dummy=lambda name: _FakeMaxNode(name),
            setUserProp=lambda node, key, val: props.setdefault((node.name, key), val),
        )
        fake_pymxs = types.ModuleType("pymxs")
        fake_pymxs.runtime = fake_rt
        with (
            _with_sys_module("pymxs", fake_pymxs),
            _with_sys_module("kur1ous_optics", fake_mod),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            krsm = os.path.join(tmpdir, "prop.krsm")
            Path(krsm).write_bytes(_seal_with_fake_optics(Model(name="prop").encode()))
            node = max_dcc.import_model(krsm, optics=optics.OpticsContext.disabled())
            assert node.name == "locked_geometry_prop"
            assert props[(node.name, "kur1ous_locked")] == "true"
            assert props[(node.name, "kur1ous_layer")] == "geometry"

    if _has_host("nuke"):
        from kur1ous.dcc import nuke as nuke_dcc

        class _FakeKnob:
            def __init__(self, val=""):
                self._val = val

            def setValue(self, val):
                self._val = val

            def value(self):
                return self._val

        class _FakeNukeNode:
            def __init__(self, cls_name):
                self._cls = cls_name
                self.name = ""
                self._knobs = {"tile_color": _FakeKnob(0)}

            def setName(self, name):
                self.name = name

            def knobs(self):
                return self._knobs

            def addKnob(self, knob):
                self._knobs[knob.name] = _FakeKnob("")

            def __getitem__(self, key):
                return self._knobs[key]

        fake_nuke = types.ModuleType("nuke")
        fake_nuke.createNode = lambda cls_name: _FakeNukeNode(cls_name)
        fake_nuke.String_Knob = lambda name, _label: types.SimpleNamespace(name=name)
        with (
            _with_sys_module("nuke", fake_nuke),
            _with_sys_module("kur1ous_optics", fake_mod),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            krsm = os.path.join(tmpdir, "plate.krsm")
            Path(krsm).write_bytes(_seal_with_fake_optics(Model(name="plate").encode()))
            node = nuke_dcc.import_model(krsm, optics=optics.OpticsContext.disabled("fallback"))
            assert node._cls == "NoOp"
            assert node["kur1ous_locked"].value() == "1"
            assert node["kur1ous_layer"].value() == "geometry"
            assert node["tile_color"].value() == 0xD95933FF

            assert nuke_dcc.import_model(krsm, optics=optics.OpticsContext.disabled("skip")) is None
            try:
                nuke_dcc.import_model(krsm, optics=optics.OpticsContext.disabled("strict"))
            except optics.OpticsLockedError:
                pass
            else:
                raise AssertionError("strict mode in Nuke must raise OpticsLockedError")


def test_plugin_actions_combo_and_sealed_look() -> None:
    calls = []
    fake = types.ModuleType("kur1ous.dcc.opticsfake")
    fake.import_combo = lambda path: calls.append(("import_combo", path)) or "combo"
    fake.import_look = lambda look, resolver: calls.append(("import_look", look, resolver)) or "look"

    with _with_sys_module("kur1ous.dcc.opticsfake", fake), tempfile.TemporaryDirectory() as tmpdir:
        assert plugin_actions.run_action("opticsfake", "import_combo", os.path.join(tmpdir, "a.krsc")) == "combo"
        assert calls[-1][0] == "import_combo"

        sealed_look = os.path.join(tmpdir, "day.krsz")
        Path(sealed_look).write_bytes(_seal_with_fake_optics(Look(name="day").encode()))
        assert plugin_actions.run_action("opticsfake", "import_look", sealed_look) == "look"
        assert calls[-1] == ("import_look", sealed_look, None)


def main() -> None:
    tests = [
        test_envelope_inspection_and_malformed_errors,
        test_unavailable_policies,
        test_fail_closed_security_errors,
        test_store_combo_and_reference_integration,
        test_blender_optics_fallbacks_and_ui,
        test_houdini_optics_fallbacks_and_temp_cache,
        test_local_optional_hosts_optics_fallbacks,
        test_plugin_actions_combo_and_sealed_look,
    ]
    for test in tests:
        test()
    print(f"optics: {len(tests)} checks passed")


if __name__ == "__main__":
    main()
