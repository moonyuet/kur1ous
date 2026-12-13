"""Material-slot assignment: bind a look (``.krsz``) to a model (``.krsm``).

This is the DCC-independent half of "assign a look". It decides *what* should be
assigned — and reports everything that does not line up — so a DCC integration can
apply the result, or refuse to, without guessing. The integration only has to walk
:attr:`ModelAssignment.slots` and create a shader per entry.

The matching rules are deliberately small and explicit:

1. **Exact** — the model slot name equals the look's binding slot name. Always
   wins, and is the only rule when ``case_insensitive`` is off.
2. **Case-insensitive** (default on) — after stripping and lowercasing both
   names. Applied only when exactly one binding matches: a slot that several
   bindings match is reported as a conflict and left unassigned rather than
   guessed at.
3. **First binding wins** — if a look binds the same slot twice, the first entry
   is used and the slot is reported as a duplicate.

A look may legitimately cover several models and carry bindings for slots a given
model does not have, so per-target ``unused`` bindings are reported but do not by
themselves make that target incomplete. Missing slots, conflicts, duplicates and
layout nodes whose model was not supplied do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .look import Look, MaterialBinding, TextureRef
from .model import Model

__all__ = [
    "Assigner",
    "AssignmentError",
    "AssignmentReport",
    "MatchPolicy",
    "ModelAssignment",
    "SlotAssignment",
    "UnresolvedTarget",
    "plan_assignments",
    "plan_for_layout",
]

_EXACT = "exact"
_CASE_INSENSITIVE = "case-insensitive"


class AssignmentError(ValueError):
    """Raised by strict assignment when a look cannot be applied cleanly."""


@dataclass(frozen=True)
class MatchPolicy:
    """How look bindings are matched to model slots.

    ``case_insensitive`` adds the documented fallback described in the module
    docstring. ``strict`` turns any reported problem into an
    :class:`AssignmentError` instead of returning a report to inspect.
    """

    case_insensitive: bool = True
    strict: bool = False

    @staticmethod
    def normalize(name: str) -> str:
        """The one normalisation used by the case-insensitive fallback."""
        return name.strip().lower()


DEFAULT_POLICY = MatchPolicy()


@dataclass(frozen=True)
class SlotAssignment:
    """One resolved ``model slot <- look binding`` pair."""

    slot: str  # the model's slot: what a DCC assigns the material to
    binding_slot: str  # the look's slot name it was matched from
    matched_by: str  # ``"exact"`` or ``"case-insensitive"``
    material_hash: bytes  # 32-byte content address
    textures: Tuple[TextureRef, ...] = ()

    @property
    def material(self) -> str:
        """The material content address as lowercase hex."""
        return self.material_hash.hex()

    def textures_by_channel(self) -> Dict[str, str]:
        """Return ``channel -> texture hash (hex)`` in the look's order."""
        return {texture.channel: texture.texture_hash.hex() for texture in self.textures}

    def to_dict(self) -> Dict[str, object]:
        return {
            "slot": self.slot,
            "binding_slot": self.binding_slot,
            "matched_by": self.matched_by,
            "material_hash": self.material,
            "textures": [
                {"channel": t.channel, "texture_hash": t.texture_hash.hex()}
                for t in self.textures
            ],
        }


@dataclass
class ModelAssignment:
    """Everything one look does to one model, at one layout node if any."""

    model: str
    model_slots: List[str] = field(default_factory=list)
    node: Optional[str] = None
    slots: List[SlotAssignment] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    unused: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    duplicates: List[str] = field(default_factory=list)

    @property
    def assigned(self) -> Dict[str, str]:
        """Return ``slot -> material hash (hex)``, the shape callers had before."""
        return {entry.slot: entry.material for entry in self.slots}

    @property
    def unassigned(self) -> List[str]:
        """Model slots left without a material: missing plus conflicted."""
        taken = {entry.slot for entry in self.slots}
        return [slot for slot in self.model_slots if slot not in taken]

    @property
    def complete(self) -> bool:
        """True when no slot is missing, ambiguous or duplicated."""
        return not (self.missing or self.conflicts or self.duplicates)

    def problems(self) -> List[str]:
        """Human-readable problems, in a stable order."""
        out = [f"missing slot: {slot}" for slot in self.missing]
        out.extend(self.conflicts)
        out.extend(f"duplicate binding for slot: {slot}" for slot in self.duplicates)
        out.extend(f"unused binding for slot: {slot}" for slot in self.unused)
        return out

    def to_dict(self) -> Dict[str, object]:
        return {
            "model": self.model,
            "node": self.node,
            "complete": self.complete,
            "slots": [entry.to_dict() for entry in self.slots],
            "missing": list(self.missing),
            "unused": list(self.unused),
            "conflicts": list(self.conflicts),
            "duplicates": list(self.duplicates),
        }


