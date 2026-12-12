"""Tool catalog: does every mutating host channel reach a PACT gate or declare why not?

G-22's failure mode is coverage by assumption. The bridge registers a fixed set of
tools, but the platform's catalogue moves: a new mutating tool with no gate looks
exactly like a clean run, because nothing it refuses is refused. This module reads
an adapter's declared catalog and checks it against three truths:

* the mutating canonical vocabulary the vendored gates reason about;
* the packaged snapshot the catalog declares it was observed against (declarative
  gaps are errors: a name in the snapshot with no row is an unmapped channel);
* live activation or MCP health evidence, when the doctor has it. DSH live drift
  remains a warning; Kimi MCP bridge drift is an error because the managed server
  inventory is deterministic.

The catalog is conformance evidence, not runtime configuration: the bridge never
reads this file (design A8). Malformed rows are reported as failures rather than
raised, so one bad row cannot hide the rest of the picture; only an unreadable or
missing file is a "could not read the evidence" condition.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..errors import PactHarnessError
from ..runtime.registry import matcher_matches
from ..runtime.vocabulary import (
    DECLARED_UPSTREAM_ONLY,
    MUTATING_TOOLS,
    declared_mutating_names,
)
from .gates import GateMatrix

#: Where the catalog lives inside a harness checkout.
CATALOG_RELATIVE = Path("adapters") / "dsh" / "lib" / "tool-catalog.json"

CHANNELS = frozenset({"tool", "dispatch", "ptc-transport", "bridge"})
POLICIES = frozenset({"gated", "exempt"})
EVIDENCE = frozenset({"witness", "source", "unverified"})
AVAILABILITY = frozenset({"live", "packaged", "bridge"})

#: The compositions an observation can come from. The committed snapshot is the
#: PTC SDK-binding list, so it can never witness a preset-scoped host tool; the
#: scope is recorded rather than argued (design P6 §2.5).
OBSERVED_SCOPES = frozenset({"sdk-bindings", "global", "agent"})

#: The exact keys a catalog row may carry (FIX 9: a typo fails, not drops).
_ROW_KEYS = frozenset(
    {
        "native",
        "canonical",
        "mutating",
        "channel",
        "policy",
        "gate",
        "appliesTo",
        "availability",
        "evidence",
        "reason",
        "declaredOnly",
        "nativeAsk",
    }
)

#: The exact keys an unsupportedCanonical entry may carry.
_UNSUPPORTED_KEYS = frozenset({"canonical", "appliesTo", "reason"})


class ToolCatalogError(PactHarnessError):
    """The catalog could not be read (missing, unreadable, or not an object)."""


@dataclass(frozen=True, slots=True)
class CatalogRow:
    """One native tool and how the catalog accounts for it."""

    native: str
    canonical: str | None
    mutating: bool
    channel: str
    policy: str
    gate: str | None
    applies_to: tuple[str, ...]
    availability: str
    evidence: str
    reason: str = ""
    #: True when the row is a declared-only channel whose observation could not
    #: be taken (S2's documented exception to the snapshot-must-be-live rule).
    declared_only: bool = False
    #: True when the host renders the approval ask itself, so PACT must not
    #: render a second one (G-16). A documentation/binding artifact: the bridge
    #: never reads the catalog (design A8, P6 §2.2).
    native_ask: bool = False

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the doctor."""
        return {
            "native": self.native,
            "canonical": self.canonical,
            "mutating": self.mutating,
            "channel": self.channel,
            "policy": self.policy,
            "gate": self.gate,
            "appliesTo": list(self.applies_to),
            "availability": self.availability,
            "evidence": self.evidence,
            "reason": self.reason,
            **({"declaredOnly": True} if self.declared_only else {}),
            **({"nativeAsk": True} if self.native_ask else {}),
        }


@dataclass(frozen=True, slots=True)
class CatalogReport:
    """The doctor and the tests share one report."""

    rows: tuple[CatalogRow, ...]
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    declared: int
    observed: int
    mutating: int
    gated: int
    exempt: int
    unverified: int

    def to_dict(self) -> dict[str, object]:
        """The doctor JSON block."""
        return {
            "rows": [row.to_dict() for row in self.rows],
            "failures": list(self.failures),
            "warnings": list(self.warnings),
            "summary": {
                "declared": self.declared,
                "observed": self.observed,
                "mutating": self.mutating,
                "gated": self.gated,
                "exempt": self.exempt,
                "unverified": self.unverified,
            },
        }


