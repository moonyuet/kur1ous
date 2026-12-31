"""The plugin contract every DCC integration implements.

Each host — Maya, Blender, 3ds Max, Houdini, Nuke — gets one child class holding only the
operations that genuinely need that host's API. Everything else lives here as concrete
template methods: the recursive export fan-out and its layout capture, applying a layout,
planning a look, and the axis/unit conversion. Four integrations had drifted into four
copies of that orchestration (about 1,300 duplicated lines), which is what this exists to
stop happening again.

The shared work needs to know *how* to talk to a scene, not *what* a scene is, so a class
with abstract primitives plus template methods is the smallest shape that expresses "same
steps, different host". The module-level functions in ``kur1ous.dcc.<host>`` stay as thin
wrappers over a singleton, so existing callers and tests are unaffected.

To add a host: subclass :class:`DccPlugin`, implement the primitives, decorate the class
with :func:`register`, and run the conformance suite.
"""

from __future__ import annotations

import importlib
import inspect
import os
import warnings
from abc import ABC, abstractmethod
from array import array
from typing import Dict, List, Optional, Sequence, Type

from kur1ous.dcc._export import layout_path_for, plan_output_paths, require_polygons, write_pair
from kur1ous.dcc._layout import (
    canonical_matrix_to_scene,
    capture_layout,
    order_layout_nodes,
    plan_look_for_layout,
    resolve_layout_cameras,
    resolve_layout_models,
    scene_matrix_to_canonical,
)
from kur1ous.dcc._look import DEFAULT_POLICY, LookApplication, cannot_apply, resolve_material
from kur1ous.layout import IDENTITY, Layout
from kur1ous.model import Model

__all__ = ["DccPlugin", "axis_matrix", "load", "plugin_for", "plugins", "register"]


def axis_matrix(scene_up: str, metres_per_unit: float, world: Sequence[float]) -> List[float]:
    """The canonical bake for object-space vertices: axis and unit conversion.

    Pure — no host, no plugin instance — so it is testable without a DCC and shared by every
    host. ``world`` is a flat, row-major matrix in column-vector form; passing
    :data:`kur1ous.layout.IDENTITY` returns just the conversion, which leaves geometry in
    object space, as a captured layout needs.
    """
    scaled = [metres_per_unit * value for value in world]
    if scene_up == "Y":
        return scaled
    # Z-up source: (x, y, z) -> (x, z, -y), so rows 1 and 2 swap and the new row 2 flips.
    return [
        scaled[0], scaled[1], scaled[2], scaled[3],
        scaled[8], scaled[9], scaled[10], scaled[11],
        -scaled[4], -scaled[5], -scaled[6], -scaled[7],
        scaled[12], scaled[13], scaled[14], scaled[15],
    ]


