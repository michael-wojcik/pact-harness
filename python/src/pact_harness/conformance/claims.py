"""Capability-claim SSOT: one row per Capability, evidence-bound.

`docs/conformance/claim-matrix.json` and its Kimi sibling are capability-claim
records: for every member of the `Capability` enum they state what the evaluated
adapter claims, the evidence rung (CP1-CP6), evidence class, witness paths,
honest limit, and one of three statuses. They are counterparts of
`conformance/catalog.py`, not second gate matrices: a row key may not name a
gate or parity value, and the evaluator rejects unknown keys so drift fails
loudly instead of silently.

The module follows the same read -> evaluate -> summarize shape as the catalog:
`read_claim_matrix` owns the unreadable-evidence error, `evaluate_claim_matrix`
turns a payload into a report of stable failure/warning tokens, and `summarize`
returns the doctor JSON block. Malformed rows are reported, never raised, so one
bad row cannot hide the rest of the matrix; only a missing or unparseable file is
a "could not read the evidence" condition.

`evidenceClass` is the strongest class of a committed CI artifact witness; a
class-B lane script named in `witnesses` does not upgrade the row (design §1.5.1).

G-54 adds the witness-identity sidecar: `docs/conformance/witness-bindings.json`
names, per capability, the exact witness-entry strings the matrix must keep; G-60
extends it to v2, which also binds the claim LEVEL (`rung`, `evidenceClass` and
`status`) so a silent rung/class inflation or demotion is a named failure. It is
written once by review and only read at runtime -- never auto-derived. The v1
array-of-strings shape is retired: a non-2 schemaVersion is a loud failure, never
a silent fallback to an unbound claim. The committed snapshot is complete while
the runtime witness evaluator stays one-directional: the sidecar must list every
witness entry the matrix carries, so any addition or removal is a two-file
change; the level stamps are scalar equality in both surfaces. Completeness is
enforced by `python/tests/test_claim_matrix.py`.

Used by `pact doctor` (`cli.py`) and `python/tests/test_claim_matrix.py`; both
share this one evaluator so the doctor and the test cannot disagree.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection, Mapping

from ..adapters.registry import normalize_adapter_id
from ..capabilities import Capability
from ..errors import PactHarnessError

#: Where the claim matrix lives inside a harness checkout.
CLAIM_MATRIX_RELATIVE = Path("docs") / "conformance" / "claim-matrix.json"

#: G-54/G-60: the committed claim-identity sidecar (capability -> level + witnesses).
#: Read-only at runtime; the file is written by review, never auto-derived.
WITNESS_BINDINGS_RELATIVE = Path("docs") / "conformance" / "witness-bindings.json"

#: G-60: the committed sidecar schema version. The v1 array-of-strings shape is
#: retired; a non-2 version is a named failure with no silent fallback.
WITNESS_BINDINGS_SCHEMA_VERSION = 2

#: R2: CP6 is reserved for the first NEW claim; no backfilled row may carry it.
#: Flip with that claim once the doctor render is exercised in CI (design §1.6).
CP6_RESERVED = True

#: R1: exactly three statuses, one matrix, no parallel map.
STATUSES = frozenset({"claimed", "unproven", "declared-unsupported"})

#: The evidence ladder, lowest rung first.
RUNGS = ("CP1", "CP2", "CP3", "CP4", "CP5", "CP6")

#: Evidence classes: A harness-side CI, B real headless runtime, C recorded real app.
EVIDENCE_CLASSES = frozenset({"A", "B", "C"})

#: The composition scopes an observation can come from (mirrors the catalog's
#: `observed.captureScope`; the two must stay one vocabulary).
SCOPES = frozenset({"sdk-bindings", "global", "agent"})

#: The exact keys a matrix row may carry. A row key naming a gate, a parity
#: value or a promotion policy fails here: that semantics belongs to
#: `docs/conformance/gate-matrix.json`, not to this file.
_ROW_KEYS = frozenset(
    {"declaredBy", "rung", "evidenceClass", "witnesses", "honestLimit", "status"}
)

#: The exact top-level keys the file may carry.
_TOP_KEYS = frozenset({"schemaVersion", "adapter", "evidenceProfile", "capabilities"})

#: Keys the evidence profile must carry as non-empty strings.
_PROFILE_REQUIRED = ("dshVersion", "profile", "at")

#: The exact keys the evidence profile may carry (exact-key discipline, N2).
_PROFILE_KEYS = frozenset({"dshVersion", "profile", "agentPreset", "captureScope", "at"})


class ClaimMatrixError(PactHarnessError):
    """The claim matrix could not be read (missing, unreadable, or not an object)."""


@dataclass(frozen=True, slots=True)
class ClaimRow:
    """One capability claim and the evidence behind it."""

    capability: str
    declared_by: str
    rung: str
    evidence_class: str
    witnesses: tuple[str, ...]
    honest_limit: str
    status: str

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the doctor."""
        return {
            "capability": self.capability,
            "declaredBy": self.declared_by,
            "rung": self.rung,
            "evidenceClass": self.evidence_class,
            "witnesses": list(self.witnesses),
            "honestLimit": self.honest_limit,
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class WitnessBinding:
    """One committed claim identity: the level stamps and the witness entries."""

    rung: str
    evidence_class: str
    status: str
    witnesses: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClaimReport:
    """The doctor and the tests share one report."""

    rows: tuple[ClaimRow, ...]
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    summary: Mapping[str, object]

    def to_dict(self) -> dict[str, object]:
        """The doctor JSON block."""
        return {
            "rows": [row.to_dict() for row in self.rows],
            "failures": list(self.failures),
            "warnings": list(self.warnings),
            "summary": dict(self.summary),
        }


def claim_matrix_path(harness_root: Path) -> Path:
    """The claim-matrix path inside one harness checkout."""
    return Path(harness_root) / CLAIM_MATRIX_RELATIVE


def witness_bindings_path(harness_root: Path, adapter_id: str = "dsh") -> Path:
    """The adapter's witness-identity sidecar inside one harness checkout."""
    adapter_id = normalize_adapter_id(adapter_id)
    if adapter_id == "dsh":
        return Path(harness_root) / WITNESS_BINDINGS_RELATIVE
    return (
        Path(harness_root)
        / "docs"
        / "conformance"
        / f"{adapter_id}-witness-bindings.json"
    )


def unsupported_declaration_path(harness_root: Path, adapter_id: str = "dsh") -> Path:
    """The platform document that binds declared-unsupported capabilities."""
    adapter_id = normalize_adapter_id(adapter_id)
    filename = "unsupported.md" if adapter_id == "dsh" else f"{adapter_id}.md"
    return Path(harness_root) / "docs" / "platforms" / filename


def read_claim_matrix(path: Path) -> Mapping[str, Any]:
    """Read the JSON object; raise when the evidence cannot be read."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ClaimMatrixError(f"claim matrix missing: {path}") from exc
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        # A corrupted (non-UTF-8) or pathologically nested (RecursionError) file
        # is unreadable evidence, not a crash: the doctor converts
        # ClaimMatrixError to its documented warning.
        raise ClaimMatrixError(f"claim matrix unreadable: {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ClaimMatrixError(f"claim matrix is not a JSON object: {path}")
    return raw


def evaluate_claim_matrix(
    payload: Mapping[str, Any],
    *,
    declared: Collection[str],
    repo_root: Path,
    unsupported_doc: str,
    adapter_id: str,
    witness_bindings_relative: Path = WITNESS_BINDINGS_RELATIVE,
) -> ClaimReport:
    """Validate the matrix's schema, completeness and evidence invariants.

    `declared` is the adapter's claimed capability values (the SSOT the matrix
    must agree with); `repo_root` resolves the witness and declaration paths;
    `unsupported_doc` is the canonical declaration text the declared-unsupported
    rows must be bound to; `adapter_id` is the adapter this evaluation belongs
    to, and the matrix's `adapter` field must name it (an evidence matrix
    evaluated against the wrong adapter must not pass).

    Status membership is per-row and subset-shaped: `claimed` and `unproven` are
    both subsets of `declared` (a declared capability whose evidence is only
    class-C lands as `unproven` until its artifact exists), and only
    `declared-unsupported` must be disjoint from it. There is no aggregate
    "every declared capability is claimed" rule -- that would make the honest
    unproven state impossible to express.

    The witness-identity sidecar (G-54) is resolved from `repo_root`, the same
    root that resolves the witness paths, so a matrix and its bindings are always
    evaluated against one checkout. A missing or malformed sidecar is reported as
    a failure, never raised: unlike the matrix itself, it is structural evidence
    whose absence means the identity binding did not ship.
    """
    adapter_id = normalize_adapter_id(adapter_id)
    repo_root = Path(repo_root)
    declared_set = frozenset(str(value) for value in declared)
    failures: list[str] = []
    warnings: list[str] = []

    for key in sorted(set(payload) - _TOP_KEYS):
        failures.append(f"claim_matrix_schema_invalid: unknown top-level field {key}")

    schema_version = payload.get("schemaVersion")
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != 1
    ):
        failures.append("claim_matrix_schema_invalid: schemaVersion must be 1")

    adapter = payload.get("adapter")
    if not isinstance(adapter, str) or not adapter.strip():
        failures.append("claim_matrix_schema_invalid: adapter must be a non-empty string")
    elif adapter != adapter_id:
        failures.append(
            "claim_matrix_adapter_id_mismatch: "
            f"{adapter!r} != {adapter_id!r} (the evaluated adapter)"
        )

    profile: dict[str, object] = {}
    profile_raw = payload.get("evidenceProfile")
    if not isinstance(profile_raw, dict):
        failures.append("claim_matrix_schema_invalid: evidenceProfile must be an object")
    else:
        for field in sorted(set(profile_raw) - _PROFILE_KEYS):
            failures.append(f"claim_matrix_unknown_field: evidenceProfile.{field}")
        for field in _PROFILE_REQUIRED:
            value = profile_raw.get(field)
            if not isinstance(value, str) or not value.strip():
                failures.append(
                    f"claim_matrix_schema_invalid: evidenceProfile.{field} must be a non-empty string"
                )
            else:
                profile[field] = value
        scope = profile_raw.get("captureScope")
        if not isinstance(scope, str) or scope not in SCOPES:
            failures.append(
                "claim_matrix_bad_enum: evidenceProfile.captureScope="
                f"{scope!r} (allowed: {sorted(SCOPES)})"
            )
        else:
            profile["captureScope"] = scope
        preset = profile_raw.get("agentPreset")
        if preset is not None and not isinstance(preset, str):
            failures.append(
                "claim_matrix_schema_invalid: evidenceProfile.agentPreset must be a string or null"
            )
        else:
            profile["agentPreset"] = preset

    capabilities = payload.get("capabilities")
    rows: list[ClaimRow] = []
    seen: set[str] = set()
    if not isinstance(capabilities, dict):
        failures.append("claim_matrix_schema_invalid: capabilities must be an object")
        capabilities = {}
    known = {member.value for member in Capability}
    # File order (the enum's order in the committed matrix) drives the report
    # order: the doctor prints one line per row in the order the SSOT states.
    for key in capabilities:
        if key not in known:
            failures.append(f"claim_matrix_unknown_capability: {key}")
            continue
        seen.add(key)
        row = _row_from_dict(key, capabilities[key], repo_root, failures)
        if row is not None:
            rows.append(row)
    for missing in sorted(known - seen):
        failures.append(f"claim_matrix_missing_capability: {missing}")

    for row in rows:
        _check_invariants(
            row,
            declared=declared_set,
            unsupported_doc=unsupported_doc,
            failures=failures,
            warnings=warnings,
        )

    if witness_bindings_relative == WITNESS_BINDINGS_RELATIVE:
        bindings = _read_witness_bindings(repo_root, failures)
    else:
        bindings = _read_witness_bindings(
            repo_root, failures, witness_bindings_relative
        )
    _check_witness_bindings(rows, bindings, known, failures, witness_bindings_relative)

    summary = _summary(rows, profile)
    return ClaimReport(
        rows=tuple(rows),
        failures=tuple(dict.fromkeys(failures)),
        warnings=tuple(dict.fromkeys(warnings)),
        summary=summary,
    )


def _summary(rows: list[ClaimRow], profile: Mapping[str, object]) -> dict[str, object]:
    """The doctor-facing aggregate over one validated matrix."""
    rung_counts = {rung: 0 for rung in RUNGS}
    for row in rows:
        if row.rung in rung_counts:
            rung_counts[row.rung] += 1
    return {
        "rows": len(rows),
        "claimed": sum(1 for row in rows if row.status == "claimed"),
        "unproven": sum(1 for row in rows if row.status == "unproven"),
        "declared_unsupported": sum(
            1 for row in rows if row.status == "declared-unsupported"
        ),
        "rungs": rung_counts,
        "evidence_profile": dict(profile),
    }


def _row_from_dict(
    key: str, item: Any, repo_root: Path, failures: list[str]
) -> ClaimRow | None:
    """Validate one row's own fields; cross-field rules run in the caller."""
    if not isinstance(item, dict):
        failures.append(
            f"claim_matrix_schema_invalid: capabilities[{key}] must be an object"
        )
        return None
    for field in sorted(set(item) - _ROW_KEYS):
        failures.append(f"claim_matrix_unknown_field: {key}.{field}")

    declared_by = item.get("declaredBy")
    if not isinstance(declared_by, str) or not declared_by.strip():
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy must be a non-empty string"
        )
        declared_by = ""
    else:
        _check_declared_by(key, declared_by, repo_root, failures)

    rung = _enum(key, "rung", item.get("rung"), set(RUNGS), failures, RUNGS[0])
    evidence_class = _enum(
        key, "evidenceClass", item.get("evidenceClass"), EVIDENCE_CLASSES, failures, "A"
    )
    status = _enum(key, "status", item.get("status"), STATUSES, failures, "claimed")

    honest_limit = item.get("honestLimit")
    if not isinstance(honest_limit, str) or not honest_limit.strip():
        failures.append(
            f"claim_matrix_schema_invalid: {key}.honestLimit must be a non-empty string"
        )
        honest_limit = ""

    witnesses = _witnesses(key, item.get("witnesses"), status, repo_root, failures)
    return ClaimRow(
        capability=key,
        declared_by=declared_by,
        rung=rung,
        evidence_class=evidence_class,
        witnesses=tuple(witnesses),
        honest_limit=honest_limit,
        status=status,
    )


