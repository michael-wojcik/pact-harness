"""Gate matrix: the declared baseline, the promotion policy, and doctor checks.

G-10's failure mode is a gate that is declared enforceable without evidence. The
matrix is the one place that claim is written down, and the doctor plus the
conformance test read the same file. Two rules keep it honest:

* the matrix is the DECLARED baseline, not the runtime truth. Runtime mode lives
  in the DSH profile patch and activation record, or Kimi's validated managed
  global mode; the doctor compares the two and warns on drift (design A4);
* a row may say `enforce` only with `parity: proven` and at least one witness.
  A row that is not proven is not promotable, and names the specific predicate
  it still fails in `promotion.blockedBy`.

The module is deliberately declaration-driven: every check reads the matrix or
the vendored hook registry, never a second hand-maintained list. Hook rows are
cross-checked against `hooks/hooks.json` by hook name, event and matcher; a row
whose registration moved fails instead of silently describing a gate that no
longer exists.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..adapters.registry import normalize_adapter_id
from ..errors import PactHarnessError
from ..runtime.manifest import MANIFEST_BY_KIND
from ..runtime.matchers import MatcherSyntaxError, matcher_tokens, parse_matcher
from ..runtime.registry import HookRegistry

#: Where the SSOT lives, relative to a harness checkout.
GATE_MATRIX_RELATIVE = Path("docs") / "conformance" / "gate-matrix.json"

#: The markers the rendered table is found between in docs/platforms/dsh.md.
BEGIN_MARKER = "<!-- gate-matrix:begin -->"
END_MARKER = "<!-- gate-matrix:end -->"

#: The exact fields a matrix row may carry (FIX 9: a typo fails, not drops).
_ROW_KEYS = frozenset(
    {
        "gate",
        "kind",
        "hook",
        "module",
        "event",
        "matcher",
        "control",
        "reads",
        "emitter",
        "mode",
        "parity",
        "witness",
        "sideEffects",
        "promotion",
    }
)

KINDS = frozenset({"hook", "policy"})
CONTROLS = frozenset({"deny", "ask", "block", "steer", "none"})
MODES = frozenset({"off", "shadow", "enforce"})
PARITIES = frozenset({"proven", "input", "absent", "blocked"})
EVENTS_WITH_CONTROL = frozenset({"PreToolUse", "Stop", "SubagentStop"})

#: Gates whose vendored module reads a PACT_* mode knob. An absent entry means no
#: conflict is modelled: a gate is never guessed to have an environment knob, and
#: a blanket PACT_* scan is deliberately NOT performed (it would false-positive on
#: PACT_MANAGED / PACT_MEMORY / PACT_SESSION_DIR, which are not mode selectors).
#: Evidence: hooks/shared/pact_config.py:63-86 (consumer "hook"), read by
#: dispatch_gate.py:219 and handoff_ordering_gate.py:112.
GATE_ENV_VARS: Mapping[str, str] = {
    "dispatch_gate": "PACT_DISPATCH_INLINE_MISSION_MODE",
    "handoff_ordering_gate": "PACT_DISPATCH_VARIETY_MODE",
}

#: Values that weaken the gate relative to the bridge's enforce mode. Both knobs
#: use warn|deny|shadow, and deny is the strongest value.
_WEAKENING_ENV_VALUES = frozenset({"warn", "shadow"})


class GateMatrixError(PactHarnessError):
    """The gate matrix is missing, malformed, or contradicts the registry."""


@dataclass(frozen=True, slots=True)
class Emitter:
    """One event kind the gate's verdict rides, and the DSH hook it subscribes to."""

    kind: str
    dsh_hook: str

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view."""
        return {"kind": self.kind, "dshHook": self.dsh_hook}


@dataclass(frozen=True, slots=True)
class Promotion:
    """Whether a gate may be promoted, and the predicates/blockers still open."""

    eligible: bool
    blocked_by: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view."""
        return {"eligible": self.eligible, "blockedBy": list(self.blocked_by)}