class DccPlugin(ABC):
    # ================================================================== the contract
    #
    # Two halves, and the difference matters when adding a capability:
    #
    #   primitives   what a host implements. Each either raises NotImplementedError or returns a
    #                host-defined default, so a host overrides exactly the ones it can answer.
    #   flows        what the family provides, in terms of the primitives. `import_*`/`export_*`
    #                open a file, walk the format's own order and hand each item to a primitive,
    #                so no host sorts, guesses, or re-implements the format.
    #
    # A capability is therefore a flow plus the primitives it needs, and camera, rig, look and
    # layout all have both halves.
    #
    # Weights are the exception that proves the rule: a `.krsgeo` weights payload is a *section of
    # the geometry file* rather than a member of its own, so there is no file for a flow to open.
    # `read_weights` and `write_weights` are correctly primitives alone, and that is not an
    # omission to be tidied away later.
    #
    # Animation follows the usual shape: `import_animation`/`export_animation` as flows over
    # `Rig.order()`, plus one primitive, `key_transform(node, time)`, because applying a clip keys
    # a joint rather than only moving it.
    #
    # ------------------------------------------------------------------ primitives
    # What a host implements. Each either raises NotImplementedError or returns a host-defined
    # default, and a host overrides exactly the ones it can answer.

    """The primitives a host provides, plus the orchestration they are driven by."""

    name = "dcc"

    up_axis = "Y"

    row_vector = True

    @abstractmethod
    def metres_per_unit(self) -> float:
        """Metres in one host internal unit: Maya is ``0.01``, a metre-based scene ``1.0``."""

    @abstractmethod
    def selection(self):
        """Whatever the host currently has selected — passed back to the other primitives."""

    @abstractmethod
    def iter_meshes(self, selection=None):
        """Every mesh under ``selection`` (or the current selection), in walk order."""

    @abstractmethod
    def mesh_name(self, mesh) -> str:
        """A node name for a mesh: used for the model name and as a layout node name."""

    def node_name(self, mesh) -> str:
        """The name a captured layout should use for this mesh.

        Usually the same as :meth:`mesh_name`, but not always: Maya and Houdini both record
        a *container* — the transform or the OBJ — as the thing a layout places, while the
        model is named after the geometry inside it. :meth:`parent_name` must answer in the
        same namespace, because a layout resolves parents by name.
        """
        return self.mesh_name(mesh)

    @abstractmethod
    def extract_geometry(self, mesh):
        """``(verts, poly_offsets, indices, corner_uvs)`` for one mesh, in host space."""

    @abstractmethod
    def world_matrix(self, mesh) -> Sequence[float]:
        """The mesh's world matrix: flat, row-major, **column-vector** (translation 4th column)."""

    @abstractmethod
    def parent_name(self, mesh) -> Optional[str]:
        """The parent node's name, or ``None`` at the root — used by the layout capture."""

    @abstractmethod
    def material_slots(self, mesh):
        """``(slot names, per-face slot indices or None)`` for one mesh."""

    @abstractmethod
    def create_empty(self, name):
        """Create a transform-only node: a group, Empty, Dummy or Null."""

    @abstractmethod
    def set_parent(self, child, parent):
        """Parent ``child`` under ``parent`` and return the child (its name may change)."""

    @abstractmethod
    def set_local_transform(self, node, matrix, parent=None):
        """Place ``node`` at a canonical matrix already converted for this host.

        ``parent`` is the node it was just parented to, which hosts whose transform is
        stored in world space need in order to compose the parent's world in.
        """

    # A host that cannot key a pose it has already been given sets this: assigning the same value
    # inside its keying block is a no-op, so no key is created. 3ds Max is such a host - its keys
    # are written by assigning the transform inside `animate on`, and a pose assigned first makes
    # every key collapse to the final value.
    keys_transform = False

    def key_transform(self, node, time, matrix=None, parent=None):
        """Key whatever `set_local_transform` wrote, at a **canonical time in seconds**.

        `matrix` and `parent` are the canonical scene matrix and the node it was parented to, passed
        only to a host whose `keys_transform` is True: such a host assigns and keys in one operation
        rather than keying a pose it was handed beforehand.

        A time rather than a frame, because the frame is the host's business: `set_frame_rate` has
        already put its timeline on the clip's rate, so the time lands on the sample it came from.
        A host that cannot animate says so - and it must say so here rather than at the call site,
        which is what an omitted primitive costs: an AttributeError instead of a clear refusal.
        """
        raise NotImplementedError(f"animation is not implemented for {self.name} yet")

    def set_frame_rate(self, fps):
        """Put this host's timeline on `fps`, the clip's own rate.

        A clip's seconds are sampled at its own rate. A host that runs at a different one either
        resamples - keys at uneven frames, and a re-export reporting the wrong rate - or retimes its
        timeline. This is the retime, which is what an animation import does in every DCC: applied on
        Max's default 30 fps, a 24 fps clip landed on uneven frames and exported as 30.
        """
        raise NotImplementedError(f"animation is not implemented for {self.name} yet")

    def set_frame(self, time):
        """Move this host's timeline to a **canonical time in seconds**.

        A time rather than a frame, because the frame is the host's business: its timeline runs at
        its own rate, and passing frames assumed the clip's rate and the scene's agreed. They did
        for Maya and Blender at 24, and did not for Max at 30.

        It is also why the order matters - a host that animates re-evaluates when the timeline
        moves, so a pose set before this is the pose that gets overwritten. The flow sets the time,
        then poses, then keys; a host that cannot be moved says so.
        """
        raise NotImplementedError(f"animation is not implemented for {self.name} yet")

    def animation_targets(self, selection=None):
        """`{joint name: handle}` - what this host animates, which is not always a node.

        Blender's joints are bones inside an armature and Houdini's are a SOP's code, so a host
        needs to say what an animatable joint *is* there. Maya's and 3ds Max's joints are nodes and
        return themselves; a host whose joints cannot be animated individually says so.
        """
        raise NotImplementedError(f"animation is not implemented for {self.name} yet")

    def read_animation(self, selection=None):
        """Read this scene's joint animation as `(fps, {(target, channel): [(seconds, value)]})`.

        Canonical seconds and scalar channels, so what this returns is the same kind of thing a
        `.krsa` holds and `import_animation` applies - the two are inverses. A host that cannot
        report its own animation says so.
        """
        raise NotImplementedError(f"animation capture is not implemented for {self.name} yet")

    def iter_targets(self, selection=None):
        """``[(target name, slot names)]`` for the nodes a look would apply to."""

    def mesh_geometry(self, mesh):
        """``(verts, offsets, indices, corner_uvs, slot names, face slots)`` for one mesh.

        The default is the two primitives composed. A host that can only answer both
        questions in one pass — 3ds Max has to *snapshot* the object, which is the expensive
        part — overrides this instead, and pays for the snapshot once.
        """
        verts, offsets, indices, corner_uvs = self.extract_geometry(mesh)
        slot_names, face_slots = self.material_slots(mesh)
        return verts, offsets, indices, corner_uvs, slot_names, face_slots

    def transform_matrix(self, world: Sequence[float]) -> List[float]:
        """The canonical bake for object-space vertices: axis and unit conversion.

        ``world`` is in this host's convention. Passing :data:`kur1ous.layout.IDENTITY`
        returns just the conversion, which leaves geometry in object space — what a captured
        layout wants, because the placement then lives in the layout instead of being baked
        into the blob twice.
        """
        return axis_matrix(self.up_axis, self.metres_per_unit(), world)

    def bake_matrix(self, mesh, world: Sequence[float], bake_world: bool) -> List[float]:
        """The matrix baked into the geometry blob for one mesh.

        The default composes the host's world matrix — or the identity, leaving geometry in
        object space — through the axis and unit conversion. A host whose extraction is
        *already* in world space overrides this, because for it "bake the world" means "do
        not apply the transform a second time" (3ds Max snapshots in world space).
        """
        return self.transform_matrix(world if bake_world else IDENTITY)

    def plan_look_for_layout(self, look, layout, models=None, policy=None):
        """Plan one look across a whole ``.krsly``, without importing it first."""
        return plan_look_for_layout(look, layout, models, policy)

    def plan_look(self, look, policy=None, selection=None):
        """Report what applying ``look`` to this host's scene would assign."""
        from kur1ous.dcc._look import look_report

        return look_report(
            look, self.iter_targets(selection), DEFAULT_POLICY if policy is None else policy
        )

    def look_scope(self, selection=None):
        """Context manager around applying a look.

        Hosts whose material builder moves the selection (Maya) restore the caller's here; the
        default does nothing.
        """
        from contextlib import nullcontext

        return nullcontext()

    def look_material(self, slot, definition, **options):
        """Build one slot's material and return ``(material, notes)``.

        The material is the host object the assignment step expects; ``None`` means "could not be
        built", and the notes say why. Options such as Houdini's ``shader`` pass through.
        """
        raise NotImplementedError(
            f"look application is not implemented for {getattr(self, 'name', type(self).__name__)}"
        )

    def assign_look_materials(self, model, mesh, materials, **options):
        """Attach built materials to one target; returns notes as ``[(slot, note)]``.

        The default does nothing, for hosts whose material builder already attached it (Maya
        connects a shader to its slot's shading engine as it builds one).
        """
        return []

    def import_look(self, look, resolver=None, selection=None, policy=None, strict=False, **options):
        """Apply ``look`` to the planned targets through this host's two primitives.

        The plan comes from :meth:`plan_look`, so what is applied is exactly what planning
        reported. ``resolver`` maps a binding's hex material address to a
        :class:`~kur1ous.dcc._look.MaterialDef`; without one nothing can be built, because a
        binding holds only content addresses. ``strict`` raises when any planned slot was not
        built.
        """
        if resolver is None:
            raise cannot_apply(getattr(self, "name", type(self).__name__))

        report = self.plan_look(look, policy, selection)
        handles = {}
        for mesh in self.iter_meshes(selection):
            # A plan names a target the way iter_targets names it; hosts differ on whether that is
            # the mesh or its container, so both names are mapped rather than guessed.
            handles.setdefault(self.mesh_name(mesh), mesh)
            handles.setdefault(self.node_name(mesh), mesh)
        applied: List[tuple] = []
        skipped: List[tuple] = []
        notes: List[tuple] = []
        with self.look_scope(selection):
            for planned in report.targets:
                mesh = handles.get(planned.model)
                materials = {}
                for entry in planned.slots:
                    definition = resolve_material(resolver, entry.material, entry.slot)
                    if definition is None:
                        skipped.append(
                            (planned.model, entry.slot, f"no material for {entry.material}")
                        )
                        continue
                    material, channel_notes = self.look_material(entry.slot, definition, **options)
                    if material is None:
                        skipped.append(
                            (
                                planned.model,
                                entry.slot,
                                "; ".join(channel_notes) or "no material built",
                            )
                        )
                        continue
                    materials[entry.slot] = material
                    applied.append((planned.model, entry.slot, entry.material))
                    notes.extend(
                        (planned.model, entry.slot, note) for note in channel_notes
                    )
                if mesh is not None and materials:
                    notes.extend(
                        (planned.model, slot, note)
                        for slot, note in self.assign_look_materials(
                            planned.model, mesh, materials, **options
                        )
                    )

        result = LookApplication(report=report, applied=applied, skipped=skipped, notes=notes)
        if strict and not result.complete:
            host = getattr(self, "name", type(self).__name__)
            raise ValueError(
                f"{host}: look could not be fully applied:\n  "
                + "\n  ".join(f"{model} {slot}: {reason}" for model, slot, reason in skipped)
            )
        return result

    def iter_cameras(self, selection=None):
        """Every camera under ``selection`` (or the current selection), in walk order."""
        raise NotImplementedError(f"camera export is not implemented for {self.name} yet")

    def create_camera(self, camera, name=None):
        """Create a host camera carrying a `.krscam` :class:`~kur1ous.camera.Camera`."""
        raise NotImplementedError(f"camera import is not implemented for {self.name} yet")

    def read_camera(self, node):
        """Read a host camera back into a :class:`~kur1ous.camera.Camera`."""
        raise NotImplementedError(f"camera export is not implemented for {self.name} yet")

    def camera_scene_transform(self, camera, row_vector=None):
        """A camera's canonical placement in this host's axes and units.

        Camera transforms differ from mesh placements: a mesh has geometry in the
        host's axis convention, while a camera's local frame is a camera frame.
        The canonical `.krscam` convention is +X right, +Y up and +Z forward;
        Blender/Maya/Max/Houdini cameras look down local -Z, so the local frame is
        flipped through 180° about local Y. The host world axes are then changed
        with a left-multiplied change of basis (not the model-layout conjugation),
        and the translation is converted to host units.
        """
        matrix = list(camera.transform)
        if self.up_axis.upper() == "Z":
            # C * M_canonical: scene (x, y, z) = (canonical x, -canonical z, canonical y)
            matrix = [
                *matrix[0:4],
                *[-value for value in matrix[8:12]],
                *matrix[4:8],
                *matrix[12:16],
            ]
        elif self.up_axis.upper() != "Y":
            raise ValueError(f"unsupported camera up axis {self.up_axis!r}")
        unit = self.metres_per_unit()
        if unit:
            for row in range(3):
                matrix[row * 4 + 3] /= unit
        # Host camera local -Z forward -> canonical +Z forward.
        for row in range(4):
            matrix[row * 4] = -matrix[row * 4]
            matrix[row * 4 + 2] = -matrix[row * 4 + 2]
        use_row_vector = self.row_vector if row_vector is None else row_vector
        if use_row_vector:
            matrix = [matrix[column * 4 + row] for row in range(4) for column in range(4)]
        return matrix

    def camera_canonical_transform(self, flat, row_vector=None):
        """A host camera placement, back in canonical camera space.

        This is the inverse of :meth:`camera_scene_transform`: transpose a row-vector
        host matrix, normalize the host camera's -Z forward to canonical +Z, apply
        ``C⁻¹`` to the world axes, and convert host units to canonical metres.
        """
        use_row_vector = self.row_vector if row_vector is None else row_vector
        matrix = list(flat)
        if use_row_vector:
            matrix = [matrix[column * 4 + row] for row in range(4) for column in range(4)]
        for row in range(4):
            matrix[row * 4] = -matrix[row * 4]
            matrix[row * 4 + 2] = -matrix[row * 4 + 2]
        if self.up_axis.upper() == "Z":
            # C⁻¹: canonical (x, y, z) = (scene x, scene z, -scene y)
            matrix = [
                *matrix[0:4],
                *matrix[8:12],
                *[-value for value in matrix[4:8]],
                *matrix[12:16],
            ]
        elif self.up_axis.upper() != "Y":
            raise ValueError(f"unsupported camera up axis {self.up_axis!r}")
        unit = self.metres_per_unit()
        if unit:
            for row in range(3):
                matrix[row * 4 + 3] *= unit
        return matrix

    def clip_to_scene(self, metres):
        """Canonical metres as this host's scene units."""
        return float(metres) / self.metres_per_unit()

    def clip_from_scene(self, value):
        """This host's scene units back to canonical metres."""
        return float(value) * self.metres_per_unit()

    def iter_lights(self, selection=None):
        """Every light under ``selection`` (or the current selection), in walk order."""
        raise NotImplementedError(f"light export is not implemented for {self.name} yet")

    def create_light(self, light, name=None):
        """Create a host light carrying a `.krsx` :class:`~kur1ous.light.Light`."""
        raise NotImplementedError(f"light import is not implemented for {self.name} yet")

    def read_light(self, node):
        """Read a host light back into a :class:`~kur1ous.light.Light`."""
        raise NotImplementedError(f"light export is not implemented for {self.name} yet")

    def light_scene_transform(self, light, row_vector=None):
        """A light's canonical placement in this host's axes and units."""
        return canonical_matrix_to_scene(
            light.transform,
            self.up_axis,
            self.metres_per_unit(),
            self.row_vector if row_vector is None else row_vector,
        )

    def light_canonical_transform(self, flat, row_vector=None):
        """A host light placement back in canonical space."""
        return scene_matrix_to_canonical(
            flat,
            self.up_axis,
            self.metres_per_unit(),
            self.row_vector if row_vector is None else row_vector,
        )

    def iter_skeletons(self, selection=None):
        """Every skeleton under ``selection`` (or the current selection), in walk order."""
        raise NotImplementedError(f"skeleton export is not implemented for {self.name} yet")

    def open_skeleton(self, name=None):
        """Open the container a host hangs joints on, or ``None`` when it needs none.

        Maya's joints are free-standing nodes, so it needs nothing; Blender's bones live inside
        one armature object, so creating any joint means having that object first. Returning a
        handle keeps that difference in the host instead of in shared state.
        """
        return None

    def create_joint(self, joint, parent=None, skeleton=None):
        """Create one joint at its **local** transform, under ``skeleton`` and ``parent``."""
        raise NotImplementedError(f"skeleton import is not implemented for {self.name} yet")

    def read_skeleton(self, nodes, name=None):
        """Read a skeleton back out of the nodes that make it; returns a `~kur1ous.rig.Rig`."""
        raise NotImplementedError(f"skeleton export is not implemented for {self.name} yet")

    def rig_scene_transform(self, joint, row_vector=None):
        """A joint's local transform in this host's axes and units.

        The camera helpers' sibling, and for the same reason: the conversion is the family's, and
        only the parm or attribute names a host writes it to are its own.
        """
        return canonical_matrix_to_scene(
            joint.transform,
            self.up_axis,
            self.metres_per_unit(),
            self.row_vector if row_vector is None else row_vector,
        )

    def rig_canonical_transform(self, flat, row_vector=None):
        """A host's joint transform, back in canonical space. See `rig_scene_transform`."""
        return scene_matrix_to_canonical(
            flat,
            self.up_axis,
            self.metres_per_unit(),
            self.row_vector if row_vector is None else row_vector,
        )

    def read_weights(self, mesh):
        """Read a mesh's skin weights as the `.krsgeo` section's payload shape.

        Returns `{"joints": [...], "indices": [...], "weights": [...], "influences": n}` — joint
        **names**, in vertex order, `influences` entries per vertex. A host that cannot bind
        meshes to skeletons says so rather than returning something empty.
        """
        raise NotImplementedError(f"skin capture is not implemented for {self.name} yet")

    def write_weights(self, mesh, weights):
        """Apply a payload of that shape to a mesh. Returns the mesh."""
        raise NotImplementedError(f"skin capture is not implemented for {self.name} yet")

    def _call_read_materials(self, selection=None, notes=None, texture_directory=None):
        """Call ``read_materials`` passing optional kwargs only when accepted."""
        sig = inspect.signature(self.read_materials)
        params = sig.parameters
        accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs = {}
        if notes is not None and ("notes" in params or accepts_varkw):
            kwargs["notes"] = notes
        if texture_directory is not None and ("texture_directory" in params or accepts_varkw):
            td = getattr(texture_directory, "directory", None)
            kwargs["texture_directory"] = os.fspath(td if td is not None else texture_directory)
        return self.read_materials(selection, **kwargs)

    def read_materials(self, selection=None, notes=None):
        """Read this scene's materials back out as `(slot, Material)` pairs.

        The reverse of applying a look, and the one thing that cannot be shared: a host decides
        where a channel value lives. Whatever it returns is what `export_look` writes.
        When ``notes`` is a list, a host that captured an OpenPBR material appends a ``(slot, note)``
        pair for every OpenPBR input the canonical material cannot carry (see ``kur1ous.openpbr``);
        the look still exports, and the gaps are explicit.
        """
        raise NotImplementedError(f"material capture is not implemented for {self.name} yet")


    # ---------------------------------------------------------------------- flows
    # What the family provides, in terms of the primitives above. A flow opens a file, walks
    # the format's own order and hands each item to a primitive, so a host never sorts,
    # guesses, or re-implements the format.

    def geometry_up_axis(self) -> str:
        """The axis decoded geometry is expressed in for this host's scene.

        Blender and 3ds Max decode Z-up; Maya and Houdini Y-up. The default is the host's
        ``up_axis``, and a caller may override it per import.
        """
        return self.up_axis

    def geometry_metres_per_unit(self) -> float:
        """One canonical metre in this host's scene units (the host's own conversion)."""
        return self.metres_per_unit()

    def create_model_mesh(
        self, model, verts, offsets, indices, corner_uvs, face_slots, name=None, **options
    ):
        """Create a host mesh from decoded geometry: the model's slots, then its per-face mapping.

        ``name`` is a hint for the container a host creates; Houdini places each model in its own
        object, so it uses it.
        """
        raise NotImplementedError(
            f"model import is not implemented for {getattr(self, 'name', type(self).__name__)} yet"
        )

    def import_model(self, path, name=None, **options):
        """Import a ``.krsm`` + ``.krsgeo`` pair and return the node it created.

        The payload is read, decoded for this host's axis and unit, and handed to
        :meth:`create_model_mesh` with the model's material slots and the geometry's per-face
        assignment - so no host repeats the file handling or the decode.
        """
        from kur1ous import _ensure_native

        native = _ensure_native()
        model = Model.load(path)
        geometry_path = os.path.splitext(path)[0] + ".krsgeo"
        with open(geometry_path, "rb") as handle:
            payload = handle.read()

        decode_fn = getattr(native, "decode_geometry_buffers", native.decode_geometry_full)
        verts, offsets, indices, corner_uvs, face_slots = decode_fn(
            payload,
            options.get("up_axis") or self.geometry_up_axis(),
            self.geometry_metres_per_unit(),
        )
        return self.create_model_mesh(
            model, verts, offsets, indices, corner_uvs, face_slots, name, path=path, **options
        )

    def export_model(self, path, encoding="ascii", selection=None, layout=None, bake=None):
        """Export every mesh under ``selection`` as a ``.krsm`` model (plus its ``.krsgeo``).

        One mesh writes exactly ``path``; several write ``<stem>_<mesh>.krsm`` beside it, so
        nothing is silently overwritten. ``encoding`` is the geometry codec, "ascii" or
        "binary".

        ``layout`` optionally captures the hierarchy as a ``.krsly`` beside the fan-out — one
        node per mesh, ``model`` the ``.krsm`` stem so it resolves beside the file, ``parent``
        the parent's node name when that parent is also in the set, and the **local**
        transform in canonical space — and leaves placement out of the geometry.
        ``bake="world"`` keeps the world placement baked in, which is the default when no
        layout is asked for. ``layout`` may be ``True`` for ``<stem>.krsly`` or a path.

        Returns one :class:`~kur1ous.model.Model` per mesh, in walk order.
        """
        from kur1ous import _ensure_native

        if bake not in (None, "world", "object"):
            raise ValueError("bake must be 'world', 'object' or None")
        bake_world = (bake == "world") if bake else layout is None
        native = _ensure_native()

        meshes = list(self.iter_meshes(selection))
        captured_meshes = []
        for mesh in meshes:
            verts, offsets, indices, corner_uvs, slot_names, face_slots = self.mesh_geometry(mesh)
            if len(offsets) < 2 or len(indices) == 0:
                if len(meshes) > 1:
                    warnings.warn(
                        f"skipping {self.mesh_name(mesh)!r}: no polygons to export",
                        stacklevel=2,
                    )
                    continue
                require_polygons(self.mesh_name(mesh), offsets, indices)
            captured_meshes.append(
                (mesh, verts, offsets, indices, corner_uvs, slot_names, face_slots)
            )
        if not captured_meshes:
            raise ValueError("no polygons found in any selected mesh (nothing to export)")

        output_paths = plan_output_paths(
            path, [self.mesh_name(item[0]) for item in captured_meshes]
        )
        entries = []

        models = []
        for (mesh, verts, offsets, indices, corner_uvs, slot_names, face_slots), output_path in zip(
            captured_meshes, output_paths
        ):
            require_polygons(self.mesh_name(mesh), offsets, indices)
            world = list(self.world_matrix(mesh))

            encoded, digest = native.encode_geometry(
                verts,
                self.bake_matrix(mesh, world, bake_world),
                offsets,
                indices,
                encoding,
                corner_uvs,
                None if face_slots is None else array("i", face_slots),
            )

            model = Model(
                name=self.mesh_name(mesh),
                material_slots=slot_names,
                geometry_hash=bytes(digest),
                geometry_size=len(encoded),
            )
            write_pair(model, output_path, encoded)
            models.append(model)

            if layout:
                entries.append(
                    (
                        self.node_name(mesh),
                        os.path.splitext(os.path.basename(output_path))[0],
                        self.parent_name(mesh),
                        world,
                    )
                )

        if layout:
            capture_layout(
                os.path.splitext(os.path.basename(path))[0],
                entries,
                self.up_axis,
                self.metres_per_unit(),
            ).save(layout_path_for(path, layout))

        return models

    def layout_node(self, node):
        """Return the scene object handle that `import_layout` parents and places."""
        return node

    def import_layout(self, path, models=None):
        """Place a ``.krsly`` layout's models into the scene, parents first.

        Each node's model is imported, parented, and then placed — the transform is local to
        the parent, so parenting comes first. A node with no model becomes an empty for its
        children to hang on. ``models`` maps a model name to a ``.krsm`` path and overrides
        looking beside the layout.

        A node may place a *camera* instead: it names one in a ``.krscam`` rig, and the single
        rig beside the layout is the one meant. Returns ``{node name: node}``.
        """
        layout = Layout.load(path) if isinstance(path, str) else path
        directory = os.path.dirname(os.path.abspath(path)) if isinstance(path, str) else None
        found, missing = resolve_layout_models(layout, directory, models)
        if missing:
            raise ValueError("layout refers to models that were not found: " + ", ".join(missing))

        cameras, missing_cameras = resolve_layout_cameras(layout, directory)
        if missing_cameras:
            raise ValueError(
                "layout refers to cameras that were not found: " + ", ".join(missing_cameras)
            )

        created: Dict[str, object] = {}
        for entry in order_layout_nodes(layout):
            if entry.camera and not entry.model:
                # The layout decides *where*, the rig decides *what*. The node is named after
                # the layout node, not the rig's camera.
                node = self.create_camera(
                    camera_at(cameras[entry.camera], entry.transform), entry.name
                )
            elif entry.model:
                node = self.layout_node(self.import_model(found[entry.model], entry.name))
            else:
                node = self.create_empty(entry.name)
            parent = created.get(entry.parent)
            if parent is not None:
                node = self.set_parent(node, parent)
            self.set_local_transform(
                node,
                canonical_matrix_to_scene(
                    entry.transform, self.up_axis, self.metres_per_unit(), self.row_vector
                ),
                parent,
            )
            created[entry.name] = node
        return created

    def export_animation(self, path, selection=None, name=None):
        """Write this scene's animation as a `.krsa`; returns the `~kur1ous.animation.Clip`.

        Reading is the host's job, because a host decides where a channel value lives - and its own
        frame rate, which is what turns its frames back into the canonical seconds a clip stores.
        Everything the format needs is done here: the tracks and the span.
        """
        from kur1ous.animation import Clip, Key, Track

        fps, channels = self.read_animation(selection)
        tracks = [
            Track(target, channel, [Key(time, value) for time, value in keys])
            for (target, channel), keys in sorted(channels.items())
        ]
        clip = Clip(name or os.path.splitext(os.path.basename(path))[0], tracks)
        clip.fps = float(fps) if fps else None
        span = [time for keys in channels.values() for time, _ in keys]
        if span:
            clip.start, clip.end = min(span), max(span)
        clip.save(path)
        return clip

    def import_animation(self, path, selection=None):
        """Key every joint a `.krsa` describes; returns the `~kur1ous.animation.Clip`.

        The clip is stepped across its own span at its own rate and asked for a pose at each time,
        which is a bake - what per-frame sampling means. The host's timeline is first put on the
        clip's rate, then handed canonical **times**, so the bake is one sample per frame and a
        re-export reports the rate it was authored at.
        """
        from kur1ous.animation import Clip
        from kur1ous.rig import Joint

        clip = Clip.load(path)
        if clip.fps is None:
            raise ValueError(
                f"{os.path.basename(path)} records no fps, and a clip without a rate cannot say "
                "which frame a key falls on - guessing the scene's rate is how two hosts produce "
                "different animation from the same clip"
            )

        # Read each node on its own to learn its name, rather than pairing a filtered list with an
        # unfiltered one by index: read_skeleton drops what it cannot read, so a zip misaligns the
        # moment a scene holds anything that is not a joint. The whole-rig read is still what gives
        # the format's order and the parent names.
        by_name = self.animation_targets(selection)
        rig = self.read_skeleton(list(self.iter_skeletons(selection)))
        parents = {joint.name: by_name.get(joint.parent) for joint in rig.joints}

        start = clip.start if clip.start is not None else 0.0
        end = clip.end if clip.end is not None else clip.duration()
        rate = float(clip.fps)
        # The clip's rate becomes the host's, so one sample is one frame. Without this a 24 fps
        # clip on Max's default 30 fps timeline keyed uneven frames and re-exported as 30 fps.
        self.set_frame_rate(rate)
        # The clip's targets, in the format's order - not every joint in the scene. A clip is a
        # statement about specific targets, and keying the joints it does not name would write
        # "this joint does not move", which is not what it said. Rig.order() still decides the
        # order, so a parent is posed before the children that compose against it.
        joint_by_name = {joint.name: joint for joint in rig.joints}
        targets = set(clip.targets())
        for missing in sorted(targets - set(joint_by_name)):
            warnings.warn(f"{os.path.basename(path)} names {missing!r}, which this scene has no joint for")

        for step in range(int(round((end - start) * rate)) + 1):
            time = start + step / rate
            # The timeline moves first. A host that animates re-evaluates when it does, so a pose
            # set before this is the pose that gets overwritten - which is how a keyed bone came
            # back reading zero on every frame.
            #
            # A **canonical time**, not a frame. A host's timeline runs at its own rate, so the frame
            # for a canonical time is that host's business: passing frames computed from the clip's
            # rate assumed the two agreed, which held for Maya and Blender at 24 and broke on Max at
            # 30 - the clip's keys landed 20% early and the export reported the scene's rate.
            self.set_frame(time)
            pose = clip.pose(time)
            for joint in rig.order():
                if joint.name not in targets:
                    continue
                node = by_name.get(joint.name)
                if node is None:
                    continue
                posed = Joint(
                    name=joint.name,
                    parent=joint.parent,
                    transform=posed_transform(pose, joint.name, joint.transform),
                )
                scene = self.rig_scene_transform(posed)
                parent_node = parents.get(joint.name)
                if self.keys_transform:
                    self.key_transform(node, time, scene, parent_node)
                else:
                    self.set_local_transform(node, scene, parent_node)
                    self.key_transform(node, time)
        return clip

    def import_rig(self, path):
        """Create every joint a `.krsr` describes; returns ``{joint name: node}``.

        The order is the format's own rule: :meth:`kur1ous.rig.Rig.order` reaches every joint
        exactly once and puts a parent before its children, so a host never sorts or guesses. A
        joint whose parent the rig does not contain is created as a root.
        """
        from kur1ous.rig import Rig

        rig = Rig.load(path)
        created = {}
        skeleton = self.open_skeleton(rig.name)
        for joint in rig.order():
            parent = created.get(joint.parent) if joint.parent else None
            created[joint.name] = self.create_joint(joint, parent, skeleton)
        return created

    def export_rig(self, path, selection=None, name=None):
        """Write the selected skeleton as a `.krsr`; returns the `~kur1ous.rig.Rig`.

        Reading is the host's job, because a skeleton is whatever that host calls one: joints,
        bones, or a KineFX skeleton.
        """
        nodes = list(self.iter_skeletons(selection))
        rig = self.read_skeleton(nodes, name=name or os.path.splitext(os.path.basename(path))[0])
        rig.save(path)
        return rig

    def export_cache(
        self,
        path,
        name=None,
        selection=None,
        start=0.0,
        end=None,
        rate=24.0,
        animate=None,
        encoding="binary",
    ):
        """Capture geometry over time as a `.krsf` cache plus its content-addressed blobs.

        Steps the range at `rate`, sets the frame, captures each mesh, and writes one cache per mesh
        (`<stem>_<mesh>.krsf` when there are several, like `export_model`), because a cache is one
        object's geometry over time.

        `animate` is an optional `(time) -> None` hook for a procedural scene that is not keyed: it
        runs after the frame is set and before the capture. A keyed scene needs nothing — setting the
        frame evaluates it.

        A frame's address is the **payload's** hash, so frames that capture identical geometry name
        one blob: blobs go to `<cache stem>_frames/<hex address>.krsgeo` and each is written once.
        That is where content addressing was always heading — a mostly-static cache costs one
        payload — and `Cache.authored_bytes` / `stored_bytes` report what it saved.

        Geometry is captured world-baked, so an object that moves has a different shape per frame,
        which is what makes the cache a cache rather than one payload repeated.
        """
        from kur1ous import _ensure_native
        from kur1ous.cache import Cache, Frame
        from kur1ous.dcc._export import plan_output_paths

        if encoding not in ("ascii", "binary"):
            raise ValueError("encoding must be 'ascii' or 'binary'")
        if not rate or rate <= 0:
            raise ValueError("rate must be a positive frame rate")
        last = end if end is not None else start + 1.0 / rate
        if last <= start:
            raise ValueError("end must come after start")

        native = _ensure_native()
        meshes = list(self.iter_meshes(selection))
        output_paths = plan_output_paths(path, [self.mesh_name(mesh) for mesh in meshes])
        steps = int(round((last - start) * rate)) + 1

        caches = []
        for mesh, output_path in zip(meshes, output_paths):
            store = os.path.splitext(output_path)[0] + "_frames"
            frames = []
            for step in range(steps):
                time = start + step / rate
                self.set_frame(time)
                if animate is not None:
                    animate(time)
                verts, offsets, indices, corner_uvs, _slots, face_slots = self.mesh_geometry(mesh)
                require_polygons(self.mesh_name(mesh), offsets, indices)
                encoded, _digest = native.encode_geometry(
                    verts,
                    self.bake_matrix(mesh, list(self.world_matrix(mesh)), True),
                    offsets,
                    indices,
                    encoding,
                    corner_uvs,
                    None if face_slots is None else array("i", face_slots),
                )
                payload = bytes(encoded)
                address = bytes.fromhex(native.sha256_hex(payload))
                blob = os.path.join(store, address.hex() + ".krsgeo")
                if not os.path.isfile(blob):
                    os.makedirs(store, exist_ok=True)
                    with open(blob, "wb") as handle:
                        handle.write(payload)
                frames.append(Frame(time, address, len(payload)))
            cache = Cache(
                name or os.path.splitext(os.path.basename(output_path))[0], frames
            )
            cache.save(output_path)
            caches.append(cache)
        return caches

    def export_library(self, path, name=None, selection=None, notes=None):
        """Write a `.krsl` palette from the materials this scene already resolved.

        Each material becomes a preset named after its **slot**, kind `.krsmt`, addressed by the
        payload the store writes - so the palette is derived from the scene rather than hand-written,
        and every address in it is one the store can resolve. The payloads live in
        `<palette stem>_materials/`, the same convention `export_look` uses, and `Library.bundle`
        can package them if a single file is wanted.
        """
        from kur1ous.library import Library, Preset
        from kur1ous.store import MaterialStore

        stem = os.path.splitext(os.path.basename(path))[0]
        directory = os.path.join(os.path.dirname(os.path.abspath(path)), f"{stem}_materials")
        store = MaterialStore(directory)
        presets = []
        used: set = set()
        captured = self._call_read_materials(selection=selection, notes=notes)
        for slot, material in captured:
            # A palette's names must be unique, and a host may report one shader name for several
            # slots (Maya does when the look created placeholders). Suffix rather than drop: the
            # preset still describes a material, just one whose name needed disambiguation.
            preset_name, index = slot, 2
            while preset_name in used:
                preset_name = f"{slot}-{index}"
                index += 1
            used.add(preset_name)
            address = store.add(material)
            raw = bytes.fromhex(address) if isinstance(address, str) else address
            presets.append(Preset(preset_name, ".krsmt", raw))
        library = Library(name or stem, presets)
        library.save(path)
        return library

    def export_look(self, path, selection=None, name=None, texture_directory=None, notes=None):
        """Capture this scene's materials as a `.krsz` look plus a `.krsmt` per material.

        The export-side counterpart of `import_look`: what `read_materials` reads becomes a look
        whose bindings carry the materials' content addresses, so another host can apply it with
        no hand-written map. Payloads are written to `<look>_materials/` beside the look. Given a
        `texture_directory`, captured texture paths become content addresses, so the images travel
        too. Returns the `MaterialStore` holding everything.
        When ``notes`` is a list, a host that captured an OpenPBR material appends a ``(slot, note)``
        pair for every OpenPBR input the canonical material cannot carry, so the loss is explicit.
        """
        from kur1ous.store import MaterialStore

        stem = os.path.splitext(os.path.basename(path))[0]
        directory = os.path.join(os.path.dirname(os.path.abspath(path)), f"{stem}_materials")
        store = MaterialStore(directory, textures=texture_directory)
        captured = self._call_read_materials(
            selection=selection, notes=notes, texture_directory=store.textures
        )
        store.write_look(path, captured, name=name, textures=store.textures)
        return store

    def export_mtlx(
        self,
        directory,
        selection=None,
        texture_directory=None,
        notes=None,
        surface="open_pbr_surface",
    ):
        """Write each captured material as a MaterialX `.mtlx` document inside ``directory``.

        The capture is the same `read_materials` used by `export_look`, so the `.mtlx` documents
        describe the scene's actual host materials through the OpenPBR profile. Returns one
        `MaterialXExport` per material (with ``path`` set); ``notes`` receives ``(slot, note)``
        pairs for unmapped channels and unresolved textures.
        """
        from kur1ous import materialx

        captured = self._call_read_materials(
            selection=selection, notes=notes, texture_directory=texture_directory
        )
        os.makedirs(directory, exist_ok=True)
        exports = []
        for slot, material in captured:
            export = materialx.export_mtlx(
                material,
                name=slot,
                surface=surface,
                texture_store=texture_directory,
            )
            export.save(os.path.join(directory, materialx.file_name(slot) + ".mtlx"))
            exports.append(export)
            if notes is not None:
                notes.extend((slot, note) for note in export.notes)
        return exports

    def import_mtlx(self, path, texture_directory=None, notes=None):
        """Build host materials from a MaterialX `.mtlx` document; returns ``{name: material}``.

        The document is read by `kur1ous.materialx` (`open_pbr_surface` and `standard_surface`
        through the OpenPBR profile). Each material is built with this host's `look_material`
        primitive; image references resolve back to host paths (through the texture store when
        one is given). ``notes`` receives ``(name, note)`` pairs for unmapped OpenPBR inputs,
        unsupported nodes, unresolved textures and any channel this host could not build.
        """
        from kur1ous import materialx, openpbr
        from kur1ous.dcc._look import MaterialDef
        from kur1ous.store import TextureStore

        if texture_directory is not None and not isinstance(texture_directory, TextureStore):
            store = TextureStore(os.fspath(texture_directory))
        else:
            store = texture_directory
        imported = materialx.import_mtlx(path, texture_store=store)
        document_directory = os.path.dirname(os.path.abspath(path))

        def _is_address(reference):
            return len(reference) == 64 and all(character in "0123456789abcdefABCDEF" for character in reference)

        def _host_path(resolved, reference):
            if isinstance(resolved, str) and _is_address(resolved):
                if store is not None:
                    located = store.resolve(resolved)
                    if located:
                        return located
            candidate = reference
            if not os.path.isabs(candidate):
                candidate = os.path.join(document_directory, candidate)
            return candidate if os.path.exists(candidate) else reference

        created = {}
        for item in imported.materials:
            host_textures = {}
            for input_name, resolved in item.material.textures.items():
                # item.material.textures is keyed by canonical channel; item.references by
                # OpenPBR input name.
                openpbr_input = openpbr.CANONICAL_TO_OPENPBR.get(input_name, input_name)
                reference = item.references.get(openpbr_input, resolved)
                host_textures[input_name] = _host_path(resolved, reference)
            definition = MaterialDef(
                shader=item.material.shader,
                values=dict(item.material.values),
                textures=host_textures,
                name=item.name,
                colorspaces=dict(item.material.colorspaces),
            )
            built, channel_notes = self.look_material(item.name, definition)
            if built is not None:
                created[item.name] = built
            if notes is not None:
                notes.extend((item.name, note) for note in item.notes)
                notes.extend((item.name, note) for note in channel_notes)
                if built is None:
                    notes.append((item.name, "material could not be built"))
        return created

    def export_combo(
        self,
        path,
        name=None,
        selection=None,
        model_path=None,
        look_path=None,
        light_path=None,
        *,
        encoding="ascii",
        merge=True,
        texture_directory=None,
    ):
        """Bundle a model, a look and optionally a light as one ``.krsc``.

        Parts named by path are used as they are; parts not named are captured through the same
        `export_model` / `export_look` flows every other export uses, so a combo never invents a
        second way to capture. When multiple meshes are selected and ``merge=True`` (the default),
        their evaluated geometry is merged in canonical space with deduplicated material slots.

        **Geometry and materials are embedded**, so the bundle is self-contained instead of relying on
        sidecars: the model's `.krsgeo` bytes go in under their own record kind, and the look's
        `.krsmt` payloads go in **in the look's binding order**, resolved from the store written beside
        the look. Materials are embedded only when every binding resolves, because a partial set would
        misalign the look's slots.
        """
        import shutil
        import tempfile

        from kur1ous import _ensure_native
        from kur1ous.combo import Combo
        from kur1ous.dcc._export import geometry_path_for
        from kur1ous.light import LightRig
        from kur1ous.look import Look
        from kur1ous.model import Model

        if encoding not in ("ascii", "binary"):
            raise ValueError("encoding must be 'ascii' or 'binary'")

        directory = tempfile.mkdtemp(prefix="kur1ous_combo_")
        try:
            if model_path is not None:
                model = Model.load(model_path)
                geometry_source = geometry_path_for(model_path)
                geometry = None
                if os.path.isfile(geometry_source):
                    with open(geometry_source, "rb") as handle:
                        geometry = handle.read()
            else:
                meshes = list(self.iter_meshes(selection))
                valid = []
                for mesh in meshes:
                    geo = self.mesh_geometry(mesh)
                    verts, offsets, indices = geo[0], geo[1], geo[2]
                    if len(offsets) < 2 or len(indices) == 0:
                        if len(meshes) > 1:
                            warnings.warn(
                                f"skipping {self.mesh_name(mesh)!r}: no polygons to export",
                                stacklevel=2,
                            )
                            continue
                        require_polygons(self.mesh_name(mesh), offsets, indices)
                    valid.append((mesh, *geo))
                if not valid:
                    raise ValueError("no polygons found in any selected mesh (nothing to export)")

                if len(valid) == 1:
                    mesh, verts, offsets, indices, corner_uvs, slot_names, face_slots = valid[0]
                    native = _ensure_native()
                    world = list(self.world_matrix(mesh))
                    encoded, digest = native.encode_geometry(
                        verts,
                        self.bake_matrix(mesh, world, True),
                        offsets,
                        indices,
                        encoding,
                        corner_uvs,
                        None if face_slots is None else array("i", face_slots),
                    )
                    geometry = bytes(encoded)
                    model = Model(
                        name=self.mesh_name(mesh),
                        material_slots=slot_names,
                        geometry_hash=bytes(digest),
                        geometry_size=len(geometry),
                    )
                else:
                    if not merge:
                        raise ValueError(
                            f"a combo names one model, but the selection holds {len(valid)} meshes "
                            "(pass merge=True to combine them)"
                        )
                    stem = os.path.splitext(os.path.basename(path))[0]
                    model, geometry = _merge_meshes_to_model(
                        self, valid, name or stem, encoding
                    )

            if look_path is not None:
                look = Look.load(look_path)
                materials = _look_materials(look, look_path)
            else:
                captured = os.path.join(directory, "look.krsz")
                store = self.export_look(
                    captured, selection=selection, texture_directory=texture_directory
                )
                look = Look.load(captured)
                resolved = [store.resolve(binding.material_hash) for binding in look.bindings]
                materials = (
                    [] if any(material is None for material in resolved) else list(resolved)
                )

            light = LightRig.load(light_path) if light_path is not None else None

            data = Combo.bundle(
                name or model.name,
                model,
                look,
                light,
                geometry=geometry,
                materials=materials or None,
            )
            with open(path, "wb") as handle:
                handle.write(data)
            return Combo.decode(data)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def import_camera(self, path):
        """Create every camera a `.krscam` describes; returns ``{camera name: node}``."""
        from kur1ous.camera import CameraRig

        rig = CameraRig.load(path)
        return {camera.name: self.create_camera(camera, camera.name) for camera in rig.cameras}

    def export_camera(self, path, selection=None, name=None):
        """Write the selected cameras as a `.krscam`; returns the :class:`CameraRig`.

        Reading is the host's job, because every host states a focal length, a film back and a
        clip range differently. What they share is in :mod:`kur1ous.dcc.camera`, and a camera's
        placement needs nothing new: it is the same canonical convention as a layout, converted
        with ``scene_matrix_to_canonical``.
        """
        from kur1ous.camera import CameraRig

        nodes = list(self.iter_cameras(selection))
        rig = CameraRig(
            name=name or os.path.splitext(os.path.basename(path))[0],
            cameras=[self.read_camera(node) for node in nodes],
        )
        rig.save(path)
        return rig

    def import_light(self, path):
        """Create every light a `.krsx` describes; returns ``{light name: node}``."""
        from kur1ous.light import LightRig

        rig = LightRig.load(path)
        return {light.name: self.create_light(light, light.name) for light in rig.lights}

    def export_light(self, path, selection=None, name=None):
        """Write the selected lights as a `.krsx`; returns the :class:`LightRig`."""
        from kur1ous.light import LightRig

        nodes = list(self.iter_lights(selection))
        rig = LightRig(
            name=name or os.path.splitext(os.path.basename(path))[0],
            lights=[self.read_light(node) for node in nodes],
        )
        rig.save(path)
        return rig