def _enum(
    key: str,
    field: str,
    value: Any,
    allowed: Collection[str],
    failures: list[str],
    default: str,
) -> str:
    """Validate one enum field; a bad value is reported with the row and value."""
    if not isinstance(value, str):
        failures.append(
            f"claim_matrix_schema_invalid: {key}.{field} must be a string, "
            f"got {type(value).__name__} ({value!r}); allowed: {sorted(allowed)}"
        )
        return default
    if value not in allowed:
        failures.append(
            f"claim_matrix_bad_enum: {key}.{field}={value!r} "
            f"(allowed: {sorted(allowed)})"
        )
        return default
    return value


def _contained_path(repo_root: Path, value: str) -> Path | None:
    """Resolve a repo-relative evidence path inside the repository.

    Absolute paths and upward traversal are rejected, and symlinks are resolved
    before the check: evidence that resolves outside the checkout is not
    evidence for this repository (the S1 gate bypass). Returns None when the
    path escapes.
    """
    candidate = Path(value)
    if candidate.is_absolute():
        return None
    root = repo_root.resolve()
    try:
        resolved = (root / candidate).resolve()
    except (OSError, RuntimeError):
        return None
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


def _check_declared_by(
    key: str, value: str, repo_root: Path, failures: list[str]
) -> None:
    """A declaredBy is '<repo-relative path>:<line>' or '<path> (section)'.

    A line-bearing declaration must also name the capability it declares: the
    cited line has to carry "Capability.<NAME>". Path existence plus a positive
    integer is not enough -- an off-by-N re-baseline resolves to a real line of
    the right file and would otherwise ship as a dead pointer that no test can
    catch (the P6 review's B1).
    """
    path, line = _split_declared_by(value)
    if line is not None and line <= 0:
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy line must be a positive integer: {value!r}"
        )
    if not path:
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy names no path: {value!r}"
        )
        return
    target = _contained_path(repo_root, path)
    if target is None:
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy path escapes the repository: {path}"
        )
        return
    if not target.exists():
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy path does not exist: {path}"
        )
        return
    if line is None:
        return
    try:
        member = Capability(key)
    except ValueError:
        return
    token = f"Capability.{member.name}"
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy is unreadable: {path}: {exc}"
        )
        return
    if line > len(lines):
        failures.append(
            f"claim_matrix_schema_invalid: {key}.declaredBy line {line} is beyond "
            f"{path} ({len(lines)} lines)"
        )
        return
    if token not in lines[line - 1]:
        failures.append(
            f"claim_matrix_declared_by_mismatch: {key} {path}:{line} does not name {token}"
        )