@dataclass(frozen=True, slots=True)
class GateRow:
    """One gate or policy row of the matrix."""

    gate: str
    kind: str
    hook: str | None
    module: str
    events: tuple[str, ...]
    matcher: str | None
    control: str
    reads: tuple[str, ...]
    emitters: tuple[Emitter, ...]
    mode: str
    parity: str
    witness: tuple[str, ...]
    side_effects: tuple[str, ...]
    promotion: Promotion

    @property
    def event(self) -> str | tuple[str, ...]:
        """The event as the matrix file carries it: a string when single."""
        return self.events[0] if len(self.events) == 1 else self.events

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view, inverse of the file shape."""
        emitter: object = (
            self.emitters[0].to_dict()
            if len(self.emitters) == 1
            else [item.to_dict() for item in self.emitters]
        )
        return {
            "gate": self.gate,
            "kind": self.kind,
            "hook": self.hook,
            "module": self.module,
            "event": list(self.events) if len(self.events) > 1 else self.event,
            "matcher": self.matcher,
            "control": self.control,
            "reads": list(self.reads),
            "emitter": emitter,
            "mode": self.mode,
            "parity": self.parity,
            "witness": list(self.witness),
            "sideEffects": list(self.side_effects),
            "promotion": self.promotion.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class GateMatrix:
    """The parsed SSOT."""

    rows: tuple[GateRow, ...]
    source: Path | None = None
    schema_version: int = 1
    policy_rules: tuple[dict[str, str], ...] = ()
    enforce_requires: str = "proven"

    @property
    def by_id(self) -> dict[str, GateRow]:
        """Rows keyed by gate id."""
        return {row.gate: row for row in self.rows}

    def gates(self) -> tuple[GateRow, ...]:
        """The hook rows."""
        return tuple(row for row in self.rows if row.kind == "hook")

    def policies(self) -> tuple[GateRow, ...]:
        """The policy rows."""
        return tuple(row for row in self.rows if row.kind == "policy")

    def gate_ids(self) -> tuple[str, ...]:
        """Every id the mode table may name, in matrix order."""
        return tuple(row.gate for row in self.rows)

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for tests and mutation fixtures."""
        return {
            "schemaVersion": self.schema_version,
            "promotionPolicy": {
                "id": "P1-P6",
                "enforceRequires": self.enforce_requires,
                "rules": [dict(rule) for rule in self.policy_rules],
            },
            "rows": [row.to_dict() for row in self.rows],
        }


@dataclass(frozen=True, slots=True)
class GateMode:
    """One row with the runtime mode the doctor reports."""

    gate: str
    kind: str
    events: tuple[str, ...]
    control: str
    mode: str
    source: str
    parity: str
    eligible: bool
    evidence: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the doctor."""
        return {
            "gate": self.gate,
            "kind": self.kind,
            "event": list(self.events),
            "control": self.control,
            "mode": self.mode,
            "source": self.source,
            "parity": self.parity,
            "eligible": self.eligible,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class GateReport:
    """The evidence the doctor and the conformance test share."""

    rows: tuple[GateMode, ...]
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    enforced: tuple[str, ...]
    ineligible: int
    policy_rules: tuple[dict[str, str], ...] = ()
    source: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The doctor JSON block."""
        return {
            "rows": [row.to_dict() for row in self.rows],
            "enforced": list(self.enforced),
            "ineligible": self.ineligible,
            "policy": [dict(rule) for rule in self.policy_rules],
            "failures": list(self.failures),
            "warnings": list(self.warnings),
            "source": self.source,
        }


def harness_matrix_path(harness_root: Path, adapter_id: str = "dsh") -> Path:
    """The matrix path for one adapter inside a harness checkout."""
    adapter_id = normalize_adapter_id(adapter_id)
    if adapter_id == "dsh":
        return Path(harness_root) / GATE_MATRIX_RELATIVE
    return (
        Path(harness_root)
        / "docs"
        / "conformance"
        / f"{adapter_id}-gate-matrix.json"
    )


