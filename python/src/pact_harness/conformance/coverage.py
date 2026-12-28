"""Event coverage: does each host bridge emit what the registry and claims assume?

Two independent sources are compared: the vendored hook registry and the host's
own event evidence. DSH reads its JavaScript declarations through one Node
subprocess. Kimi executes its stdlib Python normalizer over the real captured
JSONL hooks, including derived Agent spawn and TurnStarted completion events.

The kind-to-manifest map is imported from runtime.manifest, shared with the
engine and adapters. Matcher membership is the harness gate vocabulary, not the
bridge inventory. A token the DSH adapter cannot emit is informational detail,
because a gate may legitimately name a tool no adapter can emit.

A report contains per-registration verdicts and failure strings shared by pact
doctor and contract tests. CoverageError means the evidence could not be read;
DSH retains its warning-only doctor behavior, while declared Kimi evidence is
required and its read failure is a doctor error.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapters.registry import get_adapter, normalize_adapter_id
from ..capabilities import Capability
from ..errors import PactHarnessError
from ..runtime.manifest import MANIFEST_BY_KIND
from ..runtime.matchers import matcher_tokens
from ..runtime.registry import HookRegistry
from ..runtime.vocabulary import gate_vocabulary

#: Per-registration verdicts, in the doctor vocabulary.
EMITTED = "EMITTED"
MATCHER_GAP = "MATCHER-GAP"
DECLARE_UNSUPPORTED = "DECLARE-UNSUPPORTED"
NEVER_EMITTED = "NEVER-EMITTED"


class CoverageError(PactHarnessError):
    """The bridge event declaration could not be read."""


@dataclass(frozen=True, slots=True)
class EmittedKind:
    """One event kind the bridge declares it emits, and the host hook it rides."""

    kind: str
    dsh_hook: str
    manifest: str
    host_hook: str | None = None

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view for the doctor."""
        if self.host_hook is not None:
            return {
                "kind": self.kind,
                "host_hook": self.host_hook,
                "manifest": self.manifest,
            }
        return {"kind": self.kind, "dsh_hook": self.dsh_hook, "manifest": self.manifest}


@dataclass(frozen=True, slots=True)
class UnsupportedDeclaration:
    """One manifest event the bridge declares it cannot emit, and why."""

    manifest: str
    capability: str
    reason: str
    warning: str

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view for the doctor."""
        return {
            "manifest": self.manifest,
            "capability": self.capability,
            "reason": self.reason,
            "warning": self.warning,
        }


@dataclass(frozen=True, slots=True)
class UnsupportedToolDeclaration:
    """One canonical tool matcher the bridge declares it cannot emit, and why."""

    tool: str
    capability: str
    reason: str
    warning: str

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view for the doctor."""
        return {
            "tool": self.tool,
            "capability": self.capability,
            "reason": self.reason,
            "warning": self.warning,
        }