def catalog_path(harness_root: Path, adapter_id: str = "dsh") -> Path:
    """The catalog path for one adapter inside a harness checkout."""
    if adapter_id == "dsh":
        return Path(harness_root) / CATALOG_RELATIVE
    return (
        Path(harness_root)
        / "docs"
        / "conformance"
        / f"{adapter_id}-tool-catalog.json"
    )


def read_catalog(path: Path) -> Mapping[str, Any]:
    """Read the JSON object; raise when the evidence cannot be read."""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ToolCatalogError(f"tool catalog missing: {path}") from exc
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ToolCatalogError(f"tool catalog unreadable: {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ToolCatalogError(f"tool catalog is not a JSON object: {path}")
    return raw


def evaluate_catalog(
    payload: Mapping[str, Any],
    *,
    matrix: GateMatrix | None = None,
    live_tools: Iterable[str] | None = None,
    live_scope: str | None = None,
    adapter_id: str = "dsh",
    observed_tools: Iterable[str] | None = None,
    live_channel: str | None = None,
    live_drift_is_error: bool = False,
) -> CatalogReport:
    """Validate the catalog's schema, its completeness and (optionally) live drift."""
    failures: list[str] = []
    warnings: list[str] = []

    schema_version = payload.get("schemaVersion")
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        failures.append("catalog_schema_invalid: schemaVersion must be an integer")
        schema_version = 1

    snapshot_raw = payload.get("snapshot")
    snapshot: tuple[str, ...] = ()
    if not isinstance(snapshot_raw, dict):
        failures.append("catalog_schema_invalid: snapshot must be an object")
    else:
        tools = snapshot_raw.get("tools")
        source_name = snapshot_raw.get("source")
        if not isinstance(source_name, str) or not source_name.strip():
            failures.append("catalog_schema_invalid: snapshot.source must be a non-empty string")
        if not isinstance(tools, list) or not all(isinstance(item, str) for item in tools):
            failures.append("catalog_schema_invalid: snapshot.tools must be an array of strings")
        else:
            snapshot = tuple(tools)

    observed = payload.get("observed")
    observed_payload: dict[str, str] | None = None
    observed_scope: str | None = None
    if not isinstance(observed, dict):
        failures.append("catalog_schema_invalid: observed must be an object")
    else:
        observed_payload = {
            key: str(observed.get(key) or "") for key in ("dshVersion", "profile", "at")
        }
        for key, value in observed_payload.items():
            if not value:
                failures.append(f"catalog_schema_invalid: observed.{key} must be a non-empty string")
        # P6 §2.5: the observed block describes the composition the committed
        # snapshot came from, not the last doctor run. captureScope is required
        # so a claim cannot silently describe a different mount.
        scope = observed.get("captureScope")
        if not isinstance(scope, str) or scope not in OBSERVED_SCOPES:
            failures.append(
                "catalog_schema_invalid: observed.captureScope must be one of "
                f"{sorted(OBSERVED_SCOPES)} (got {scope!r})"
            )
        else:
            observed_scope = scope
            observed_payload["captureScope"] = scope
        preset = observed.get("agentPreset")
        if preset is not None and not isinstance(preset, str):
            failures.append(
                "catalog_schema_invalid: observed.agentPreset must be a string or null"
            )

    unsupported_raw = payload.get("unsupportedCanonical", [])
    unsupported: list[dict[str, Any]] = []
    if not isinstance(unsupported_raw, list):
        failures.append("catalog_schema_invalid: unsupportedCanonical must be an array")
    else:
        for item in unsupported_raw:
            if not isinstance(item, dict) or not isinstance(item.get("canonical"), str):
                failures.append("catalog_schema_invalid: unsupportedCanonical entry needs canonical")
                continue
            unknown_keys = sorted(set(item) - _UNSUPPORTED_KEYS)
            if unknown_keys:
                failures.append(
                    "catalog_schema_invalid: unsupportedCanonical["
                    + str(item.get("canonical"))
                    + "] has unknown field(s) "
                    + ", ".join(unknown_keys)
                )
            canonical = item["canonical"]
            applies = item.get("appliesTo", [])
            reason = item.get("reason", "")
            if not isinstance(applies, list) or not all(isinstance(value, str) for value in applies):
                failures.append(f"catalog_schema_invalid: unsupportedCanonical[{canonical}].appliesTo")
                applies = []
            if not isinstance(reason, str):
                failures.append(f"catalog_schema_invalid: unsupportedCanonical[{canonical}].reason")
                reason = ""
            if not reason.strip():
                failures.append(f"exempt_without_reason: {canonical}")
            unsupported.append(
                {"canonical": canonical, "appliesTo": list(applies), "reason": reason}
            )

    rows_raw = payload.get("tools")
    rows: list[CatalogRow] = []
    if not isinstance(rows_raw, list):
        failures.append("catalog_schema_invalid: tools must be an array")
        rows_raw = []
    for index, item in enumerate(rows_raw):
        row = _row_from_dict(item, index, failures)
        if row is not None:
            rows.append(row)

    known_gates: set[str] | None = None
    if matrix is not None:
        known_gates = set(matrix.gate_ids())
    else:
        warnings.append("tool catalog gate checks skipped: gate matrix unavailable")

    seen: set[str] = set()
    for row in rows:
        if row.native in seen:
            failures.append(f"duplicate_native: {row.native}")
        seen.add(row.native)
        if row.mutating and row.canonical is None:
            if row.policy != "exempt" or not row.reason.strip():
                failures.append(f"mutating_row_without_coverage: {row.native}")
        if row.policy == "gated":
            if row.gate is None or not row.gate.strip():
                failures.append(f"mutating_row_without_coverage: {row.native}")
            elif known_gates is not None:
                if row.gate not in known_gates:
                    failures.append(f"declared_gate_unknown: {row.gate}")
                else:
                    gate_row = matrix.by_id[row.gate]  # type: ignore[union-attr]
                    # Declared-only rows (packaged/bridge) were never observed
                    # live; asserting the gate's matcher admits them would be an
                    # unverified claim (B1), so only live rows are asserted.
                    if (
                        row.availability == "live"
                        and row.canonical is not None
                        and gate_row.kind == "hook"
                    ):
                        if not matcher_matches(gate_row.matcher, row.canonical):
                            failures.append(
                                f"gate_does_not_match_tool: {gate_row.gate} {row.canonical}"
                            )
        elif row.policy == "exempt" and not row.reason.strip():
            failures.append(f"exempt_without_reason: {row.native}")
        if row.evidence == "unverified":
            warnings.append(f"catalog_row_unverified: {row.native}")

    covered = {
        row.canonical
        for row in rows
        if row.canonical is not None and adapter_id in row.applies_to
    } | {
        str(item["canonical"])
        for item in unsupported
        if adapter_id == "dsh"
        or not item["appliesTo"]
        or adapter_id in item["appliesTo"]
    }
    for canonical in sorted(MUTATING_TOOLS):
        if canonical not in covered:
            failures.append(f"mutating_tool_unmapped: {canonical}")

    # A declared upstream-only name is covered by its own declaration, never by
    # a synthetic adapter row: it has no native, and the catalog is adapter-scoped.
    # The MUTATING_TOOLS guard keeps its mutating subset; the catalog-boundary and
    # structure checks cover every declared name, so a non-mutating declaration
    # (REPL, Poll) cannot drift into the catalog or lose its owner unguarded.
    for name in sorted(declared_mutating_names()):
        if name in MUTATING_TOOLS:
            failures.append(f"declared_name_in_mutating_tools: {name}")
    for name in sorted(DECLARED_UPSTREAM_ONLY):
        if name in covered:
            failures.append(f"declared_name_in_catalog: {name}")
        entry = DECLARED_UPSTREAM_ONLY[name]
        if not entry.reason.strip() or not entry.owner.strip():
            failures.append(f"declared_name_without_owner: {name}")

    rowed = {row.native for row in rows}
    by_native = {row.native: row for row in rows}
    if observed_tools is not None:
        for name in sorted(set(observed_tools) - rowed):
            failures.append(f"captured_tool_unmapped: {name}")
    for name in sorted(set(snapshot) - rowed):
        failures.append(f"snapshot_tool_unmapped: {name}")
    # S2: the snapshot is a LIVE observation, so a snapshot name whose row says
    # packaged/bridge is a declared row pretending to have been observed.
    for name in sorted(set(snapshot) & rowed):
        row = by_native[name]
        documented_exception = row.availability == "bridge" or row.declared_only
        if row.availability != "live" and not documented_exception:
            failures.append(
                f"snapshot_name_not_live: {name} (availability {row.availability})"
            )
    for row in rows:
        if row.availability == "live" and row.native not in snapshot:
            failures.append(f"live_row_not_observed: {row.native}")

    live = tuple(live_tools) if live_tools is not None else ()
    scope = live_scope if isinstance(live_scope, str) else None
    if live_tools is not None and live_channel is not None:
        findings = failures if live_drift_is_error else warnings
        expected_live = {
            row.native
            for row in rows
            if row.channel == live_channel
            and not row.declared_only
            and row.availability in {"live", "bridge"}
        }
        for name in sorted(set(live) - expected_live):
            findings.append(f"live_tool_not_in_catalog: {name}")
        for name in sorted(expected_live - set(live)):
            findings.append(f"catalog_tool_not_live: {name}")
    elif live_tools is not None:
        for name in sorted(set(live) - rowed):
            warnings.append(f"live_tool_not_in_catalog: {name}")
        missing_live = [
            row.native for row in rows if row.availability == "live" and row.native not in live
        ]
        if scope == "global":
            # P6 §2.6: a deployment-global capture cannot see agent-scoped
            # tools, so the per-row flood is one defect repeated, not N
            # findings. One structural warning names the missing rows and the expected cause.
            if missing_live:
                names = ", ".join(missing_live)
                warnings.append(
                    "catalog_capture_global_scope: the activation record captured the "
                    f"deployment-global view; {len(missing_live)} catalog row(s) marked live "
                    "are absent from the deployment-global capture (agent-scoped in a "
                    "preset-based profile is the expected cause, not a determined per-row "
                    f"cause): {names}"
                )
        elif scope == "agent":
            # The honest drift signal: an agent-scoped capture can see the
            # preset tools, so a live row missing from it is real drift.
            for native in missing_live:
                warnings.append(f"catalog_tool_not_live: {native}")
        elif scope is None:
            for native in missing_live:
                warnings.append(f"catalog_tool_not_live: {native}")
            warnings.append(
                "catalog_capture_scope_unknown: the activation record predates the scope field"
            )
        else:
            # N3: an unrecognised scope (a future deployment value, or a corrupt
            # record) must not be silently read as the agent branch. Keep the
            # per-row drift signal, but name the unknown value.
            for native in missing_live:
                warnings.append(f"catalog_tool_not_live: {native}")
            warnings.append(
                "catalog_capture_scope_unknown: the activation record carries an "
                f"unrecognised capture scope {scope!r} (expected 'agent' or 'global')"
            )
        # Both blocks say which composition they observed: when both are known
        # and differ, a re-stamp must not silently describe a different mount
        # (design P6 §2.5; today the catalog is sdk-bindings, so this cannot fire).
        if (
            observed_scope in {"global", "agent"}
            and scope in {"global", "agent"}
            and observed_scope != scope
        ):
            warnings.append(
                f"catalog_observed_scope_mismatch: catalog={observed_scope} activation={scope}"
            )

    mutating = sum(1 for row in rows if row.mutating)
    gated = sum(1 for row in rows if row.policy == "gated")
    exempt = sum(1 for row in rows if row.policy == "exempt")
    unverified = sum(1 for row in rows if row.evidence == "unverified")
    observed_count = len(live) if live_tools is not None else len(snapshot)
    return CatalogReport(
        rows=tuple(rows),
        failures=tuple(dict.fromkeys(failures)),
        warnings=tuple(dict.fromkeys(warnings)),
        declared=len(rows),
        observed=observed_count,
        mutating=mutating,
        gated=gated,
        exempt=exempt,
        unverified=unverified,
    )


def _enum_field(
    item: dict[str, Any],
    field: str,
    allowed: frozenset[str],
    default: str,
    where: str,
    failures: list[str],
) -> str:
    """Validate one enum row field without hashing a non-string value.

    A raw ``value not in frozenset(...)`` raises TypeError for a list or dict and
    reports nothing about which row failed; the guard reports the row, field,
    offending value and allowed set instead, and falls back to the field default.
    """
    value = item.get(field)
    if not isinstance(value, str):
        failures.append(
            f"catalog_schema_invalid: {where}.{field} must be a string, got "
            f"{type(value).__name__} ({value!r}); allowed: {sorted(allowed)}"
        )
        return default
    if value not in allowed:
        failures.append(
            f"catalog_schema_invalid: {where}.{field} must be one of {sorted(allowed)} "
            f"(got {value!r})"
        )
        return default
    return value


def _row_from_dict(item: Any, index: int, failures: list[str]) -> CatalogRow | None:
    where = f"tools[{index}]"
    if not isinstance(item, dict):
        failures.append(f"catalog_schema_invalid: {where} must be an object")
        return None
    native = item.get("native")
    if not isinstance(native, str) or not native.strip():
        failures.append(f"catalog_schema_invalid: {where}.native must be a non-empty string")
        return None
    where = f"tools[{native}]"
    unknown_keys = sorted(set(item) - _ROW_KEYS)
    if unknown_keys:
        failures.append(
            f"catalog_schema_invalid: {where} has unknown field(s) "
            + ", ".join(unknown_keys)
        )
    canonical = item.get("canonical")
    if canonical is not None and not isinstance(canonical, str):
        failures.append(f"catalog_schema_invalid: {where}.canonical must be a string or null")
        canonical = None
    mutating = item.get("mutating")
    if not isinstance(mutating, bool):
        failures.append(f"catalog_schema_invalid: {where}.mutating must be a boolean")
        mutating = False
    channel = _enum_field(item, "channel", CHANNELS, "tool", where, failures)
    policy = _enum_field(item, "policy", POLICIES, "exempt", where, failures)
    gate = item.get("gate")
    if gate is not None and not isinstance(gate, str):
        failures.append(f"catalog_schema_invalid: {where}.gate must be a string or null")
        gate = None
    applies = item.get("appliesTo", [])
    if not isinstance(applies, list) or not all(isinstance(value, str) for value in applies):
        failures.append(f"catalog_schema_invalid: {where}.appliesTo must be an array of strings")
        applies = []
    availability = _enum_field(item, "availability", AVAILABILITY, "live", where, failures)
    evidence = _enum_field(item, "evidence", EVIDENCE, "unverified", where, failures)
    reason = item.get("reason", "")
    if not isinstance(reason, str):
        failures.append(f"catalog_schema_invalid: {where}.reason must be a string")
        reason = ""
    declared_only = item.get("declaredOnly", False)
    if not isinstance(declared_only, bool):
        failures.append(f"catalog_schema_invalid: {where}.declaredOnly must be a boolean")
        declared_only = False
    native_ask = item.get("nativeAsk", False)
    if not isinstance(native_ask, bool):
        failures.append(f"catalog_schema_invalid: {where}.nativeAsk must be a boolean")
        native_ask = False
    if native_ask and channel != "tool":
        failures.append(
            f'catalog_schema_invalid: {where}.nativeAsk requires channel "tool"'
        )
    if native_ask and policy != "exempt":
        failures.append(
            f'catalog_schema_invalid: {where}.nativeAsk requires policy "exempt"'
        )
    if native_ask and gate is not None:
        failures.append(
            f"catalog_schema_invalid: {where}.nativeAsk requires a null gate"
        )
    return CatalogRow(
        native=native,
        canonical=canonical,
        mutating=mutating,
        channel=channel,
        policy=policy,
        gate=gate,
        applies_to=tuple(applies),
        availability=availability,
        evidence=evidence,
        reason=reason,
        declared_only=declared_only,
        native_ask=native_ask,
    )


def evaluate_catalog_path(
    path: Path,
    *,
    matrix: GateMatrix | None = None,
    live_tools: Iterable[str] | None = None,
    live_scope: str | None = None,
    adapter_id: str = "dsh",
    observed_tools: Iterable[str] | None = None,
    live_channel: str | None = None,
    live_drift_is_error: bool = False,
) -> CatalogReport:
    """Read and evaluate one catalog file (the doctor's entry point)."""
    payload = read_catalog(path)
    return evaluate_catalog(
        payload,
        matrix=matrix,
        live_tools=live_tools,
        live_scope=live_scope,
        adapter_id=adapter_id,
        observed_tools=observed_tools,
        live_channel=live_channel,
        live_drift_is_error=live_drift_is_error,
    )


def summarize(report: CatalogReport) -> dict[str, object]:
    """The doctor JSON block for one report."""
    return report.to_dict()


__all__ = [
    "AVAILABILITY",
    "CATALOG_RELATIVE",
    "CHANNELS",
    "EVIDENCE",
    "POLICIES",
    "CatalogReport",
    "CatalogRow",
    "OBSERVED_SCOPES",
    "ToolCatalogError",
    "catalog_path",
    "evaluate_catalog",
    "evaluate_catalog_path",
    "read_catalog",
    "summarize",
]