def load_matrix(path: Path) -> GateMatrix:
    """Read and structurally validate one matrix file.

    Structural problems raise here (a malformed matrix is an unusable SSOT);
    semantic claims that can be contradicted by evidence (an enforce row without
    parity) are REPORTED by :func:`evaluate_matrix` so the doctor can print them
    and the mutation test can assert the failure string.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise GateMatrixError(f"gate matrix missing: {path}") from exc
    except (OSError, ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise GateMatrixError(f"gate matrix unreadable: {path}: {exc}") from exc
    return matrix_from_dict(raw, source=path)


def matrix_from_dict(payload: Any, *, source: Path | None = None) -> GateMatrix:
    """Build a matrix from its JSON shape, validating every field."""
    if not isinstance(payload, dict):
        raise GateMatrixError("gate matrix must be a JSON object")
    version = payload.get("schemaVersion")
    if not isinstance(version, int) or isinstance(version, bool):
        raise GateMatrixError("gate matrix schemaVersion must be an integer")
    policy_raw = payload.get("promotionPolicy")
    if not isinstance(policy_raw, dict):
        raise GateMatrixError("gate matrix promotionPolicy must be an object")
    rules_raw = policy_raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise GateMatrixError("gate matrix promotionPolicy.rules must be a non-empty array")
    rules: list[dict[str, str]] = []
    for item in rules_raw:
        if not isinstance(item, dict):
            raise GateMatrixError("promotionPolicy rule must be an object")
        rule = {key: str(item.get(key) or "") for key in ("id", "name", "requires")}
        if not all(rule.values()):
            raise GateMatrixError("promotionPolicy rule needs id, name and requires")
        rules.append(rule)
    enforce_requires = str(policy_raw.get("enforceRequires") or "proven")
    if enforce_requires not in PARITIES:
        raise GateMatrixError(f"promotionPolicy.enforceRequires is not a parity: {enforce_requires!r}")
    rows_raw = payload.get("rows")
    if not isinstance(rows_raw, list) or not rows_raw:
        raise GateMatrixError("gate matrix rows must be a non-empty array")
    rows: list[GateRow] = []
    seen: set[str] = set()
    for index, raw_row in enumerate(rows_raw):
        row = _row_from_dict(raw_row, index)
        if row.gate in seen:
            raise GateMatrixError(f"duplicate gate row: {row.gate}")
        seen.add(row.gate)
        rows.append(row)
    return GateMatrix(
        rows=tuple(rows),
        source=source,
        schema_version=version,
        policy_rules=tuple(rules),
        enforce_requires=enforce_requires,
    )


def _require_string(raw: Mapping[str, Any], key: str, where: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise GateMatrixError(f"{where}: {key} must be a non-empty string")
    return value


def _string_list(raw: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise GateMatrixError(f"{where}: {key} must be an array of strings")
    return tuple(value)


def _events(raw: Mapping[str, Any], where: str) -> tuple[str, ...]:
    value = raw.get("event")
    if isinstance(value, str) and value.strip():
        return (value,)
    if isinstance(value, list) and value and all(isinstance(item, str) and item.strip() for item in value):
        return tuple(value)
    raise GateMatrixError(f"{where}: event must be a string or a non-empty array of strings")


def _emitters(raw: Mapping[str, Any], where: str) -> tuple[Emitter, ...]:
    value = raw.get("emitter")
    items = value if isinstance(value, list) else [value]
    if not items:
        raise GateMatrixError(f"{where}: emitter must be an object or a non-empty array")
    emitters: list[Emitter] = []
    for item in items:
        if not isinstance(item, dict):
            raise GateMatrixError(f"{where}: emitter entry must be an object")
        kind = item.get("kind")
        hook = item.get("dshHook")
        if not isinstance(kind, str) or not kind.strip():
            raise GateMatrixError(f"{where}: emitter.kind must be a non-empty string")
        if not isinstance(hook, str) or not hook.strip():
            raise GateMatrixError(f"{where}: emitter.dshHook must be a non-empty string")
        emitters.append(Emitter(kind=kind, dsh_hook=hook))
    return tuple(emitters)


def _row_from_dict(raw: Any, index: int) -> GateRow:
    where = f"row {index}"
    if not isinstance(raw, dict):
        raise GateMatrixError(f"{where}: must be an object")
    gate = _require_string(raw, "gate", where)
    where = f"row {gate}"
    unknown = sorted(set(raw) - _ROW_KEYS)
    if unknown:
        raise GateMatrixError(f"{where}: unknown field(s) {', '.join(unknown)}")
    kind = _require_string(raw, "kind", where)
    if kind not in KINDS:
        raise GateMatrixError(f"{where}: kind must be one of {sorted(KINDS)}")
    hook = raw.get("hook")
    if hook is not None and (not isinstance(hook, str) or not hook.strip()):
        raise GateMatrixError(f"{where}: hook must be a string or null")
    if kind == "hook" and not hook:
        raise GateMatrixError(f"{where}: a hook row must name its registration")
    if kind == "policy" and hook is not None:
        raise GateMatrixError(f"{where}: a policy row must not name a hooks.json registration")
    module = _require_string(raw, "module", where)
    events = _events(raw, where)
    matcher = raw.get("matcher")
    if matcher is not None and not isinstance(matcher, str):
        raise GateMatrixError(f"{where}: matcher must be a string or null")
    if kind == "hook" and matcher is not None:
        # Only hook rows carry a tool matcher: catalog evaluation calls
        # matcher_matches on those and nothing else. Policy rows use the field
        # descriptively ("dispatch channels"), so validating them would reject
        # the committed matrix for prose that never reaches the predicate.
        try:
            parse_matcher(matcher)
        except MatcherSyntaxError as exc:
            raise GateMatrixError(f"{where}: matcher {matcher!r}: {exc.reason}") from exc
    control = _require_string(raw, "control", where)
    if control not in CONTROLS:
        raise GateMatrixError(f"{where}: control must be one of {sorted(CONTROLS)}")
    reads = _string_list(raw, "reads", where)
    emitters = _emitters(raw, where)
    mode = _require_string(raw, "mode", where)
    if mode not in MODES:
        raise GateMatrixError(f"{where}: mode must be one of {sorted(MODES)}")
    parity = _require_string(raw, "parity", where)
    if parity not in PARITIES:
        raise GateMatrixError(f"{where}: parity must be one of {sorted(PARITIES)}")
    witness = _string_list(raw, "witness", where)
    side_effects = _string_list(raw, "sideEffects", where)
    promotion_raw = raw.get("promotion")
    if not isinstance(promotion_raw, dict):
        raise GateMatrixError(f"{where}: promotion must be an object")
    eligible = promotion_raw.get("eligible")
    if not isinstance(eligible, bool):
        raise GateMatrixError(f"{where}: promotion.eligible must be a boolean")
    blocked_by = promotion_raw.get("blockedBy", [])
    if not isinstance(blocked_by, list) or not all(isinstance(item, str) for item in blocked_by):
        raise GateMatrixError(f"{where}: promotion.blockedBy must be an array of strings")
    return GateRow(
        gate=gate,
        kind=kind,
        hook=hook,
        module=module,
        events=events,
        matcher=matcher,
        control=control,
        reads=reads,
        emitters=emitters,
        mode=mode,
        parity=parity,
        witness=witness,
        side_effects=side_effects,
        promotion=Promotion(eligible=eligible, blocked_by=tuple(blocked_by)),
    )


def render_markdown(matrix: GateMatrix) -> str:
    """The docs block, generated from the matrix (tested for equality)."""
    lines = [BEGIN_MARKER]
    lines.append("| gate | kind | event | matcher | control | mode | parity | witness / blockedBy |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for row in matrix.rows:
        events = " / ".join(row.events)
        matcher = f"`{row.matcher}`" if row.matcher else "—"
        # N3: the witness is the evidence and the blockers are the reason the row
        # is not promoted, so a row that has both must show both. Only a row with
        # no witness falls back to the blocker-only form (the pre-G-16 shape).
        witness = "; ".join(row.witness)
        blocked_by = "; ".join(row.promotion.blocked_by)
        if witness and blocked_by:
            evidence = f"{witness}; blocked: {blocked_by}"
        elif witness:
            evidence = witness
        elif blocked_by:
            evidence = "blocked: " + blocked_by
        else:
            evidence = "—"
        cells = (
            f"`{row.gate}`",
            row.kind,
            events,
            matcher,
            row.control,
            row.mode,
            row.parity,
            evidence,
        )
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
    lines.append(END_MARKER)
    return "\n".join(lines) + "\n"


def extract_docs_block(text: str) -> str | None:
    """The generated block inside a docs page, without the trailing newline."""
    lines = text.splitlines()
    try:
        start = lines.index(BEGIN_MARKER)
    except ValueError:
        return None
    try:
        end = lines.index(END_MARKER, start)
    except ValueError:
        return None
    return "\n".join(lines[start : end + 1])


def _registration_index(registry: HookRegistry) -> dict[str, tuple[Any, ...]]:
    index: dict[str, list[Any]] = {}
    for registration in registry.registrations:
        index.setdefault(registration.hook, []).append(registration)
    return {hook: tuple(items) for hook, items in index.items()}


def _flatten_modes(activation: Mapping[str, Any] | None) -> dict[str, str]:
    """The per-gate table the bridge recorded, plus its global fallback.

    The bridge records the resolved table; this reader accepts the flat mapping
    (`{gate: mode}`) and the richer `{table: {...}}` shape so a wheel whose
    bridge and harness versions differ still gives the doctor usable evidence.
    """
    if not isinstance(activation, Mapping):
        return {}
    modes: dict[str, str] = {}
    raw = activation.get("gates")
    if isinstance(raw, Mapping):
        table = raw.get("table") if isinstance(raw.get("table"), Mapping) else raw
        modes.update(
            {
                str(key): str(value)
                for key, value in table.items()
                if isinstance(key, str) and isinstance(value, str) and value in MODES
            }
        )
        mode = raw.get("mode")
        if isinstance(mode, str) and mode in MODES:
            modes["__global__"] = mode
        enforce = raw.get("enforceGates")
        if isinstance(enforce, Sequence) and not isinstance(enforce, (str, bytes)):
            modes["__enforce_gates__"] = ",".join(
                str(item) for item in enforce if isinstance(item, str)
            )
    mode = activation.get("mode")
    if "__global__" not in modes and isinstance(mode, str) and mode in MODES:
        modes["__global__"] = mode
        enforce = activation.get("enforceGates")
        if isinstance(enforce, Sequence) and not isinstance(enforce, (str, bytes)):
            modes["__enforce_gates__"] = ",".join(
                str(item) for item in enforce if isinstance(item, str)
            )
    return modes


def _profile_table(profile: Mapping[str, Any] | None) -> dict[str, str]:
    """The explicit per-gate entries the current profile patch carries."""
    if not isinstance(profile, Mapping):
        return {}
    raw = profile.get("gates")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): str(value)
        for key, value in raw.items()
        if isinstance(key, str) and isinstance(value, str) and value in MODES
    }


def _profile_enforce_gates(profile: Mapping[str, Any] | None) -> tuple[str, ...] | None:
    """The current profile's enforceGates list, or None when it says nothing."""
    if not isinstance(profile, Mapping):
        return None
    raw = profile.get("enforceGates")
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return tuple(str(item) for item in raw if isinstance(item, str))
    return None