@dataclass(frozen=True, slots=True)
class CoverageRow:
    """One registration accounting."""

    event: str
    hook: str
    matcher: str | None
    verdict: str
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the doctor."""
        return {
            "event": self.event,
            "hook": self.hook,
            "matcher": self.matcher,
            "verdict": self.verdict,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class BridgeInventory:
    """What the bridge says it emits, parsed from its own declaration."""

    emitted: tuple[EmittedKind, ...]
    unsupported: tuple[UnsupportedDeclaration, ...]
    canonical_tools: frozenset[str]
    unsupported_tools: tuple[UnsupportedToolDeclaration, ...] = ()
    native_tools: frozenset[str] = field(default_factory=frozenset)
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """The doctor and the tests shared evidence."""

    rows: tuple[CoverageRow, ...]
    emitted: tuple[EmittedKind, ...]
    unsupported: tuple[UnsupportedDeclaration, ...]
    failures: tuple[str, ...]
    registrations: int
    canonical_tools: tuple[str, ...]
    unsupported_tools: tuple[UnsupportedToolDeclaration, ...] = ()
    native_tools: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()


def bridge_inventory_paths(harness_root: Path) -> tuple[Path, Path]:
    """The two bridge files that carry the declaration, in read order."""
    lib = Path(harness_root) / "adapters" / "dsh" / "lib"
    return lib / "events.js", lib / "tools.js"


#: The one JS read. Imports the two bridge modules as ESM and prints the three
#: declarations as JSON. argv carries the file URLs because turning a path into
#: a file:// URL is something only the JS side should do.
_READ_INVENTORY_JS = (
    "const events = await import(process.argv[1]);"
    " const tools = await import(process.argv[2]);"
    " console.log(JSON.stringify({"
    " emitted: events.EMITTED_EVENTS,"
    " unsupported: events.UNSUPPORTED_EVENTS,"
    " canonicalTools: tools.CANONICAL_TOOL_NAMES,"
    " }));"
)


def read_bridge_inventory(
    events_js: Path, tools_js: Path, *, node: str = "node"
) -> BridgeInventory:
    """Read the bridge declaration through one node subprocess.

    One subprocess, no duplicated list on the Python side: a second copy here
    would be the same drift the module exists to catch. Raises CoverageError
    when the evidence cannot be read -- a missing node, a missing bridge file
    (an installed wheel need not ship adapters/dsh), or a declaration whose
    shape is not the frozen one.
    """
    for path in (events_js, tools_js):
        if not Path(path).is_file():
            raise CoverageError(f"bridge module missing: {path}")
    executable = shutil.which(node) or (node if Path(node).is_file() else None)
    if executable is None:
        raise CoverageError(
            "node not found on PATH: event coverage needs node to read the bridge "
            "declaration (install node 20, or run the contract lane with setup-node)"
        )
    try:
        completed = subprocess.run(
            [
                executable,
                "--input-type=module",
                "-e",
                _READ_INVENTORY_JS,
                Path(events_js).resolve().as_uri(),
                Path(tools_js).resolve().as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoverageError(
            f"node timed out reading the bridge declaration after {exc.timeout}s"
        ) from exc
    except OSError as exc:
        # A non-executable or unreadable interpreter path: the evidence is
        # unreadable, not the platform broken. The doctor warns; it never
        # tracebacks on a permission error.
        raise CoverageError(
            f"node could not be executed ({executable}): {exc}"
        ) from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        reason = detail[-1] if detail else "no output"
        raise CoverageError(f"node could not read the bridge declaration: {reason}")
    try:
        payload = json.loads(completed.stdout)
    except ValueError as exc:
        raise CoverageError(f"bridge declaration is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise CoverageError("bridge declaration is not a JSON object")
    return _inventory_from(payload, events_js, tools_js)


#: Required empirical captures: SHA-256, raw records, and normalized EventV1 count.
KIMI_REQUIRED_FIXTURES = {
    "acp-lifecycle.jsonl": (
        "4b5d33ec2ecd87fe58e2e70ef95169a2003357f3495c2c272812ba949c1838a2",
        7,
        6,
    ),
    "agent-resume.jsonl": (
        "ce7e84f00b42e1168ebb7b82510dffd4e1d9442ce0c7ed2c145a6a93dfe83443",
        12,
        12,
    ),
    "background-task.jsonl": (
        "a07c00d719b535573cdcb3b88bdff52d746c0d16dff87ff14ec8e8a292084743",
        10,
        8,
    ),
    "basic.jsonl": (
        "22e5d64c77178de76ec77012dce6c9cefdfbe8e6d3a3a7a938d45302f7d3efdf",
        5,
        4,
    ),
    "compact.jsonl": (
        "869c6b8ad75de44f99ec8711d3c7479b1b6cc2cb3b76abc612fb462faa048de9",
        9,
        8,
    ),
    "orchestrator-profile.jsonl": (
        "de7551bbbb5a7bb3690f3f853262bf6b8c57a42ff79f4e6d32ddd7881ead85f1",
        1,
        1,
    ),
    "parallel-subagents.jsonl": (
        "0ef5faeeaf546074f16f1467a2aec554fd12e48032c514b0518d2718192c49c4",
        23,
        20,
    ),
    "stop-failure.jsonl": (
        "1e141c6f9e6d6e978c0d764da63188f191d089dcac660f6a83d3541ee68aafd9",
        4,
        2,
    ),
}


_READ_KIMI_INVENTORY_PY = r'''
import json
import sys
from pathlib import Path

host_root = Path(sys.argv[1])
sys.path.insert(0, str(host_root))
from pact_kimi.events import CANONICAL_TOOLS, normalize

manifest = json.loads((host_root / "kimi.plugin.json").read_text(encoding="utf-8"))
hooks = manifest.get("hooks") if isinstance(manifest, dict) else None
if not isinstance(hooks, list) or not hooks:
    raise ValueError("Kimi managed manifest declares no hooks")
declared_hooks = {
    hook.get("event")
    for hook in hooks
    if isinstance(hook, dict) and isinstance(hook.get("event"), str)
}
if len(declared_hooks) != len(hooks):
    raise ValueError("Kimi managed manifest has a malformed or duplicate hook")
fixture_root = host_root / "fixtures"
fixture_paths = sorted(fixture_root.glob("*.jsonl"))
if not fixture_paths:
    raise ValueError(f"Kimi captured fixtures are missing: {fixture_root}")
emitted = {}
native_tools = set()
canonical_tools = set(CANONICAL_TOOLS.values())
observed_hooks = set()
evidence = []
for fixture_path in fixture_paths:
    normalized_count = 0
    with fixture_path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            record = json.loads(line)
            payload = record.get("payload", record) if isinstance(record, dict) else None
            if not isinstance(payload, dict):
                raise ValueError(f"{fixture_path}:{line_number}: capture is not an object")
            native_hook = payload.get("hook_event_name")
            if native_hook not in declared_hooks:
                continue
            observed_hooks.add(native_hook)
            event = normalize(payload, now="2026-12-12T00:00:00Z")
            if event is None:
                continue
            kind = event.get("kind")
            if not isinstance(kind, str):
                raise ValueError(f"{fixture_path}:{line_number}: normalized kind is missing")
            emitted[(kind, native_hook)] = {"kind": kind, "dshHook": native_hook}
            normalized_count += 1
            tool = event.get("tool")
            if isinstance(tool, dict):
                native = tool.get("native")
                canonical = tool.get("canonical")
                if isinstance(native, str):
                    native_tools.add(native)
                if isinstance(canonical, str):
                    canonical_tools.add(canonical)
            spawn = event.get("payload")
            if isinstance(spawn, dict) and isinstance(spawn.get("native"), str):
                native_tools.add(spawn["native"])
                canonical_tools.add(spawn["native"])
    evidence.append(f"{fixture_path.name}:{normalized_count}")
missing = sorted(declared_hooks - observed_hooks)
if missing:
    raise ValueError("Kimi declared hooks lack captured fixtures: " + ", ".join(missing))
if not emitted:
    raise ValueError("Kimi captured fixtures produced no normalized events")
print(json.dumps({
    "emitted": sorted(emitted.values(), key=lambda item: (item["kind"], item["dshHook"])),
    "nativeTools": sorted(native_tools | set(CANONICAL_TOOLS)),
    "canonicalTools": sorted(canonical_tools),
    "evidence": evidence,
}))
'''


def _validate_kimi_captures(host_root: Path) -> None:
    fixture_root = host_root / "fixtures"
    actual = {path.name: path for path in fixture_root.glob("*.jsonl")}
    expected = KIMI_REQUIRED_FIXTURES
    for name in sorted(set(expected) - set(actual)):
        raise CoverageError(f"Kimi required capture missing: {name}")
    for name in sorted(set(actual) - set(expected)):
        raise CoverageError(f"Kimi unexpected capture: {name}")
    for name, (digest, records, normalized) in expected.items():
        if records <= 0 or normalized <= 0:
            raise CoverageError(f"Kimi capture manifest requires nonzero evidence: {name}")
        try:
            content = actual[name].read_bytes()
        except OSError as exc:
            raise CoverageError(f"Kimi required capture unreadable: {name}: {exc}") from exc
        if hashlib.sha256(content).hexdigest() != digest:
            raise CoverageError(f"Kimi capture manifest SHA-256 mismatch: {name}")
        actual_records = len(content.splitlines())
        if actual_records != records:
            raise CoverageError(
                f"Kimi capture record count mismatch: {name} "
                f"expected {records}, got {actual_records}"
            )


def _validate_kimi_normalized_counts(evidence: list[str]) -> None:
    actual: dict[str, int] = {}
    for entry in evidence:
        name, separator, count = entry.rpartition(":")
        if not separator or name not in KIMI_REQUIRED_FIXTURES or not count.isdigit():
            raise CoverageError(f"Kimi normalized capture evidence is malformed: {entry!r}")
        actual[name] = int(count)
    for name, (_digest, _records, normalized) in KIMI_REQUIRED_FIXTURES.items():
        if actual.get(name) != normalized:
            raise CoverageError(
                f"Kimi normalized evidence count mismatch: {name} "
                f"expected {normalized}, got {actual.get(name)}"
            )


def read_kimi_bridge_inventory(
    harness_root: Path, *, python: str | None = None
) -> BridgeInventory:
    """Normalize the real captured Kimi hooks with the stdlib Python bridge."""
    root = Path(harness_root)
    host_root = root / "adapters" / "kimi-code"
    for relative in ("pact_kimi/events.py", "kimi.plugin.json"):
        if not (host_root / relative).is_file():
            raise CoverageError(f"Kimi bridge evidence missing: {host_root / relative}")
    _validate_kimi_captures(host_root)
    executable = python or sys.executable
    try:
        completed = subprocess.run(
            [executable, "-I", "-S", "-B", "-c", _READ_KIMI_INVENTORY_PY, str(host_root)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoverageError(
            f"Python timed out reading Kimi bridge evidence after {exc.timeout}s"
        ) from exc
    except OSError as exc:
        raise CoverageError(f"Python could not read Kimi bridge evidence: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise CoverageError(
            "Kimi bridge evidence could not be normalized: "
            + (detail[-1] if detail else "no output")
        )
    try:
        payload = json.loads(completed.stdout)
    except ValueError as exc:
        raise CoverageError(f"Kimi bridge evidence is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise CoverageError("Kimi bridge evidence is not a JSON object")
    emitted_raw = payload.get("emitted")
    native_raw = payload.get("nativeTools")
    canonical_raw = payload.get("canonicalTools")
    evidence_raw = payload.get("evidence")
    if not isinstance(emitted_raw, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("kind"), str)
        and isinstance(item.get("dshHook"), str)
        for item in emitted_raw
    ):
        raise CoverageError("Kimi emitted event evidence is malformed")
    if not isinstance(native_raw, list) or not all(
        isinstance(item, str) for item in native_raw
    ):
        raise CoverageError("Kimi native tool evidence is malformed")
    if not isinstance(canonical_raw, list) or not all(
        isinstance(item, str) for item in canonical_raw
    ):
        raise CoverageError("Kimi canonical tool evidence is malformed")
    if not isinstance(evidence_raw, list) or not all(
        isinstance(item, str) for item in evidence_raw
    ):
        raise CoverageError("Kimi fixture evidence is malformed")
    _validate_kimi_normalized_counts(evidence_raw)
    unsupported = _read_kimi_unsupported(root)
    return BridgeInventory(
        emitted=tuple(
            EmittedKind(
                kind=item["kind"],
                dsh_hook=item["dshHook"],
                manifest=MANIFEST_BY_KIND.get(item["kind"], ""),
            )
            for item in emitted_raw
        ),
        unsupported=unsupported,
        canonical_tools=frozenset(canonical_raw),
        native_tools=frozenset(native_raw),
        evidence=tuple(evidence_raw),
    )


def _read_kimi_unsupported(harness_root: Path) -> tuple[UnsupportedDeclaration, ...]:
    path = harness_root / "docs" / "conformance" / "kimi-code-claim-matrix.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise CoverageError(f"Kimi unsupported-event declarations are unreadable: {exc}") from exc
    capabilities = payload.get("capabilities") if isinstance(payload, dict) else None
    if not isinstance(capabilities, dict):
        raise CoverageError("Kimi claim matrix has no capability declarations")
    declarations: list[UnsupportedDeclaration] = []
    for capability, row in capabilities.items():
        if not isinstance(row, dict) or row.get("status") != "declared-unsupported":
            continue
        if not capability.startswith("event."):
            continue
        kind = capability[len("event.") :]
        manifest = MANIFEST_BY_KIND.get(kind)
        reason = row.get("honestLimit")
        if manifest is None or not isinstance(reason, str) or not reason.strip():
            raise CoverageError(
                f"Kimi unsupported-event declaration is malformed: {capability}"
            )
        declarations.append(
            UnsupportedDeclaration(
                manifest=manifest,
                capability=capability,
                reason=reason,
                warning=f"{manifest}: {reason}",
            )
        )
    return tuple(declarations)


def _inventory_from(
    payload: dict[str, Any], events_js: Path, tools_js: Path
) -> BridgeInventory:
    for key in ("emitted", "unsupported", "canonicalTools"):
        if key not in payload:
            source = events_js if key != "canonicalTools" else tools_js
            exported = {
                "emitted": "EMITTED_EVENTS",
                "unsupported": "UNSUPPORTED_EVENTS",
                "canonicalTools": "CANONICAL_TOOL_NAMES",
            }[key]
            raise CoverageError(f"{source} does not export {exported}")
    emitted_raw = payload["emitted"]
    unsupported_raw = payload["unsupported"]
    tools_raw = payload["canonicalTools"]
    if not isinstance(emitted_raw, list) or not isinstance(unsupported_raw, list):
        raise CoverageError("EMITTED_EVENTS/UNSUPPORTED_EVENTS must be arrays")
    if not isinstance(tools_raw, list) or not all(
        isinstance(item, str) for item in tools_raw
    ):
        raise CoverageError("CANONICAL_TOOL_NAMES must be an array of strings")

    emitted: list[EmittedKind] = []
    for item in emitted_raw:
        if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
            raise CoverageError(f"EMITTED_EVENTS entry is malformed: {item!r}")
        kind = item["kind"]
        dsh_hook = item.get("dshHook")
        emitted.append(
            EmittedKind(
                kind=kind,
                dsh_hook=dsh_hook if isinstance(dsh_hook, str) else "",
                # An unmapped kind is a dead declaration, reported by check 5 --
                # not a read failure, because the declaration itself was valid.
                manifest=MANIFEST_BY_KIND.get(kind, ""),
            )
        )
    unsupported: list[UnsupportedDeclaration] = []
    for item in unsupported_raw:
        if not isinstance(item, dict) or not isinstance(item.get("manifest"), str):
            raise CoverageError(f"UNSUPPORTED_EVENTS entry is malformed: {item!r}")
        unsupported.append(
            UnsupportedDeclaration(
                manifest=item["manifest"],
                capability=str(item.get("capability") or ""),
                reason=str(item.get("reason") or ""),
                warning=str(item.get("warning") or ""),
            )
        )
    return BridgeInventory(
        emitted=tuple(emitted),
        unsupported=tuple(unsupported),
        canonical_tools=frozenset(tools_raw),
    )


def _adapter_unemittable(
    tokens: tuple[str, ...], inventory: BridgeInventory, adapter_id: str
) -> tuple[str, ...]:
    """The matcher tokens the DSH or Antigravity adapter cannot emit, as an informational detail.

    Gate-language membership decides MATCHER-GAP; this decides only what the row
    detail reports. A token here is dead weight on this platform, never a failure:
    the gate still fires for every token the adapter can emit.
    """
    if normalize_adapter_id(adapter_id) not in ("dsh", "antigravity"):
        return ()
    return tuple(token for token in tokens if token not in inventory.canonical_tools)


def read_antigravity_inventory() -> BridgeInventory:
    """Read the Antigravity adapter's own event/tool declarations directly."""
    from ..adapters.antigravity import (
        CANONICAL_TOOL_NAMES,
        EMITTED_EVENTS,
        LIVE_NATIVE_TOOLS,
        UNSUPPORTED_EVENTS,
        UNSUPPORTED_TOOLS,
    )

    emitted: list[EmittedKind] = []
    for item in EMITTED_EVENTS:
        kind = item["kind"]
        hook_name = item.get("antigravity_hook", "")
        emitted.append(
            EmittedKind(
                kind=kind,
                dsh_hook=hook_name,
                manifest=MANIFEST_BY_KIND.get(kind, ""),
                host_hook=hook_name,
            )
        )
    unsupported = tuple(
        UnsupportedDeclaration(
            manifest=item["manifest"],
            capability=item["capability"],
            reason=item["reason"],
            warning=item["warning"],
        )
        for item in UNSUPPORTED_EVENTS
    )
    unsupported_tools = tuple(
        UnsupportedToolDeclaration(
            tool=item["tool"],
            capability=item["capability"],
            reason=item["reason"],
            warning=item["warning"],
        )
        for item in UNSUPPORTED_TOOLS
    )
    return BridgeInventory(
        emitted=tuple(emitted),
        unsupported=unsupported,
        canonical_tools=frozenset(CANONICAL_TOOL_NAMES),
        unsupported_tools=unsupported_tools,
        native_tools=frozenset(LIVE_NATIVE_TOOLS),
    )