def _split_declared_by(value: str) -> tuple[str, int | None]:
    """Split the two documented declaration forms without guessing."""
    text = value.strip()
    head, separator, tail = text.rpartition(":")
    if separator and tail.isdigit():
        return head.strip(), int(tail)
    section = text.find(" (")
    if section != -1:
        return text[:section].strip(), None
    return text, None


def _split_witness(entry: str) -> tuple[str, str]:
    """Split '<path> (<what it proves>)' at the first ' ('."""
    path, separator, rest = entry.partition(" (")
    if not separator:
        return entry.strip(), ""
    what = rest[:-1] if rest.endswith(")") else rest
    return path.strip(), what.strip()


def _witnesses(
    key: str, value: Any, status: str, repo_root: Path, failures: list[str]
) -> list[str]:
    """Validate the witness entries.

    A claimed or declared-unsupported witness must resolve inside the repo and
    carry a non-empty parenthetical. An unproven row may carry path-only
    witnesses (or none): the artifact is exactly what is missing, so its
    absence is the honest state, not a schema error.
    """
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        failures.append(
            f"claim_matrix_schema_invalid: {key}.witnesses must be an array of strings"
        )
        return []
    entries: list[str] = []
    for entry in value:
        path, what = _split_witness(entry)
        if not path:
            failures.append(
                f"claim_matrix_schema_invalid: {key}.witnesses entry names no path: {entry!r}"
            )
            continue
        if status == "unproven":
            entries.append(entry)
            continue
        target = _contained_path(repo_root, path)
        if target is None:
            failures.append(
                f"claim_matrix_schema_invalid: {key}.witnesses path escapes the "
                f"repository: {path}"
            )
            continue
        if not target.exists():
            failures.append(f"claim_matrix_witness_missing: {key} {path}")
            continue
        if not what:
            failures.append(
                f"claim_matrix_schema_invalid: {key}.witnesses entry must be "
                f"'<path> (<what it proves>)': {entry!r}"
            )
            continue
        entries.append(entry)
    return entries