def _activation_table(activation_modes: Mapping[str, str]) -> dict[str, str]:
    """The explicit per-gate entries the activation record captured."""
    return {
        key: value
        for key, value in activation_modes.items()
        if key not in {"__global__", "__enforce_gates__"}
    }


def _activation_enforce_gates(activation_modes: Mapping[str, str]) -> tuple[str, ...] | None:
    """The activation record's enforceGates list, or None when it says nothing."""
    if "__enforce_gates__" not in activation_modes:
        return None
    return tuple(item for item in activation_modes["__enforce_gates__"].split(",") if item)


def _global_mode(
    profile: Mapping[str, Any] | None, activation_modes: Mapping[str, str]
) -> tuple[str | None, str]:
    """The effective global mode, current profile first, recorded state second.

    A6's precedence starts from the profile; the activation record is the
    evidence of what the bridge last resolved. The source names which side won.
    """
    if isinstance(profile, Mapping):
        raw_mode = profile.get("mode")
        if isinstance(raw_mode, str) and raw_mode in MODES:
            return raw_mode, "profile"
    recorded = activation_modes.get("__global__")
    if recorded in MODES:
        return recorded, "activation"
    return None, "default"


def _resolve_mode(
    gate: str,
    *,
    matrix_row: GateRow,
    profile_table: Mapping[str, str],
    profile_enforce: tuple[str, ...] | None,
    activation_table: Mapping[str, str],
    activation_enforce: tuple[str, ...] | None,
    global_mode: str | None,
) -> tuple[str, str]:
    """The effective mode and its source for one gate.

    Global `off` short-circuits everything: the bridge never wires under it, so
    an explicit `enforce` entry is inert (FIX 3), not an error. Otherwise the
    profile's explicit entry wins, then the recorded activation entry, then the
    global mode and its `enforceGates` membership.
    """
    if global_mode == "off":
        return "off", "global"
    if gate in profile_table:
        return profile_table[gate], "profile"
    if gate in activation_table:
        return activation_table[gate], "activation"
    if global_mode is None:
        return matrix_row.mode, "default"
    if global_mode == "enforce":
        return "enforce", "global"
    enforce = profile_enforce if profile_enforce is not None else (activation_enforce or ())
    if gate in enforce:
        return "enforce", "enforceGates"
    return "shadow", "global"