def evaluate_coverage(
    plugin_root: Path, adapter_id: str, inventory: BridgeInventory
) -> CoverageReport:
    """Account for every registration and every capability claim.

    The checks, each appending to failures:
    1. reachability -- every registration event is emitted or declared
       unsupported. An unsupported declaration WINS its rows: a manifest the
       bridge says it cannot emit never reads as EMITTED;
    2. matchers -- every matcher token is a gate vocabulary name; a token the
       DSH adapter cannot emit is reported in the row detail and is NOT a failure;
    3. witness -- every declared event.* capability has its kind EMITTED, and
       an emitted manifest may not also be declared unsupported (the two claims
       contradict). The kind is derived from the capability value (exact for all
       14 kinds): EVENT_AGENT_SPAWN_PRE has no EVENT_CAPABILITIES entry, so a
       manifest-level reverse lookup could not witness it. A declared-unsupported
       manifest is NOT a witness -- it is the opposite claim;
    4. unsupported honesty -- each declaration names a real manifest, a real
       capability the adapter does NOT claim, and carries its reason and warning;
    5. declared liveness -- every emitted kind has a manifest that still exists
       in the vendored manifest.
    """
    registry = HookRegistry.from_plugin_root(Path(plugin_root))
    adapter_id = normalize_adapter_id(adapter_id)
    declared = get_adapter(adapter_id).capabilities

    # A manifest can carry more than one kind (PreToolUse runs both tool.pre and
    # agent.spawn.pre), so keep every kind: naming only one would tell a reader
    # that a Bash gate depends on the spawn emitter, which is false.
    kinds_by_manifest: dict[str, list[str]] = {}
    for item in inventory.emitted:
        if item.manifest:
            kinds_by_manifest.setdefault(item.manifest, []).append(item.kind)
    unsupported_by_manifest = {item.manifest: item for item in inventory.unsupported}
    unsupported_tools_by_name = {item.tool: item for item in inventory.unsupported_tools}
    registry_events = set(registry.events)
    # Membership is the gate language, not the adapter's emittable canonicals:
    # a gate may name a tool no adapter can emit, and that is not a gap here.
    accepted = gate_vocabulary()
    registry_matcher_tokens = {
        token
        for registration in registry.registrations
        for token in matcher_tokens(registration.matcher)
    }

    rows: list[CoverageRow] = []
    for registration in registry.registrations:
        event = registration.event
        # Unsupported is checked FIRST: a manifest must never read as EMITTED
        # when the bridge itself declares it cannot emit it. The disjointness
        # check below reports the contradictory declaration separately.
        if event in unsupported_by_manifest:
            rows.append(
                CoverageRow(
                    event=event,
                    hook=registration.hook,
                    matcher=registration.matcher,
                    verdict=DECLARE_UNSUPPORTED,
                    detail=unsupported_by_manifest[event].reason,
                )
            )
        elif event in kinds_by_manifest:
            # The registry validated every matcher at load (registry.py), so a
            # MatcherSyntaxError cannot reach this loop.
            tokens = matcher_tokens(registration.matcher)
            bad_tokens = [token for token in tokens if token not in accepted]
            declared_unsupported_tokens = [
                token for token in tokens if token in unsupported_tools_by_name
            ]
            if bad_tokens:
                unemittable = _adapter_unemittable(tokens, inventory, adapter_id)
                detail = "not a gate vocabulary name: " + ", ".join(bad_tokens)
                if unemittable:
                    detail += f"; {adapter_id} adapter cannot emit: " + ", ".join(
                        unemittable
                    )
                rows.append(
                    CoverageRow(
                        event=event,
                        hook=registration.hook,
                        matcher=registration.matcher,
                        verdict=MATCHER_GAP,
                        detail=detail,
                    )
                )
            elif tokens and len(declared_unsupported_tokens) == len(tokens):
                reasons = "; ".join(
                    dict.fromkeys(
                        unsupported_tools_by_name[token].reason
                        for token in declared_unsupported_tokens
                    )
                )
                rows.append(
                    CoverageRow(
                        event=event,
                        hook=registration.hook,
                        matcher=registration.matcher,
                        verdict=DECLARE_UNSUPPORTED,
                        detail=reasons,
                    )
                )
            else:
                kinds = kinds_by_manifest[event]
                label = "kind" if len(kinds) == 1 else "kinds"
                if declared_unsupported_tokens:
                    supported = [
                        token for token in tokens if token in inventory.canonical_tools
                    ]
                    other_unemittable = [
                        token
                        for token in _adapter_unemittable(tokens, inventory, adapter_id)
                        if token not in unsupported_tools_by_name
                    ]
                    parts: list[str] = []
                    if supported:
                        parts.append(f"supported: {', '.join(supported)}")
                    parts.append(
                        f"declared unsupported: {', '.join(declared_unsupported_tokens)}"
                    )
                    detail = f"emitted by {label} {', '.join(kinds)} ({'; '.join(parts)})"
                    if other_unemittable:
                        detail += f"; {adapter_id} adapter cannot emit: " + ", ".join(
                            other_unemittable
                        )
                else:
                    unemittable = _adapter_unemittable(tokens, inventory, adapter_id)
                    detail = f"emitted by {label} {', '.join(kinds)}"
                    if unemittable:
                        detail += f"; {adapter_id} adapter cannot emit: " + ", ".join(
                            unemittable
                        )
                rows.append(
                    CoverageRow(
                        event=event,
                        hook=registration.hook,
                        matcher=registration.matcher,
                        verdict=EMITTED,
                        detail=detail,
                    )
                )
        else:
            rows.append(
                CoverageRow(
                    event=event,
                    hook=registration.hook,
                    matcher=registration.matcher,
                    verdict=NEVER_EMITTED,
                    detail="no emitted kind and no unsupported declaration names this event",
                )
            )

    failures: list[str] = []
    for row in rows:
        if row.verdict == NEVER_EMITTED:
            failures.append(f"never_emitted: {row.event} ({row.hook})")
        elif row.verdict == MATCHER_GAP:
            failures.append(f"matcher_gap: {row.event} ({row.hook}): {row.detail}")

    emitted_kinds = {item.kind for item in inventory.emitted}
    emitted_manifests = {item.manifest for item in inventory.emitted if item.manifest}
    unsupported_manifests = set(unsupported_by_manifest)
    # Declared-unsupported and emitted are contradictory claims about one
    # manifest. A bridge that adds a compact.pre emitter and forgets to delete
    # the declaration would satisfy both checks on their own; this makes the
    # contradiction fail the report.
    for manifest in sorted(emitted_manifests & unsupported_manifests):
        failures.append(
            f"declaration_conflict: {manifest} is both emitted and declared unsupported"
        )
    for capability in sorted(declared.capabilities, key=lambda item: item.value):
        if not capability.value.startswith("event."):
            continue
        kind = capability.value[len("event.") :]
        # Emitted only. A declared-unsupported manifest is the OPPOSITE of a
        # witness: it says the bridge cannot emit that event, so it may never
        # satisfy a capability claim.
        if kind not in emitted_kinds:
            failures.append(
                f"capability_without_witness: {capability.value} "
                f"(would run as kind {kind or '<unmapped>'})"
            )

    for item in inventory.unsupported:
        if item.manifest not in registry_events:
            failures.append(
                f"unsupported_manifest_unknown: {item.manifest} is not in the vendored registry"
            )
        try:
            capability = Capability(item.capability)
        except ValueError:
            failures.append(
                f"unsupported_capability_unknown: {item.capability} is not a Capability"
            )
        else:
            if capability in declared.capabilities:
                failures.append(
                    f"unsupported_capability_claimed: {item.capability} is both "
                    "declared unsupported and claimed by the adapter"
                )
        if not item.reason.strip():
            failures.append(f"unsupported_reason_empty: {item.manifest}")
        if not item.warning.strip():
            failures.append(f"unsupported_warning_empty: {item.manifest}")

    for item in inventory.unsupported_tools:
        if item.tool not in registry_matcher_tokens:
            failures.append(
                f"unsupported_tool_unknown: {item.tool} does not appear in any vendored registry matcher"
            )
        if item.tool in inventory.canonical_tools:
            failures.append(
                f"declaration_conflict: tool {item.tool} is both mapped and declared unsupported"
            )
        try:
            capability = Capability(item.capability)
        except ValueError:
            failures.append(
                f"unsupported_capability_unknown: {item.capability} is not a Capability"
            )
        else:
            if capability in declared.capabilities:
                failures.append(
                    f"unsupported_capability_claimed: {item.capability} is both "
                    "declared unsupported and claimed by the adapter"
                )
        if not item.reason.strip():
            failures.append(f"unsupported_reason_empty: {item.tool}")
        if not item.warning.strip():
            failures.append(f"unsupported_warning_empty: {item.tool}")

    for item in inventory.emitted:
        if not item.manifest:
            failures.append(
                f"dead_declaration: kind {item.kind} has no entry in the kind->manifest map"
            )
        elif item.manifest not in registry_events:
            failures.append(
                f"dead_declaration: kind {item.kind} maps to {item.manifest}, "
                "which is not in the vendored registry"
            )

    return CoverageReport(
        rows=tuple(rows),
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        failures=tuple(failures),
        registrations=len(registry.registrations),
        canonical_tools=tuple(sorted(inventory.canonical_tools)),
        unsupported_tools=inventory.unsupported_tools,
        native_tools=tuple(sorted(inventory.native_tools)),
        evidence=inventory.evidence,
    )