def _read_witness_bindings(
    repo_root: Path,
    failures: list[str],
    relative: Path = WITNESS_BINDINGS_RELATIVE,
) -> Mapping[str, WitnessBinding] | None:
    """Read the committed v2 claim-identity sidecar through the containment gate.

    The sidecar is an evidence path like any witness path: it is resolved by
    _contained_path before the read, so a committed symlink that points outside
    the checkout is a named failure and its target is never read (the S1 gate
    bypass). A structural failure (escaped, missing, unreadable, not an object,
    or a non-2 schemaVersion) returns None after exactly ONE failure, so the
    caller does not report one "no binding" failure per row. A malformed
    capability entry is reported by name, that binding is skipped, and the other
    entries are still checked.
    """
    target = _contained_path(repo_root, str(relative))
    if target is None:
        failures.append(
            "claim_matrix_bound_schema_invalid: witness bindings path escapes the "
            f"repository: {relative}"
        )
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        failures.append(f"claim_matrix_bound_missing: {relative}")
        return None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        failures.append(f"claim_matrix_bound_unreadable: {relative}: {exc}")
        return None
    if not isinstance(raw, dict):
        failures.append(
            "claim_matrix_bound_schema_invalid: witness bindings must be a JSON object"
        )
        return None
    version = raw.get("schemaVersion")
    # F3 (PR #39 review): a strict int, not a bool (bool is an int subclass)
    # and not a float -- 2.0 must not pass the v2 gate by numeric equality.
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version != WITNESS_BINDINGS_SCHEMA_VERSION
    ):
        failures.append(
            "claim_matrix_bound_schema_invalid: schemaVersion must be 2 "
            f"(got {version!r}); the v1 array shape is retired"
        )
        return None
    for field in sorted(set(raw) - {"schemaVersion", "capabilities"}):
        failures.append(
            f"claim_matrix_bound_schema_invalid: unknown top-level field {field}"
        )
    capabilities = raw.get("capabilities")
    if not isinstance(capabilities, dict):
        failures.append(
            "claim_matrix_bound_schema_invalid: capabilities must be a JSON object"
        )
        return None
    bindings: dict[str, WitnessBinding] = {}
    for key in sorted(capabilities):
        value = capabilities[key]
        if not isinstance(value, dict):
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key} must be an object"
            )
            continue
        for field in sorted(set(value) - {"rung", "evidenceClass", "status", "witnesses"}):
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key}.{field} is not a v2 binding field"
            )
        rung = value.get("rung")
        evidence_class = value.get("evidenceClass")
        status = value.get("status")
        witnesses = value.get("witnesses")
        malformed = False
        if rung not in RUNGS:
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key}.rung={rung!r} "
                f"(allowed: {list(RUNGS)})"
            )
            malformed = True
        if evidence_class not in EVIDENCE_CLASSES:
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key}.evidenceClass={evidence_class!r} "
                f"(allowed: {sorted(EVIDENCE_CLASSES)})"
            )
            malformed = True
        if status not in STATUSES:
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key}.status={status!r} "
                f"(allowed: {sorted(STATUSES)})"
            )
            malformed = True
        if not isinstance(witnesses, list) or not all(
            isinstance(entry, str) for entry in witnesses
        ):
            failures.append(
                f"claim_matrix_bound_schema_invalid: {key}.witnesses must be an "
                "array of strings"
            )
            malformed = True
        if malformed:
            continue
        bindings[key] = WitnessBinding(
            rung=str(rung),
            evidence_class=str(evidence_class),
            status=str(status),
            witnesses=tuple(witnesses),
        )
    return bindings