@dataclass(frozen=True)
class UnresolvedTarget:
    """A layout node whose model was not supplied to the planner."""

    node: str
    model: str
    reason: str

    def to_dict(self) -> Dict[str, object]:
        return {"node": self.node, "model": self.model, "reason": self.reason}


def _target_label(target: ModelAssignment) -> str:
    """A short, unambiguous name for one target in messages."""
    if target.node is None:
        return f"model {target.model!r}"
    if target.node == target.model:
        return repr(target.node)
    return f"{target.node!r} (model {target.model!r})"


def _unresolved_message(item: UnresolvedTarget) -> str:
    """One line explaining a placement that could not be planned."""
    if item.model:
        return f"{item.node}: model {item.model!r} {item.reason}"
    return f"{item.node}: {item.reason}"


@dataclass
class AssignmentReport:
    """The whole plan: one target per model, plus anything left unresolved."""

    look: str
    targets: List[ModelAssignment] = field(default_factory=list)
    unresolved: List[UnresolvedTarget] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True when every target is complete and every placement resolved."""
        return not self.unresolved and all(target.complete for target in self.targets)

    @property
    def assigned(self) -> Dict[str, Dict[str, str]]:
        """Return ``target key -> {slot: material hash}``.

        The key is the layout node when there is one, otherwise the model name.
        """
        return {target.node or target.model: target.assigned for target in self.targets}

    def problems(self) -> List[str]:
        """Every problem in the plan, prefixed with the target it belongs to."""
        out: List[str] = []
        for target in self.targets:
            out.extend(f"{_target_label(target)}: {problem}" for problem in target.problems())
        out.extend(_unresolved_message(item) for item in self.unresolved)
        return out

    def raise_if_incomplete(self) -> None:
        """Raise :class:`AssignmentError` if anything is wrong with the plan."""
        if self.complete:
            return
        problems = self.problems()
        if problems:
            raise AssignmentError(
                f"look {self.look!r} does not fit cleanly:\n  " + "\n  ".join(problems)
            )

    def format(self) -> str:
        """A readable, deterministic summary for logs and the CLI."""
        lines = [f"look {self.look!r}: {len(self.targets)} target(s)"]
        for target in self.targets:
            state = "complete" if target.complete else "INCOMPLETE"
            lines.append(f"  {_target_label(target)}  [{state}]")
            for entry in target.slots:
                textures = ", ".join(t.channel for t in entry.textures) or "no textures"
                via = "" if entry.matched_by == _EXACT else f" (via {entry.matched_by} {entry.binding_slot!r})"
                lines.append(f"    {entry.slot} <- material {entry.material} [{textures}]{via}")
            for problem in target.problems():
                lines.append(f"    ! {problem}")
        for item in self.unresolved:
            lines.append(f"  ! {_unresolved_message(item)}")
        return "\n".join(lines)

    def __str__(self) -> str:
        """Print as the readable report, so ``print(report)`` is useful in a DCC."""
        return self.format()

    def to_dict(self) -> Dict[str, object]:
        return {
            "look": self.look,
            "complete": self.complete,
            "targets": [target.to_dict() for target in self.targets],
            "unresolved": [item.to_dict() for item in self.unresolved],
        }


def _index_bindings(
    look: Look, policy: MatchPolicy
) -> Tuple[Dict[str, MaterialBinding], Dict[str, List[MaterialBinding]], List[str]]:
    """Index the look's bindings, keeping the first per slot and noting repeats."""
    exact: Dict[str, MaterialBinding] = {}
    duplicates: List[str] = []
    for binding in look.bindings:
        if binding.slot in exact:
            if binding.slot not in duplicates:
                duplicates.append(binding.slot)
            continue
        exact[binding.slot] = binding

    loose: Dict[str, List[MaterialBinding]] = {}
    if policy.case_insensitive:
        for binding in exact.values():
            loose.setdefault(policy.normalize(binding.slot), []).append(binding)
    return exact, loose, duplicates