def quaternion_matrix(quaternion):
    """A canonical row-major 4x4 from `(w, x, y, z)`, translation in the fourth column."""
    w, x, y, z = quaternion
    return [
        1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y), 0.0,
        2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x), 0.0,
        2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def posed_transform(pose, target, rest):
    """A joint's canonical local transform from a clip pose.

    A channel the clip names overrides; a channel it does not comes from the joint's rest
    translation, rotation and scale. That matters: a clip animating only `rotations.qy` must
    rotate the joint where it stands rather than move it to the origin or strip rest scale.
    """
    from kur1ous.dcc._bake import column_length, quaternion_from_matrix

    def value(channel, fallback):
        return float(pose.get((target, channel), fallback))

    rest_scale = (
        column_length((rest[0], rest[4], rest[8])),
        column_length((rest[1], rest[5], rest[9])),
        column_length((rest[2], rest[6], rest[10])),
    )
    rest_quat = quaternion_from_matrix(rest, rest_scale)

    translation = [
        value("translations.x", rest[3]),
        value("translations.y", rest[7]),
        value("translations.z", rest[11]),
    ]
    quaternion = (
        value("rotations.qw", rest_quat[0]),
        value("rotations.qx", rest_quat[1]),
        value("rotations.qy", rest_quat[2]),
        value("rotations.qz", rest_quat[3]),
    )
    norm = sum(component * component for component in quaternion) ** 0.5
    if norm > 0.0:
        quaternion = tuple(component / norm for component in quaternion)
    else:
        quaternion = (1.0, 0.0, 0.0, 0.0)
    scale = (
        value("scales.x", rest_scale[0]),
        value("scales.y", rest_scale[1]),
        value("scales.z", rest_scale[2]),
    )

    matrix = quaternion_matrix(quaternion)
    for column in range(3):
        for row in range(3):
            matrix[row * 4 + column] *= scale[column]
    matrix[3], matrix[7], matrix[11] = translation
    return matrix