def _check_witness_bindings(
    rows: list[ClaimRow],
    bindings: Mapping[str, WitnessBinding] | None,
    known: Collection[str],
    failures: list[str],
    relative: Path = WITNESS_BINDINGS_RELATIVE,
) -> None:
    """G-54/G-60: bind every witnessed row's entries AND its level stamps.

    The sidecar names the entries a row must keep: deleting one is red, adding
    one is not -- a fabricated entry still has to name a path that exists and
    pass the witness schema, which is the review-audited honest limit. The level
    stamps (rung, evidenceClass, status) are scalar equality in both directions:
    an inflation and a demotion are the same silent-claim-change class. An
    unknown capability key, or a witnessed row left unbound, is a schema
    failure: the sidecar drifted from the matrix instead of binding it.
    Completeness is the committed-pair test's job: that snapshot requires the
    sidecar edit for any addition or removal, so a new witness cannot stay
    unbound and a stamp change is a deliberate two-file edit.
    """
    if bindings is None:
        return
    for key in sorted(set(bindings) - set(known)):
        failures.append(f"claim_matrix_bound_unknown_capability: {key}")
    by_capability = {row.capability: row for row in rows}
    for key in sorted(bindings):
        binding = bindings[key]
        row = by_capability.get(key)
        if row is None:
            continue
        present = frozenset(row.witnesses)
        for entry in binding.witnesses:
            if entry not in present:
                failures.append(f"claim_matrix_bound_witness_missing: {key} {entry}")
        if binding.rung != row.rung:
            failures.append(
                f"claim_matrix_bound_rung_mismatch: {key} bound {binding.rung} row {row.rung}"
            )
        if binding.evidence_class != row.evidence_class:
            failures.append(
                f"claim_matrix_bound_class_mismatch: {key} bound "
                f"{binding.evidence_class} row {row.evidence_class}"
            )
        if binding.status != row.status:
            failures.append(
                f"claim_matrix_bound_status_mismatch: {key} bound "
                f"{binding.status} row {row.status}"
            )
    for row in rows:
        if row.witnesses and not bindings.get(row.capability):
            failures.append(
                f"claim_matrix_bound_schema_invalid: {row.capability}.witnesses has no "
                f"binding in {relative}"
            )