def assign_model(
    model: Model,
    look: Look,
    policy: MatchPolicy = DEFAULT_POLICY,
    node: Optional[str] = None,
) -> ModelAssignment:
    """Match ``look`` against one ``model``, reporting anything that does not fit."""
    exact, loose, duplicates = _index_bindings(look, policy)

    entries: List[SlotAssignment] = []
    missing: List[str] = []
    conflicts: List[str] = []
    used: List[str] = []

    for slot in model.material_slots:
        binding = exact.get(slot)
        matched_by = _EXACT
        if binding is None and policy.case_insensitive:
            candidates = loose.get(policy.normalize(slot), [])
            if len(candidates) == 1:
                binding = candidates[0]
                matched_by = _CASE_INSENSITIVE
            elif len(candidates) > 1:
                names = ", ".join(repr(candidate.slot) for candidate in candidates)
                conflicts.append(
                    f"slot {slot!r} matches several bindings ({names}); left unassigned"
                )
                continue
        if binding is None:
            missing.append(slot)
            continue
        used.append(binding.slot)
        entries.append(
            SlotAssignment(
                slot=slot,
                binding_slot=binding.slot,
                matched_by=matched_by,
                material_hash=binding.material_hash,
                textures=tuple(binding.textures),
            )
        )

    unused = [slot for slot in exact if slot not in used]
    return ModelAssignment(
        model=model.name,
        model_slots=list(model.material_slots),
        node=node,
        slots=entries,
        missing=missing,
        unused=unused,
        conflicts=conflicts,
        duplicates=duplicates,
    )


def plan_assignments(
    look: Look,
    models: Sequence[Model],
    policy: MatchPolicy = DEFAULT_POLICY,
) -> AssignmentReport:
    """Assign one look to each model in ``models``.

    In strict mode this raises :class:`AssignmentError` as soon as the plan has
    any problem, so a caller cannot half-apply a look.
    """
    report = AssignmentReport(
        look=look.name,
        targets=[assign_model(model, look, policy) for model in models],
    )
    if policy.strict:
        report.raise_if_incomplete()
    return report


def plan_for_layout(
    look: Look,
    layout,
    models_by_name: Dict[str, Model],
    policy: MatchPolicy = DEFAULT_POLICY,
) -> AssignmentReport:
    """Assign one look across the placements of a ``.krsly`` layout.

    Every node that references a model gets its own target, keyed by node name, so
    the same model placed twice is planned twice. A node whose model was not
    supplied is reported in ``unresolved`` instead of being skipped silently.
    """
    targets: List[ModelAssignment] = []
    unresolved: List[UnresolvedTarget] = []

    for entry in layout.nodes:
        if entry.model is None:
            unresolved.append(
                UnresolvedTarget(node=entry.name, model="", reason="node has no model")
            )
            continue
        model = models_by_name.get(entry.model)
        if model is None:
            unresolved.append(
                UnresolvedTarget(node=entry.name, model=entry.model, reason="was not supplied")
            )
            continue
        targets.append(assign_model(model, look, policy, node=entry.name))

    report = AssignmentReport(look=look.name, targets=targets, unresolved=unresolved)
    if policy.strict:
        report.raise_if_incomplete()
    return report


class Assigner:
    """Map one model's material slots to one look's bindings.

    ``assigned()`` and ``missing()`` are the original entry points and keep their
    behaviour; :meth:`plan` and :meth:`report` expose the richer form.
    """

    def __init__(
        self,
        model: Model,
        look: Look,
        policy: MatchPolicy = DEFAULT_POLICY,
        node: Optional[str] = None,
    ) -> None:
        self.model = model
        self.look = look
        self.policy = policy
        self.node = node
        self._assignment = assign_model(model, look, policy, node=node)

    def assigned(self) -> Dict[str, str]:
        """Return a ``slot -> material hash (hex)`` map."""
        return self._assignment.assigned

    def missing(self) -> List[str]:
        """Return model slots that have no matching look binding."""
        return list(self._assignment.missing)

    def plan(self) -> ModelAssignment:
        """Return the full assignment for this model, including problems."""
        return self._assignment

    def report(self) -> str:
        """Return a readable summary of this model's assignment."""
        return AssignmentReport(look=self.look.name, targets=[self._assignment]).format()