def camera_at(camera, transform):
    """A copy of ``camera`` placed at ``transform`` — the layout decides where, the rig what."""
    from kur1ous.camera import Camera

    placed = Camera(
        name=camera.name,
        kind=camera.kind,
        focal_length=camera.focal_length,
        sensor_width=camera.sensor_width,
        near_clip=camera.near_clip,
        far_clip=camera.far_clip,
    )
    placed.transform = list(transform)
    return placed


#: Registered plugins, by host name.
_PLUGINS: Dict[str, Type[DccPlugin]] = {}


def register(plugin: Type[DccPlugin]) -> Type[DccPlugin]:
    """Register a plugin class under its ``name``; usable as a class decorator."""
    if not plugin.name or plugin.name == DccPlugin.name:
        raise ValueError("a plugin must set its own `name`")
    _PLUGINS[plugin.name] = plugin
    return plugin


def plugins() -> Dict[str, Type[DccPlugin]]:
    """Every registered plugin class, by host name."""
    return dict(_PLUGINS)


def plugin_for(host: str) -> DccPlugin:
    """Instantiate the plugin registered for ``host``.

    Imports ``kur1ous.dcc.<host>`` first if it has not been imported yet, because that
    module is what registers itself — so a caller only has to know the host's name.
    """
    if host not in _PLUGINS:
        try:
            importlib.import_module(f"kur1ous.dcc.{host}")
        except ImportError as exc:
            raise ValueError(
                f"no kur1ous plugin for {host!r}: {exc}; known: "
                + ", ".join(sorted(_PLUGINS))
            ) from exc
    if host not in _PLUGINS:
        raise ValueError(
            "kur1ous.dcc.%s did not register a plugin; known: %s"
            % (host, ", ".join(sorted(_PLUGINS)))
        )
    return _PLUGINS[host]()