def _is_runnable_witness(entry: str) -> bool:
    """A runnable witness is a test file (or a lane script paired with an artifact)."""
    path, _ = _split_witness(entry)
    normalized = path.replace("\\", "/")
    if normalized.startswith("python/tests/test_") and normalized.endswith(".py"):
        return True
    if normalized.startswith("adapters/kimi-code/tests/test_") and normalized.endswith(".py"):
        return True
    return normalized.startswith("adapters/dsh/test/") and normalized.endswith(".test.js")


def _has_run_witness(witnesses: tuple[str, ...]) -> bool:
    """Whether a claimed row can be run today, not only read."""
    if any(_is_runnable_witness(entry) for entry in witnesses):
        return True
    has_lane = any(_split_witness(entry)[0].startswith("tools/") for entry in witnesses)
    has_artifact = any(
        _split_witness(entry)[0].startswith("docs/review/") for entry in witnesses
    )
    return has_lane and has_artifact


def _check_invariants(
    row: ClaimRow,
    *,
    declared: frozenset[str],
    unsupported_doc: str,
    failures: list[str],
    warnings: list[str],
) -> None:
    """R1/R2 cross-field rules that a single row cannot express."""
    reserved_cp6 = row.rung == "CP6" and CP6_RESERVED
    if reserved_cp6:
        failures.append(
            f"claim_matrix_invariant: {row.capability} rung CP6 is reserved while CP6_RESERVED"
        )

    if row.status == "claimed":
        if row.capability not in declared:
            failures.append(f"claim_matrix_adapter_mismatch: {row.capability}")
        # CP6 is allowed once R2's reservation lifts (design §1.6). While
        # CP6_RESERVED is True the reservation failure above fires and this
        # range check is skipped; no further evaluator edit is needed to flip.
        if not reserved_cp6 and row.rung not in {"CP3", "CP4", "CP5", "CP6"}:
            failures.append(
                f"claim_matrix_invariant: {row.capability} claimed row must be rung CP3-CP6 "
                f"(got {row.rung})"
            )
        if row.evidence_class not in {"A", "B"}:
            failures.append(
                f"claim_matrix_invariant: {row.capability} claimed row needs class A or B "
                f"(got {row.evidence_class})"
            )
        if not row.witnesses:
            failures.append(
                f"claim_matrix_invariant: {row.capability} claimed row needs at least one witness"
            )
        elif not _has_run_witness(row.witnesses):
            failures.append(
                f"claim_matrix_invariant: {row.capability} claimed row has no runnable test witness"
            )
        return

    if row.status == "unproven":
        if row.capability not in declared:
            failures.append(f"claim_matrix_adapter_mismatch: {row.capability}")
        if not reserved_cp6 and row.rung not in {"CP1", "CP2", "CP3", "CP4", "CP5"}:
            failures.append(
                f"claim_matrix_invariant: {row.capability} unproven row must be rung CP1-CP5 "
                f"(got {row.rung})"
            )
        if row.evidence_class != "C":
            failures.append(
                f"claim_matrix_invariant: {row.capability} unproven row must be class C "
                f"(got {row.evidence_class})"
            )
        if "artifact" not in row.honest_limit.lower():
            failures.append(
                f"claim_matrix_invariant: {row.capability} unproven row honestLimit must name "
                "the missing artifact"
            )
        warnings.append(f"claim_matrix_unproven: {row.capability}")
        warnings.append(f"claim_matrix_class_c_pending: {row.capability}")
        return

    # declared-unsupported (the only remaining status; an unknown value already failed the enum)
    if row.capability in declared:
        failures.append(f"claim_matrix_adapter_mismatch: {row.capability}")
    if not reserved_cp6 and row.rung != "CP1":
        failures.append(
            f"claim_matrix_invariant: {row.capability} declared-unsupported row must be rung CP1 "
            f"(got {row.rung})"
        )
    if row.evidence_class != "A":
        failures.append(
            f"claim_matrix_invariant: {row.capability} declared-unsupported row must be class A "
            f"(got {row.evidence_class})"
        )
    if not row.witnesses:
        failures.append(
            f"claim_matrix_invariant: {row.capability} declared-unsupported row needs the "
            "docs-binding witness"
        )
    member = Capability(row.capability)
    if f"Capability.{member.name}" not in unsupported_doc:
        failures.append(
            f"claim_matrix_declared_unsupported_unbound: {row.capability}"
        )


def summarize(report: ClaimReport) -> dict[str, object]:
    """The doctor JSON block for one report."""
    return report.to_dict()


__all__ = [
    "CLAIM_MATRIX_RELATIVE",
    "CP6_RESERVED",
    "EVIDENCE_CLASSES",
    "RUNGS",
    "SCOPES",
    "STATUSES",
    "WITNESS_BINDINGS_RELATIVE",
    "WITNESS_BINDINGS_SCHEMA_VERSION",
    "ClaimMatrixError",
    "ClaimReport",
    "ClaimRow",
    "WitnessBinding",
    "claim_matrix_path",
    "evaluate_claim_matrix",
    "read_claim_matrix",
    "summarize",
    "unsupported_declaration_path",
    "witness_bindings_path",
]