def _evidence(row: GateRow) -> tuple[str, ...]:
    if row.witness:
        return row.witness
    return row.promotion.blocked_by


def evaluate_matrix(
    matrix: GateMatrix,
    *,
    registry: HookRegistry | None = None,
    emitted_kinds: Iterable[str] | None = None,
    emitted_hooks: Mapping[str, str] | None = None,
    profile: Mapping[str, Any] | None = None,
    activation: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    adapter_id: str = "dsh",
    unsupported_events: Iterable[str] | None = None,
    unsupported_tools: Iterable[str] | None = None,
) -> GateReport:
    """Check the matrix's claims against the registry, the bridge and the runtime.

    Every failure string is the doctor's error vocabulary. The function never
    raises for a semantic contradiction: a contradiction is evidence to print,
    and the mutation test depends on seeing it.
    """
    adapter_id = normalize_adapter_id(adapter_id)
    failures: list[str] = []
    warnings: list[str] = []
    index = _registration_index(registry) if registry is not None else None
    kinds = set(emitted_kinds or ())
    unsupported_set = frozenset(
        str(event)
        for event in (unsupported_events or ())
        if isinstance(event, str) and event.strip()
    )
    unsupported_tools_set = frozenset(
        str(tool).strip()
        for tool in (unsupported_tools or ())
        if isinstance(tool, str) and tool.strip()
    )
    activation_modes = _flatten_modes(activation)
    profile_table = _profile_table(profile)
    profile_enforce = _profile_enforce_gates(profile)
    activation_table = _activation_table(activation_modes)
    activation_enforce = _activation_enforce_gates(activation_modes)
    global_mode, global_source = _global_mode(profile, activation_modes)

    # S4: the doctor must not silently drop invalid profile state. The bridge
    # refuses an invalid mode at boot, so a profile that would not boot is an
    # error here rather than a defaulted row.
    if isinstance(profile, Mapping):
        if "mode" in profile:
            raw_mode = profile.get("mode")
            if not isinstance(raw_mode, str) or raw_mode not in MODES:
                failures.append(f"invalid_profile_global_mode: {raw_mode}")
        raw_gates = profile.get("gates")
        if isinstance(raw_gates, Mapping):
            for key, value in raw_gates.items():
                if not isinstance(value, str) or value not in MODES:
                    failures.append(f"invalid_profile_gate_mode: {key}={value}")
        raw_enforce = profile.get("enforceGates")
        if raw_enforce is not None and (
            not isinstance(raw_enforce, Sequence)
            or isinstance(raw_enforce, (str, bytes))
            or not all(isinstance(item, str) for item in raw_enforce)
        ):
            failures.append(f"invalid_profile_enforce_gates: {raw_enforce}")

    for row in matrix.rows:
        if row.kind == "hook" and index is not None:
            registrations = index.get(row.hook or "", ())
            if not registrations:
                failures.append(f"matrix_hook_not_in_registry: {row.gate}")
            else:
                if not any(registration.event in row.events for registration in registrations):
                    events = ", ".join(sorted({registration.event for registration in registrations}))
                    failures.append(
                        f"matrix_hook_event_mismatch: {row.gate} "
                        f"matrix={','.join(row.events)} registry={events}"
                    )
                if not any(registration.matcher == row.matcher for registration in registrations):
                    matchers = ", ".join(
                        sorted({str(registration.matcher) for registration in registrations})
                    )
                    failures.append(
                        f"matrix_hook_matcher_mismatch: {row.gate} "
                        f"matrix={row.matcher!r} registry={matchers}"
                    )
        # Under global off nothing is enforced, so the declared baseline is
        # not an enforce claim in this deployment (FIX 3). Proven rows still
        # pass the check; a suppressed one here is the off state, not a pass.
        if (
            row.mode == "enforce"
            and global_mode != "off"
            and (row.parity != "proven" or not row.witness)
        ):
            failures.append(f"gate_enforced_without_parity: {row.gate}")
        if row.promotion.eligible and row.parity != matrix.enforce_requires:
            failures.append(f"gate_promoted_without_parity: {row.gate}")
        if not row.promotion.eligible and not row.promotion.blocked_by:
            failures.append(f"gate_ineligible_without_blocker: {row.gate}")
        row_unsupported = (
            row.kind == "hook"
            and bool(unsupported_set)
            and bool(row.events)
            and all(event in unsupported_set for event in row.events)
        )
        if row_unsupported and (
            row.mode == "enforce" or row.parity != "blocked" or row.promotion.eligible
        ):
            failures.append(f"gate_unsupported_event_claimed: {row.gate}")
        row_unsupported_tool = False
        if row.kind == "hook" and row.matcher and unsupported_tools_set:
            try:
                row_tokens = matcher_tokens(row.matcher)
            except MatcherSyntaxError:
                row_tokens = ()
            if row_tokens and all(token in unsupported_tools_set for token in row_tokens):
                row_unsupported_tool = True
        if row_unsupported_tool and (
            row.mode == "enforce" or row.parity != "blocked" or row.promotion.eligible
        ):
            failures.append(f"gate_unsupported_tool_claimed: {row.gate}")
        exempt_unsupported_emitter = row_unsupported and row.parity == "blocked"
        if kinds:
            for emitter in row.emitters:
                if (
                    exempt_unsupported_emitter
                    and MANIFEST_BY_KIND.get(emitter.kind) in unsupported_set
                ):
                    continue
                if emitter.kind not in kinds:
                    if adapter_id == "dsh":
                        bridge = "adapters/dsh/lib/events.js"
                    elif adapter_id == "antigravity":
                        bridge = (
                            "python/src/pact_harness/adapters/antigravity.py "
                            "(EMITTED_EVENTS/UNSUPPORTED_EVENTS)"
                        )
                    else:
                        bridge = f"the {adapter_id} host bridge and captured fixtures"
                    failures.append(
                        f"gate_emitter_unwitnessed: {row.gate} kind {emitter.kind} "
                        f"is not declared in {bridge}"
                    )
        # S8: the declared DSH hook point must be the one conformance/coverage.py
        # read from events.js for that kind -- a row keyed on a stale hook would
        # look wired in the matrix and never fire.
        if emitted_hooks is not None:
            for emitter in row.emitters:
                if (
                    exempt_unsupported_emitter
                    and MANIFEST_BY_KIND.get(emitter.kind) in unsupported_set
                ):
                    continue
                expected_hook = emitted_hooks.get(emitter.kind)
                if expected_hook is not None and expected_hook != emitter.dsh_hook:
                    failures.append(
                        f"gate_emitter_hook_mismatch: {row.gate} kind {emitter.kind} "
                        f"matrix={emitter.dsh_hook} bridge={expected_hook}"
                    )

    if registry is not None:
        rowed = {row.hook for row in matrix.gates()}
        for registration in registry.registrations:
            if registration.event in EVENTS_WITH_CONTROL and registration.hook not in rowed:
                failures.append(
                    f"unregistered_control_surface: {registration.event}:{registration.hook}"
                )

    # -- Runtime truth: profile table, activation record, global mode ----------
    unknown: list[str] = []
    for source, ids in (
        ("profile", tuple(profile_table)),
        ("activation", tuple(activation_table)),
        ("profile enforceGates", profile_enforce or ()),
        ("activation enforceGates", activation_enforce or ()),
    ):
        for gate_id in ids:
            if gate_id not in matrix.by_id and gate_id not in unknown:
                unknown.append(gate_id)
                failures.append(f"unknown_gate_id: {gate_id} ({source})")

    # Drift is bidirectional: an entry only one side names is drift too,
    # otherwise an edit that ADDS or REMOVES a gate reads as agreement.
    # Only compare when both a profile and an activation record exist: a fresh
    # install with activation=None has no recorded runtime truth to drift from.
    if isinstance(profile, Mapping) and isinstance(activation, Mapping):
        for gate_id in sorted(set(profile_table) | set(activation_table)):
            patch_value = profile_table.get(gate_id, "absent")
            activation_value = activation_table.get(gate_id, "absent")
            if patch_value != activation_value:
                warnings.append(
                    f"gate_mode_drift: {gate_id} "
                    f"patch={patch_value} activation={activation_value}"
                )
    if isinstance(profile, Mapping) and "__global__" in activation_modes:
        patch_mode = profile.get("mode")
        recorded_mode = activation_modes["__global__"]
        if isinstance(patch_mode, str) and patch_mode in MODES and patch_mode != recorded_mode:
            warnings.append(
                f"gate_mode_drift: <global> patch={patch_mode} activation={recorded_mode}"
            )
    if isinstance(profile, Mapping) and activation_enforce is not None:
        patch_list = tuple(sorted(profile_enforce or ()))
        recorded_list = tuple(sorted(activation_enforce))
        if patch_list != recorded_list:
            warnings.append(
                "gate_mode_drift: enforceGates "
                f"patch={','.join(patch_list) or 'none'} "
                f"activation={','.join(recorded_list) or 'none'}"
            )

    effective: list[tuple[GateRow, str, str]] = []
    for row in matrix.rows:
        mode, source = _resolve_mode(
            row.gate,
            matrix_row=row,
            profile_table=profile_table,
            profile_enforce=profile_enforce,
            activation_table=activation_table,
            activation_enforce=activation_enforce,
            global_mode=global_mode,
        )
        effective.append((row, mode, source))

    # Global off: the bridge never wires, so every explicit selection is inert.
    # Name each ignored entry once; the mode itself is already off.
    if global_mode == "off":
        ignored = set(profile_table) | set(activation_table)
        ignored.update(profile_enforce or ())
        ignored.update(activation_enforce or ())
        for gate_id in sorted(ignored):
            warnings.append(f"gate_ignored_under_global_off: {gate_id}")

    enforced: list[str] = []
    for row, mode, source in effective:
        if mode == "enforce":
            enforced.append(row.gate)
            if row.parity != "proven" or not row.witness:
                if source == "default":
                    # The MATRIX row itself claims enforce: a declaration
                    # contradiction, still an error (B1a).
                    failure = f"gate_enforced_without_parity: {row.gate}"
                    if failure not in failures:
                        failures.append(failure)
                else:
                    # Runtime opt-in enforcement is allowed (A4/B1b): a profile
                    # or activation entry may enforce a gate whose matrix parity
                    # is not proven. It is a warning; the row keeps its mode.
                    warnings.append(
                        f"gate_enforced_without_parity_runtime: {row.gate} "
                        f"(source: {source})"
                    )
        # FIX 6: a proven gate the deployment has turned off or down is visible
        # even when nothing is being wrongly enforced.
        if row.parity == "proven" and mode != "enforce":
            warnings.append(
                f"gate_proven_gate_not_enforced: {row.gate} parity=proven mode={mode}"
            )
    if env is not None:
        for row, mode, _source in effective:
            if mode != "enforce":
                continue
            env_var = GATE_ENV_VARS.get(row.gate)
            if env_var is None:
                continue
            value = (env.get(env_var) or "").strip().lower()
            if value in _WEAKENING_ENV_VALUES:
                warnings.append(
                    f"gate_env_conflict: {row.gate} bridge=enforce {env_var}={value}"
                )

    rows = tuple(
        GateMode(
            gate=row.gate,
            kind=row.kind,
            events=row.events,
            control=row.control,
            mode=mode,
            source=source,
            parity=row.parity,
            eligible=row.promotion.eligible,
            evidence=_evidence(row),
        )
        for row, mode, source in effective
    )
    return GateReport(
        rows=rows,
        failures=tuple(dict.fromkeys(failures)),
        warnings=tuple(dict.fromkeys(warnings)),
        enforced=tuple(enforced),
        ineligible=sum(1 for row in matrix.rows if not row.promotion.eligible),
        policy_rules=matrix.policy_rules,
        # Where the effective global mode came from (profile | activation |
        # default); the doctor prints it on the gate-matrix line (New-7).
        source=global_source,
    )


def summarize(report: GateReport) -> dict[str, object]:
    """The doctor JSON block for one report."""
    return report.to_dict()


__all__ = [
    "BEGIN_MARKER",
    "CONTROLS",
    "END_MARKER",
    "EVENTS_WITH_CONTROL",
    "Emitter",
    "GATE_ENV_VARS",
    "GATE_MATRIX_RELATIVE",
    "GateMatrix",
    "GateMatrixError",
    "GateMode",
    "GateReport",
    "GateRow",
    "KINDS",
    "MODES",
    "PARITIES",
    "Promotion",
    "evaluate_matrix",
    "extract_docs_block",
    "harness_matrix_path",
    "load_matrix",
    "matrix_from_dict",
    "render_markdown",
    "summarize",
]