def load(host: Optional[str] = None) -> DccPlugin:
    """The plugin for the running host, detecting the host when it is not given.

    Detection is by which host module is importable, which is the same question the
    integrations already ask themselves when they reach for ``maya.cmds`` or ``bpy``. Pass
    ``host`` when the caller already knows and detection would be wasteful or ambiguous.
    """
    if host:
        return plugin_for(host)
    for module, name in (
        ("maya", "maya"),
        ("bpy", "blender"),
        ("pymxs", "max"),
        ("hou", "houdini"),
    ):
        try:
            importlib.import_module(module)
        except ImportError:
            continue
        return plugin_for(name)
    raise ValueError(
        "not running inside a supported host; pass host= one of " + ", ".join(sorted(_PLUGINS))
    )


def _merge_meshes_to_model(plugin, items, model_name, encoding):
    """Merge multiple extracted meshes into a single canonical Model + encoded geometry."""
    from kur1ous import _ensure_native
    from kur1ous.model import Model

    global_slots: List[str] = []
    slot_to_idx: Dict[str, int] = {}

    def _slot_index(slot_name: str) -> int:
        key = slot_name or "default"
        idx = slot_to_idx.get(key)
        if idx is None:
            idx = len(global_slots)
            global_slots.append(key)
            slot_to_idx[key] = idx
        return idx

    any_uvs = any(item[4] is not None for item in items)
    any_slots = any(bool(item[5]) for item in items)
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        np = None

    if np is not None:
        all_verts = []
        all_indices = []
        all_totals = []
        all_uvs = []
        all_face_slots = []
        vert_offset = 0
        total_polys = 0
        for mesh, verts, offsets, indices, corner_uvs, slot_names, face_slots in items:
            v = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
            world = list(plugin.world_matrix(mesh))
            mat = np.asarray(plugin.bake_matrix(mesh, world, True), dtype=np.float32).reshape(4, 4)
            v_canon = v @ mat[:3, :3].T + mat[:3, 3]
            all_verts.append(v_canon.astype(np.float32, copy=False))

            off = np.asarray(offsets, dtype=np.int32)
            idx = np.asarray(indices, dtype=np.int32) + vert_offset
            totals = np.diff(off)
            all_indices.append(idx)
            all_totals.append(totals)

            if any_uvs:
                if corner_uvs is not None:
                    all_uvs.append(np.asarray(corner_uvs, dtype=np.float32))
                else:
                    all_uvs.append(np.zeros(len(idx) * 2, dtype=np.float32))

            if any_slots:
                poly_count = len(totals)
                if slot_names:
                    local_map = np.asarray([_slot_index(sn) for sn in slot_names], dtype=np.int32)
                    if face_slots is not None and len(face_slots) == poly_count:
                        local_idx = np.clip(np.asarray(face_slots, dtype=np.int32), 0, len(slot_names) - 1)
                        all_face_slots.append(local_map[local_idx])
                    else:
                        all_face_slots.append(np.full(poly_count, local_map[0], dtype=np.int32))
                else:
                    fb_idx = _slot_index("default")
                    all_face_slots.append(np.full(poly_count, fb_idx, dtype=np.int32))

            vert_offset += len(v)
            total_polys += len(totals)

        verts_flat = np.concatenate(all_verts, axis=0).reshape(-1)
        merged_indices = np.concatenate(all_indices, axis=0)
        merged_totals = np.concatenate(all_totals, axis=0)
        merged_offsets = np.empty(total_polys + 1, dtype=np.int32)
        merged_offsets[0] = 0
        np.cumsum(merged_totals, out=merged_offsets[1:])
        merged_uvs = np.concatenate(all_uvs, axis=0) if any_uvs else None
        merged_face_slots = np.concatenate(all_face_slots, axis=0) if any_slots else None
    else:
        verts_flat = []
        merged_indices = []
        merged_offsets = [0]
        merged_uvs = [] if any_uvs else None
        merged_face_slots = [] if any_slots else None
        vert_offset = 0
        for mesh, verts, offsets, indices, corner_uvs, slot_names, face_slots in items:
            raw_v = [float(x) for x in verts]
            world = list(plugin.world_matrix(mesh))
            m = plugin.bake_matrix(mesh, world, True)
            for i in range(0, len(raw_v), 3):
                x, y, z = raw_v[i], raw_v[i + 1], raw_v[i + 2]
                verts_flat.extend((
                    m[0] * x + m[1] * y + m[2] * z + m[3],
                    m[4] * x + m[5] * y + m[6] * z + m[7],
                    m[8] * x + m[9] * y + m[10] * z + m[11],
                ))
            raw_off = [int(x) for x in offsets]
            raw_idx = [int(x) for x in indices]
            for j in range(1, len(raw_off)):
                merged_offsets.append(merged_offsets[-1] + (raw_off[j] - raw_off[j - 1]))
            merged_indices.extend(i + vert_offset for i in raw_idx)
            if merged_uvs is not None:
                if corner_uvs is not None:
                    merged_uvs.extend(float(x) for x in corner_uvs)
                else:
                    merged_uvs.extend(0.0 for _ in range(len(raw_idx) * 2))
            if merged_face_slots is not None:
                poly_count = max(0, len(raw_off) - 1)
                if slot_names:
                    local_map = [_slot_index(sn) for sn in slot_names]
                    if face_slots is not None and len(face_slots) == poly_count:
                        for fidx in face_slots:
                            clamped = max(0, min(len(slot_names) - 1, int(fidx)))
                            merged_face_slots.append(local_map[clamped])
                    else:
                        merged_face_slots.extend([local_map[0]] * poly_count)
                else:
                    fb_idx = _slot_index("default")
                    merged_face_slots.extend([fb_idx] * poly_count)
            vert_offset += len(raw_v) // 3

    native = _ensure_native()
    if np is None:
        verts_arg = array("f", verts_flat)
        offsets_arg = array("i", merged_offsets)
        indices_arg = array("i", merged_indices)
        uvs_arg = None if merged_uvs is None else array("f", merged_uvs)
    else:
        verts_arg = verts_flat
        offsets_arg = merged_offsets
        indices_arg = merged_indices
        uvs_arg = merged_uvs
    encoded, digest = native.encode_geometry(
        verts_arg,
        IDENTITY,
        offsets_arg,
        indices_arg,
        encoding,
        uvs_arg,
        None if merged_face_slots is None else array("i", merged_face_slots),
    )
    geometry = bytes(encoded)
    model = Model(
        name=model_name,
        material_slots=global_slots,
        geometry_hash=bytes(digest),
        geometry_size=len(geometry),
    )
    return model, geometry


def _look_materials(look, look_path):
    """The materials a look binds, in binding order, from the store written beside it.

    `export_look` writes them to `<look stem>_materials/`, so a look that travelled with its store can
    have those payloads embedded in a combo without the caller naming them. A missing store, or a
    binding that does not resolve, yields an empty list: a partial set would misalign the look's
    slots, which is worse than embedding none.
    """
    from kur1ous.store import MaterialStore

    look_directory = os.path.dirname(os.path.abspath(look_path))
    stem = os.path.splitext(os.path.basename(look_path))[0]
    # `export_look` writes a `<stem>_materials/` store beside the look; fixtures and hand-built
    # stores keep the payloads in the look's own directory. Either is a complete set or none is.
    for directory in (os.path.join(look_directory, stem + "_materials"), look_directory):
        if not os.path.isdir(directory):
            continue
        store = MaterialStore(directory)
        resolved = [store.resolve(binding.material_hash) for binding in look.bindings]
        if all(material is not None for material in resolved):
            return list(resolved)
    return []