def summarize(report: CoverageReport) -> dict[str, object]:
    """The doctor JSON payload for one report.

    reachable counts EMITTED registrations only. A declared-unsupported
    registration is accounted for but not reachable, and neither is a
    MATCHER-GAP row: an event whose gate would never fire because its matcher
    names a tool outside the gate vocabulary is not reachable in any sense. Counting either as
    reachable made the summary contradict the table it summarises.
    """
    reachable = sum(1 for row in report.rows if row.verdict == EMITTED)
    declared_unsupported = sum(
        1 for row in report.rows if row.verdict == DECLARE_UNSUPPORTED
    )
    return {
        "rows": [row.to_dict() for row in report.rows],
        "emitted": [item.to_dict() for item in report.emitted],
        "unsupported": [item.to_dict() for item in report.unsupported],
        "unsupported_tools": [item.to_dict() for item in report.unsupported_tools],
        "failures": list(report.failures),
        "registrations": report.registrations,
        "reachable": reachable,
        "declared_unsupported": declared_unsupported,
        "canonical_tools": list(report.canonical_tools),
        "native_tools": list(report.native_tools),
        "evidence": list(report.evidence),
    }


__all__ = [
    "BridgeInventory",
    "CoverageError",
    "CoverageReport",
    "CoverageRow",
    "DECLARE_UNSUPPORTED",
    "EMITTED",
    "EmittedKind",
    "MATCHER_GAP",
    "NEVER_EMITTED",
    "UnsupportedDeclaration",
    "UnsupportedToolDeclaration",
    "KIMI_REQUIRED_FIXTURES",
    "bridge_inventory_paths",
    "evaluate_coverage",
    "read_antigravity_inventory",
    "read_bridge_inventory",
    "read_kimi_bridge_inventory",
    "summarize",
]
