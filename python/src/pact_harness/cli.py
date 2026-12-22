"""The pact command line.

Bare invocation is a passthrough. Upstream documents symlinking its own pact
launcher onto PATH, so a harness that claimed the name and then errored on a
bare invocation would break every existing user. A bare pact, or one carrying
only flags, therefore execs the same command upstream's launcher runs; the
harness's own verbs are new surface underneath.

The doctor is deliberately blunt. It reports what is wired, not what is
intended, and exits non-zero when a claim cannot be backed.
"""

from __future__ import annotations

import argparse
import errno
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import CONTRACT_VERSION, __version__
from .adapters.registry import (
    NotImplementedAdapterError,
    available_adapters,
    detect_adapter,
    get_adapter,
    normalize_adapter_id,
)
from .capabilities import CapabilitySet, Tier
from .errors import PactHarnessError, VendorError
from .journal_lifecycle import scan_journals, session_journals
from .paths import (
    StateRoot,
    expand_tilde_path_strict,
    find_harness_root,
    plugin_dir,
    plugin_source,
    resolve_backlog_dir,
    resolve_compat_root,
    resolve_kimi_code_home,
    resolve_memory_dir,
    resolve_plugin_root,
    resolve_python,
    resolve_safe_home,
    resolve_state_root,
)
from .runtime.decode import sanitize_directive_text
from .runtime.record_read import RecordReadError, read_regular_file
from .runtime.registry import HookRegistry, RegistryError
from .runtime.transport import warm_supported
from .vendor import inspect_vendor, load_pin

EXIT_OK = 0
EXIT_PROBLEM = 1
#: A command-line usage refusal (design §5 names exit 2 for a bad --gate value
#: and for a profile with no managed block), distinct from a failed check.
EXIT_USAGE = 2

PASSTHROUGH_AGENT = "PACT:pact-orchestrator"

_HARNESS_HELP_FLAGS = frozenset({"-h", "--help", "-V", "--version"})

_SCHEMA_DIR = Path(__file__).resolve().parent / "contract" / "schema"


def capabilities_for(adapter: str) -> CapabilitySet:
    """The capabilities an adapter declares, or nothing when it is not shipped."""
    try:
        return get_adapter(adapter).capabilities
    except NotImplementedAdapterError:
        return CapabilitySet()


def _should_passthrough(argv: Sequence[str]) -> bool:
    """Whether this invocation belongs to the upstream launcher, not the harness."""
    if not argv:
        return True
    first = argv[0]
    if not first.startswith("-"):
        return False
    return first not in _HARNESS_HELP_FLAGS


def _launch_claude(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    which=shutil.which,
) -> int:
    """Exec the same command upstream's launcher runs, preserving usage."""
    executable = which("claude")
    if not executable:
        print(
            "pact: no subcommand given and no claude executable on PATH.\n"
            "Run pact --help for the harness commands.",
            file=sys.stderr,
        )
        return 127
    resolved_env = dict(os.environ if env is None else env)
    os.execvpe(executable, [executable, "--agent", PASSTHROUGH_AGENT, *argv], resolved_env)
    return 127  # unreachable; execvpe replaces the process


def _emit(payload: Mapping[str, Any], *, as_json: bool, text: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(text)


def _cmd_version(args: argparse.Namespace) -> int:
    root = find_harness_root()
    pin_text = "unknown"
    if root is not None:
        try:
            pin = load_pin(root)
            pin_text = f"v{pin.pact_version} ({pin.commit[:12]})"
        except VendorError as exc:
            pin_text = f"unknown ({exc})"
    payload = {
        "harness": __version__,
        "contract": CONTRACT_VERSION,
        "pact": pin_text,
        "adapters": list(available_adapters()),
    }
    _emit(
        payload,
        as_json=args.json,
        text=(
            f"pact-harness {__version__}\n"
            f"contract     v{CONTRACT_VERSION}\n"
            f"pact         {pin_text}\n"
            f"adapters     {', '.join(available_adapters())}"
        ),
    )
    return EXIT_OK


def _cmd_paths(args: argparse.Namespace) -> int:
    from .state_contract import contract_payload

    # Normalise before the state-root lookup and before printing: a legacy alias
    # must report the same shipped id that doctor and capabilities report.
    adapter = normalize_adapter_id(args.adapter or detect_adapter())
    state = resolve_state_root(adapter=adapter)
    root = find_harness_root()
    plugin = resolve_plugin_root(harness_root=root)
    cwd = Path.cwd()
    payload = {
        "adapter": adapter,
        "harness_root": str(root) if root else None,
        "plugin_root": str(plugin) if plugin else None,
        "plugin_source": plugin_source(),
        "state_root": str(state.path),
        "state_root_source": state.source,
        "memory_dir": str(resolve_memory_dir()),
        "backlog_dir": str(resolve_backlog_dir()),
        "project_dir": str(cwd),
    }
    # P3 (G-11): the same state-contract payload the doctor reports.
    payload.update(
        contract_payload(state_root=state.path, env=os.environ, home=Path.home(), cwd=cwd)
    )
    compat_lines = "".join(
        f"  {class_id:13}: {entry['path']} ({entry['kind']})"
        + (f" -> {entry['target']}" if entry.get("target") else "")
        + "\n"
        for class_id, entry in payload["compat_writes"].items()
    )
    _emit(
        payload,
        as_json=args.json,
        text=(
            f"adapter      : {adapter}\n"
            f"harness root : {payload['harness_root']}\n"
            f"plugin root  : {payload['plugin_root']} ({payload['plugin_source']})\n"
            f"state root   : {payload['state_root']} ({state.source})\n"
            f"memory       : {payload['memory_dir']} (upstream-pinned)\n"
            f"backlog      : {payload['backlog_dir']} (upstream-pinned)\n"
            f"project dir  : {payload['project_dir']}\n"
            f"compat root  : {payload['compat_root']}\n"
            "compat writes:\n"
            f"{compat_lines}"
            f"contract     : {payload['contract_artifact']} "
            f"({len(payload['state_contract'])} rows)"
        ),
    )
    return EXIT_OK


def _cmd_capabilities(args: argparse.Namespace) -> int:
    # G-17: a legacy id (`generic`) must resolve to the shipped adapter instead
    # of being reported as unimplemented while the adapter is right there.
    adapter = normalize_adapter_id(args.adapter or detect_adapter())
    declared = capabilities_for(adapter)
    payload = {
        "adapter": adapter,
        "tier": declared.tier.value,
        "capabilities": list(declared.sorted_names()),
        "implemented": adapter in available_adapters(),
    }
    body = (
        f"adapter      : {adapter}\n"
        f"tier         : {declared.tier.value}\n"
        f"capabilities : {len(declared.capabilities)} declared"
    )
    if not payload["implemented"]:
        body += (
            "\nnote         : this adapter is not implemented in this build, so nothing is claimed"
            f" (available: {', '.join(available_adapters())})"
        )
    _emit(payload, as_json=args.json, text=body)
    return EXIT_OK


def _schema_problems() -> list[str]:
    problems: list[str] = []
    expected = {
        "event.v1.json": "pact.event.v1",
        "directive.v1.json": "pact.directive.v1",
    }
    for name, schema_id in expected.items():
        path = _SCHEMA_DIR / name
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            problems.append(f"contract schema missing: {path}")
            continue
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"contract schema unreadable: {path}: {exc}")
            continue
        if raw.get("$id") != schema_id:
            problems.append(
                f"contract schema {name} has $id {raw.get('$id')!r}, expected {schema_id!r}"
            )
    return problems


def _agent_memory_root(*, home: Path | None = None) -> Path:
    """The agent-memory root declared as P3 compat #4 (no contract amendment)."""
    resolved_home = home if home is not None else resolve_safe_home()
    return resolved_home / ".claude" / "agent-memory"


def _agent_memory_counts(root: Path) -> dict[str, Any]:
    """Count provisioned persona directories and their index files.

    The bridge provisions PACT-<persona> directories; the doctor only counts what
    exists and never creates or rewrites anything (R3).
    """
    agents = 0
    with_index = 0
    try:
        entries = sorted(Path(root).iterdir())
    except OSError:
        entries = []
    for entry in entries:
        # Only the provisioned PACT-<persona> directories count, and a symlink is
        # never followed or counted (compat #4 is read-only observation here).
        if not entry.name.startswith("PACT-"):
            continue
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            if (entry / "MEMORY.md").is_file() and not (entry / "MEMORY.md").is_symlink():
                with_index += 1
            agents += 1
        except OSError:
            continue
    return {"root": str(root), "agents": agents, "with_memory_index": with_index}


#: The stale-unconfirmed threshold (seconds). Older accepted wakes are surfaced
#: as a warning line, never an error: delivery is a host-scheduling property.
_WAKE_STALE_SECONDS = 900


def _parse_ledger_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _consumption_pairs(send: dict[str, Any], entry: dict[str, Any]) -> bool:
    """The bridge's consumptionPairs rule (one-consumption-per-dispatch, S1).

    When both rows carry a messageId the ids are authoritative and must match.
    Otherwise the rows must name the same target and the consumption must not
    predate the send (an unparseable timestamp is treated as compatible).
    """
    send_id = send.get("messageId") or ""
    entry_id = entry.get("messageId") or ""
    if send_id and entry_id:
        return send_id == entry_id
    if entry.get("to") != send.get("to"):
        return False
    sent_at = send.get("at")
    consumed_at = entry.get("at")
    if sent_at is None or consumed_at is None:
        return True
    return consumed_at >= sent_at


def _read_wake_ledger_file(path: Path, now: datetime, team: str) -> dict[str, Any]:
    """Read one bridge-owned wake-ledger file; never creates anything.

    Schema (P4 design section 3, reconciled with the bridge): a send appends
    {at, from, to, messageId} where messageId may be empty when the host result
    carried none; a consumption appends {at, to, consumed: true}, optionally with
    the dispatch messageId. Each consumption pairs with at most ONE dispatch: the
    exact messageId when both rows carry one (ids are authoritative), otherwise
    the oldest unused compatible consumption for the same target. The ledger is an observability
    surface: a missing file or a malformed line is not an error, it is one fewer
    confirmed send.
    """
    sends: list[dict[str, Any]] = []
    consumed: list[dict[str, Any]] = []
    entries = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                entries += 1
                target = record.get("to")
                if not isinstance(target, str) or not target.strip():
                    continue
                at = _parse_ledger_time(record.get("at"))
                message_id = record.get("messageId")
                if not isinstance(message_id, str):
                    message_id = ""
                if record.get("consumed") is True:
                    consumed.append(
                        {"at": at, "to": target.strip(), "messageId": message_id}
                    )
                    continue
                # The bridge records a dispatch even when the host result carried
                # no messageId (the field is written as an empty string).
                sends.append(
                    {"at": at, "to": target.strip(), "messageId": message_id}
                )
    except FileNotFoundError:
        pass
    except OSError:
        pass
    unconfirmed: list[dict[str, Any]] = []
    # One consumption confirms at most one dispatch (the bridge's rule): a send
    # with an id prefers its exact consumed row; otherwise it pairs the oldest
    # unused compatible consumption for the same target.
    used: set[int] = set()
    for send in sends:
        matched: int | None = None
        if send["messageId"]:
            for index, entry in enumerate(consumed):
                if index in used or entry["to"] != send["to"]:
                    continue
                if entry["messageId"] == send["messageId"]:
                    matched = index
                    break
        if matched is None:
            for index, entry in enumerate(consumed):
                if index in used or entry["to"] != send["to"]:
                    continue
                if _consumption_pairs(send, entry):
                    matched = index
                    break
        if matched is not None:
            used.add(matched)
            continue
        age: int | None = None
        if send["at"] is not None:
            age = max(0, int((now - send["at"]).total_seconds()))
        unconfirmed.append(
            {
                "to": send["to"],
                "age_seconds": age,
                "team": team,
                "messageId": send["messageId"],
            }
        )
    stale = [
        entry
        for entry in unconfirmed
        if isinstance(entry.get("age_seconds"), int)
        and entry["age_seconds"] > _WAKE_STALE_SECONDS
    ]
    return {
        "path": str(path),
        "team": team,
        "entries": entries,
        "unconfirmed_count": len(unconfirmed),
        "unconfirmed": unconfirmed,
        "stale_unconfirmed": stale,
    }


def _wake_ledger_report(state_root: Path) -> dict[str, Any]:
    """All bridge-owned wake ledgers (R2), aggregated and per-file attributed.

    The bridge writes one file per team (wake-ledger-<team>.jsonl) plus the
    legacy global wake-ledger.jsonl. Doctor reads every one under
    PACT_HOME/pact-harness and reports the aggregate keys (kept stable) and a
    per-file 'ledgers' list with the team attribution. A missing directory or a
    malformed line is one fewer confirmed send, never an error.
    """
    directory = Path(state_root) / "pact-harness"
    now = datetime.now(timezone.utc)
    ledgers: list[dict[str, Any]] = []
    try:
        paths = sorted(directory.glob("wake-ledger*.jsonl"))
    except OSError:
        paths = []
    for path in paths:
        stem = path.name[len("wake-ledger"):-len(".jsonl")]
        if stem and not stem.startswith("-"):
            continue
        team = stem[1:] if stem.startswith("-") else ""
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        ledgers.append(_read_wake_ledger_file(path, now, team))
    unconfirmed = [entry for ledger in ledgers for entry in ledger["unconfirmed"]]
    stale = [
        entry
        for entry in unconfirmed
        if isinstance(entry.get("age_seconds"), int)
        and entry["age_seconds"] > _WAKE_STALE_SECONDS
    ]
    return {
        "path": str(directory),
        "ledgers": ledgers,
        "entries": sum(ledger["entries"] for ledger in ledgers),
        "unconfirmed_count": len(unconfirmed),
        "unconfirmed": unconfirmed[-10:],
        "stale_unconfirmed": stale,
    }


def _task_mirror_report(state_root: Path) -> dict[str, Any]:
    """G-49: the task mirror root and team dirs must be real directories.

    The bridge refuses a symlinked component on read, write and remove; this
    check surfaces a pre-planted link from the operator side instead of waiting
    for the next bridge refusal to appear only in a log. Absent is a normal
    state (a fresh install), a symlink or a non-directory is an error.
    """
    tasks = Path(state_root) / "tasks"
    errors: list[str] = []
    teams: list[dict[str, str]] = []

    def classify(target: Path, label: str) -> str:
        try:
            # is_symlink() is the lstat-based check; it is False for an absent
            # path, so a dangling or planted link is still classified as a link.
            if target.is_symlink():
                errors.append(f"task mirror {label} is a symlink, not a directory: {target}")
                return "symlink"
            if not target.exists():
                return "absent"
            if not target.is_dir():
                errors.append(f"task mirror {label} is not a directory: {target}")
                return "not-a-directory"
            return "directory"
        except OSError as exc:
            errors.append(f"task mirror {label} is not inspectable: {target}: {exc}")
            return "error"

    root_state = classify(tasks, "root")
    if root_state == "directory":
        try:
            children = sorted(tasks.iterdir())
        except OSError as exc:
            errors.append(f"task mirror root is not readable: {tasks}: {exc}")
            children = []
        for child in children:
            teams.append({"name": child.name, "state": classify(child, "team " + child.name)})
    return {"path": str(tasks), "root": root_state, "teams": teams, "errors": errors}


def _lifecycle_report() -> dict[str, str]:
    """The declared lifecycle reality doctor prints (P4 sections 2, 3, 5)."""
    return {
        "stop": "interrupt + tombstone; the subagent session persists until session end (declared residual)",
        "wake": "bounded wait_agent; accepted-but-unconsumed sends are surfaced by the wake ledger (visibility, not delivery proof); no --teammate-mode tmux mitigation on DSH",
        "precompact": "unsupported: custom_instructions has no DSH rendering seam (declared in event coverage)",
        "compact": "model-initiated compact unavailable; /compact is a human GUI step",
    }


def _journal_report(state_root: Path) -> dict[str, object]:
    """The session-journal lifecycle block the doctor reports (G-61).

    PACT-generic state, so the block is populated for every adapter. Findings
    are data, not failures by default: the live store intentionally carries the
    recorded 8d763b06 anomaly and G-65-class volume. The strict flag promotes
    findings, unreadable journals and a wholesale scan failure to errors;
    malformed lines stay a data quality warning in both modes.
    """
    root = Path(state_root) / "pact-sessions"
    try:
        scan = scan_journals(session_journals(root), base=root)
    except Exception as exc:  # COLD-B1/S2: store data must never crash the doctor
        # A wholesale scan failure is a REPORTED condition, never a silent zero:
        # the summary entry and the strict flag both key on scanned=False, and the
        # bounded, single-line error text is carried so the failure is diagnosable.
        detail = _forge_display_text(str(exc), bound=240)
        error = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
        return {
            "root": _sanitize_path_display(str(root), bound=512),
            "journals": 0,
            "anchored": 0,
            "unanchored": [],
            "findings": {},
            "findings_total": 0,
            "malformed_lines": 0,
            "unreadable": [],
            "scanned": False,
            "scan_error": error,
        }
    findings: dict[str, list[dict[str, object]]] = {}
    findings_total = 0
    for key, items in scan.findings.items():
        if not items:
            continue
        findings[key] = [
            {"rule": item.rule, "index": item.index, "ts": item.ts, "detail": item.detail}
            for item in items
        ]
        findings_total += len(items)
    return {
        "root": _sanitize_path_display(str(root), bound=512),
        "journals": scan.journals,
        "anchored": scan.anchored,
        "unanchored": list(scan.unanchored),
        "findings": findings,
        "findings_total": findings_total,
        "malformed_lines": scan.malformed_lines,
        "unreadable": list(scan.unreadable),
        "scanned": True,
    }


def _journal_summary_entry(journal: Mapping[str, object]) -> str | None:
    """The ONE aggregated journal entry (a warning by default, an error in strict)."""
    # COLD-S2: a failed scan must be visible. Returning None here made the whole
    # failure a silent zero (no warning, and --strict-journal exited 0).
    if journal.get("scanned") is False:
        error = str(journal.get("scan_error") or "unknown error")
        return f"journal lifecycle: scan failed: {error}; run --strict-journal to fail"
    findings_total = int(journal.get("findings_total") or 0)
    malformed = int(journal.get("malformed_lines") or 0)
    unreadable = journal.get("unreadable")
    unreadable_count = len(unreadable) if isinstance(unreadable, list) else 0
    if not findings_total and not malformed and not unreadable_count:
        return None
    anchored = int(journal.get("anchored") or 0)
    entry = (
        f"journal lifecycle: {findings_total} finding(s) across {anchored} "
        "anchored journal(s); run --strict-journal to fail"
    )
    rules: set[object] = set()
    findings = journal.get("findings")
    if isinstance(findings, dict):
        for items in findings.values():
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        rules.add(item.get("rule"))
    if "work_outside_session" in rules:
        entry += "; work_outside_session findings can include the G-65 allowance gap"
    if unreadable_count:
        entry += f"; {unreadable_count} unreadable journal(s)"
    if malformed:
        entry += f"; {malformed} malformed line(s) skipped"
    return entry


#: Maximum activation-record bytes read by doctor (BLK-10).
_MAX_ACTIVATION_BYTES = 65536

#: Allowlisted schema fields projected from antigravity-activation.json (BLK-10).
_ANTIGRAVITY_ACTIVATION_FIELDS: tuple[str, ...] = (
    "schemaVersion",
    "adapter",
    "mode",
    "enforceGates",
    "gates",
    "defaultRole",
    "activatedAt",
)


def _sanitize_projected_value(value: Any, *, bound: int = 240) -> Any:
    """Recursively sanitize untrusted strings projected from JSON before stdout."""
    if isinstance(value, str):
        return _forge_display_text(value, bound=bound)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, list):
        return [_sanitize_projected_value(item, bound=bound) for item in value]
    if isinstance(value, dict):
        return {
            _forge_display_text(str(k), bound=120): _sanitize_projected_value(v, bound=bound)
            for k, v in value.items()
        }
    return _forge_display_text(str(value), bound=bound)


def _read_antigravity_activation(
    state_root: Path,
) -> tuple[dict[str, object] | None, str | None, list[str]]:
    """Read ``antigravity-activation.json`` safely (BLK-10 / G-49 / Cold r05 S4).

    Refuses symlinks on ``state_root``, ``pact-harness/``, and
    ``antigravity-activation.json``, opens ``pact-harness/`` with
    ``O_DIRECTORY | O_NOFOLLOW`` and opens ``antigravity-activation.json``
    relative to that directory descriptor with ``O_NOFOLLOW | O_NONBLOCK``
    (closing the ancestor-symlink TOCTOU window), checks ``S_ISDIR`` and
    ``S_ISREG``, caps the read at 64 KiB, fails closed on any non-ENOENT
    ``OSError``, and projects and sanitizes only the known activation schema
    fields so arbitrary or control-injected JSON fields are never disclosed by
    ``pact doctor``.
    """
    errors: list[str] = []
    state_path = Path(state_root)
    if "\x00" in str(state_path):
        msg = (
            "antigravity_activation_unreadable: state root contains NUL byte: "
            f"{_forge_display_text(str(state_path))}"
        )
        errors.append(msg)
        return None, msg, errors
    if state_path.is_symlink():
        msg = (
            "antigravity_activation_symlink_state_root: state root is a symlink: "
            f"{_forge_display_text(str(state_path))}"
        )
        errors.append(msg)
        return None, msg, errors

    harness_dir = state_path / "pact-harness"
    activation_path = harness_dir / "antigravity-activation.json"

    if harness_dir.is_symlink():
        msg = (
            "antigravity activation directory is a symlink, not a directory: "
            f"{_forge_display_text(str(harness_dir))}"
        )
        errors.append(msg)
        return None, msg, errors

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(str(harness_dir), dir_flags)
    except FileNotFoundError:
        return None, None, errors
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
            msg = (
                "antigravity activation directory is a symlink, not a directory: "
                f"{_forge_display_text(str(harness_dir))}"
            )
            errors.append(msg)
            return None, msg, errors
        if isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
            if harness_dir.is_symlink():
                msg = (
                    "antigravity activation directory is a symlink, not a directory: "
                    f"{_forge_display_text(str(harness_dir))}"
                )
            else:
                msg = (
                    "antigravity activation directory is not a directory: "
                    f"{_forge_display_text(str(harness_dir))}"
                )
            errors.append(msg)
            return None, msg, errors
        msg = (
            f"antigravity_activation_unreadable: cannot read "
            f"{_forge_display_text(str(harness_dir))}: {_forge_display_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors

    try:
        try:
            dir_st = os.fstat(dir_fd)
        except OSError as exc:
            msg = (
                f"antigravity_activation_unreadable: cannot stat "
                f"{_forge_display_text(str(harness_dir))}: {_forge_display_text(str(exc))}"
            )
            errors.append(msg)
            return None, msg, errors
        if not stat.S_ISDIR(dir_st.st_mode):
            msg = (
                "antigravity activation directory is not a directory: "
                f"{_forge_display_text(str(harness_dir))}"
            )
            errors.append(msg)
            return None, msg, errors

        file_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            fd = os.open("antigravity-activation.json", file_flags, dir_fd=dir_fd)
        except FileNotFoundError:
            return None, None, errors
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                msg = (
                    "antigravity activation file is a symlink, not a regular file: "
                    f"{_forge_display_text(str(activation_path))}"
                )
                errors.append(msg)
                return None, msg, errors
            msg = (
                f"antigravity_activation_unreadable: cannot read "
                f"{_forge_display_text(str(activation_path))}: {_forge_display_text(str(exc))}"
            )
            errors.append(msg)
            return None, msg, errors

        fd_owned = True
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                msg = (
                    "antigravity activation file is not a regular file: "
                    f"{_forge_display_text(str(activation_path))}"
                )
                errors.append(msg)
                return None, msg, errors
            fd_owned = False
            with os.fdopen(fd, "rb") as handle:
                raw_bytes = handle.read(_MAX_ACTIVATION_BYTES + 1)
        except OSError as exc:
            msg = (
                f"antigravity_activation_unreadable: cannot read "
                f"{_forge_display_text(str(activation_path))}: {_forge_display_text(str(exc))}"
            )
            errors.append(msg)
            return None, msg, errors
        finally:
            if fd_owned:
                try:
                    os.close(fd)
                except OSError:
                    pass
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass

    if len(raw_bytes) > _MAX_ACTIVATION_BYTES:
        msg = (
            f"antigravity_activation_oversized: cannot read "
            f"{_forge_display_text(str(activation_path))}: "
            f"exceeds {_MAX_ACTIVATION_BYTES} bytes"
        )
        errors.append(msg)
        return None, msg, errors
    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        msg = (
            f"antigravity_activation_corrupt: cannot read "
            f"{_forge_display_text(str(activation_path))}: {_forge_display_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors
    if not isinstance(loaded, dict):
        msg = (
            "antigravity_activation_invalid_shape: "
            f"{_forge_display_text(str(activation_path))} is not a JSON object"
        )
        errors.append(msg)
        return None, msg, errors
    projected: dict[str, object] = {
        key: _sanitize_projected_value(loaded[key])
        for key in _ANTIGRAVITY_ACTIVATION_FIELDS
        if key in loaded
    }
    return projected, None, errors


_ANTIGRAVITY_REQUIRED_HOOKS: tuple[str, ...] = (
    "SessionStart",
    "PreInvocation",
    "PostInvocation",
    "PreToolUse",
    "PostToolUse",
    "Stop",
)
_ANTIGRAVITY_FLAT_HOOK_EVENTS: frozenset[str] = frozenset(
    {"SessionStart", "PreInvocation", "PostInvocation", "Stop"}
)
_ANTIGRAVITY_GROUPED_HOOK_EVENTS: frozenset[str] = frozenset(
    {"PreToolUse", "PostToolUse"}
)
_ANTIGRAVITY_HOOK_SAFE_PY_FLAGS: frozenset[str] = frozenset(
    {"-P", "-I", "-s", "-S", "-E", "-B", "-u"}
)
_ANTIGRAVITY_HOOK_SHIM_FLAGS: frozenset[str] = frozenset({"--event"})
_ANTIGRAVITY_OS_ROOT_SYMLINKS: frozenset[Path] = frozenset(
    Path(p) for p in ("/tmp", "/var", "/etc", "/bin", "/sbin", "/lib", "/lib64")
)
_ANTIGRAVITY_HOOK_SHELL_OPS: frozenset[str] = frozenset(
    {";", "&&", "||", "|", "&", ">", ">>", "<", "<<", "(", ")"}
)
_ANTIGRAVITY_PLUGIN_JSON_MAX_BYTES = 256 * 1024
_ANTIGRAVITY_VALID_MODES: frozenset[str] = frozenset({"off", "shadow", "enforce"})
_ANTIGRAVITY_MCP_PROBE_TIMEOUT_S = 15.0
_ANTIGRAVITY_MCP_CONFIG_ALLOWED_ENV_KEYS: frozenset[str] = frozenset(
    {"ANTIGRAVITY_PLUGIN_ROOT", "PACT_HOME", "CLAUDE_CONFIG_DIR", "PYTHONPATH"}
)
_ANTIGRAVITY_MCP_ALLOWED_OPTIONS: frozenset[str] = frozenset(
    {"--adapter", "--plugin-root", "--state-root"}
)
_ANTIGRAVITY_MCP_SAFE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "SYSTEMROOT",
)


def _expand_antigravity_tokens(text: str, plugin_dir: Path) -> str:
    """Expand Antigravity plugin path placeholders (``${PLUGIN_ROOT}``, ``${PLUGIN_DATA}``)."""
    root_str = str(plugin_dir)
    return text.replace("${PLUGIN_ROOT}", root_str).replace("${PLUGIN_DATA}", root_str)


def _scan_symlinks_at(
    parent_fd: int,
    subdir: str,
    *,
    error_prefix: str = "antigravity_skills",
) -> tuple[list[str], list[str]]:
    """Walk ``subdir`` relative to an already-open ``parent_fd`` without TOCTOU."""
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        root_fd = os.open(subdir, dir_flags, dir_fd=parent_fd)
    except FileNotFoundError:
        return [], []
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return [_forge_display_text(subdir)], []
        if exc.errno == errno.ENOTDIR:
            try:
                st = os.lstat(subdir, dir_fd=parent_fd)
                if stat.S_ISLNK(st.st_mode):
                    return [_forge_display_text(subdir)], []
            except OSError:
                pass
            return [], [
                f"{error_prefix}_invalid: {_forge_display_text(subdir)} is not a directory"
            ]
        return [], [
            f"{error_prefix}_unreadable: {_forge_display_text(subdir)}: "
            f"{_forge_display_text(str(exc))}"
        ]

    symlinks: list[str] = []
    scan_errors: list[str] = []
    stack: list[tuple[int, str]] = [(root_fd, subdir)]
    try:
        while stack:
            cur_fd, rel_prefix = stack.pop()
            try:
                try:
                    names = sorted(os.listdir(cur_fd))
                except OSError as exc:
                    scan_errors.append(
                        f"{error_prefix}_unreadable: {_forge_display_text(rel_prefix)}: "
                        f"{_forge_display_text(str(exc))}"
                    )
                    continue
                for name in names:
                    rel_path = f"{rel_prefix}/{name}"
                    try:
                        entry_st = os.lstat(name, dir_fd=cur_fd)
                    except OSError as exc:
                        scan_errors.append(
                            f"{error_prefix}_unreadable: {_forge_display_text(rel_path)}: "
                            f"{_forge_display_text(str(exc))}"
                        )
                        continue
                    if stat.S_ISLNK(entry_st.st_mode):
                        symlinks.append(_forge_display_text(rel_path, bound=512))
                    elif stat.S_ISDIR(entry_st.st_mode):
                        try:
                            child_fd = os.open(name, dir_flags, dir_fd=cur_fd)
                        except OSError as exc:
                            if exc.errno == errno.ELOOP:
                                symlinks.append(_forge_display_text(rel_path, bound=512))
                            else:
                                scan_errors.append(
                                    f"{error_prefix}_unreadable: "
                                    f"{_forge_display_text(rel_path)}: "
                                    f"{_forge_display_text(str(exc))}"
                                )
                        else:
                            stack.append((child_fd, rel_path))
            finally:
                try:
                    os.close(cur_fd)
                except OSError:
                    pass
    finally:
        for pending_fd, _ in stack:
            try:
                os.close(pending_fd)
            except OSError:
                pass
    return sorted(symlinks), scan_errors


def _trusted_pact_harness_src() -> Path:
    """Return the resolved source root containing the running ``pact_harness`` package."""
    return Path(__file__).resolve().parents[1]


def _path_is_inside_untrusted(candidate: Path, ancestor: Path) -> bool:
    """True when ``candidate`` (lexically or resolved) lies inside ``ancestor`` (lexically or resolved)."""
    cand_variants: list[Path] = [Path(os.path.abspath(str(candidate)))]
    try:
        cand_variants.append(candidate.resolve())
    except (OSError, RuntimeError, ValueError):
        pass
    anc_variants: list[Path] = [Path(os.path.abspath(str(ancestor)))]
    try:
        anc_variants.append(ancestor.resolve())
    except (OSError, RuntimeError, ValueError):
        pass
    for cand in cand_variants:
        for anc in anc_variants:
            try:
                cand.relative_to(anc)
                return True
            except ValueError:
                continue
    return False


def _ancestors_root_owned_and_unwritable(path: Path) -> bool:
    """Verify every ancestor directory from ``/`` down to ``path.parent`` is root-owned and non-0o022.

    Any symlink component along the chain (e.g. Debian ``/bin -> /usr/bin``) must
    itself be root-owned (``lstat.st_uid == 0``) and resolve to a root-owned,
    non-group/world-writable directory.
    """
    parent = Path(os.path.abspath(str(path))).parent
    parts = parent.parts
    if not parts:
        return False
    cur = Path(parts[0])
    chain = [cur]
    for part in parts[1:]:
        cur = cur / part
        chain.append(cur)
    for anc in chain:
        try:
            lst = os.lstat(anc)
            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid != 0:
                    return False
                st = os.stat(anc)
            else:
                st = lst
        except OSError:
            return False
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_uid != 0
            or (st.st_mode & 0o022) != 0
        ):
            return False
    return True


def _is_trusted_parent_alias(cand_parent: Path, sys_parent: Path) -> bool:
    """Verify PEP 405 parent directory identity between candidate and ``sys.executable`` (R7-B1).

    Accepts either:
    - Exact lexical equality (``cand_parent == sys_parent``), guaranteeing bit-for-bit
      identical ``dirname(argv[0])`` and ``dirname(dirname(argv[0]))``; OR
    - An OS-managed root-owned symlink alias ONLY (e.g. ``/bin -> /usr/bin`` or
      ``/var -> /private/var``): both resolve to the same real directory, EVERY symlink
      component along either chain is root-owned with root-owned unwritable ancestors and
      a root-owned unwritable target directory, AND both PEP 405 ``pyvenv.cfg`` positions
      (``parent/pyvenv.cfg`` and ``parent.parent/pyvenv.cfg``) match identically (neither
      exists, or both exist as non-symlinks sharing the exact same inode).
    """
    if cand_parent == sys_parent:
        return True
    try:
        if cand_parent.resolve() != sys_parent.resolve():
            return False
    except (OSError, RuntimeError, ValueError):
        return False

    for base in (cand_parent, sys_parent):
        for comp in (base, *base.parents):
            try:
                lst = os.lstat(comp)
            except OSError:
                return False
            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid != 0 or not _ancestors_root_owned_and_unwritable(comp):
                    return False
                try:
                    target_st = os.stat(comp)
                except OSError:
                    return False
                if (
                    not stat.S_ISDIR(target_st.st_mode)
                    or target_st.st_uid != 0
                    or (target_st.st_mode & 0o022) != 0
                ):
                    return False

    for cand_cfg, sys_cfg in (
        (cand_parent / "pyvenv.cfg", sys_parent / "pyvenv.cfg"),
        (cand_parent.parent / "pyvenv.cfg", sys_parent.parent / "pyvenv.cfg"),
    ):
        c_exists = os.path.lexists(str(cand_cfg))
        s_exists = os.path.lexists(str(sys_cfg))
        if c_exists != s_exists:
            return False
        if c_exists:
            try:
                c_st = os.lstat(cand_cfg)
                s_st = os.lstat(sys_cfg)
            except OSError:
                return False
            if (
                stat.S_ISLNK(c_st.st_mode)
                or stat.S_ISLNK(s_st.st_mode)
                or not os.path.samestat(c_st, s_st)
            ):
                return False
    return True


def _validate_antigravity_mcp_command(
    command: str,
    *,
    host_path: str | None,
    plugin_dir: Path | None = None,
    state_root: Path | None = None,
    command_label: str = "MCP command",
) -> tuple[str | None, str | None]:
    """Validate that an MCP or hook command is a trusted executable Python interpreter (R4-C1/R4-C6/R7-B1/R34-S2)."""
    from .install.antigravity import ANTIGRAVITY_PYTHON_BASENAME_RE

    is_mcp = command_label == "MCP command"
    if not isinstance(command, str) or not command.strip():
        return None, (
            "mcp_config.json pact server missing command"
            if is_mcp
            else f"missing {command_label}"
        )
    if _has_unsafe_path_controls(command):
        prefix = "mcp_config.json pact server command" if is_mcp else command_label
        return (
            None,
            f"{prefix} contains unsafe control characters: "
            f"{_forge_display_text(command)}",
        )
    if command != command.strip():
        prefix = "mcp_config.json pact server command" if is_mcp else command_label
        return (
            None,
            f"{prefix} must not have leading or trailing "
            f"whitespace: {_forge_display_text(command)}",
        )
    cleaned = command
    raw_segments = re.split(r"[/\\]", cleaned)
    if "." in raw_segments or ".." in raw_segments or any(
        part in {".", ".."} for part in Path(cleaned).parts
    ):
        return (
            None,
            f"{_forge_display_text(cleaned)} must not contain '.' or '..' segments",
        )
    cmd_path = Path(cleaned)
    if not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(cmd_path.name):
        return (
            None,
            f"{_forge_display_text(cleaned)} is not an allowed Python interpreter",
        )
    if cmd_path.is_absolute():
        if not os.path.isfile(cleaned) or not os.access(cleaned, os.X_OK):
            return (
                None,
                f"{_forge_display_text(cleaned)} is missing or not executable",
            )
        candidate_exec = cleaned
    else:
        if "/" in cleaned or "\\" in cleaned:
            return (
                None,
                f"relative path command {_forge_display_text(cleaned)} is not allowed",
            )
        located = shutil.which(cleaned, path=host_path)
        if located is None:
            return None, f"{_forge_display_text(cleaned)} not found on PATH"
        if _has_unsafe_path_controls(located):
            return (
                None,
                f"PATH-resolved {command_label} contains unsafe control characters: "
                f"{_forge_display_text(located)}",
            )
        located_segments = re.split(r"[/\\]", located)
        if "." in located_segments or ".." in located_segments:
            return (
                None,
                f"{_forge_display_text(located)} must not contain '.' or '..' segments",
            )
        if not os.path.isfile(located) or not os.access(located, os.X_OK):
            return (
                None,
                f"{_forge_display_text(located)} is not an executable regular file",
            )
        candidate_exec = located

    candidate_abs = Path(os.path.abspath(candidate_exec))
    sys_abs = Path(os.path.abspath(sys.executable))
    try:
        resolved = Path(candidate_exec).resolve()
        cand_lstat = os.lstat(candidate_abs)
        resolved_st = os.lstat(resolved)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve {_forge_display_text(candidate_exec)}: {_forge_display_text(str(exc))}",
        )
    if not stat.S_ISREG(
        resolved_st.st_mode
    ) or not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(resolved.name):
        return (
            None,
            f"{_forge_display_text(cleaned)} does not resolve to a Python interpreter",
        )

    # Trust invariant (R4-C1 / R7-B1):
    # (a) Same Python installation as `sys.executable`: allowed Python basename,
    #     same resolved interpreter inode, and PEP 405 parent directory identity
    #     (exact lexical parent match OR OS root-owned symlink alias with matching
    #     pyvenv.cfg positions). Defeats symlink-venv, hardlink-venv, AND
    #     symlinked-parent-dir (`evil_venv/bin -> real_venv/bin`) attacks while
    #     accepting legitimate siblings (e.g. `.venv/bin/python3` when running
    #     `.venv/bin/python`). Always returns `sys.executable`.
    try:
        sys_resolved = Path(sys.executable).resolve()
        sys_st = os.stat(sys_resolved)
        same_running_entry = (
            bool(ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(candidate_abs.name))
            and resolved == sys_resolved
            and os.path.samestat(resolved_st, sys_st)
            and _is_trusted_parent_alias(candidate_abs.parent, sys_abs.parent)
        )
    except (OSError, RuntimeError, ValueError):
        same_running_entry = False
    if same_running_entry:
        return sys.executable, None

    # (b) Root-owned, non-group/world-writable system Python whose candidate path,
    #     resolved path, and EVERY ancestor directory up to `/` are root-owned and
    #     non-0o022, outside plugin_dir/state_root/temp dirs, with no pyvenv.cfg;
    #     returns canonical `str(resolved)` (never an unresolved symlink).
    untrusted_roots: list[Path] = [
        Path("/tmp"),
        Path("/var/tmp"),
        Path(tempfile.gettempdir()),
    ]
    if plugin_dir is not None:
        untrusted_roots.append(plugin_dir)
    if state_root is not None:
        untrusted_roots.append(state_root)
    in_untrusted_root = any(
        _path_is_inside_untrusted(p, bad_root)
        for p in (candidate_abs, candidate_abs.parent, resolved)
        for bad_root in untrusted_roots
    )
    if not in_untrusted_root:
        cand_mode_ok = (
            stat.S_ISLNK(cand_lstat.st_mode) or (cand_lstat.st_mode & 0o022) == 0
        )
        pyvenv_cfgs = (
            resolved.parent / "pyvenv.cfg",
            resolved.parent.parent / "pyvenv.cfg",
            candidate_abs.parent / "pyvenv.cfg",
            candidate_abs.parent.parent / "pyvenv.cfg",
        )
        has_pyvenv = any(os.path.lexists(str(cfg)) for cfg in pyvenv_cfgs)
        if (
            cand_lstat.st_uid == 0
            and cand_mode_ok
            and stat.S_ISREG(resolved_st.st_mode)
            and resolved_st.st_uid == 0
            and (resolved_st.st_mode & 0o022) == 0
            and _ancestors_root_owned_and_unwritable(candidate_abs)
            and _ancestors_root_owned_and_unwritable(resolved)
            and not has_pyvenv
        ):
            return str(resolved), None

    if is_mcp:
        untrusted_msg = (
            f"untrusted {command_label}; refusing to execute {_forge_display_text(cleaned)} "
            "(run `pact doctor` with the configured Python interpreter or configure a root-owned system Python)"
        )
    else:
        untrusted_msg = (
            f"untrusted {command_label}: {_forge_display_text(cleaned)} "
            "(run `pact doctor` with the configured Python interpreter or configure a root-owned system Python)"
        )
    return None, untrusted_msg


def _extract_mcp_arg_option(expanded_args: Sequence[str], flag: str) -> str | None:
    """Extract the value of ``flag`` (``--flag val`` or ``--flag=val``) from validated MCP args."""
    prefix = f"{flag}="
    for idx, token in enumerate(expanded_args):
        if token == flag and idx + 1 < len(expanded_args):
            return expanded_args[idx + 1]
        if token.startswith(prefix):
            return token[len(prefix) :]
    return None


def _validate_antigravity_mcp_args(expanded_args: Sequence[str]) -> str | None:
    """Validate that MCP args strictly match the ``_render_mcp_config()`` grammar (R3-B1/R5-N2)."""
    args = list(expanded_args)
    if args[:5] != ["-P", "-m", "pact_harness", "mcp", "serve"]:
        return (
            "mcp_config.json pact server args must start with "
            "-P -m pact_harness mcp serve"
        )
    idx = 5

    seen_flags: set[str] = set()
    adapter_value: str | None = None
    total = len(args)
    while idx < total:
        token = args[idx]
        if token.startswith("--") and "=" in token:
            flag, value = token.split("=", 1)
            idx += 1
        elif token in _ANTIGRAVITY_MCP_ALLOWED_OPTIONS:
            if idx + 1 >= total:
                return f"mcp_config.json pact server dangling option {token}"
            flag = token
            value = args[idx + 1]
            if value.startswith("-"):
                return f"mcp_config.json pact server option {flag} missing value"
            idx += 2
        else:
            return (
                "mcp_config.json pact server disallowed argument "
                f"{_forge_display_text(token, bound=60)}"
            )
        if flag not in _ANTIGRAVITY_MCP_ALLOWED_OPTIONS:
            return (
                "mcp_config.json pact server disallowed option "
                f"{_forge_display_text(flag, bound=60)}"
            )
        if flag in seen_flags:
            return f"mcp_config.json pact server duplicate option {flag}"
        seen_flags.add(flag)
        if not value.strip() or _has_unsafe_path_controls(value):
            return f"mcp_config.json pact server option {flag} requires a safe non-empty value"
        if flag == "--adapter":
            if value != "antigravity":
                return (
                    "mcp_config.json pact server --adapter must be 'antigravity', "
                    f"got {_forge_display_text(value, bound=40)}"
                )
            adapter_value = value
        elif flag in ("--plugin-root", "--state-root"):
            raw_parts = re.split(r"[/\\]", value)
            if "." in raw_parts or ".." in raw_parts:
                return (
                    f"mcp_config.json pact server {flag} must not contain '.' or '..' segments"
                )
    if adapter_value != "antigravity":
        return "mcp_config.json pact server args must include --adapter antigravity"
    return None


def _validate_antigravity_mcp_env(expanded_env: Mapping[str, str]) -> str | None:
    """Validate that MCP env keys stay within the strict allowlist and trusted PYTHONPATH (R3-B1/R7-B2)."""
    for key in sorted(expanded_env):
        if key not in _ANTIGRAVITY_MCP_CONFIG_ALLOWED_ENV_KEYS:
            return (
                "mcp_config.json pact server disallowed env key "
                f"{_forge_display_text(key, bound=60)}"
            )
        if _has_unsafe_path_controls(expanded_env[key]):
            return (
                f"mcp_config.json pact server {key} contains unsafe control characters"
            )
    if "PYTHONPATH" in expanded_env:
        raw_pp = expanded_env["PYTHONPATH"]
        if not raw_pp.strip() or _has_unsafe_path_controls(raw_pp):
            return "mcp_config.json pact server PYTHONPATH must be non-empty"
        trusted_src = _trusted_pact_harness_src()
        for entry in raw_pp.split(os.pathsep):
            if not entry.strip() or _has_unsafe_path_controls(entry):
                return "mcp_config.json pact server PYTHONPATH contains an empty entry"
            raw_parts = re.split(r"[/\\]", entry)
            if "." in raw_parts or ".." in raw_parts:
                return (
                    "mcp_config.json pact server PYTHONPATH entry must not contain "
                    f"'.' or '..' segments: {_forge_display_text(entry)}"
                )
            entry_path = Path(entry)
            if not entry_path.is_absolute():
                return (
                    "mcp_config.json pact server PYTHONPATH entry must be absolute: "
                    f"{_forge_display_text(entry)}"
                )
            if not entry_path.is_dir():
                return (
                    "mcp_config.json pact server PYTHONPATH entry is not an existing "
                    f"directory: {_forge_display_text(entry)}"
                )
            try:
                resolved_entry = entry_path.resolve()
            except (OSError, RuntimeError, ValueError) as exc:
                return (
                    "mcp_config.json pact server PYTHONPATH entry cannot be resolved: "
                    f"{_forge_display_text(str(exc))}"
                )
            if resolved_entry != trusted_src:
                return (
                    "mcp_config.json pact server PYTHONPATH entry must resolve to "
                    f"trusted harness source root: {_forge_display_text(entry)}"
                )
    return None


def _validate_antigravity_mcp_cwd(
    raw_cwd: Any, plugin_dir: Path
) -> tuple[str | None, str | None]:
    """Validate that optional MCP cwd resolves strictly to ``plugin_dir`` (SEC-NEW-B1)."""
    if raw_cwd is None:
        return str(plugin_dir), None
    if not isinstance(raw_cwd, str) or not raw_cwd.strip() or _has_unsafe_path_controls(raw_cwd):
        return None, "mcp_config.json pact server cwd must be a safe non-empty string"
    expanded = _expand_antigravity_tokens(raw_cwd.strip(), plugin_dir)
    try:
        resolved_cwd = Path(expanded).resolve()
        resolved_plugin = plugin_dir.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"mcp_config.json pact server cwd cannot be resolved: {_forge_display_text(str(exc))}",
        )
    if resolved_cwd != resolved_plugin:
        return (
            None,
            "mcp_config.json pact server cwd "
            f"{_forge_display_text(expanded)} must resolve to plugin_dir",
        )
    return str(plugin_dir), None


def _probe_antigravity_mcp_server(
    command: str,
    expanded_args: list[str],
    expanded_env: Mapping[str, str],
    *,
    cwd: str,
    base_env: Mapping[str, str],
    plugin_dir: Path | None = None,
    state_root: Path | None = None,
) -> dict[str, Any]:
    """Run a bounded JSON-RPC ``initialize`` + ``tools/list`` subprocess probe (R3-B1)."""
    resolved_cmd, cmd_err = _validate_antigravity_mcp_command(
        command,
        host_path=base_env.get("PATH"),
        plugin_dir=plugin_dir,
        state_root=state_root,
    )
    if cmd_err is not None or resolved_cmd is None:
        return {
            "ok": False,
            "initialized": False,
            "tools": [],
            "error": f"refused unsafe MCP command: {cmd_err}",
        }
    args_err = _validate_antigravity_mcp_args(expanded_args)
    if args_err is not None:
        return {
            "ok": False,
            "initialized": False,
            "tools": [],
            "error": f"refused unsafe MCP args: {args_err}",
        }
    env_err = _validate_antigravity_mcp_env(expanded_env)
    if env_err is not None:
        return {
            "ok": False,
            "initialized": False,
            "tools": [],
            "error": f"refused unsafe MCP env: {env_err}",
        }
    if plugin_dir is not None:
        pinned_cwd, cwd_err = _validate_antigravity_mcp_cwd(cwd, plugin_dir)
        if cwd_err is not None or pinned_cwd is None:
            return {
                "ok": False,
                "initialized": False,
                "tools": [],
                "error": f"refused unsafe MCP cwd: {cwd_err}",
            }
        effective_cwd = pinned_cwd
    else:
        effective_cwd = cwd

    child_env: dict[str, str] = {}
    for key in _ANTIGRAVITY_MCP_SAFE_ENV_KEYS:
        val = base_env.get(key)
        if isinstance(val, str):
            child_env[key] = val
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    if "PYTHONPATH" not in expanded_env and isinstance(base_env.get("PYTHONPATH"), str):
        child_env["PYTHONPATH"] = base_env["PYTHONPATH"]
    for key in _ANTIGRAVITY_MCP_CONFIG_ALLOWED_ENV_KEYS:
        if key in expanded_env:
            child_env[key] = expanded_env[key]

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    try:
        completed = subprocess.run(
            [resolved_cmd, *expanded_args],
            input="".join(json.dumps(item) + "\n" for item in requests),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_ANTIGRAVITY_MCP_PROBE_TIMEOUT_S,
            check=False,
            cwd=effective_cwd,
            env=child_env,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {
            "ok": False,
            "initialized": False,
            "tools": [],
            "error": f"MCP process failed: {_forge_display_text(str(exc))}",
        }

    responses: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines()[:100]:
        try:
            value = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            continue
        if isinstance(value, dict):
            responses.append(value)

    initialized = any(
        item.get("id") == 1
        and isinstance(item.get("result"), dict)
        and "error" not in item
        for item in responses
    )
    tools: list[str] = []
    for item in responses:
        if (
            item.get("id") == 2
            and isinstance(item.get("result"), dict)
            and "error" not in item
        ):
            listed = item["result"].get("tools")
            if isinstance(listed, list):
                tools = [
                    _forge_display_text(tool["name"], bound=120)
                    for tool in listed
                    if isinstance(tool, dict)
                    and isinstance(tool.get("name"), str)
                    and tool["name"].strip()
                ]
    ok = completed.returncode == 0 and initialized and bool(tools)
    result: dict[str, Any] = {
        "ok": ok,
        "initialized": initialized,
        "tools": sorted(tools),
    }
    if not ok:
        detail = _forge_display_text(completed.stderr, bound=240)
        result["error"] = (
            f"MCP initialize/tools/list failed: {detail or completed.returncode}"
        )
    return result


def _resolve_antigravity_default_socket(
    state_root: Path, plugin_root: Path | None
) -> Path:
    """Resolve the default Antigravity warm socket for ``(state_root, plugin_root)``."""
    from .adapters.antigravity_bridge import default_antigravity_socket_path

    return default_antigravity_socket_path(state_root, plugin_root)


def _entry_exists_at(dir_fd: int, filename: str) -> bool:
    """Return True if ``filename`` exists (including as a symlink) relative to ``dir_fd``."""
    try:
        os.lstat(filename, dir_fd=dir_fd)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _read_plugin_json_nofollow(
    dir_fd: int, filename: str, *, max_bytes: int = _ANTIGRAVITY_PLUGIN_JSON_MAX_BYTES
) -> tuple[dict[str, Any] | None, str | None, bool]:
    """Read a regular JSON object relative to ``dir_fd`` with ``O_NOFOLLOW | O_NONBLOCK``.

    Returns ``(parsed_dict_or_None, error_message_or_None, existed)``.
    """
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(filename, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        return None, None, False
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None, f"{filename} is a symlink, not a regular file", True
        return None, f"cannot open {filename}: {_forge_display_text(str(exc))}", True

    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"{filename} is not a regular file", True
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            raw_bytes = handle.read(max_bytes + 1)
    except OSError as exc:
        return None, f"cannot read {filename}: {_forge_display_text(str(exc))}", True
    finally:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass

    if len(raw_bytes) > max_bytes:
        return None, f"{filename} exceeds {max_bytes} bytes", True
    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        return (
            None,
            f"{filename} is not valid JSON: {_forge_display_text(str(exc))}",
            True,
        )
    if not isinstance(loaded, dict):
        return None, f"{filename} must be a JSON object", True
    return loaded, None, True


def _has_unsafe_hook_shell_syntax(command: str) -> bool:
    """Return True if ``command`` contains unquoted shell operators or shell expansions (R30-S1)."""
    in_single = False
    in_double = False
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            elif ch in ("`", "$"):
                return True
            continue
        if ch == "\\":
            escaped = True
        elif ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch in (";", "&", "|", "<", ">", "(", ")", "`", "$", "#"):
            return True
    return in_single or in_double or escaped


def _has_only_trusted_mount_symlinks(base: Path) -> bool:
    """Return True iff every symlink component in ``(base, *base.parents)`` is a root-owned OS mount alias (R31-N1/R33-N2)."""
    for comp in (base, *base.parents):
        try:
            lst = os.lstat(comp)
        except OSError:
            return False
        if stat.S_ISLNK(lst.st_mode):
            if lst.st_uid != 0 or not _ancestors_root_owned_and_unwritable(comp):
                return False
            try:
                target_st = os.stat(comp)
            except OSError:
                return False
            if not stat.S_ISDIR(target_st.st_mode) or target_st.st_uid != 0:
                return False
            if comp in _ANTIGRAVITY_OS_ROOT_SYMLINKS:
                continue
            if (target_st.st_mode & 0o022) != 0:
                return False
    return True


def _is_plugin_hook_shim_token(tok: str, plugin_dir: Path) -> bool:
    """Return True iff ``tok`` names this installed plugin's ``scripts/pact-hook.py`` (R29-S3/R30-S1/R31-N1)."""
    if not tok or _has_unsafe_path_controls(tok):
        return False
    sep_suffixes = ("/", os.altsep) if os.altsep else ("/",)
    if tok.endswith(sep_suffixes):
        return False
    allow_backslash = os.sep == "\\" or os.altsep == "\\"
    if not allow_backslash and "\\" in tok:
        return False
    norm_tok = tok.replace("\\", "/") if allow_backslash else tok
    raw_parts = [part for part in norm_tok.split("/") if part]
    if ".." in raw_parts:
        return False
    if norm_tok in ("./scripts/pact-hook.py", "scripts/pact-hook.py"):
        return True
    tok_path = Path(tok)
    if not tok_path.is_absolute():
        return False
    # Reject raw '.' or '..' segments before symlink/containment checks (R30-S1).
    if any(part in (".", "..") for part in raw_parts):
        return False
    if len(raw_parts) < 2 or raw_parts[-2:] != ["scripts", "pact-hook.py"]:
        return False
    # Reject direct symlinks at leaf, scripts/ parent, or plugin-dir grandparent (closes alias bypass).
    if (
        tok_path.is_symlink()
        or tok_path.parent.is_symlink()
        or tok_path.parent.parent.is_symlink()
    ):
        return False
    expected_raw = Path(os.path.normpath(str(plugin_dir / "scripts" / "pact-hook.py")))
    norm_path = Path(os.path.normpath(str(tok_path)))
    if norm_path == expected_raw:
        return True
    try:
        resolved_plugin_dir = plugin_dir.resolve()
        candidate_plugin_dir = norm_path.parent.parent
        if candidate_plugin_dir == resolved_plugin_dir:
            return True
        if (
            candidate_plugin_dir.resolve() == resolved_plugin_dir
            and _has_only_trusted_mount_symlinks(candidate_plugin_dir)
        ):
            return True
    except (OSError, RuntimeError, ValueError):
        pass
    return False


def _verify_direct_hook_shim_executable_nofollow(
    plugin_dir: Path,
    *,
    dir_fd: int | None = None,
) -> str | None:
    """Verify ``scripts/pact-hook.py`` is a regular executable file without following symlinks (R34-N1)."""
    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    owned_base_fd = False
    base_fd = dir_fd
    if base_fd is None:
        try:
            base_fd = os.open(str(plugin_dir), dir_flags)
            owned_base_fd = True
        except FileNotFoundError:
            return "direct hook shim scripts/pact-hook.py is missing"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return "direct hook shim plugin directory is a symlink"
            return (
                "direct hook shim scripts/pact-hook.py is not executable: "
                f"{_forge_display_text(str(exc))}"
            )

    try:
        try:
            scripts_fd = os.open("scripts", dir_flags, dir_fd=base_fd)
        except FileNotFoundError:
            return "direct hook shim scripts/pact-hook.py is missing"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return "direct hook shim scripts directory is a symlink, not a directory"
            if exc.errno == errno.ENOTDIR:
                try:
                    st_link = os.stat("scripts", dir_fd=base_fd, follow_symlinks=False)
                    if stat.S_ISLNK(st_link.st_mode):
                        return (
                            "direct hook shim scripts directory is a symlink, "
                            "not a directory"
                        )
                except OSError:
                    pass
                return "direct hook shim scripts is not a directory"
            return (
                "direct hook shim scripts/pact-hook.py is not executable: "
                f"{_forge_display_text(str(exc))}"
            )

        try:
            scripts_st = os.fstat(scripts_fd)
            if not stat.S_ISDIR(scripts_st.st_mode):
                return "direct hook shim scripts is not a directory"
            try:
                shim_st = os.stat("pact-hook.py", dir_fd=scripts_fd, follow_symlinks=False)
            except FileNotFoundError:
                return "direct hook shim scripts/pact-hook.py is missing"
            except OSError as exc:
                return (
                    "direct hook shim scripts/pact-hook.py is not executable: "
                    f"{_forge_display_text(str(exc))}"
                )
            if stat.S_ISLNK(shim_st.st_mode):
                return (
                    "direct hook shim scripts/pact-hook.py is a symlink, "
                    "not an executable regular file"
                )
            if not stat.S_ISREG(shim_st.st_mode):
                return "direct hook shim scripts/pact-hook.py is not a regular file"
            if (shim_st.st_mode & 0o111) == 0:
                return "direct hook shim scripts/pact-hook.py is not executable"
            try:
                exec_ok = os.access(
                    "pact-hook.py",
                    os.X_OK,
                    dir_fd=scripts_fd,
                    follow_symlinks=False,
                )
            except (NotImplementedError, OSError):
                exec_ok = os.access("pact-hook.py", os.X_OK, dir_fd=scripts_fd)
                try:
                    post_st = os.stat(
                        "pact-hook.py", dir_fd=scripts_fd, follow_symlinks=False
                    )
                    if not stat.S_ISREG(post_st.st_mode) or not os.path.samestat(
                        shim_st, post_st
                    ):
                        exec_ok = False
                except OSError:
                    exec_ok = False
            if not exec_ok:
                return "direct hook shim scripts/pact-hook.py is not executable"
            return None
        finally:
            try:
                os.close(scripts_fd)
            except OSError:
                pass
    finally:
        if owned_base_fd and base_fd is not None:
            try:
                os.close(base_fd)
            except OSError:
                pass


def _validate_hook_shim_command(
    command: str,
    plugin_dir: Path,
    *,
    event_name: str | None = None,
    host_path: str | None = None,
    state_root: Path | None = None,
    dir_fd: int | None = None,
) -> str | None:
    """Validate that ``command`` strictly invokes this plugin's ``scripts/pact-hook.py`` (R29-S3/R30-S1/R33-S2/R34-S2/R34-N1)."""
    shim_err_msg = (
        "handler command must strictly invoke this plugin's scripts/pact-hook.py: "
        f"{_forge_display_text(command, bound=120)}"
    )
    if not command.strip() or _has_unsafe_path_controls(command):
        return shim_err_msg
    if _has_unsafe_hook_shell_syntax(command):
        return shim_err_msg
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return shim_err_msg
    if not tokens:
        return shim_err_msg
    if any(tok in _ANTIGRAVITY_HOOK_SHELL_OPS for tok in tokens):
        return shim_err_msg

    # 1) Strict invocation grammar first: direct shim or <python> [safe flags] <shim>.
    direct_shim = _is_plugin_hook_shim_token(tokens[0], plugin_dir)
    if direct_shim:
        shim_idx = 0
    else:
        idx = 1
        while idx < len(tokens) and tokens[idx] in _ANTIGRAVITY_HOOK_SAFE_PY_FLAGS:
            idx += 1
        if idx >= len(tokens) or not _is_plugin_hook_shim_token(tokens[idx], plugin_dir):
            return shim_err_msg
        shim_idx = idx

    # 2) Strict shim CLI arguments: only --event <event_name>, zero override/positional args (R33-S2).
    seen_events: list[str] = []
    arg_idx = shim_idx + 1
    while arg_idx < len(tokens):
        tok = tokens[arg_idx]
        if tok in _ANTIGRAVITY_HOOK_SHIM_FLAGS:
            if arg_idx + 1 >= len(tokens):
                return shim_err_msg
            val = tokens[arg_idx + 1]
            if not val.strip() or _has_unsafe_path_controls(val) or val.startswith("-"):
                return shim_err_msg
            if tok == "--event":
                seen_events.append(val)
            arg_idx += 2
            continue
        if "=" in tok:
            flag_name, flag_val = tok.split("=", 1)
            if flag_name in _ANTIGRAVITY_HOOK_SHIM_FLAGS:
                if not flag_val.strip() or _has_unsafe_path_controls(flag_val):
                    return shim_err_msg
                if flag_name == "--event":
                    seen_events.append(flag_val)
                arg_idx += 1
                continue
        return shim_err_msg

    if event_name in _ANTIGRAVITY_REQUIRED_HOOKS:
        if len(seen_events) != 1 or seen_events[0] != event_name:
            return shim_err_msg
    elif seen_events and event_name is not None and any(ev != event_name for ev in seen_events):
        return shim_err_msg

    # 3) Interpreter and direct-shim execution trust checks (R33-S2/R34-S2/R34-N1).
    if direct_shim:
        direct_err = _verify_direct_hook_shim_executable_nofollow(
            plugin_dir, dir_fd=dir_fd
        )
        if direct_err is not None:
            return direct_err
        # Direct shim runs via `#!/usr/bin/env python3`; validate `python3` on PATH.
        resolved_py, py_err = _validate_antigravity_mcp_command(
            "python3",
            host_path=host_path,
            plugin_dir=plugin_dir,
            state_root=state_root,
            command_label="hook command",
        )
        if py_err is not None or resolved_py is None:
            return py_err or shim_err_msg
        return None

    py_tok = tokens[0]
    if _has_unsafe_path_controls(py_tok):
        return shim_err_msg
    sep_suffixes = ("/", os.altsep) if os.altsep else ("/",)
    if py_tok.endswith(sep_suffixes):
        return f"hook command {_forge_display_text(py_tok)} must not have a trailing separator"
    resolved_py, py_err = _validate_antigravity_mcp_command(
        py_tok,
        host_path=host_path,
        plugin_dir=plugin_dir,
        state_root=state_root,
        command_label="hook command",
    )
    if py_err is not None or resolved_py is None:
        return py_err or shim_err_msg
    return None


def _command_references_hook_shim(
    command: str,
    plugin_dir: Path,
    *,
    event_name: str | None = None,
    host_path: str | None = None,
    state_root: Path | None = None,
    dir_fd: int | None = None,
) -> bool:
    """Return True iff ``command`` strictly invokes this plugin's ``scripts/pact-hook.py`` (R29-S3/R30-S1/R33-S2/R34-S2/R34-N1)."""
    return (
        _validate_hook_shim_command(
            command,
            plugin_dir,
            event_name=event_name,
            host_path=host_path,
            state_root=state_root,
            dir_fd=dir_fd,
        )
        is None
    )


def _validate_antigravity_flat_hook_handler(
    entry: Any,
    plugin_dir: Path,
    *,
    event_name: str | None = None,
    host_path: str | None = None,
    state_root: Path | None = None,
    dir_fd: int | None = None,
) -> str | None:
    """Validate one flat ``{"type": "command", "command": "..."}`` hooks.json entry (R29-S3/R30-S1/R33-S2/R34-S2/R34-N1)."""
    if not isinstance(entry, dict):
        return "handler entry must be an object"
    if entry.get("type") != "command":
        return "handler entry must have type 'command'"
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        return "handler entry missing non-empty command string"
    if _has_unsafe_path_controls(command):
        return "handler command contains unsafe control characters"
    return _validate_hook_shim_command(
        command,
        plugin_dir,
        event_name=event_name,
        host_path=host_path,
        state_root=state_root,
        dir_fd=dir_fd,
    )


def _validate_antigravity_grouped_hook_entry(
    entry: Any,
    plugin_dir: Path,
    *,
    event_name: str,
    host_path: str | None = None,
    state_root: Path | None = None,
    dir_fd: int | None = None,
) -> str | None:
    """Validate one grouped ``{"matcher": "...", "hooks": [...]}`` hooks.json entry (R30-S1/R33-S2/R34-N1)."""
    if not isinstance(entry, dict):
        return "must be an object"
    if "hooks" not in entry:
        return "must use grouped {'matcher': ..., 'hooks': [...]} schema"
    matcher = entry.get("matcher")
    if (
        not isinstance(matcher, str)
        or not matcher.strip()
        or _has_unsafe_path_controls(matcher)
    ):
        return "matcher must be a non-empty string"
    sub_hooks = entry.get("hooks")
    if not isinstance(sub_hooks, list) or not sub_hooks:
        return "hooks must be a non-empty list of hook handlers"
    for sub_idx, sub_entry in enumerate(sub_hooks):
        sub_err = _validate_antigravity_flat_hook_handler(
            sub_entry,
            plugin_dir,
            event_name=event_name,
            host_path=host_path,
            state_root=state_root,
            dir_fd=dir_fd,
        )
        if sub_err is not None:
            return f"hooks[{sub_idx}] {sub_err}"
    return None


def _validate_antigravity_event_handlers(
    event_name: str,
    entries: Any,
    plugin_dir: Path,
    *,
    host_path: str | None = None,
    state_root: Path | None = None,
    dir_fd: int | None = None,
) -> str | None:
    """Validate one event's handler list against its event-specific hooks.json schema (R29-S3/R30-S1/R33-S2/R33-S3/R34-N1)."""
    if not isinstance(entries, list) or not entries:
        return "must be a non-empty list of hook handlers"
    is_grouped_event = event_name in _ANTIGRAVITY_GROUPED_HOOK_EVENTS
    is_flat_event = event_name in _ANTIGRAVITY_FLAT_HOOK_EVENTS
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return f"entry[{idx}] must be an object"
        if is_grouped_event:
            grp_err = _validate_antigravity_grouped_hook_entry(
                entry,
                plugin_dir,
                event_name=event_name,
                host_path=host_path,
                state_root=state_root,
                dir_fd=dir_fd,
            )
            if grp_err is not None:
                return f"entry[{idx}] {grp_err}"
        elif is_flat_event:
            if "hooks" in entry:
                return (
                    f"entry[{idx}] flat event {event_name} must not use grouped 'hooks' schema"
                )
            flat_err = _validate_antigravity_flat_hook_handler(
                entry,
                plugin_dir,
                event_name=event_name,
                host_path=host_path,
                state_root=state_root,
                dir_fd=dir_fd,
            )
            if flat_err is not None:
                return f"entry[{idx}] {flat_err}"
        elif "hooks" in entry:
            grp_err = _validate_antigravity_grouped_hook_entry(
                entry,
                plugin_dir,
                event_name=event_name,
                host_path=host_path,
                state_root=state_root,
                dir_fd=dir_fd,
            )
            if grp_err is not None:
                return f"entry[{idx}] {grp_err}"
        else:
            flat_err = _validate_antigravity_flat_hook_handler(
                entry,
                plugin_dir,
                event_name=event_name,
                host_path=host_path,
                state_root=state_root,
                dir_fd=dir_fd,
            )
            if flat_err is not None:
                return f"entry[{idx}] {flat_err}"
    if is_grouped_event and not any(entry.get("matcher") == "*" for entry in entries):
        return f"grouped event {event_name} must include a catch-all '*' matcher entry"
    return None


def _verify_antigravity_hook_shim_nofollow(dir_fd: int, plugin_dir: Path) -> str | None:
    """Verify ``scripts/pact-hook.py`` relative to ``dir_fd`` with ``O_NOFOLLOW`` (R29-S3)."""
    scripts_dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    shim_display = _forge_display_text(str(plugin_dir / "scripts" / "pact-hook.py"))
    try:
        scripts_fd = os.open("scripts", scripts_dir_flags, dir_fd=dir_fd)
    except FileNotFoundError:
        return f"antigravity_hook_shim_missing: {shim_display}"
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return "antigravity_hook_shim_invalid: scripts directory is a symlink, not a directory"
        if exc.errno == errno.ENOTDIR:
            # Linux returns ENOTDIR (not ELOOP) for O_DIRECTORY | O_NOFOLLOW on a symlink.
            try:
                st_link = os.stat("scripts", dir_fd=dir_fd, follow_symlinks=False)
                if stat.S_ISLNK(st_link.st_mode):
                    return (
                        "antigravity_hook_shim_invalid: scripts directory is a symlink, "
                        "not a directory"
                    )
            except OSError:
                pass
            return "antigravity_hook_shim_invalid: scripts is not a directory"
        return (
            "antigravity_hook_shim_invalid: cannot open scripts directory: "
            f"{_forge_display_text(str(exc))}"
        )

    try:
        scripts_st = os.fstat(scripts_fd)
        if not stat.S_ISDIR(scripts_st.st_mode):
            return "antigravity_hook_shim_invalid: scripts is not a directory"
        shim_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            shim_fd = os.open("pact-hook.py", shim_flags, dir_fd=scripts_fd)
        except FileNotFoundError:
            return f"antigravity_hook_shim_missing: {shim_display}"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return (
                    "antigravity_hook_shim_invalid: scripts/pact-hook.py is a symlink, "
                    "not a regular file"
                )
            return (
                "antigravity_hook_shim_invalid: cannot open scripts/pact-hook.py: "
                f"{_forge_display_text(str(exc))}"
            )
        try:
            shim_st = os.fstat(shim_fd)
            if not stat.S_ISREG(shim_st.st_mode):
                return (
                    "antigravity_hook_shim_invalid: scripts/pact-hook.py is not a regular file"
                )
            if shim_st.st_size <= 0:
                return "antigravity_hook_shim_invalid: scripts/pact-hook.py is empty"
            return None
        finally:
            try:
                os.close(shim_fd)
            except OSError:
                pass
    finally:
        try:
            os.close(scripts_fd)
        except OSError:
            pass


@dataclass(frozen=True)
class _AntigravityPluginPaths:
    """Validated raw ``Path`` values returned alongside display-sanitized doctor JSON (R4-C4)."""

    effective_state_root: Path
    config_state_root: Path | None = None
    config_plugin_root: Path | None = None
    config_warm_socket: Path | None = None


def _doctor_antigravity_plugin_with_paths(
    state_root: Path,
    env: Mapping[str, str] | None = None,
    *,
    explicit_state_root: bool = False,
) -> tuple[dict[str, Any], _AntigravityPluginPaths]:
    """Inspect an installed global Antigravity native plugin without mutating it (F-01/F-11/R4-C4/R4-C8)."""
    from .install.antigravity import (
        PLUGIN_NAME,
        AntigravityInstallError,
        resolve_antigravity_home,
    )

    environ = os.environ if env is None else env
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    payload: dict[str, Any] = {
        "installed": False,
        "plugin_dir": "",
        "hooks_events": [],
        "hook_shim_ok": False,
        "mcp_enabled": False,
        "mcp_probe": None,
        "live_mcp_tools": None,
        "skill_symlinks": [],
        "hook_symlinks": [],
        "protocol_symlinks": [],
        "reference_symlinks": [],
        "agent_symlinks": [],
        "rule_symlinks": [],
        "script_symlinks": [],
        "asset_symlinks": [],
        "profile_settings": None,
        "config_state_root": None,
        "config_plugin_root": None,
        "config_warm_socket": None,
        "effective_state_root": _sanitize_path_display(str(state_root), bound=512),
        "errors": errors,
        "warnings": warnings,
        "notes": notes,
    }
    raw_config_state_root: Path | None = None
    raw_config_plugin_root: Path | None = None
    raw_config_warm_socket: Path | None = None
    config_state_root_invalid = False

    raw_env_agy = environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
    try:
        agy_home = resolve_antigravity_home(env=environ)
    except AntigravityInstallError as exc:
        payload["plugin_dir"] = _sanitize_path_display(raw_env_agy, bound=512)
        errors.append(
            f"antigravity_home_invalid: {_forge_display_text(str(exc))}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    plugins_dir = agy_home / "plugins"
    plugin_dir = plugins_dir / PLUGIN_NAME
    payload["plugin_dir"] = _sanitize_path_display(str(plugin_dir), bound=512)

    if "\x00" in str(agy_home) or "\x00" in str(plugin_dir) or "\x00" in str(plugins_dir):
        errors.append(
            f"antigravity_home_invalid: {_forge_display_text(str(plugin_dir))} contains NUL byte"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    # R12-B2 / R51-S2: refuse unexpandable/relative/empty-HOME tilde or direct/padded
    # symlink on ANTIGRAVITY_CONFIG_DIR / agy_home BEFORE inspecting plugins/ or spawning MCP.
    if raw_env_agy and raw_env_agy != raw_env_agy.strip():
        raw_env_stripped = raw_env_agy.strip()
        raw_env_expanded, raw_env_err = _expand_cli_tilde_path(raw_env_agy, env=environ)
        if raw_env_err is None and raw_env_stripped.startswith("~"):
            _, raw_env_err = _expand_cli_tilde_path(raw_env_stripped, env=environ)
        if raw_env_err is not None or raw_env_expanded is None:
            errors.append(
                f"antigravity_home_invalid: ANTIGRAVITY_CONFIG_DIR {raw_env_err or 'cannot expand home directory'}"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
        try:
            raw_env_is_symlink = raw_env_expanded.is_symlink()
        except (OSError, RuntimeError, ValueError):
            raw_env_is_symlink = False
        if raw_env_is_symlink:
            errors.append(
                f"antigravity_home_symlink: {_forge_display_text(raw_env_agy)} is a symlink"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    if agy_home.is_symlink():
        errors.append(
            f"antigravity_home_symlink: {_forge_display_text(str(agy_home))} is a symlink"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if agy_home.exists() and not agy_home.is_dir():
        errors.append(
            f"antigravity_home_not_dir: {_forge_display_text(str(agy_home))} is not a directory"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if plugins_dir.is_symlink():
        errors.append(
            f"antigravity_plugin_symlink: {_forge_display_text(str(plugins_dir))} is a symlink"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if plugin_dir.is_symlink():
        errors.append(
            f"antigravity_plugin_symlink: {_forge_display_text(str(plugin_dir))} is a symlink"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        home_fd = os.open(str(agy_home), dir_flags)
    except FileNotFoundError:
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
            errors.append(
                f"antigravity_home_symlink: {_forge_display_text(str(agy_home))} is a symlink"
            )
        elif isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
            errors.append(
                f"antigravity_home_not_dir: {_forge_display_text(str(agy_home))} is not a directory"
            )
        else:
            errors.append(
                f"antigravity_home_unreadable: {_forge_display_text(str(agy_home))}: "
                f"{_forge_display_text(str(exc))}"
            )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    try:
        try:
            plugins_fd = os.open("plugins", dir_flags, dir_fd=home_fd)
        except FileNotFoundError:
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
                errors.append(
                    f"antigravity_plugin_symlink: {_forge_display_text(str(plugins_dir))} is a symlink"
                )
            elif isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
                errors.append(
                    f"antigravity_plugin_invalid: {_forge_display_text(str(plugins_dir))} is not a directory"
                )
            else:
                errors.append(
                    f"antigravity_plugin_unreadable: {_forge_display_text(str(plugins_dir))}: "
                    f"{_forge_display_text(str(exc))}"
                )
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    finally:
        try:
            os.close(home_fd)
        except OSError:
            pass

    try:
        try:
            dir_fd = os.open(PLUGIN_NAME, dir_flags, dir_fd=plugins_fd)
        except FileNotFoundError:
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                errors.append(
                    f"antigravity_plugin_symlink: {_forge_display_text(str(plugin_dir))} is a symlink"
                )
            elif exc.errno == errno.ENOTDIR:
                errors.append(
                    f"antigravity_plugin_invalid: {_forge_display_text(str(plugin_dir))} is not a directory"
                )
            else:
                errors.append(
                    f"antigravity_plugin_unreadable: {_forge_display_text(str(plugin_dir))}: "
                    f"{_forge_display_text(str(exc))}"
                )
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    finally:
        try:
            os.close(plugins_fd)
        except OSError:
            pass

    effective_state_root = Path(state_root)
    try:
        try:
            dir_st = os.fstat(dir_fd)
        except OSError as exc:
            errors.append(
                f"antigravity_plugin_unreadable: {_forge_display_text(str(plugin_dir))}: "
                f"{_forge_display_text(str(exc))}"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=effective_state_root)
        if not stat.S_ISDIR(dir_st.st_mode):
            errors.append(
                f"antigravity_plugin_invalid: {_forge_display_text(str(plugin_dir))} is not a directory"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=effective_state_root)

        # R8-S1: a cleanly uninstalled plugin directory preserving user-owned files
        # retains `.pact-antigravity.json` with `installed: false` and none of the
        # active plugin files (`plugin.json`, `hooks.json`, `pact-config.json`).
        stub_doc, stub_err, stub_exists = _read_plugin_json_nofollow(
            dir_fd, ".pact-antigravity.json"
        )
        if (
            stub_exists
            and stub_err is None
            and isinstance(stub_doc, dict)
            and stub_doc.get("installed") is False
            and not any(
                _entry_exists_at(dir_fd, name)
                for name in ("plugin.json", "hooks.json", "pact-config.json")
            )
        ):
            payload["installed"] = False
            notes.append(
                "Antigravity plugin is uninstalled (preserved user files remain); "
                "run 'pact install antigravity' to reinstall"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=effective_state_root)

        payload["installed"] = True

        # 1) plugin.json
        plugin_doc, plugin_err, plugin_exists = _read_plugin_json_nofollow(
            dir_fd, "plugin.json"
        )
        if not plugin_exists:
            errors.append(
                f"antigravity_plugin_manifest_missing: {_forge_display_text(str(plugin_dir / 'plugin.json'))}"
            )
        elif plugin_err is not None or plugin_doc is None:
            errors.append(f"antigravity_plugin_manifest_invalid: {plugin_err}")
        elif not isinstance(plugin_doc.get("name"), str) or not str(plugin_doc["name"]).strip():
            errors.append("antigravity_plugin_manifest_invalid: plugin.json missing name")

        # 2) pact-config.json -> dir_fd-pinned SSOT validation via parse_bridge_config()
        #    Settled BEFORE hooks.json and mcp_config.json so both validate Python interpreters
        #    against the exact same effective_state_root (R4-C4/R4-C8/R34-S1).
        cfg_doc, cfg_err, cfg_exists = _read_plugin_json_nofollow(dir_fd, "pact-config.json")
        if not cfg_exists:
            errors.append(
                f"antigravity_config_missing: {_forge_display_text(str(plugin_dir / 'pact-config.json'))}"
            )
        elif cfg_err is not None or cfg_doc is None:
            errors.append(f"antigravity_config_invalid: {cfg_err}")
            config_state_root_invalid = True
        else:
            from .adapters.antigravity_bridge import _optional_path, parse_bridge_config
            from .install.antigravity import (
                AntigravityInstallError,
                _normalize_config_path,
            )

            config_valid = True
            if "mode" not in cfg_doc or not isinstance(cfg_doc.get("mode"), str):
                errors.append(
                    "antigravity_config_invalid: pact-config.json missing string mode"
                )
                config_valid = False

            bridge_cfg = None
            try:
                bridge_cfg = parse_bridge_config(
                    cfg_doc,
                    config_dir=plugin_dir,
                    source=str(plugin_dir / "pact-config.json"),
                    env=environ,
                )
            except (ValueError, OSError, PactHarnessError) as exc:
                errors.append(
                    f"antigravity_config_invalid: {_forge_display_text(str(exc))}"
                )
                config_valid = False

            raw_cfg_state = (
                cfg_doc["stateRoot"]
                if "stateRoot" in cfg_doc
                else cfg_doc.get("state_root")
            )
            normalized_cfg_state: Path | None = None
            if raw_cfg_state is not None:
                if not isinstance(raw_cfg_state, str):
                    if not any("state_root" in err or "stateRoot" in err for err in errors):
                        errors.append(
                            "antigravity_config_invalid: pact-config.json stateRoot must be a string"
                        )
                    config_valid = False
                    config_state_root_invalid = True
                elif raw_cfg_state:
                    try:
                        opt_state = _optional_path(
                            raw_cfg_state,
                            "stateRoot",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_state is not None:
                            normalized_cfg_state = _normalize_config_path(
                                raw_cfg_state, "stateRoot", env=environ
                            )
                            try:
                                cfg_state_st = os.lstat(normalized_cfg_state)
                            except FileNotFoundError:
                                cfg_state_st = None
                            if cfg_state_st is not None and not stat.S_ISDIR(
                                cfg_state_st.st_mode
                            ):
                                normalized_cfg_state = None
                                raise AntigravityInstallError(
                                    f"stateRoot path {raw_cfg_state} exists and is not a directory"
                                )
                    except (AntigravityInstallError, ValueError, OSError) as exc:
                        if not any("state_root" in err or "stateRoot" in err for err in errors):
                            errors.append(
                                f"antigravity_config_invalid: {_forge_display_text(str(exc))}"
                            )
                        config_valid = False
                        config_state_root_invalid = True

            raw_cfg_warm_socket = (
                cfg_doc["warmSocket"]
                if "warmSocket" in cfg_doc
                else cfg_doc.get("warm_socket")
            )
            normalized_cfg_warm_socket: Path | None = None
            if raw_cfg_warm_socket is not None:
                if not isinstance(raw_cfg_warm_socket, str):
                    if not any("warm_socket" in err or "warmSocket" in err for err in errors):
                        errors.append(
                            "antigravity_config_invalid: pact-config.json warmSocket must be a string"
                        )
                    config_valid = False
                elif raw_cfg_warm_socket:
                    try:
                        opt_ws = _optional_path(
                            raw_cfg_warm_socket,
                            "warmSocket",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_ws is not None:
                            normalized_cfg_warm_socket = _normalize_config_path(
                                raw_cfg_warm_socket, "warmSocket", env=environ
                            )
                    except (AntigravityInstallError, ValueError, OSError) as exc:
                        if not any("warm_socket" in err or "warmSocket" in err for err in errors):
                            errors.append(
                                f"antigravity_config_invalid: {_forge_display_text(str(exc))}"
                            )
                        config_valid = False

            raw_cfg_plugin = (
                cfg_doc["pluginRoot"]
                if "pluginRoot" in cfg_doc
                else cfg_doc.get("plugin_root")
            )
            normalized_cfg_plugin: Path | None = None
            if raw_cfg_plugin is not None:
                if not isinstance(raw_cfg_plugin, str):
                    if not any("plugin_root" in err or "pluginRoot" in err for err in errors):
                        errors.append(
                            "antigravity_config_invalid: pact-config.json pluginRoot must be a string"
                        )
                    config_valid = False
                elif raw_cfg_plugin:
                    try:
                        opt_plugin = _optional_path(
                            raw_cfg_plugin,
                            "pluginRoot",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_plugin is not None:
                            normalized_cfg_plugin = _normalize_config_path(
                                raw_cfg_plugin, "pluginRoot", env=environ
                            )
                    except (AntigravityInstallError, ValueError, OSError) as exc:
                        if not any("plugin_root" in err or "pluginRoot" in err for err in errors):
                            errors.append(
                                f"antigravity_config_invalid: {_forge_display_text(str(exc))}"
                            )
                        config_valid = False
                    else:
                        if normalized_cfg_plugin is not None:
                            try:
                                has_cfg_hooks = (
                                    normalized_cfg_plugin / "hooks" / "hooks.json"
                                ).is_file()
                            except OSError as exc:
                                errors.append(
                                    "antigravity_plugin_root_missing: pact-config.json pluginRoot "
                                    f"cannot be inspected: {_forge_display_text(str(exc))}"
                                )
                            else:
                                if not has_cfg_hooks:
                                    errors.append(
                                        "antigravity_plugin_root_missing: pact-config.json pluginRoot "
                                        "is missing hooks/hooks.json: "
                                        f"{_forge_display_text(str(normalized_cfg_plugin))}"
                                    )

            if config_valid and bridge_cfg is not None:
                profile: dict[str, Any] = {
                    "mode": _forge_display_text(bridge_cfg.mode, bound=32),
                    "gates": {
                        _forge_display_text(k, bound=80): _forge_display_text(v, bound=32)
                        for k, v in bridge_cfg.gates.items()
                    },
                    "enforceGates": [
                        _forge_display_text(item, bound=80)
                        for item in bridge_cfg.enforce_gates
                    ],
                }
                payload["profile_settings"] = profile
                if normalized_cfg_warm_socket is not None:
                    raw_config_warm_socket = normalized_cfg_warm_socket
                    payload["config_warm_socket"] = _sanitize_path_display(
                        str(normalized_cfg_warm_socket), bound=512
                    )
                if normalized_cfg_plugin is not None:
                    raw_config_plugin_root = normalized_cfg_plugin
                    payload["config_plugin_root"] = _sanitize_path_display(
                        str(normalized_cfg_plugin), bound=512
                    )

            # R10-S2: preserve a cleanly normalized stateRoot even when an
            # unrelated key (e.g. bogus mode/role/gate) invalidates pact-config.json,
            # so doctor avoids spurious mcp_state_root_mismatch errors and still
            # runs the live MCP probe against the true configured state root.
            if normalized_cfg_state is not None:
                raw_config_state_root = normalized_cfg_state
                payload["config_state_root"] = _sanitize_path_display(
                    str(normalized_cfg_state), bound=512
                )
                if not explicit_state_root:
                    effective_state_root = normalized_cfg_state
                    payload["effective_state_root"] = _sanitize_path_display(
                        str(effective_state_root), bound=512
                    )

        # 3) hooks.json (all 6 Antigravity lifecycle events + handler structure validation, R29-S3/R34-S1/R34-N1)
        hooks_doc, hooks_err, hooks_exists = _read_plugin_json_nofollow(dir_fd, "hooks.json")
        if not hooks_exists:
            errors.append(
                f"antigravity_hooks_missing: {_forge_display_text(str(plugin_dir / 'hooks.json'))}"
            )
        elif hooks_err is not None or hooks_doc is None:
            errors.append(f"antigravity_hooks_invalid: {hooks_err}")
        else:
            harness_hooks = hooks_doc.get("pact-harness")
            if not isinstance(harness_hooks, dict):
                errors.append(
                    "antigravity_hooks_invalid: hooks.json missing 'pact-harness' object"
                )
            else:
                wired: list[str] = []
                valid_raw_events: set[str] = set()
                for key, value in sorted(harness_hooks.items(), key=lambda kv: str(kv[0])):
                    if not isinstance(key, str) or not key.strip():
                        errors.append(
                            "antigravity_hooks_invalid: hooks.json contains non-string or empty event key"
                        )
                        continue
                    display_key = _forge_display_text(key, bound=80)
                    entry_err = _validate_antigravity_event_handlers(
                        key,
                        value,
                        plugin_dir,
                        host_path=environ.get("PATH"),
                        state_root=effective_state_root,
                        dir_fd=dir_fd,
                    )
                    if entry_err is not None:
                        errors.append(
                            f"antigravity_hooks_invalid: event {display_key} {entry_err}"
                        )
                    else:
                        wired.append(display_key)
                        valid_raw_events.add(key)
                payload["hooks_events"] = sorted(wired)
                missing = [
                    event for event in _ANTIGRAVITY_REQUIRED_HOOKS if event not in valid_raw_events
                ]
                if missing:
                    errors.append(
                        f"antigravity_hooks_incomplete: missing {', '.join(missing)}"
                    )

        # 3b) scripts/pact-hook.py (dir_fd-pinned O_NOFOLLOW regular-file verification, R29-S3)
        shim_err = _verify_antigravity_hook_shim_nofollow(dir_fd, plugin_dir)
        if shim_err is not None:
            errors.append(shim_err)
            payload["hook_shim_ok"] = False
        else:
            payload["hook_shim_ok"] = True

        # 4) mcp_config.json (optional when installed with --no-mcp) + real subprocess probe
        mcp_doc, mcp_err, mcp_exists = _read_plugin_json_nofollow(dir_fd, "mcp_config.json")
        if mcp_exists:
            if mcp_err is not None or mcp_doc is None:
                errors.append(f"antigravity_mcp_config_invalid: {mcp_err}")
            else:
                servers = mcp_doc.get("mcpServers")
                if not isinstance(servers, dict):
                    errors.append(
                        "antigravity_mcp_config_invalid: mcp_config.json missing mcpServers object"
                    )
                else:
                    pact_server = servers.get("pact")
                    if not isinstance(pact_server, dict):
                        errors.append(
                            "antigravity_mcp_config_invalid: mcp_config.json missing pact server object"
                        )
                    else:
                        payload["mcp_enabled"] = True
                        mcp_shape_ok = True

                        command = pact_server.get("command")
                        resolved_command: str | None = None
                        if not isinstance(command, str) or not command.strip():
                            errors.append(
                                "antigravity_mcp_config_invalid: mcp_config.json pact server missing command"
                            )
                            mcp_shape_ok = False
                        else:
                            resolved_command, cmd_err = _validate_antigravity_mcp_command(
                                command,
                                host_path=environ.get("PATH"),
                                plugin_dir=plugin_dir,
                                state_root=effective_state_root,
                            )
                            if cmd_err is not None or resolved_command is None:
                                errors.append(f"antigravity_mcp_command_invalid: {cmd_err}")
                                mcp_shape_ok = False

                        raw_args = pact_server.get("args", [])
                        expanded_args: list[str] = []
                        mcp_arg_state_root: Path | None = None
                        if not isinstance(raw_args, list) or not all(
                            isinstance(item, str) for item in raw_args
                        ):
                            errors.append(
                                "antigravity_mcp_config_invalid: mcp_config.json pact server args must be a string list"
                            )
                            mcp_shape_ok = False
                        else:
                            expanded_args = [
                                _expand_antigravity_tokens(item, plugin_dir)
                                for item in raw_args
                            ]
                            args_err = _validate_antigravity_mcp_args(expanded_args)
                            if args_err is not None:
                                errors.append(f"antigravity_mcp_args_invalid: {args_err}")
                                mcp_shape_ok = False
                            else:
                                # R6-S1: verify any explicit --plugin-root in mcp_config.json args
                                # is a non-symlink existing directory containing hooks/hooks.json.
                                mcp_plugin_root_raw = _extract_mcp_arg_option(
                                    expanded_args, "--plugin-root"
                                )
                                mcp_state_root_raw = _extract_mcp_arg_option(
                                    expanded_args, "--state-root"
                                )
                                if (
                                    mcp_plugin_root_raw is not None
                                    or mcp_state_root_raw is not None
                                ):
                                    from .adapters.antigravity_bridge import (
                                        _optional_path as _opt_bridge_path,
                                    )
                                    from .install.antigravity import (
                                        AntigravityInstallError as _AgInstallErr,
                                        _normalize_config_path as _norm_cfg_path,
                                    )

                                    if mcp_plugin_root_raw is not None:
                                        try:
                                            _opt_bridge_path(
                                                mcp_plugin_root_raw,
                                                "--plugin-root",
                                                reject_dot_segments=True,
                                                reject_symlink=True,
                                                require_absolute=True,
                                                env=environ,
                                            )
                                            mcp_plugin_root = _norm_cfg_path(
                                                mcp_plugin_root_raw,
                                                "--plugin-root",
                                                env=environ,
                                            )
                                            mcp_plugin_ok = mcp_plugin_root.is_dir() and (
                                                mcp_plugin_root / "hooks" / "hooks.json"
                                            ).is_file()
                                        except (_AgInstallErr, ValueError, OSError) as exc:
                                            errors.append(
                                                "antigravity_mcp_plugin_root_missing: "
                                                f"{_forge_display_text(str(exc))}"
                                            )
                                            mcp_shape_ok = False
                                        else:
                                            if not mcp_plugin_ok:
                                                errors.append(
                                                    "antigravity_mcp_plugin_root_missing: "
                                                    "mcp_config.json --plugin-root is missing "
                                                    "hooks/hooks.json: "
                                                    f"{_forge_display_text(str(mcp_plugin_root))}"
                                                )
                                                mcp_shape_ok = False

                                    # R8-B2 / R41-C-S2: validate --state-root in mcp_config.json args
                                    # with the same absolute/non-symlink/non-dot invariants as BridgeConfig.
                                    if mcp_state_root_raw is not None:
                                        try:
                                            _opt_bridge_path(
                                                mcp_state_root_raw,
                                                "mcp_config.json --state-root",
                                                reject_dot_segments=True,
                                                reject_symlink=True,
                                                require_absolute=True,
                                                env=environ,
                                            )
                                            mcp_arg_state_root = _norm_cfg_path(
                                                mcp_state_root_raw,
                                                "mcp_config.json --state-root",
                                                env=environ,
                                            )
                                        except (_AgInstallErr, ValueError, OSError) as exc:
                                            errors.append(
                                                "antigravity_mcp_args_invalid: "
                                                f"{_forge_display_text(str(exc))}"
                                            )
                                            mcp_shape_ok = False

                        raw_env = pact_server.get("env")
                        expanded_env: dict[str, str] = {}
                        if raw_env is not None:
                            if not isinstance(raw_env, dict) or not all(
                                isinstance(k, str) and isinstance(v, str)
                                for k, v in raw_env.items()
                            ):
                                errors.append(
                                    "antigravity_mcp_config_invalid: mcp_config.json pact server env must be a string map"
                                )
                                mcp_shape_ok = False
                            else:
                                expanded_env = {
                                    k: _expand_antigravity_tokens(v, plugin_dir)
                                    for k, v in raw_env.items()
                                }
                                env_err = _validate_antigravity_mcp_env(expanded_env)
                                if env_err is not None:
                                    errors.append(f"antigravity_mcp_env_unsafe: {env_err}")
                                    mcp_shape_ok = False

                        # SEC-R8-N1: check raw values BEFORE .strip() so trailing controls do not
                        # slip into mismatch/incomplete warnings after antigravity_mcp_env_unsafe.
                        raw_mcp_pact_home = expanded_env.get("PACT_HOME", "")
                        raw_mcp_claude_cfg = expanded_env.get("CLAUDE_CONFIG_DIR", "")
                        mcp_env_paths_unsafe = _has_unsafe_path_controls(
                            raw_mcp_pact_home
                        ) or _has_unsafe_path_controls(raw_mcp_claude_cfg)
                        mcp_pact_home = raw_mcp_pact_home.strip()
                        mcp_claude_cfg = raw_mcp_claude_cfg.strip()
                        resolved_pact: Path | None = None
                        resolved_claude: Path | None = None
                        try:
                            resolved_eff = expand_tilde_path_strict(
                                effective_state_root, env=environ
                            ).resolve()
                        except (OSError, RuntimeError, ValueError):
                            resolved_eff = effective_state_root

                        # R22-N1: expand and control-check each non-empty PACT_HOME / CLAUDE_CONFIG_DIR
                        # independently BEFORE the completeness check so partial unsafe env records
                        # antigravity_mcp_env_unsafe and skips _probe_antigravity_mcp_server().
                        expanded_env_paths: dict[str, Path] = {}
                        if not mcp_env_paths_unsafe:
                            for env_key, env_val in (
                                ("PACT_HOME", mcp_pact_home),
                                ("CLAUDE_CONFIG_DIR", mcp_claude_cfg),
                            ):
                                if not env_val:
                                    continue
                                expanded_val, env_expand_err = _expand_cli_tilde_path(
                                    env_val, env=environ
                                )
                                if env_expand_err is not None or expanded_val is None:
                                    errors.append(
                                        f"antigravity_mcp_env_unsafe: mcp_config.json {env_key} "
                                        f"{env_expand_err or 'cannot expand home directory'}"
                                    )
                                    mcp_env_paths_unsafe = True
                                    mcp_shape_ok = False
                                elif _has_unsafe_path_controls(str(expanded_val)):
                                    errors.append(
                                        f"antigravity_mcp_env_unsafe: mcp_config.json {env_key} "
                                        "expands to unsafe control characters"
                                    )
                                    mcp_env_paths_unsafe = True
                                    mcp_shape_ok = False
                                else:
                                    expanded_env_paths[env_key] = expanded_val

                        emitted_eff_mismatch_warn = False
                        if not mcp_env_paths_unsafe:
                            if (
                                "PACT_HOME" in expanded_env_paths
                                and "CLAUDE_CONFIG_DIR" in expanded_env_paths
                            ):
                                expanded_pact = expanded_env_paths["PACT_HOME"]
                                expanded_claude = expanded_env_paths["CLAUDE_CONFIG_DIR"]
                                try:
                                    resolved_pact = expanded_pact.resolve()
                                    resolved_claude = expanded_claude.resolve()
                                except (OSError, RuntimeError, ValueError):
                                    resolved_pact = expanded_pact
                                    resolved_claude = expanded_claude
                                if resolved_pact != resolved_claude:
                                    warnings.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "PACT_HOME differs from CLAUDE_CONFIG_DIR"
                                    )
                                elif resolved_pact != resolved_eff:
                                    warnings.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "state root disagrees with effective state root "
                                        f"{_forge_display_text(str(effective_state_root))}"
                                    )
                                    emitted_eff_mismatch_warn = True
                            elif raw_config_state_root is not None or mcp_pact_home or mcp_claude_cfg:
                                # R5-B2: when pact-config.json pins stateRoot, mcp_config.json MUST pin
                                # both PACT_HOME and CLAUDE_CONFIG_DIR; when unpinned, both omitted is
                                # valid (dynamic runtime PACT_HOME) while partial pinning warns incomplete.
                                warnings.append(
                                    "antigravity_mcp_env_incomplete: mcp_config.json pact server "
                                    "missing PACT_HOME or CLAUDE_CONFIG_DIR"
                                )

                        # R8-B2: reconcile validated mcp_config.json --state-root against
                        # pact-config.json stateRoot, effective_state_root, and env PACT_HOME/CLAUDE_CONFIG_DIR.
                        if mcp_arg_state_root is not None:
                            try:
                                resolved_arg_state = expand_tilde_path_strict(
                                    mcp_arg_state_root, env=environ
                                ).resolve()
                            except (OSError, RuntimeError, ValueError):
                                resolved_arg_state = mcp_arg_state_root
                            if raw_config_state_root is None:
                                if not config_state_root_invalid:
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root is set while pact-config.json stateRoot is unpinned: "
                                        f"{_forge_display_text(str(mcp_arg_state_root))}"
                                    )
                                    mcp_shape_ok = False
                            else:
                                try:
                                    resolved_cfg_state = expand_tilde_path_strict(
                                        raw_config_state_root, env=environ
                                    ).resolve()
                                except (OSError, RuntimeError, ValueError):
                                    resolved_cfg_state = raw_config_state_root
                                if resolved_arg_state != resolved_cfg_state:
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root disagrees with pact-config.json stateRoot "
                                        f"{_forge_display_text(str(raw_config_state_root))}"
                                    )
                                    mcp_shape_ok = False
                                elif (
                                    not explicit_state_root
                                    and resolved_arg_state != resolved_eff
                                ):
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root disagrees with effective state root "
                                        f"{_forge_display_text(str(effective_state_root))}"
                                    )
                                    mcp_shape_ok = False
                                elif (
                                    explicit_state_root
                                    and resolved_arg_state != resolved_eff
                                    and not emitted_eff_mismatch_warn
                                ):
                                    warnings.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root disagrees with effective state root "
                                        f"{_forge_display_text(str(effective_state_root))}"
                                    )
                            # R54-C-S4: internal mcp_config.json split-brain (--state-root vs
                            # PACT_HOME/CLAUDE_CONFIG_DIR) must be evaluated independently of
                            # pact-config.json / effective_state_root mismatches.
                            if (
                                not mcp_env_paths_unsafe
                                and resolved_pact is not None
                                and resolved_claude is not None
                                and resolved_pact == resolved_claude
                                and resolved_arg_state != resolved_pact
                            ):
                                warnings.append(
                                    "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                    "--state-root disagrees with PACT_HOME/CLAUDE_CONFIG_DIR"
                                )

                        raw_cwd = pact_server.get("cwd")
                        probe_cwd, cwd_err = _validate_antigravity_mcp_cwd(
                            raw_cwd, plugin_dir
                        )
                        if cwd_err is not None or probe_cwd is None:
                            errors.append(f"antigravity_mcp_cwd_unsafe: {cwd_err}")
                            mcp_shape_ok = False

                        if (
                            mcp_shape_ok
                            and resolved_command is not None
                            and probe_cwd is not None
                        ):
                            probe = _probe_antigravity_mcp_server(
                                resolved_command,
                                expanded_args,
                                expanded_env,
                                cwd=probe_cwd,
                                base_env=environ,
                                plugin_dir=plugin_dir,
                                state_root=effective_state_root,
                            )
                            payload["mcp_probe"] = probe
                            if not probe.get("ok"):
                                errors.append(
                                    "antigravity_mcp_probe_failed: "
                                    f"{probe.get('error', 'MCP probe failed')}"
                                )
                            else:
                                payload["live_mcp_tools"] = [
                                    f"mcp__pact__{name}"
                                    for name in probe.get("tools", [])
                                    if isinstance(name, str) and name
                                ]

        # 5) Scan installed plugin subdirectories relative to open dir_fd for any
        #    symlinks (no TOCTOU, F-01 / R65-Cold-S1). Absent optional subdirs
        #    (e.g. --no-skills installs without skills/ or hooks/) return ([], []).
        for subdir, payload_key, symlink_err_code, scan_err_prefix in (
            ("skills", "skill_symlinks", "antigravity_skill_symlink_detected", "antigravity_skills"),
            ("hooks", "hook_symlinks", "antigravity_hook_symlink_detected", "antigravity_hooks"),
            ("protocols", "protocol_symlinks", "antigravity_protocol_symlink_detected", "antigravity_protocols"),
            ("reference", "reference_symlinks", "antigravity_reference_symlink_detected", "antigravity_reference"),
            ("agents", "agent_symlinks", "antigravity_agent_symlink_detected", "antigravity_agents"),
            ("rules", "rule_symlinks", "antigravity_rule_symlink_detected", "antigravity_rules"),
            ("scripts", "script_symlinks", "antigravity_script_symlink_detected", "antigravity_scripts"),
            ("assets", "asset_symlinks", "antigravity_asset_symlink_detected", "antigravity_assets"),
        ):
            found_links, scan_errs = _scan_symlinks_at(
                dir_fd, subdir, error_prefix=scan_err_prefix
            )
            payload[payload_key] = found_links
            errors.extend(scan_errs)
            for rel_link in found_links:
                errors.append(f"{symlink_err_code}: {rel_link}")
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass

    return (
        payload,
        _AntigravityPluginPaths(
            effective_state_root=effective_state_root,
            config_state_root=raw_config_state_root,
            config_plugin_root=raw_config_plugin_root,
            config_warm_socket=raw_config_warm_socket,
        ),
    )


def _doctor_antigravity_plugin(
    state_root: Path,
    env: Mapping[str, str] | None = None,
    *,
    explicit_state_root: bool = False,
) -> dict[str, Any]:
    """Inspect an installed global Antigravity native plugin and return its JSON payload."""
    payload, _ = _doctor_antigravity_plugin_with_paths(
        state_root,
        env=env,
        explicit_state_root=explicit_state_root,
    )
    return payload


def _validate_antigravity_parity_matrix(
    root: Path,
    *,
    registry: HookRegistry | None = None,
    plugin_root: Path | None = None,
    allow_resolve_plugin_root: bool = True,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Deep-validate ``docs/conformance/antigravity-parity-matrix.json`` (R3-S6/R7-S3/R46-C-S2)."""
    from .conformance.coverage import (
        DECLARE_UNSUPPORTED,
        EMITTED,
        CoverageError,
        evaluate_coverage,
        read_antigravity_inventory,
    )
    parity_path = root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    if not parity_path.is_file():
        return None, [f"parity_matrix_load_failed: missing {parity_path}"]
    try:
        loaded = json.loads(parity_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        return None, [
            f"parity_matrix_load_failed: cannot parse {parity_path}: "
            f"{_forge_display_text(str(exc))}"
        ]
    if not isinstance(loaded, dict):
        return None, [f"parity_matrix_invalid: {parity_path} must be a JSON object"]

    def _is_nonempty_str(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def _is_pos_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value > 0

    problems: list[str] = []
    schema_version = loaded.get("schemaVersion")
    if not _is_pos_int(schema_version):
        problems.append("parity_matrix_invalid: schemaVersion must be a positive integer")
    if loaded.get("adapter") != "antigravity":
        problems.append(
            "parity_matrix_invalid: adapter must be 'antigravity', "
            f"got {_forge_display_text(repr(loaded.get('adapter')), bound=60)}"
        )
    tier_val = loaded.get("tier")
    if not _is_nonempty_str(tier_val):
        problems.append("parity_matrix_invalid: tier must be a non-empty string")

    upstream = loaded.get("upstream")
    upstream_ok = isinstance(upstream, dict) and bool(upstream)
    if not upstream_ok:
        problems.append("parity_matrix_invalid: upstream must be a non-empty object")
    else:
        for str_field in ("version", "commit"):
            if not _is_nonempty_str(upstream.get(str_field)):
                problems.append(
                    f"parity_matrix_invalid: upstream.{str_field} must be a non-empty string"
                )
        for int_field in (
            "events",
            "registrations",
            "registeredModules",
            "asyncRegistrations",
            "agents",
            "commands",
            "compiledCommands",
            "skills",
            "packagedSkills",
            "protocols",
        ):
            if not _is_pos_int(upstream.get(int_field)):
                problems.append(
                    f"parity_matrix_invalid: upstream.{int_field} must be a positive integer"
                )
        pin_file = root / "harness" / "pact-pin.json"
        if pin_file.is_file():
            try:
                pin_info = load_pin(root)
            except VendorError:
                pin_info = None
            if pin_info is not None:
                up_ver = upstream.get("version")
                if (
                    _is_nonempty_str(up_ver)
                    and up_ver.strip().lstrip("v")
                    != pin_info.pact_version.strip().lstrip("v")
                ):
                    problems.append(
                        "parity_matrix_invalid: upstream.version "
                        f"{_forge_display_text(up_ver, bound=40)} disagrees with "
                        f"pact-pin.json {pin_info.pact_version}"
                    )
                up_commit = upstream.get("commit")
                if (
                    _is_nonempty_str(up_commit)
                    and up_commit.strip() != pin_info.commit.strip()
                ):
                    problems.append(
                        "parity_matrix_invalid: upstream.commit "
                        f"{_forge_display_text(up_commit, bound=48)} disagrees with "
                        f"pact-pin.json {pin_info.commit}"
                    )
        if registry is not None:
            reg_checks = (
                ("events", len(registry.events)),
                ("registrations", len(registry)),
                ("registeredModules", len(registry.modules())),
                (
                    "asyncRegistrations",
                    sum(1 for item in registry.registrations if item.async_),
                ),
            )
            for field_name, actual_count in reg_checks:
                declared_count = upstream.get(field_name)
                if _is_pos_int(declared_count) and declared_count != actual_count:
                    problems.append(
                        f"parity_matrix_invalid: upstream.{field_name}={declared_count} "
                        f"disagrees with hook registry count {actual_count}"
                    )

    host = loaded.get("host")
    if not isinstance(host, dict) or not host:
        problems.append("parity_matrix_invalid: host must be a non-empty object")
    else:
        for str_field in ("cliVersion", "warmSocket", "boardRoot", "pluginValidation"):
            if not _is_nonempty_str(host.get(str_field)):
                problems.append(
                    f"parity_matrix_invalid: host.{str_field} must be a non-empty string"
                )
        wired_hooks = host.get("wiredHooks")
        if (
            not isinstance(wired_hooks, list)
            or not wired_hooks
            or not all(_is_nonempty_str(item) for item in wired_hooks)
        ):
            problems.append(
                "parity_matrix_invalid: host.wiredHooks must be a non-empty list of strings"
            )
        if not _is_pos_int(host.get("liveNativeTools")):
            problems.append(
                "parity_matrix_invalid: host.liveNativeTools must be a positive integer"
            )

    policies = loaded.get("policies")
    policy_names: set[str] = set()
    if not isinstance(policies, dict) or not policies:
        problems.append("parity_matrix_invalid: policies must be a non-empty object")
    else:
        for policy_key, policy_entry in policies.items():
            if not _is_nonempty_str(policy_key):
                problems.append(
                    "parity_matrix_invalid: policies keys must be non-empty strings"
                )
                continue
            policy_names.add(policy_key)
            if not isinstance(policy_entry, dict):
                problems.append(
                    f"parity_matrix_invalid: policies.{policy_key} must be an object"
                )
                continue
            for str_field in ("disposition", "mitigation"):
                if not _is_nonempty_str(policy_entry.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: policies.{policy_key}.{str_field} "
                        "must be a non-empty string"
                    )
            witnesses = policy_entry.get("witnesses")
            if (
                not isinstance(witnesses, list)
                or not witnesses
                or not all(_is_nonempty_str(item) for item in witnesses)
            ):
                problems.append(
                    f"parity_matrix_invalid: policies.{policy_key}.witnesses "
                    "must be a non-empty list of strings"
                )

    events_list = loaded.get("events")
    if not isinstance(events_list, list) or not events_list:
        problems.append("parity_matrix_invalid: events must be a non-empty list")
    else:
        event_reg_total = 0
        all_events_valid = True
        for idx, item in enumerate(events_list):
            if not isinstance(item, dict):
                problems.append(
                    f"parity_matrix_invalid: events[{idx}] must be an object"
                )
                all_events_valid = False
                continue
            for str_field in ("event", "route", "policy"):
                if not _is_nonempty_str(item.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: events[{idx}].{str_field} "
                        "must be a non-empty string"
                    )
                    all_events_valid = False
            if (
                policy_names
                and _is_nonempty_str(item.get("policy"))
                and item["policy"] not in policy_names
            ):
                problems.append(
                    f"parity_matrix_invalid: events[{idx}].policy references unknown "
                    f"policy {_forge_display_text(item['policy'], bound=40)}"
                )
            if not _is_pos_int(item.get("registrations")):
                problems.append(
                    f"parity_matrix_invalid: events[{idx}].registrations "
                    "must be a positive integer"
                )
                all_events_valid = False
            else:
                event_reg_total += int(item["registrations"])
            if not isinstance(item.get("supported"), bool):
                problems.append(
                    f"parity_matrix_invalid: events[{idx}].supported must be a boolean"
                )
                all_events_valid = False
        live_inventory = read_antigravity_inventory()
        emitted_manifests = {
            entry.manifest for entry in live_inventory.emitted if entry.manifest
        }
        unsupported_manifests = {entry.manifest for entry in live_inventory.unsupported}
        for item in events_list:
            if (
                isinstance(item, dict)
                and _is_nonempty_str(item.get("event"))
                and isinstance(item.get("supported"), bool)
            ):
                ev_name = item["event"]
                expected_supported = (
                    ev_name in emitted_manifests and ev_name not in unsupported_manifests
                )
                if item["supported"] != expected_supported:
                    problems.append(
                        f"parity_matrix_invalid: events.{_forge_display_text(ev_name, bound=60)}.supported="
                        f"{item['supported']} disagrees with live Antigravity coverage ({expected_supported})"
                    )
        if upstream_ok and _is_pos_int(upstream.get("events")):
            if len(events_list) != upstream["events"]:
                problems.append(
                    f"parity_matrix_invalid: len(events)={len(events_list)} "
                    f"disagrees with upstream.events={upstream['events']}"
                )
        if (
            all_events_valid
            and upstream_ok
            and _is_pos_int(upstream.get("registrations"))
            and event_reg_total != upstream["registrations"]
        ):
            problems.append(
                f"parity_matrix_invalid: sum(events[*].registrations)={event_reg_total} "
                f"disagrees with upstream.registrations={upstream['registrations']}"
            )
        if registry is not None and all_events_valid:
            from collections import Counter

            declared_event_counts: dict[str, int] = {}
            duplicate_events: list[str] = []
            for item in events_list:
                ev_name = item["event"]
                if ev_name in declared_event_counts:
                    duplicate_events.append(ev_name)
                else:
                    declared_event_counts[ev_name] = int(item["registrations"])
            if duplicate_events:
                problems.append(
                    "parity_matrix_invalid: events contains duplicate event(s): "
                    + ", ".join(
                        _forge_display_text(ev, bound=60)
                        for ev in sorted(set(duplicate_events))
                    )
                )
            actual_event_counts = Counter(reg.event for reg in registry.registrations)
            actual_events = set(registry.events)
            declared_events = set(declared_event_counts)
            missing_events = sorted(actual_events - declared_events)
            extra_events = sorted(declared_events - actual_events)
            if missing_events:
                problems.append(
                    "parity_matrix_invalid: events missing registry event(s): "
                    + ", ".join(missing_events)
                )
            if extra_events:
                problems.append(
                    "parity_matrix_invalid: events contains unknown event(s): "
                    + ", ".join(
                        _forge_display_text(ev, bound=60) for ev in extra_events
                    )
                )
            for ev_name in sorted(actual_events & declared_events):
                if declared_event_counts[ev_name] != actual_event_counts[ev_name]:
                    problems.append(
                        f"parity_matrix_invalid: events.{ev_name}.registrations="
                        f"{declared_event_counts[ev_name]} disagrees with registry count "
                        f"{actual_event_counts[ev_name]}"
                    )

    registrations_list = loaded.get("registrations")
    if not isinstance(registrations_list, list) or not registrations_list:
        problems.append("parity_matrix_invalid: registrations must be a non-empty list")
    else:
        all_regs_valid = True
        for idx, item in enumerate(registrations_list):
            if not isinstance(item, dict):
                problems.append(
                    f"parity_matrix_invalid: registrations[{idx}] must be an object"
                )
                all_regs_valid = False
                continue
            for str_field in ("event", "hook", "status", "policy"):
                if not _is_nonempty_str(item.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: registrations[{idx}].{str_field} "
                        "must be a non-empty string"
                    )
                    all_regs_valid = False
            if (
                policy_names
                and _is_nonempty_str(item.get("policy"))
                and item["policy"] not in policy_names
            ):
                problems.append(
                    f"parity_matrix_invalid: registrations[{idx}].policy references unknown "
                    f"policy {_forge_display_text(item['policy'], bound=40)}"
                )
            matcher_val = item.get("matcher")
            if matcher_val is not None and not _is_nonempty_str(matcher_val):
                problems.append(
                    f"parity_matrix_invalid: registrations[{idx}].matcher "
                    "must be null or a non-empty string"
                )
                all_regs_valid = False
            if not isinstance(item.get("async"), bool):
                problems.append(
                    f"parity_matrix_invalid: registrations[{idx}].async must be a boolean"
                )
                all_regs_valid = False
        if upstream_ok and _is_pos_int(upstream.get("registrations")):
            if len(registrations_list) != upstream["registrations"]:
                problems.append(
                    f"parity_matrix_invalid: len(registrations)={len(registrations_list)} "
                    f"disagrees with upstream.registrations={upstream['registrations']}"
                )
        def _fmt_reg(ev: str, hk: str, matcher: str | None, is_async: bool) -> str:
            label = f"{ev}:{hk}"
            if matcher is not None:
                label = f"{label}[{matcher}]"
            if is_async:
                label = f"{label}(async)"
            return label

        if registry is not None and all_regs_valid:
            from collections import Counter

            actual_regs = Counter(
                (reg.event, reg.hook, reg.matcher, bool(reg.async_))
                for reg in registry.registrations
            )
            parity_regs = Counter(
                (item["event"], item["hook"], item["matcher"], bool(item["async"]))
                for item in registrations_list
            )
            if parity_regs != actual_regs:
                reg_sort_key = lambda item: (
                    item[0],
                    item[1],
                    item[2] is not None,
                    item[2] or "",
                    item[3],
                )
                missing_regs = sorted(
                    (actual_regs - parity_regs).elements(), key=reg_sort_key
                )
                extra_regs = sorted(
                    (parity_regs - actual_regs).elements(), key=reg_sort_key
                )

                if missing_regs:
                    problems.append(
                        "parity_matrix_invalid: registrations missing registry entry(ies): "
                        + ", ".join(
                            _fmt_reg(ev, hk, m, a) for ev, hk, m, a in missing_regs[:8]
                        )
                    )
                if extra_regs:
                    problems.append(
                        "parity_matrix_invalid: registrations contains unexpected entry(ies): "
                        + ", ".join(
                            _forge_display_text(_fmt_reg(ev, hk, m, a), bound=80)
                            for ev, hk, m, a in extra_regs[:8]
                        )
                    )

        # R46-C-S2: cross-check every registrations[*].status against live
        # conformance.coverage.evaluate_coverage() so stale reachable/unsupported
        # status labels cannot drift silently.
        if all_regs_valid:
            resolved_plugin_root = plugin_root
            if resolved_plugin_root is None and registry is not None:
                reg_candidate = registry.source.parent.parent
                if (reg_candidate / "hooks" / "hooks.json").is_file():
                    resolved_plugin_root = reg_candidate
            if resolved_plugin_root is None and allow_resolve_plugin_root:
                resolved_plugin_root, _, _ = _resolve_validated_env_plugin_root(
                    harness_root=root
                )
            if (
                resolved_plugin_root is not None
                and (resolved_plugin_root / "hooks" / "hooks.json").is_file()
            ):
                live_cov_inventory = read_antigravity_inventory()
                try:
                    cov_report = evaluate_coverage(
                        resolved_plugin_root, "antigravity", live_cov_inventory
                    )
                except (CoverageError, PactHarnessError, OSError) as exc:
                    problems.append(
                        "parity_matrix_invalid: cannot compute live registration coverage: "
                        f"{_forge_display_text(str(exc), bound=120)}"
                    )
                else:
                    verdict_to_status = {
                        EMITTED: "reachable",
                        DECLARE_UNSUPPORTED: "declared-unsupported",
                    }
                    expected_status_by_reg = {
                        (row.event, row.hook, row.matcher): verdict_to_status.get(
                            row.verdict, row.verdict
                        )
                        for row in cov_report.rows
                    }
                    for item in registrations_list:
                        reg_key = (item["event"], item["hook"], item["matcher"])
                        expected_status = expected_status_by_reg.get(reg_key)
                        if expected_status is not None and item["status"] != expected_status:
                            problems.append(
                                f"parity_matrix_invalid: registrations."
                                f"{_forge_display_text(_fmt_reg(item['event'], item['hook'], item['matcher'], bool(item['async'])), bound=80)}"
                                f".status={_forge_display_text(item['status'], bound=40)} "
                                f"disagrees with live Antigravity coverage ({expected_status})"
                            )

    modules_list = loaded.get("modules")
    if not isinstance(modules_list, list) or not modules_list:
        problems.append("parity_matrix_invalid: modules must be a non-empty list")
    else:
        all_modules_valid = True
        for idx, item in enumerate(modules_list):
            if not isinstance(item, dict):
                problems.append(
                    f"parity_matrix_invalid: modules[{idx}] must be an object"
                )
                all_modules_valid = False
                continue
            for str_field in ("module", "applicability", "behavior", "policy"):
                if not _is_nonempty_str(item.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: modules[{idx}].{str_field} "
                        "must be a non-empty string"
                    )
                    all_modules_valid = False
            if (
                policy_names
                and _is_nonempty_str(item.get("policy"))
                and item["policy"] not in policy_names
            ):
                problems.append(
                    f"parity_matrix_invalid: modules[{idx}].policy references unknown "
                    f"policy {_forge_display_text(item['policy'], bound=40)}"
                )
        if upstream_ok and _is_pos_int(upstream.get("registeredModules")):
            if len(modules_list) != upstream["registeredModules"]:
                problems.append(
                    f"parity_matrix_invalid: len(modules)={len(modules_list)} "
                    f"disagrees with upstream.registeredModules={upstream['registeredModules']}"
                )
        if registry is not None and all_modules_valid:
            from .capabilities import applicability_for

            declared_modules: dict[str, str] = {}
            duplicate_modules: list[str] = []
            for item in modules_list:
                mod_name = item["module"]
                if mod_name in declared_modules:
                    duplicate_modules.append(mod_name)
                else:
                    declared_modules[mod_name] = item["applicability"]
            if duplicate_modules:
                problems.append(
                    "parity_matrix_invalid: modules contains duplicate module(s): "
                    + ", ".join(
                        _forge_display_text(mod, bound=60)
                        for mod in sorted(set(duplicate_modules))
                    )
                )
            try:
                app_rows = applicability_for(
                    registry.source.parent.parent,
                    get_adapter("antigravity").capabilities,
                )
                live_app = {row.hook: row.applies for row in app_rows}
            except PactHarnessError as exc:
                problems.append(
                    "parity_matrix_invalid: cannot compute live module applicability: "
                    f"{_forge_display_text(str(exc), bound=120)}"
                )
            else:
                missing_mods = sorted(set(live_app) - set(declared_modules))
                extra_mods = sorted(set(declared_modules) - set(live_app))
                if missing_mods:
                    problems.append(
                        "parity_matrix_invalid: modules missing registry module(s): "
                        + ", ".join(missing_mods)
                    )
                if extra_mods:
                    problems.append(
                        "parity_matrix_invalid: modules contains unknown module(s): "
                        + ", ".join(
                            _forge_display_text(mod, bound=60) for mod in extra_mods
                        )
                    )
                for mod_name in sorted(set(live_app) & set(declared_modules)):
                    if declared_modules[mod_name] != live_app[mod_name]:
                        problems.append(
                            f"parity_matrix_invalid: modules.{mod_name}.applicability="
                            f"{_forge_display_text(declared_modules[mod_name], bound=30)} "
                            f"disagrees with live applicability {live_app[mod_name]}"
                        )

    unregistered_list = loaded.get("unregisteredModules")
    if unregistered_list is not None:
        if not isinstance(unregistered_list, list):
            problems.append(
                "parity_matrix_invalid: unregisteredModules must be a list"
            )
        else:
            for idx, item in enumerate(unregistered_list):
                if not isinstance(item, dict):
                    problems.append(
                        f"parity_matrix_invalid: unregisteredModules[{idx}] must be an object"
                    )
                    continue
                for str_field in ("module", "disposition"):
                    if not _is_nonempty_str(item.get(str_field)):
                        problems.append(
                            f"parity_matrix_invalid: unregisteredModules[{idx}].{str_field} "
                            "must be a non-empty string"
                        )

    replacements_list = loaded.get("mcpBoardReplacements")
    if not isinstance(replacements_list, list):
        problems.append("parity_matrix_invalid: mcpBoardReplacements must be a list")
    else:
        for idx, item in enumerate(replacements_list):
            if not isinstance(item, dict):
                problems.append(
                    f"parity_matrix_invalid: mcpBoardReplacements[{idx}] must be an object"
                )
                continue
            for str_field in ("vendoredHook", "replacement", "witness"):
                if not _is_nonempty_str(item.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: mcpBoardReplacements[{idx}].{str_field} "
                        "must be a non-empty string"
                    )

    gaps_list = loaded.get("openActionableGaps")
    if not isinstance(gaps_list, list):
        problems.append("parity_matrix_invalid: openActionableGaps must be a list")
    else:
        for idx, item in enumerate(gaps_list):
            if (
                not isinstance(item, dict)
                or not item
                or not all(
                    _is_nonempty_str(k) and _is_nonempty_str(v)
                    for k, v in item.items()
                )
            ):
                problems.append(
                    f"parity_matrix_invalid: openActionableGaps[{idx}] must be an object "
                    "with non-empty string fields"
                )

    if problems:
        return None, problems
    return (
        {
            "path": _sanitize_path_display(str(parity_path), bound=512),
            "schema_version": schema_version,
            "adapter": loaded["adapter"],
            "tier": tier_val,
            "events": len(loaded["events"]),
            "registrations": len(loaded["registrations"]),
            "modules": len(loaded["modules"]),
            "mcp_board_replacements": len(loaded["mcpBoardReplacements"]),
            "open_actionable_gaps": len(loaded["openActionableGaps"]),
        },
        [],
    )


def _explicit_warm_socket_stale_findings(
    socket_path: Path, plugin_root: Path, state_root: Path
) -> list[str]:
    """Check an explicit ``warmSocket`` outside ``<state_root>/pact-harness`` via SSOT worker_identity (R4-C3)."""
    if (
        "\x00" in str(socket_path)
        or "\x00" in str(plugin_root)
        or "\x00" in str(state_root)
    ):
        return []
    from .runtime.worker_identity import stale_findings_for_socket

    try:
        raw_findings = stale_findings_for_socket(
            socket_path, plugin_root, state_root=state_root
        )
    except ValueError:
        return []
    return [_forge_display_text(finding, bound=512) for finding in raw_findings]


# --- GitHub readiness -------------------------------------------------------
#
# The doctor's GitHub availability signal, and the answer to "is this ref
# missing, or is GitHub/auth temporarily broken?". G-58 stays OPEN and gated:
# this is a warning-class diagnostic, never a bridge decision and never a gate
# input. It is not the forge consumer: the BRIDGE calls ctx.forge.readiness and
# writes the forge readiness record this doctor reads separately; this row is a
# short-timeout `gh` subprocess (no HTTP client, no dependency). At most two
# calls: the auth probe, then one reachability/readiness probe (the branches are
# mutually exclusive, so 2 x 5 s is the worst case). PACT_GH overrides the command
# path so tests drive fake scripts through the real subprocess classifier.

GITHUB_READINESS_TIMEOUT_SECONDS = 5.0

#: gh stderr markers for a network-class failure: DNS, proxy, TLS, timeout.
_GITHUB_NETWORK_MARKERS = (
    "could not resolve host",
    "no such host",
    "dial tcp",
    "connection refused",
    "connection reset",
    "network is unreachable",
    "tls handshake",
    "proxyconnect",
    "i/o timeout",
    "context deadline exceeded",
    "timed out",
    "timeout",
)

#: A GitHub auth phrase: gh or GitHub wrote it, so the API answered and the
#: network path worked. Reachability is decisive for these.
_GITHUB_AUTH_PHRASE_MARKERS = (
    "bad credentials",
    "requires authentication",
    "authentication failed",
)

#: A bare HTTP 401/403 can come from a proxy, so the status alone is NOT evidence
#: that GitHub answered. It counts only with corroboration: a GitHub URL in the
#: same message (or one of the auth phrases above).
_GITHUB_HTTP_AUTH_STATUS_MARKERS = ("http 401", "http 403")

#: The corroborating GitHub host evidence for an HTTP auth status.
_GITHUB_URL_MARKERS = ("api.github.com", "github.com")

#: gh makes no API request at all when it has no credentials. The auth axis is
#: decided (the credentials are absent) and reachability was never tested, so
#: this is not ambiguity about the host.
_GITHUB_NO_CREDENTIAL_MARKERS = (
    "to get started with github cli",
    "populate the gh_token",
    "not logged into any github hosts",
    "not logged in to any github hosts",
)

#: The cheap reachability call. GET /rate_limit answers anonymously upstream, but
#: gh still needs credentials to issue it; one constant so a witness can pin it.
_GITHUB_REACHABILITY_ARGS = (
    "api",
    "--method",
    "GET",
    "/rate_limit",
    "--jq",
    ".rate.limit",
)


def _github_probe_text(raw: str) -> str:
    """One clean bounded line: this text becomes a doctor warning, not a transcript.

    Reuses the G-66 strip-then-bound primitive so a misbehaving gh cannot inject
    terminal control sequences, and collapses newlines so the row stays one line.
    """
    return " ".join(sanitize_directive_text(raw, bound=240).split())


def _github_probe(
    command: str, args: Sequence[str], timeout_seconds: float
) -> tuple[int | None, str, bool]:
    """Run one gh probe: (exit code or None, one bounded output line, timed_out)."""
    try:
        completed = subprocess.run(
            [command, *args],
            capture_output=True,
            text=True,
            # A non-UTF-8 gh must not crash a warning-class row (S2).
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "", True
    except OSError as exc:
        # The cause is user-visible too: same strip and bound as subprocess text.
        return None, _github_probe_text(str(exc)), False
    return (
        completed.returncode,
        _github_probe_text(completed.stderr or completed.stdout or ""),
        False,
    )


def _github_matches(text: str, markers: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def _github_reachability(resolved: str, timeout_seconds: float) -> tuple[str, str]:
    """Probe GitHub reachability independently of the auth probe's own wording.

    gh auth status needs the network itself, so its failure text cannot name the
    network axis: a proxy-blocked run surfaces as an auth failure (S1). Returns
    (verdict, text): "reachable" (the API answered -- a GitHub auth phrase or an
    HTTP auth status corroborated by a GitHub URL counts, because the connection
    worked), "unreachable" (timeout or network class), "unavailable" (gh could
    not be executed), "no-credentials" (gh refused client-side with no
    credentials at all: the auth axis is decided, reachability untested), or
    "ambiguous" (a failure that is none of those -- including a bare proxy-origin
    401/403, which proves nothing about GitHub; the caller reports unreachable
    and carries the captured text).
    """
    code, text, timed_out = _github_probe(
        resolved, _GITHUB_REACHABILITY_ARGS, timeout_seconds
    )
    if timed_out:
        return "unreachable", f"gh api timed out after {timeout_seconds:g}s"
    if code is None:
        # gh broke between the auth probe and this one: the same "cannot execute"
        # state the auth probe reports, so the row cannot contradict itself (N1).
        return "unavailable", f"gh api could not be executed: {text or 'no output'}"
    if code == 0:
        return "reachable", text
    if _github_matches(text, _GITHUB_NETWORK_MARKERS):
        return "unreachable", f"gh api network failure: {text}"
    if _github_matches(text, _GITHUB_AUTH_PHRASE_MARKERS):
        return "reachable", f"gh api answered with an auth error: {text}"
    if _github_matches(
        text, _GITHUB_HTTP_AUTH_STATUS_MARKERS
    ) and _github_matches(text, _GITHUB_URL_MARKERS):
        # A 401/403 corroborated by a GitHub URL: the API answered.
        return "reachable", f"gh api answered with an auth error: {text}"
    if _github_matches(text, _GITHUB_NO_CREDENTIAL_MARKERS):
        return "no-credentials", text
    return (
        "ambiguous",
        f"gh api failure is neither network nor proven auth: {text or 'no output'}",
    )


def _github_readiness(
    gh_command: str = "gh", *, timeout_seconds: float = GITHUB_READINESS_TIMEOUT_SECONDS
) -> dict[str, str]:
    """Classify GitHub availability for the doctor.

    States: ready (authenticated and a cheap reachability call answered),
    unauthenticated (the credentials are absent or rejected), unreachable (the
    network path failed), unavailable (gh is absent or cannot be executed).

    A failed auth probe is never trusted to name the network axis: gh auth status
    needs the network itself, so a proxy-blocked run surfaces as an auth failure.
    The classifier re-probes reachability independently (GET /rate_limit) before
    choosing: a reachable API with failed auth is unauthenticated; an unreachable
    one is unreachable whatever the auth text said; a failure that is neither is
    reported unreachable with the captured text, so the ambiguity is visible in
    the reason rather than guessed away. A bare HTTP 401/403 is not proof the API
    answered -- it can be the proxy's own status -- so it counts as reachable only
    with a GitHub auth phrase or a GitHub URL in the same message.
    """
    command = (gh_command or "").strip() or "gh"
    resolved = shutil.which(command)
    if resolved is None:
        return {
            "state": "unavailable",
            "command": command,
            "reason": f"gh is not installed ({command!r} is not an executable on PATH)",
        }

    code, text, timed_out = _github_probe(resolved, ("auth", "status"), timeout_seconds)
    if timed_out:
        return {
            "state": "unreachable",
            "command": command,
            "reason": f"gh auth status timed out after {timeout_seconds:g}s",
        }
    if code is None:
        return {
            "state": "unavailable",
            "command": command,
            "reason": f"gh could not be executed: {text or 'no output'}",
        }
    if code != 0:
        auth_text = text or f"gh auth status exited {code}"
        verdict, reach = _github_reachability(resolved, timeout_seconds)
        if verdict == "reachable":
            return {
                "state": "unauthenticated",
                "command": command,
                "reason": (
                    f"gh is not authenticated: {auth_text}; "
                    f"GitHub is reachable ({reach})"
                ),
            }
        if verdict == "unreachable":
            return {
                "state": "unreachable",
                "command": command,
                "reason": (
                    "gh auth failed and GitHub could not be reached: "
                    f"{reach}; auth output: {auth_text}"
                ),
            }
        if verdict == "unavailable":
            return {
                "state": "unavailable",
                "command": command,
                "reason": (
                    f"gh could not be executed for the reachability probe: {reach}; "
                    f"auth output: {auth_text}"
                ),
            }
        if verdict == "no-credentials":
            return {
                "state": "unauthenticated",
                "command": command,
                "reason": (
                    f"gh has no credentials: {auth_text}; "
                    "reachability was not tested"
                ),
            }
        return {
            "state": "unreachable",
            "command": command,
            "reason": (
                "gh auth failed and reachability is ambiguous: "
                f"{reach}; treated as unreachable"
            ),
        }

    verdict, reach = _github_reachability(resolved, timeout_seconds)
    if verdict == "unavailable":
        return {
            "state": "unavailable",
            "command": command,
            "reason": f"gh could not be executed for the readiness probe: {reach}",
        }
    if verdict != "reachable":
        return {
            "state": "unreachable",
            "command": command,
            "reason": f"gh api failed after a successful auth check: {reach}",
        }
    return {
        "state": "ready",
        "command": command,
        "reason": f"gh is authenticated and GitHub answered (rate limit {reach or 'ok'})",
    }


def _bundle_state(value: object) -> str:
    """One bundle-service state; None means the record never probed it."""
    if value is True:
        return "mounted"
    if value is False:
        return "not mounted (probed)"
    return "not probed by this record"


#: The G-58 forge row's freshness bound: older than this is stale.
FORGE_READINESS_FRESH_SECONDS = 24 * 3600
#: Every record state this doctor recognizes; anything else is unknown.
FORGE_READINESS_STATES = frozenset(
    {"ready", "unauthenticated", "unavailable", "not-applicable", "unknown"}
)


def _forge_age_text(seconds: int | None) -> str:
    if seconds is None:
        return "unknown age"
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


#: A record larger than this is not read; the bridge's own record is tiny.
FORGE_RECORD_MAX_BYTES = 64 * 1024
#: A checkedAt more than this far in the future is untrusted clock data.
FORGE_FUTURE_SKEW_SECONDS = 300
#: The only record markers this doctor accepts.
FORGE_RECORD_MARKERS = ("forge-readiness", 1, "dsh-bridge")


_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_PATH_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)


def _has_unsafe_path_controls(value: str) -> bool:
    """Return True when ``value`` contains NUL, C0/DEL/C1, line-separator, or bidi controls.

    Ordinary ASCII space (0x20, including consecutive spaces) is permitted.
    """
    return bool(_UNSAFE_PATH_CONTROL_RE.search(value))


def _forge_scrub_surrogates(text: str) -> str:
    """Replace lone surrogates so a print can never raise UnicodeEncodeError."""
    return "".join(
        "\ufffd" if 0xD800 <= ord(char) <= 0xDFFF else char for char in text
    )


def _sanitize_path_display(raw: object, *, bound: int = 512) -> str:
    """Sanitize a path for JSON/text output without collapsing consecutive spaces (R7-B3)."""
    if not isinstance(raw, str):
        return ""
    cleaned = _forge_scrub_surrogates(raw)
    cleaned = _PATH_ANSI_ESCAPE_RE.sub("", cleaned)
    cleaned = _UNSAFE_PATH_CONTROL_RE.sub("", cleaned)
    if len(cleaned) <= bound:
        return cleaned
    suffix = " [truncated]"
    if bound <= len(suffix):
        return cleaned[:bound]
    return cleaned[: bound - len(suffix)] + suffix


def _forge_display_text(raw: object, *, bound: int = 240) -> str:
    """One sanitized, bounded display line of unparseable record text."""
    if not isinstance(raw, str):
        return ""
    cleaned = sanitize_directive_text(raw, bound=bound)
    # A JSON payload can carry a lone surrogate (U+D800..U+DFFF); stripping
    # controls does not remove it, and printing it raises. Replace, never crash.
    cleaned = _forge_scrub_surrogates(cleaned)
    collapsed = " ".join(cleaned.split())
    # The bound is the TOTAL: sanitize_directive_text may add a marker line,
    # which must not push the display field past its nominal bound.
    if len(collapsed) <= bound:
        return collapsed
    suffix = " [truncated]"
    if bound <= len(suffix):
        return collapsed[:bound]
    return collapsed[: bound - len(suffix)] + suffix


def _forge_clean_repository(raw: object) -> dict[str, str] | None:
    """Whitelist the four identity fields; every value is untrusted text."""
    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, str] = {}
    for key in ("forge", "host", "owner", "name"):
        value = raw.get(key)
        if isinstance(value, str):
            rendered = _forge_display_text(value, bound=120)
            if rendered:
                cleaned[key] = rendered
    return cleaned or None


def _forge_clean_service(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, object] = {}
    if isinstance(raw.get("mounted"), bool):
        cleaned["mounted"] = raw["mounted"]
    if isinstance(raw.get("pluginVersion"), str):
        rendered = _forge_display_text(raw["pluginVersion"], bound=80)
        if rendered:
            cleaned["pluginVersion"] = rendered
    return cleaned or None


def _forge_clean_session(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, str] = {}
    for key, bound in (("id", 200), ("cwd", 400)):
        value = raw.get(key)
        if isinstance(value, str):
            rendered = _forge_display_text(value, bound=bound)
            if rendered:
                cleaned[key] = rendered
    return cleaned or None


def _forge_attribution(session: Mapping[str, str] | None) -> str:
    if not session:
        return ""
    id_text = session.get("id")
    cwd_text = session.get("cwd")
    if id_text and cwd_text:
        return f"; session {id_text} @ {cwd_text}"
    if id_text:
        return f"; session {id_text}"
    if cwd_text:
        return f"; cwd {cwd_text}"
    return ""


def _forge_readiness(path: Path) -> dict[str, Any]:
    """Read the bridge's forge readiness record; never green on doubt.

    The record is untrusted text and reported evidence, not authority. Every
    record-derived string is sanitized and bounded before it reaches a display
    sink; an absent record is its own 'not reported' state (never green); a
    record with foreign markers, a corrupt shape, a mounted-less provider
    state, a future checkedAt or stale age can never render ready. Consumer-side
    states stay distinct from provider states, so "no forge bundle in this
    profile" never reads as "GitHub is down".
    """
    payload: dict[str, Any] = {
        "status": "not-reported",
        "record_status": None,
        "display": "not reported (no bridge record)",
        "reason": None,
        "checkedAt": None,
        "ageSeconds": None,
        "stale": False,
        "service": None,
        "repository": None,
        "session": None,
        "message": None,
        "detail": None,
    }
    def unreadable(reason: str) -> dict[str, Any]:
        payload.update(
            {
                "status": "unknown",
                "display": "unknown (record unreadable)",
                "reason": _forge_display_text(reason),
                "stale": False,
            }
        )
        return payload

    # Open the record ONCE, non-blocking, and type-check the HANDLE - never the
    # path. An is_file() gate races an agent-writable path being swapped for a
    # FIFO between the gate and the open; opening a FIFO for read would block
    # the doctor forever. O_NONBLOCK makes a FIFO open return immediately, and
    # fstat on the descriptor is the authoritative type decision.
    try:
        opened = read_regular_file(path, max_bytes=FORGE_RECORD_MAX_BYTES)
    except RecordReadError as exc:
        return unreadable(str(exc))
    if opened is None:
        return payload
    raw, _ = opened
    if len(raw) > FORGE_RECORD_MAX_BYTES:
        return unreadable("record exceeds the 64 KiB read cap")
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except RecursionError:
        # A deeply nested (but valid) record can hit the C parser's recursion
        # limit on 3.12; that is malformed evidence, never a doctor crash.
        return unreadable("record nesting exceeds the parser depth")
    except (OSError, ValueError) as exc:
        return unreadable(f"record unreadable: {exc}")
    if not isinstance(loaded, dict):
        return unreadable("record is not a JSON object")
    # S2: a syntactically valid foreign record is not a forge readiness record.
    schema_version = loaded.get("schemaVersion")
    if (
        loaded.get("kind") != FORGE_RECORD_MARKERS[0]
        or not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != FORGE_RECORD_MARKERS[1]
        or loaded.get("source") != FORGE_RECORD_MARKERS[2]
    ):
        return unreadable("record markers are not forge-readiness/schemaVersion 1/dsh-bridge")

    record_status = loaded.get("status")
    service = _forge_clean_service(loaded.get("service"))
    repository = _forge_clean_repository(loaded.get("repository"))
    session = _forge_clean_session(loaded.get("session"))
    message_text = _forge_display_text(loaded.get("message"))
    detail = _forge_display_text(loaded.get("detail")) or None
    host = repository.get("host") if repository else None
    owner = repository.get("owner") if repository else None
    name = repository.get("name") if repository else None
    has_repository = all(isinstance(value, str) and value for value in (host, owner, name))
    attribution = _forge_attribution(session)

    checked_at = loaded.get("checkedAt")
    try:
        moment = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        # Normalization belongs inside the guard: astimezone() on a year-1 local
        # time can overflow when converted to UTC (New-1).
        normalized_checked = moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        now = datetime.now(timezone.utc)
        if (moment - now).total_seconds() > FORGE_FUTURE_SKEW_SECONDS:
            return unreadable("record checkedAt is in the future")
        age_seconds: int = max(0, int((now - moment).total_seconds()))
    except (OverflowError, TypeError, ValueError):
        return unreadable("record has no valid checkedAt")
    stale = age_seconds > FORGE_READINESS_FRESH_SECONDS

    if not isinstance(record_status, str) or record_status not in FORGE_READINESS_STATES:
        # Never echo the untrusted value: it would reach the warning line.
        return unreadable("record status is not a recognized readiness state")

    payload.update(
        {
            "record_status": record_status,
            "checkedAt": normalized_checked,
            "ageSeconds": age_seconds,
            "stale": stale,
            "service": service,
            "repository": repository,
            "session": session,
            "message": message_text or None,
            "detail": detail,
        }
    )

    # Lead ruling: staleness applies to EVERY record state except absent. An
    # old not-applicable or unknown record is not current evidence.
    if stale:
        payload.update(
            {
                "status": "stale",
                "display": (
                    f"stale (checked {_forge_age_text(age_seconds)}); "
                    f"last state {record_status}{attribution}"
                ),
                "reason": f"record older than {FORGE_READINESS_FRESH_SECONDS // 3600}h",
            }
        )
        return payload

    if record_status == "ready":
        if not (
            isinstance(service, dict)
            and service.get("mounted") is True
            and has_repository
        ):
            return unreadable("ready record without a mounted service and repository")
        payload.update(
            {
                "status": "ready",
                "display": (
                    f"ready ({host}/{owner}/{name}, checked "
                    f"{_forge_age_text(age_seconds)}){attribution}"
                ),
            }
        )
        return payload

    if record_status in ("unauthenticated", "unavailable"):
        if not (isinstance(service, dict) and service.get("mounted") is True):
            return unreadable(f"{record_status} record without a mounted service")
        where = (
            f" ({host}/{owner}/{name}, checked {_forge_age_text(age_seconds)})"
            if has_repository
            else f" (checked {_forge_age_text(age_seconds)})"
        )
        suffix = f": {message_text}" if message_text else ""
        payload.update(
            {
                "status": record_status,
                "display": record_status + where + suffix + attribution,
                "reason": (
                    f"the host's forge service reported {record_status}" + suffix
                ),
            }
        )
        return payload

    if record_status == "not-applicable":
        reason = detail or "no reason recorded"
        payload.update(
            {
                "status": "not-applicable",
                "display": f"not applicable ({reason}){attribution}",
                "reason": reason,
            }
        )
        return payload

    reason_text = message_text or detail or "no reason recorded"
    payload.update(
        {
            "status": "unknown",
            "display": f"unknown ({reason_text}){attribution}",
            "reason": reason_text,
        }
    )
    return payload


def _has_dot_segments(raw_text: str) -> bool:
    """Return True if ``raw_text`` contains ``.`` or ``..`` path segments."""
    return any(seg in (".", "..") for seg in re.split(r"[/\\]", raw_text)) or any(
        part in (".", "..") for part in Path(raw_text).parts
    )


def _expand_cli_tilde_path(
    raw: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[Path | None, str | None]:
    """Expand ``~`` strictly on ``raw`` via SSOT ``paths.expand_tilde_path_strict`` (R51-B-S1/R52-S1/R52-C-S1).

    Returns ``(expanded_path, error_suffix)``. Honors explicit ``env["HOME"]``,
    rejects empty/whitespace/relative/leading-space ``HOME`` before ``Path.home()``,
    and keeps ``~//<abs>`` contained inside ``$HOME``.
    """
    try:
        expanded = expand_tilde_path_strict(raw, env=env)
    except ValueError:
        return (
            None,
            f"has unexpandable home prefix: {_forge_display_text(raw)}",
        )
    except (OSError, RuntimeError) as exc:
        return (
            None,
            f"cannot expand home directory: {_forge_display_text(str(exc))}",
        )
    return expanded, None


def _resolve_validated_env_plugin_root(
    *,
    harness_root: Path | None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path | None, str | None, bool]:
    """Validate ``PACT_PLUGIN_ROOT`` before resolving the plugin tree (R51-A-S1/R52-S3).

    Returns ``(plugin_root, error_message, plugin_env_invalid)``. Rejects NUL/control/bidi
    characters and unexpandable tilde prefixes on ``PACT_PLUGIN_ROOT`` BEFORE invoking
    ``resolve_plugin_root()`` or ``plugin_dir()``, and guards all filesystem probes so
    malformed env overrides never leak unhandled tracebacks or fall back to CWD/root.
    """
    environ = os.environ if env is None else env
    raw_plugin_raw = environ.get("PACT_PLUGIN_ROOT") or ""
    if raw_plugin_raw and _has_unsafe_path_controls(raw_plugin_raw):
        return (
            None,
            "plugin root invalid: PACT_PLUGIN_ROOT must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(raw_plugin_raw)}",
            True,
        )
    raw_plugin_env = raw_plugin_raw.strip()
    if raw_plugin_raw.startswith("~") or raw_plugin_env.startswith("~"):
        plugin_tilde_target = (
            raw_plugin_raw if raw_plugin_raw.startswith("~") else raw_plugin_env
        )
        expanded_plugin, plugin_tilde_err = _expand_cli_tilde_path(
            plugin_tilde_target, env=environ
        )
        if (
            plugin_tilde_err is None
            and raw_plugin_raw != raw_plugin_env
            and raw_plugin_env.startswith("~")
        ):
            expanded_plugin, plugin_tilde_err = _expand_cli_tilde_path(
                raw_plugin_env, env=environ
            )
        if plugin_tilde_err is not None or expanded_plugin is None:
            return (
                None,
                "plugin root invalid: PACT_PLUGIN_ROOT "
                f"{plugin_tilde_err or 'cannot expand home directory'}",
                True,
            )
        if _has_unsafe_path_controls(str(expanded_plugin)):
            return (
                None,
                "plugin root invalid: PACT_PLUGIN_ROOT expands to unsafe control characters: "
                f"{_forge_display_text(str(expanded_plugin))}",
                True,
            )
        try:
            return plugin_dir(expanded_plugin), None, False
        except (OSError, RuntimeError, ValueError) as exc:
            return (
                None,
                f"plugin root invalid: PACT_PLUGIN_ROOT {_forge_display_text(str(exc))}",
                True,
            )

    try:
        resolved = resolve_plugin_root(
            env=None if env is None else environ,
            harness_root=harness_root,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        if raw_plugin_env:
            expanded_plugin_env, plugin_tilde_err = _expand_cli_tilde_path(
                raw_plugin_env, env=environ
            )
            if plugin_tilde_err is not None or expanded_plugin_env is None:
                return (
                    None,
                    "plugin root invalid: PACT_PLUGIN_ROOT "
                    f"{plugin_tilde_err or _forge_display_text(str(exc))}",
                    True,
                )
            if _has_unsafe_path_controls(str(expanded_plugin_env)):
                return (
                    None,
                    "plugin root invalid: PACT_PLUGIN_ROOT expands to unsafe control characters: "
                    f"{_forge_display_text(str(expanded_plugin_env))}",
                    True,
                )
            try:
                return plugin_dir(expanded_plugin_env), None, False
            except (OSError, RuntimeError, ValueError) as dir_exc:
                return (
                    None,
                    f"plugin root invalid: PACT_PLUGIN_ROOT {_forge_display_text(str(dir_exc))}",
                    True,
                )
        if harness_root is not None:
            try:
                vendor_dir = harness_root / "vendor" / "pact-plugin"
                if vendor_dir.is_dir():
                    return plugin_dir(vendor_dir), None, False
            except (OSError, RuntimeError, ValueError):
                return None, None, False
        return None, None, False
    return resolved, None, False


def _validate_pact_home_env(
    env: Mapping[str, str] | None = None,
) -> tuple[StateRoot | None, str | None, str]:
    """Validate raw ``PACT_HOME`` env (controls, ``.``/``..``, ``~user``, absolute, leaf symlink) (R22-S2/R41-C-S2).

    Returns ``(StateRoot_or_None, error_detail_or_None, raw_or_expanded_display)``.
    Returns ``(None, None, "")`` when ``PACT_HOME`` is unset or whitespace-only.
    """
    environ = os.environ if env is None else env
    raw_pact_home = environ.get("PACT_HOME") or ""
    if not raw_pact_home:
        return None, None, ""
    if _has_unsafe_path_controls(raw_pact_home):
        return (
            None,
            "PACT_HOME must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(raw_pact_home)}",
            raw_pact_home,
        )
    stripped_ph = raw_pact_home.strip()
    if not stripped_ph:
        return None, None, ""
    if raw_pact_home != stripped_ph:
        raw_expanded, raw_err = _expand_cli_tilde_path(raw_pact_home, env=environ)
        if raw_err is None and stripped_ph.startswith("~"):
            _, raw_err = _expand_cli_tilde_path(stripped_ph, env=environ)
        if raw_err is not None or raw_expanded is None:
            return (
                None,
                f"PACT_HOME {raw_err or 'cannot expand home directory'}",
                raw_pact_home,
            )
        try:
            raw_is_symlink = raw_expanded.is_symlink()
        except (OSError, RuntimeError, ValueError) as exc:
            return (
                None,
                f"PACT_HOME cannot be inspected: {_forge_display_text(str(exc))}",
                raw_pact_home,
            )
        if raw_is_symlink:
            return (
                None,
                f"PACT_HOME must not be a symlink: {_forge_display_text(raw_pact_home)}",
                raw_pact_home,
            )
    if _has_dot_segments(stripped_ph):
        return (
            None,
            "PACT_HOME must not contain '.' or '..' segments: "
            f"{_forge_display_text(stripped_ph)}",
            stripped_ph,
        )
    expanded_ph, ph_expand_err = _expand_cli_tilde_path(stripped_ph, env=environ)
    if ph_expand_err is not None or expanded_ph is None:
        return (
            None,
            f"PACT_HOME {ph_expand_err or 'cannot expand home directory'}",
            stripped_ph,
        )
    expanded_text = str(expanded_ph)
    if _has_unsafe_path_controls(expanded_text):
        return (
            None,
            "expanded PACT_HOME must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(expanded_text)}",
            expanded_text,
        )
    if _has_dot_segments(expanded_text):
        return (
            None,
            "expanded PACT_HOME must not contain '.' or '..' segments: "
            f"{_forge_display_text(expanded_text)}",
            expanded_text,
        )
    if not expanded_ph.is_absolute():
        return (
            None,
            f"PACT_HOME must be an absolute path: {_forge_display_text(stripped_ph)}",
            stripped_ph,
        )
    try:
        expanded_st: os.stat_result | None = os.lstat(expanded_ph)
    except FileNotFoundError:
        expanded_st = None
    except OSError as exc:
        return (
            None,
            f"PACT_HOME cannot be inspected: {_forge_display_text(str(exc))}",
            expanded_text,
        )
    if expanded_st is not None:
        if stat.S_ISLNK(expanded_st.st_mode):
            return (
                None,
                f"PACT_HOME must not be a symlink: {_forge_display_text(expanded_text)}",
                expanded_text,
            )
        if not stat.S_ISDIR(expanded_st.st_mode):
            return (
                None,
                f"PACT_HOME exists and is not a directory: {_forge_display_text(expanded_text)}",
                expanded_text,
            )
    return StateRoot(path=expanded_ph, source="PACT_HOME"), None, expanded_text


def _peek_antigravity_pinned_state_root(
    *,
    env: Mapping[str, str] | None = None,
    antigravity_home: Path | None = None,
) -> Path | None:
    """Best-effort nofollow lookup of a valid pinned ``stateRoot`` in ``pact-config.json`` (R45-C-B2/R45-C-S1).

    Checks ``antigravity_home`` / ``ANTIGRAVITY_CONFIG_DIR`` first without
    requiring ``Path.home()`` when an explicit override is set, and returns a
    validated absolute, non-symlink, non-file ``Path`` (treating ``ENOENT`` as
    valid). Any missing/invalid home, symlinked directory, or malformed config
    returns ``None`` so callers fall back cleanly and surface exact diagnostics.
    """
    from .adapters.antigravity_bridge import _optional_path
    from .install.antigravity import (
        PLUGIN_NAME,
        AntigravityInstallError,
        _normalize_config_path,
        resolve_antigravity_home,
    )

    environ = os.environ if env is None else env
    if antigravity_home is not None:
        agy_home = Path(antigravity_home)
    else:
        raw_env_agy = environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
        if raw_env_agy and raw_env_agy != raw_env_agy.strip():
            raw_agy_stripped = raw_env_agy.strip()
            raw_agy_expanded, raw_agy_err = _expand_cli_tilde_path(
                raw_env_agy, env=environ
            )
            if raw_agy_err is None and raw_agy_stripped.startswith("~"):
                _, raw_agy_err = _expand_cli_tilde_path(raw_agy_stripped, env=environ)
            if raw_agy_err is not None or raw_agy_expanded is None:
                return None
            try:
                if raw_agy_expanded.is_symlink():
                    return None
            except (OSError, RuntimeError, ValueError):
                return None
        try:
            agy_home = resolve_antigravity_home(env=environ)
        except (AntigravityInstallError, OSError, RuntimeError, ValueError):
            return None

    plugins_dir = agy_home / "plugins"
    plugin_dir = plugins_dir / PLUGIN_NAME
    if "\x00" in str(agy_home) or "\x00" in str(plugins_dir) or "\x00" in str(plugin_dir):
        return None
    try:
        if agy_home.is_symlink() or plugins_dir.is_symlink() or plugin_dir.is_symlink():
            return None
    except OSError:
        return None

    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        home_fd = os.open(str(agy_home), dir_flags)
    except (OSError, ValueError):
        return None
    try:
        try:
            plugins_fd = os.open("plugins", dir_flags, dir_fd=home_fd)
        except (OSError, ValueError):
            return None
    finally:
        try:
            os.close(home_fd)
        except OSError:
            pass
    try:
        try:
            dir_fd = os.open(PLUGIN_NAME, dir_flags, dir_fd=plugins_fd)
        except (OSError, ValueError):
            return None
    finally:
        try:
            os.close(plugins_fd)
        except OSError:
            pass
    try:
        cfg_doc, cfg_err, cfg_exists = _read_plugin_json_nofollow(
            dir_fd, "pact-config.json"
        )
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass

    if not cfg_exists or cfg_err is not None or not isinstance(cfg_doc, dict):
        return None
    raw_cfg_state = (
        cfg_doc["stateRoot"]
        if "stateRoot" in cfg_doc
        else cfg_doc.get("state_root")
    )
    if not isinstance(raw_cfg_state, str) or not raw_cfg_state.strip():
        return None
    try:
        opt_state = _optional_path(
            raw_cfg_state,
            "stateRoot",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=environ,
        )
        if opt_state is None:
            return None
        normalized = _normalize_config_path(raw_cfg_state, "stateRoot", env=environ)
    except (AntigravityInstallError, OSError, RuntimeError, ValueError):
        return None
    try:
        st = os.lstat(normalized)
    except FileNotFoundError:
        return normalized
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode):
        return None
    return normalized


def _resolve_validated_state_root(
    adapter: str,
    env: Mapping[str, str] | None = None,
) -> tuple[StateRoot | None, str | None, str, str]:
    """Resolve and validate the default/env state root for ``adapter`` (R22-S2/R41-C-S2).

    Returns ``(StateRoot_or_None, error_detail_or_None, display_path, source_label)``.
    """
    environ = os.environ if env is None else env
    env_state, env_err, env_display = _validate_pact_home_env(environ)
    if env_err is not None:
        return None, env_err, env_display, "PACT_HOME"
    if env_state is not None:
        return env_state, None, env_display, "PACT_HOME"

    raw_home = environ.get("HOME") if "HOME" in environ else os.environ.get("HOME")
    if raw_home is not None:
        if _has_unsafe_path_controls(raw_home):
            return (
                None,
                "HOME must not contain NUL or control/bidi characters: "
                f"{_forge_display_text(raw_home)}",
                raw_home,
                "default",
            )
        if not raw_home.strip():
            return (
                None,
                "HOME must be a non-empty absolute path",
                raw_home,
                "default",
            )
        if _has_dot_segments(raw_home):
            return (
                None,
                "HOME must not contain '.' or '..' segments: "
                f"{_forge_display_text(raw_home)}",
                raw_home,
                "default",
            )
        if not Path(raw_home).is_absolute():
            return (
                None,
                "HOME must be an absolute path: "
                f"{_forge_display_text(raw_home)}",
                raw_home,
                "default",
            )

    try:
        validated_home = resolve_safe_home(env=environ)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve state root: {_forge_display_text(str(exc))}",
            raw_home or "",
            "default",
        )
    validated_home_text = str(validated_home)
    if _has_unsafe_path_controls(validated_home_text):
        return (
            None,
            "HOME must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(validated_home_text)}",
            validated_home_text,
            "default",
        )
    if _has_dot_segments(validated_home_text):
        return (
            None,
            "HOME must not contain '.' or '..' segments: "
            f"{_forge_display_text(validated_home_text)}",
            validated_home_text,
            "default",
        )

    try:
        resolved = resolve_state_root(
            adapter=adapter, env=environ, home=validated_home
        )
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve state root: {_forge_display_text(str(exc))}",
            "",
            "default",
        )
    resolved_text = str(resolved.path)
    if _has_unsafe_path_controls(resolved_text):
        return (
            None,
            "resolved state root must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(resolved_text)}",
            resolved_text,
            resolved.source,
        )
    if _has_dot_segments(resolved_text):
        return (
            None,
            "resolved state root must not contain '.' or '..' segments: "
            f"{_forge_display_text(resolved_text)}",
            resolved_text,
            resolved.source,
        )
    if not resolved.path.is_absolute():
        return (
            None,
            "resolved state root must be an absolute path: "
            f"{_forge_display_text(resolved_text)}",
            resolved_text,
            resolved.source,
        )
    try:
        resolved_st: os.stat_result | None = os.lstat(resolved.path)
    except FileNotFoundError:
        resolved_st = None
    except OSError as exc:
        return (
            None,
            f"resolved state root cannot be inspected: {_forge_display_text(str(exc))}",
            resolved_text,
            resolved.source,
        )
    if resolved_st is not None:
        if stat.S_ISLNK(resolved_st.st_mode):
            return (
                None,
                f"resolved state root must not be a symlink: {_forge_display_text(resolved_text)}",
                resolved_text,
                resolved.source,
            )
        if not stat.S_ISDIR(resolved_st.st_mode):
            return (
                None,
                f"resolved state root exists and is not a directory: {_forge_display_text(resolved_text)}",
                resolved_text,
                resolved.source,
            )
    return resolved, None, resolved_text, resolved.source


def _cmd_doctor(args: argparse.Namespace) -> int:
    # G-17: normalise before the implemented check, so `--adapter generic` and
    # `--adapter mcp` report the same platform rather than one claiming the
    # adapter is missing while the other reports its real tier.
    adapter = normalize_adapter_id(args.adapter or detect_adapter())
    declared = capabilities_for(adapter)
    tier = declared.tier
    implemented = adapter in available_adapters()
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if not implemented:
        notes.append(
            f"adapter {adapter!r} is not implemented in this build; "
            f"available: {', '.join(available_adapters())}"
        )

    root = find_harness_root()
    pin_payload: dict[str, Any] | None = None
    vendor_payload: dict[str, Any] | None = None
    plugin, plugin_env_err, _plugin_env_invalid = _resolve_validated_env_plugin_root(
        harness_root=root
    )
    if plugin_env_err is not None:
        errors.append(plugin_env_err)
    from .dev import git_dirty

    try:
        source = plugin_source()
    except (OSError, RuntimeError, ValueError):
        source = "env" if (os.environ.get("PACT_PLUGIN_ROOT") or "").strip() else "vendored"
    if root is None:
        errors.append("harness root not found (no harness/pact-pin.json above this package)")
    else:
        try:
            pin = load_pin(root)
            pin_payload = pin.to_dict()
            vendor = inspect_vendor(root, pin)
            vendor_payload = vendor.to_dict()
            if not vendor.exists:
                errors.append(f"vendored PACT tree missing: {vendor.path}")
            for problem in vendor.problems:
                if "uncommitted changes" in problem:
                    warnings.append(problem)
                else:
                    errors.append(problem)
        except VendorError as exc:
            errors.append(str(exc))

    python = resolve_python()
    if python.runtime is None:
        considered = ", ".join(
            f"{py_source}={result}" for py_source, _, result in python.considered
        )
        errors.append(f"no Python >= 3.12 found (considered: {considered or 'none'})")
    elif not python.runtime.certified:
        warnings.append(
            f"Python {python.runtime.version_text} is above the certified 3.12; upstream CI does not cover it"
        )

    raw_cli_state_root = getattr(args, "state_root", None)
    cli_state_root: Path | None = None
    invalid_state_root_err: str | None = None
    invalid_state_root_display = ""
    invalid_state_root_source = "--state-root"
    if raw_cli_state_root is not None:
        raw_sr_text = str(raw_cli_state_root)
        invalid_state_root_display = raw_sr_text
        stripped_sr = raw_sr_text.strip()
        if _has_unsafe_path_controls(raw_sr_text):
            invalid_state_root_err = (
                "invalid_state_root: --state-root must not contain NUL or control/bidi "
                f"characters: {_forge_display_text(raw_sr_text)}"
            )
        elif not stripped_sr:
            invalid_state_root_err = (
                "invalid_state_root: --state-root must be a non-empty path"
            )
        else:
            raw_sr_is_symlink = False
            if raw_sr_text != stripped_sr:
                raw_sr_expanded, raw_sr_err = _expand_cli_tilde_path(raw_sr_text)
                if raw_sr_err is None and stripped_sr.startswith("~"):
                    _, raw_sr_err = _expand_cli_tilde_path(stripped_sr)
                if raw_sr_err is not None or raw_sr_expanded is None:
                    invalid_state_root_err = (
                        "invalid_state_root: --state-root "
                        f"{raw_sr_err or 'cannot expand home directory'}"
                    )
                else:
                    try:
                        raw_sr_is_symlink = raw_sr_expanded.is_symlink()
                    except (OSError, RuntimeError, ValueError) as exc:
                        invalid_state_root_err = (
                            "invalid_state_root: --state-root cannot be inspected: "
                            f"{_forge_display_text(str(exc))}"
                        )
            if invalid_state_root_err is not None:
                pass
            elif raw_sr_is_symlink:
                invalid_state_root_err = (
                    "invalid_state_root: --state-root must not be a symlink: "
                    f"{_forge_display_text(raw_sr_text)}"
                )
            elif any(seg in (".", "..") for seg in re.split(r"[/\\]", stripped_sr)) or any(
                part in (".", "..") for part in Path(stripped_sr).parts
            ):
                invalid_state_root_err = (
                    "invalid_state_root: --state-root must not contain '.' or '..' "
                    f"segments: {_forge_display_text(stripped_sr)}"
                )
            else:
                expanded_sr, sr_expand_err = _expand_cli_tilde_path(stripped_sr)
                if sr_expand_err is not None or expanded_sr is None:
                    invalid_state_root_err = (
                        "invalid_state_root: --state-root "
                        f"{sr_expand_err or 'cannot expand home directory'}"
                    )
                else:
                    expanded_sr_text = str(expanded_sr)
                    if _has_unsafe_path_controls(expanded_sr_text):
                        invalid_state_root_err = (
                            "invalid_state_root: expanded --state-root must not contain NUL "
                            f"or control/bidi characters: {_forge_display_text(expanded_sr_text)}"
                        )
                    elif any(
                        seg in (".", "..") for seg in re.split(r"[/\\]", expanded_sr_text)
                    ) or any(part in (".", "..") for part in expanded_sr.parts):
                        invalid_state_root_err = (
                            "invalid_state_root: expanded --state-root must not contain '.' "
                            f"or '..' segments: {_forge_display_text(expanded_sr_text)}"
                        )
                    elif not expanded_sr.is_absolute():
                        invalid_state_root_err = (
                            "invalid_state_root: --state-root must be an absolute path: "
                            f"{_forge_display_text(stripped_sr)}"
                        )
                    else:
                        sr_st: os.stat_result | None = None
                        try:
                            sr_st = os.lstat(expanded_sr)
                        except FileNotFoundError:
                            sr_st = None
                        except OSError as exc:
                            invalid_state_root_err = (
                                "invalid_state_root: --state-root cannot be inspected: "
                                f"{_forge_display_text(str(exc))}"
                            )
                        if invalid_state_root_err is None:
                            if sr_st is not None and stat.S_ISLNK(sr_st.st_mode):
                                invalid_state_root_err = (
                                    "invalid_state_root: --state-root must not be a symlink: "
                                    f"{_forge_display_text(expanded_sr_text)}"
                                )
                            elif sr_st is not None and not stat.S_ISDIR(sr_st.st_mode):
                                invalid_state_root_err = (
                                    "invalid_state_root: --state-root exists and is not a directory: "
                                    f"{_forge_display_text(expanded_sr_text)}"
                                )
                            else:
                                cli_state_root = expanded_sr

    effective_state: StateRoot | None = None
    if invalid_state_root_err is None:
        if cli_state_root is not None:
            effective_state = StateRoot(path=cli_state_root, source="--state-root")
        elif adapter == "antigravity":
            pinned_state_root = _peek_antigravity_pinned_state_root(env=os.environ)
            if pinned_state_root is not None:
                effective_state = StateRoot(
                    path=pinned_state_root, source="pact-config.json"
                )
            else:
                resolved_sr, sr_err, sr_display, sr_source = _resolve_validated_state_root(
                    adapter
                )
                if sr_err is not None or resolved_sr is None:
                    invalid_state_root_display = sr_display
                    invalid_state_root_source = sr_source
                    invalid_state_root_err = (
                        f"invalid_state_root: {sr_err or 'cannot resolve state root'}"
                    )
                else:
                    effective_state = resolved_sr
        else:
            try:
                effective_state = resolve_state_root(adapter=adapter)
            except (OSError, RuntimeError, ValueError) as exc:
                invalid_state_root_display = ""
                invalid_state_root_source = "default"
                invalid_state_root_err = (
                    f"invalid_state_root: cannot resolve state root: {_forge_display_text(str(exc))}"
                )

    if invalid_state_root_err is not None or effective_state is None:
        early_errors = [*errors, invalid_state_root_err or "invalid_state_root: unavailable"]
        if args.json:
            early_payload: dict[str, Any] = {
                "harness": __version__,
                "contract": CONTRACT_VERSION,
                "adapter": adapter,
                "adapter_implemented": implemented,
                "available_adapters": list(available_adapters()),
                "tier": tier.value,
                "state_root": {
                    "path": _sanitize_path_display(invalid_state_root_display, bound=512),
                    "source": invalid_state_root_source,
                },
                "errors": early_errors,
                "warnings": warnings,
                "notes": notes,
            }
            if adapter == "antigravity":
                early_payload["antigravity_plugin"] = None
            print(json.dumps(early_payload, indent=2, sort_keys=True))
        else:
            print(f"pact: {early_errors[-1]}", file=sys.stderr)
        return EXIT_PROBLEM

    effective_state_root = effective_state.path
    kimi_code_payload: dict[str, Any] | None = None
    if adapter == "kimi-code":
        from .install.kimi_code import doctor_kimi_code

        kimi_code_payload = doctor_kimi_code(
            kimi_home=resolve_kimi_code_home(),
            state_root=effective_state_root,
            env=os.environ,
        )
        errors.extend(kimi_code_payload["errors"])
        warnings.extend(kimi_code_payload["warnings"])
        notes.extend(kimi_code_payload["notes"])

    # R5-S3: resolve Antigravity plugin config (stateRoot, pluginRoot, warmSocket)
    # BEFORE HookRegistry, modules, applicability, event_coverage, and matrix_registry
    # so pact-config.json pluginRoot is honored uniformly with zero split-tree drift.
    antigravity_plugin_payload: dict[str, Any] | None = None
    effective_plugin_root = plugin
    configured_warm_socket: Path | None = None
    if adapter == "antigravity":
        antigravity_plugin_payload, ag_paths = _doctor_antigravity_plugin_with_paths(
            effective_state_root,
            env=os.environ,
            explicit_state_root=cli_state_root is not None,
        )
        if (
            cli_state_root is None
            and ag_paths.config_state_root is not None
            and ag_paths.effective_state_root == ag_paths.config_state_root
        ):
            effective_state = StateRoot(
                path=ag_paths.effective_state_root, source="pact-config.json"
            )
        elif ag_paths.effective_state_root != effective_state.path:
            effective_state = StateRoot(
                path=ag_paths.effective_state_root, source=effective_state.source
            )
        effective_state_root = effective_state.path
        if (
            ag_paths.config_plugin_root is not None
            and (ag_paths.config_plugin_root / "hooks" / "hooks.json").is_file()
        ):
            effective_plugin_root = ag_paths.config_plugin_root
            try:
                changed_plugin = (
                    plugin is None or effective_plugin_root.resolve() != plugin.resolve()
                )
            except (OSError, RuntimeError, ValueError):
                changed_plugin = plugin is None or effective_plugin_root != plugin
            if changed_plugin:
                source = "pact-config.json"
        if ag_paths.config_warm_socket is not None:
            configured_warm_socket = ag_paths.config_warm_socket
            antigravity_plugin_payload["warm_socket"] = _sanitize_path_display(
                str(configured_warm_socket), bound=512
            )
        else:
            antigravity_plugin_payload["warm_socket"] = _sanitize_path_display(
                str(
                    _resolve_antigravity_default_socket(
                        effective_state_root, effective_plugin_root
                    )
                ),
                bound=512,
            )
        errors.extend(antigravity_plugin_payload["errors"])
        warnings.extend(antigravity_plugin_payload["warnings"])
        notes.extend(antigravity_plugin_payload["notes"])

    plugin_dirty = git_dirty(effective_plugin_root) if effective_plugin_root is not None else None
    if source == "dev-link":
        notes.append("plugin root is a development link; remove it with: pact dev unlink")
    if plugin_dirty:
        warnings.append("the tree in use has uncommitted changes (development link or PACT_PLUGIN_ROOT)")
    registry: HookRegistry | None = None
    registry_payload: dict[str, Any] | None = None
    if effective_plugin_root is None:
        errors.append("plugin root unresolved: no PACT_PLUGIN_ROOT and no vendored tree")
    else:
        try:
            registry = HookRegistry.from_plugin_root(effective_plugin_root)
            registry_payload = {
                "registrations": len(registry),
                "events": len(registry.events),
                "modules": len(registry.modules()),
            }
        except RegistryError as exc:
            errors.append(str(exc))

    # ALERT fix: a warm worker that outlived its plugin tree still caches the
    # old imports and registry, so report live workers whose identity differs
    # from the current tree. Doctor sees records under its own resolved state
    # root only, and the digest covers hooks/** only; both limits are stated in
    # the payload so a reader is not misled by the check's coverage.
    worker_identity_payload: dict[str, Any] | None = None
    if adapter in {"dsh", "antigravity"} and effective_plugin_root is not None:
        from .runtime.worker_identity import (
            TreeUnstableError,
            stale_worker_findings,
            worker_identity_limit,
        )

        worker_identity_payload = {
            "findings": [],
            "unreadable": None,
            "limit": worker_identity_limit(),
        }
        try:
            worker_findings = [
                _forge_display_text(item, bound=512)
                for item in stale_worker_findings(
                    effective_state_root, effective_plugin_root
                )
            ]
            if configured_warm_socket is not None:
                extra_findings = _explicit_warm_socket_stale_findings(
                    configured_warm_socket,
                    effective_plugin_root,
                    effective_state_root,
                )
                for item in extra_findings:
                    if item not in worker_findings:
                        worker_findings.append(item)
        except (OSError, RuntimeError, ValueError, TreeUnstableError) as exc:
            # An unreadable tree is a finding, never a crash: the identity is
            # exactly what cannot be trusted, and the doctor must say so.
            safe_exc = _forge_display_text(str(exc), bound=240)
            worker_identity_payload["unreadable"] = safe_exc
            warnings.append(f"worker_identity_unreadable: {safe_exc}")
        else:
            worker_identity_payload["findings"] = worker_findings
            warnings.extend(worker_findings)

    # G-61: the journal lifecycle block is PACT-generic state (every adapter).
    # Findings aggregate into exactly ONE warning entry by default; the strict
    # flag promotes findings and unreadable journals to errors (exit 1).
    journal_payload = _journal_report(effective_state_root)
    journal_entry = _journal_summary_entry(journal_payload)
    if journal_entry is not None:
        journal_findings = (
            bool(journal_payload["findings_total"])
            or bool(journal_payload["unreadable"])
            or journal_payload.get("scanned") is False
        )
        if bool(getattr(args, "strict_journal", False)) and journal_findings:
            errors.append(journal_entry)
        else:
            warnings.append(journal_entry)

    # G-49: the doctor reports whether the task mirror is a real directory tree;
    # a symlinked tasks/team component is an error, not a warning, because the
    # bridge will refuse every read and write through it.
    mirror_payload: dict[str, Any] | None = None
    if adapter == "dsh":
        mirror_payload = _task_mirror_report(effective_state.path)
        errors.extend(mirror_payload["errors"])

    modules_payload: list[dict[str, object]] | None = None
    if effective_plugin_root is not None:
        try:
            modules: dict[str, dict[str, object]] = {}
            for registration in HookRegistry.from_plugin_root(effective_plugin_root).registrations:
                entry = modules.setdefault(
                    registration.hook,
                    {"hook": registration.hook, "registrations": 0, "events": [], "async": False},
                )
                entry["registrations"] = int(entry["registrations"]) + 1
                entry["async"] = bool(entry["async"]) or registration.async_
                events = entry["events"]
                if isinstance(events, list) and registration.event not in events:
                    events.append(registration.event)
            modules_payload = [modules[name] for name in sorted(modules)]
        except RegistryError:
            modules_payload = None

    applicability_payload: list[dict[str, object]] | None = None
    if effective_plugin_root is not None and implemented:
        try:
            from .capabilities import applicability_for

            applicability_payload = [
                row.to_dict() for row in applicability_for(effective_plugin_root, declared)
            ]
        except PactHarnessError:
            applicability_payload = None

    adapter_definition = get_adapter(adapter) if implemented else None
    tool_catalog_declaration = getattr(adapter_definition, "tool_catalog", None)
    claim_declaration = getattr(adapter_definition, "claim_matrix", None)
    conformance_enabled = implemented and adapter in {"dsh", "kimi-code", "antigravity"}

    event_coverage_payload: dict[str, object] | None = None
    if adapter in {"dsh", "kimi-code", "antigravity"} and effective_plugin_root is not None:
        from .conformance.coverage import (
            CoverageError,
            bridge_inventory_paths,
            evaluate_coverage,
            read_antigravity_inventory,
            read_bridge_inventory,
            read_kimi_bridge_inventory,
            summarize,
        )

        if adapter in {"dsh", "kimi-code"}:
            if root is not None:
                try:
                    if adapter == "dsh":
                        events_js, tools_js = bridge_inventory_paths(root)
                        inventory = read_bridge_inventory(events_js, tools_js)
                    else:
                        inventory = read_kimi_bridge_inventory(root)
                    report = evaluate_coverage(effective_plugin_root, adapter, inventory)
                except (CoverageError, PactHarnessError) as exc:
                    if adapter == "dsh":
                        # An installed wheel need not ship adapters/dsh, and node may be
                        # absent: the evidence is unreadable, not the platform broken. One
                        # warning keeps the doctor usable while saying the check did not run.
                        warnings.append(f"event coverage unavailable: {exc}")
                    else:
                        errors.append(f"event_coverage_load_failed: {exc}")
                else:
                    event_coverage_payload = summarize(report)
                    for declaration in report.unsupported:
                        warnings.append(declaration.warning)
                    for tool_declaration in report.unsupported_tools:
                        warnings.append(tool_declaration.warning)
                    errors.extend(report.failures)
        else:
            try:
                report = evaluate_coverage(
                    effective_plugin_root, adapter, read_antigravity_inventory()
                )
            except (CoverageError, PactHarnessError) as exc:
                errors.append(f"event_coverage_load_failed: {exc}")
            else:
                event_coverage_payload = summarize(report)
                for declaration in report.unsupported:
                    warnings.append(declaration.warning)
                for tool_declaration in report.unsupported_tools:
                    warnings.append(tool_declaration.warning)
                errors.extend(report.failures)

    matrix_obj: Any = None
    matrix_error: str | None = None
    if conformance_enabled:
        from .conformance.gates import GateMatrixError, harness_matrix_path, load_matrix

        if root is None:
            matrix_error = "harness root not found; the matrix is not shipped in an installed wheel"
            warnings.append(f"gate matrix unavailable: {matrix_error}")
        else:
            try:
                matrix_path = (
                    harness_matrix_path(root)
                    if adapter == "dsh"
                    else harness_matrix_path(root, adapter)
                )
                matrix_obj = load_matrix(matrix_path)
            except GateMatrixError as exc:
                matrix_error = str(exc)
                errors.append(f"gate_matrix_load_failed: {exc}")

    activation_payload: dict[str, object] | None = None
    activation_error: str | None = None
    if adapter == "antigravity":
        activation_payload, activation_error, activation_errors = _read_antigravity_activation(
            effective_state_root
        )
        errors.extend(activation_errors)
    elif adapter == "dsh":
        activation_path = effective_state.path / "pact-harness" / "dsh-activation.json"
        if activation_path.is_file():
            try:
                loaded = json.loads(activation_path.read_text(encoding="utf-8"))
                activation_payload = loaded if isinstance(loaded, dict) else {"unreadable": True}
            except (OSError, ValueError) as exc:
                activation_error = f"cannot read {activation_path}: {exc}"
    elif adapter == "kimi-code" and isinstance(kimi_code_payload, dict):
        managed_gates = kimi_code_payload.get("gates")
        if isinstance(managed_gates, dict) and managed_gates.get("mode") in {"shadow", "enforce"}:
            activation_payload = {
                "mode": managed_gates["mode"],
                "activatedAt": "validated managed-plugin configuration",
            }

    profile_settings: Mapping[str, Any] | None = None
    if matrix_obj is not None and adapter == "dsh":
        from .install.dsh import resolve_dsh_home
        from .install.modes import find_profile_targets, read_profile_table

        try:
            profile_targets = find_profile_targets(resolve_dsh_home())
        except OSError:
            profile_targets = ()
        if len(profile_targets) == 1:
            profile_table = read_profile_table(profile_targets[0])
            if profile_table is not None:
                # N3: valid YAML of the wrong shape would be rejected by the
                # bridge at load; the doctor must say so instead of normalising
                # it into empty containers.
                for problem in profile_table.problems:
                    errors.append(f"profile_shape_invalid: {problem}")
                profile_settings = profile_table.settings()
        elif len(profile_targets) > 1:
            names = ", ".join(target.profile for target in profile_targets)
            warnings.append(
                f"gate_profile_ambiguous: multiple pact-harness profiles found ({names}); "
                "gate drift is not compared -- pass --profile to pact mode"
            )
    if adapter == "kimi-code" and isinstance(activation_payload, dict):
        profile_settings = {"mode": activation_payload.get("mode")}
    elif (
        adapter == "antigravity"
        and isinstance(antigravity_plugin_payload, dict)
        and isinstance(antigravity_plugin_payload.get("profile_settings"), Mapping)
    ):
        profile_settings = antigravity_plugin_payload["profile_settings"]

    gates_payload: dict[str, object] | None = None
    if matrix_obj is not None:
        from .conformance.gates import evaluate_matrix
        from .conformance.gates import summarize as summarize_gates

        emitted_kinds: list[str] | None = None
        emitted_hooks: dict[str, str] | None = None
        unsupported_manifest_events: list[str] | None = None
        unsupported_tool_names: list[str] | None = None
        if event_coverage_payload:
            emitted_value = event_coverage_payload.get("emitted")
            if isinstance(emitted_value, list):
                emitted_kinds = [
                    str(item.get("kind"))
                    for item in emitted_value
                    if isinstance(item, dict)
                ]
                emitted_hooks = {
                    str(item.get("kind")): str(item.get("dsh_hook") or item.get("host_hook") or "")
                    for item in emitted_value
                    if isinstance(item, dict) and item.get("kind")
                }
            unsupported_value = event_coverage_payload.get("unsupported")
            if isinstance(unsupported_value, list):
                unsupported_manifest_events = [
                    str(item.get("manifest"))
                    for item in unsupported_value
                    if isinstance(item, dict) and isinstance(item.get("manifest"), str)
                ]
            unsupported_tools_value = event_coverage_payload.get("unsupported_tools")
            if isinstance(unsupported_tools_value, list):
                unsupported_tool_names = [
                    str(item.get("tool"))
                    for item in unsupported_tools_value
                    if isinstance(item, dict) and isinstance(item.get("tool"), str)
                ]
        matrix_registry: HookRegistry | None = None
        if effective_plugin_root is not None:
            try:
                matrix_registry = HookRegistry.from_plugin_root(effective_plugin_root)
            except RegistryError:
                matrix_registry = None
        gate_env = dict(os.environ)
        if isinstance(activation_payload, dict):
            vendor_modes = activation_payload.get("vendorModes")
            if isinstance(vendor_modes, dict):
                gate_env.update(
                    {
                        str(key): str(value)
                        for key, value in vendor_modes.items()
                        if isinstance(key, str) and isinstance(value, str)
                    }
                )
        gates_report = evaluate_matrix(
            matrix_obj,
            registry=matrix_registry,
            emitted_kinds=emitted_kinds,
            emitted_hooks=emitted_hooks,
            profile=profile_settings,
            activation=activation_payload,
            env=gate_env,
            adapter_id=adapter,
            unsupported_events=unsupported_manifest_events,
            unsupported_tools=unsupported_tool_names,
        )
        gates_payload = summarize_gates(gates_report)
        errors.extend(gates_report.failures)
        warnings.extend(gates_report.warnings)

    tool_catalog_payload: dict[str, object] | None = None
    if conformance_enabled and root is not None:
        from .conformance.catalog import ToolCatalogError, evaluate_catalog_path
        from .conformance.catalog import summarize as summarize_catalog

        if not isinstance(tool_catalog_declaration, str) or not tool_catalog_declaration.strip():
            warnings.append("tool catalog unavailable: the adapter declares no tool catalog")
        else:
            catalog_file = Path(tool_catalog_declaration)
            if not catalog_file.is_absolute():
                catalog_file = root / catalog_file
            live_tools: list[str] | None = None
            live_scope: str | None = None
            live_channel: str | None = None
            live_drift_is_error = False
            if adapter == "dsh" and isinstance(activation_payload, dict):
                tools_record = activation_payload.get("tools")
                if isinstance(tools_record, dict) and isinstance(tools_record.get("names"), list):
                    live_tools = [str(name) for name in tools_record["names"]]
                    scope_value = tools_record.get("scope")
                    live_scope = scope_value if isinstance(scope_value, str) else None
            elif adapter == "kimi-code" and isinstance(kimi_code_payload, dict):
                live_channel = "bridge"
                live_drift_is_error = True
                tools_record = kimi_code_payload.get("tool_claims")
                if isinstance(tools_record, dict) and isinstance(tools_record.get("tools"), list):
                    live_tools = [
                        f"mcp__pact__{name}"
                        for name in tools_record["tools"]
                        if isinstance(name, str)
                    ]
            elif (
                adapter == "antigravity"
                and isinstance(antigravity_plugin_payload, dict)
                and antigravity_plugin_payload.get("mcp_enabled") is True
                and isinstance(antigravity_plugin_payload.get("live_mcp_tools"), list)
            ):
                live_channel = "bridge"
                live_drift_is_error = True
                live_tools = [
                    str(name)
                    for name in antigravity_plugin_payload["live_mcp_tools"]
                    if isinstance(name, str)
                ]
            observed_tools = (
                event_coverage_payload.get("native_tools")
                if isinstance(event_coverage_payload, dict)
                else None
            )
            observed_names = (
                [str(name) for name in observed_tools]
                if isinstance(observed_tools, list)
                else None
            )
            try:
                catalog_report = evaluate_catalog_path(
                    catalog_file,
                    matrix=matrix_obj,
                    live_tools=live_tools,
                    live_scope=live_scope,
                    adapter_id=adapter,
                    observed_tools=observed_names,
                    live_channel=live_channel,
                    live_drift_is_error=live_drift_is_error,
                )
            except ToolCatalogError as exc:
                if adapter == "dsh":
                    warnings.append(f"tool catalog unavailable: {exc}")
                else:
                    errors.append(f"tool_catalog_load_failed: {exc}")
            else:
                tool_catalog_payload = summarize_catalog(catalog_report)
                errors.extend(catalog_report.failures)
                warnings.extend(catalog_report.warnings)

    claim_matrix_payload: dict[str, object] | None = None
    if conformance_enabled and root is not None:
        from .conformance.claims import (
            ClaimMatrixError,
            evaluate_claim_matrix,
            read_claim_matrix,
            unsupported_declaration_path,
            witness_bindings_path,
        )
        from .conformance.claims import summarize as summarize_claims

        if not isinstance(claim_declaration, str) or not claim_declaration.strip():
            warnings.append("claim matrix unavailable: the adapter declares no claim matrix")
        else:
            claim_file = Path(claim_declaration)
            if not claim_file.is_absolute():
                claim_file = root / claim_file
            try:
                claim_payload = read_claim_matrix(claim_file)
                declared_values = [
                    capability.value
                    for capability in get_adapter(adapter).capabilities.capabilities
                ]
                unsupported_file = unsupported_declaration_path(root, adapter)
                try:
                    unsupported_doc = unsupported_file.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    unsupported_doc = ""
                    warnings.append(
                        f"claim matrix unsupported declaration unavailable: {unsupported_file}"
                    )
                claim_report = evaluate_claim_matrix(
                    claim_payload,
                    declared=declared_values,
                    repo_root=root,
                    unsupported_doc=unsupported_doc,
                    adapter_id=adapter,
                    witness_bindings_relative=witness_bindings_path(
                        root, adapter
                    ).relative_to(root),
                )
            except ClaimMatrixError as exc:
                if adapter == "dsh":
                    warnings.append(f"claim matrix unavailable: {exc}")
                else:
                    errors.append(f"claim_matrix_load_failed: {exc}")
            else:
                claim_matrix_payload = summarize_claims(claim_report)
                errors.extend(claim_report.failures)
                warnings.extend(claim_report.warnings)

    parity_matrix_payload: dict[str, object] | None = None
    if adapter == "antigravity" and conformance_enabled and root is not None:
        parity_matrix_payload, parity_errors = _validate_antigravity_parity_matrix(
            root,
            registry=registry,
            plugin_root=effective_plugin_root,
            allow_resolve_plugin_root=False,
        )
        errors.extend(parity_errors)

    bundles_payload: dict[str, object] | None = None
    if adapter == "dsh":
        services_record = (
            activation_payload.get("services")
            if isinstance(activation_payload, dict)
            else None
        )
        # C2 (P6 §6): the host owns install/update; the doctor reports whether
        # the bundle services are mounted. It probes, never invokes. A record
        # that predates the bundle probe (or carries no services block) never
        # observed these mounts: its flags are null and the source is legacy,
        # so the text can say "not probed by this record" rather than assert a
        # non-mounting the record never witnessed.
        market = services_record.get("pluginMarket") if isinstance(services_record, dict) else None
        manager = services_record.get("pluginManager") if isinstance(services_record, dict) else None
        if isinstance(market, bool) and isinstance(manager, bool):
            bundles_payload = {
                "plugin_market": market,
                "plugin_manager": manager,
                "source": "services",
            }
        else:
            bundles_payload = {
                "plugin_market": None,
                "plugin_manager": None,
                "source": "legacy",
            }

    if adapter == "dsh" and isinstance(activation_payload, dict):
        services = activation_payload.get("services")
        if isinstance(services, dict) and services.get("agentTeams") is False:
            errors.append(
                "task board unavailable: agentTeams is not mounted; "
                "the G-21 amendment is void and the fallback tools are required"
            )

    doctor_home: Path | None
    doctor_home_err: str | None = None
    try:
        doctor_home = resolve_safe_home()
    except (OSError, RuntimeError, ValueError) as exc:
        doctor_home = None
        doctor_home_err = _forge_display_text(str(exc))

    if doctor_home is None:
        memory_display: str | None = None
        notes.append(
            "memory directory unavailable: cannot resolve home directory: "
            f"{doctor_home_err or 'invalid HOME'}"
        )
    else:
        try:
            memory = resolve_memory_dir(home=doctor_home)
        except (OSError, RuntimeError, ValueError) as exc:
            memory_display = None
            notes.append(
                "memory directory unavailable: cannot resolve home directory: "
                f"{_forge_display_text(str(exc))}"
            )
        else:
            memory_display = _sanitize_path_display(str(memory), bound=512)
            try:
                memory_exists = memory.is_dir()
            except (OSError, ValueError):
                memory_exists = False
            if not memory_exists:
                notes.append(
                    f"memory directory not created yet: {memory_display} "
                    "(upstream creates it on first memory use)"
                )

    from .state_contract import CONTRACT, CONTRACT_ARTIFACT, contract_payload, contract_problems

    def _fallback_contract() -> dict[str, Any]:
        return {
            "compat_root": str(resolve_compat_root(effective_state.path)),
            "compat_writes": {},
            "state_contract": [row.to_dict() for row in CONTRACT],
            "contract_artifact": CONTRACT_ARTIFACT,
        }

    if doctor_home is None:
        notes.append(
            "state contract home-pinned checks skipped: cannot resolve home directory: "
            f"{doctor_home_err or 'invalid HOME'}"
        )
        contract = _fallback_contract()
        contract_issues: list[str] = []
    else:
        try:
            doctor_cwd = Path.cwd()
            contract = contract_payload(
                state_root=effective_state.path,
                env=os.environ,
                home=doctor_home,
                cwd=doctor_cwd,
            )
            contract_issues = contract_problems(
                state_root=effective_state.path,
                env=os.environ,
                home=doctor_home,
                cwd=doctor_cwd,
            )
        except PactHarnessError as exc:
            contract = _fallback_contract()
            contract_issues = []
            errors.append(
                f"state_contract_error: {_forge_display_text(str(exc), bound=240)}"
            )
        except (OSError, RuntimeError, ValueError) as exc:
            contract = _fallback_contract()
            contract_issues = []
            notes.append(
                "state contract checks skipped: "
                f"{_forge_display_text(str(exc), bound=240)}"
            )
    errors.extend(_sanitize_path_display(item, bound=512) for item in contract_issues)

    # The lifecycle/wake-ledger/agent-memory block is DSH-specific (its strings
    # describe DSH's platform reality); other adapters report null there.
    if adapter == "dsh":
        lifecycle = _lifecycle_report()
        if doctor_home is not None:
            agent_memory_root = _agent_memory_root(home=doctor_home)
            agent_memory = _agent_memory_counts(agent_memory_root)
        else:
            agent_memory_root = None
            agent_memory = None
            notes.append(
                "agent memory unavailable: cannot resolve home directory: "
                f"{doctor_home_err or 'invalid HOME'}"
            )
        wake_ledger = _wake_ledger_report(effective_state.path)
    else:
        lifecycle = None
        agent_memory_root = None
        agent_memory = None
        wake_ledger = None

    schema_problems = _schema_problems()
    errors.extend(schema_problems)

    # GitHub readiness is a WARNING-class, doctor-only signal (G-58 stays OPEN:
    # no bridge decision may consult it, and the adapter still never calls
    # forge). A non-ready state adds exactly one warning; ready leaves the
    # doctor green. PACT_GH overrides the command path for the tests' fake gh.
    # Under an invalid HOME without an explicit PACT_GH stub, skip spawning
    # system `gh` so Go's os.UserHomeDir() never creates relative `.local/state/gh`
    # files inside CWD (R53-A-S1).
    gh_override = (os.environ.get("PACT_GH") or "").strip()
    if doctor_home is None and not gh_override:
        github = {
            "state": "unavailable",
            "command": "gh",
            "reason": (
                "cannot resolve home directory: "
                f"{_forge_display_text(doctor_home_err or 'invalid HOME', bound=240)}"
            ),
        }
    else:
        github = _github_readiness(
            gh_override or "gh",
            timeout_seconds=GITHUB_READINESS_TIMEOUT_SECONDS,
        )
    if github["state"] != "ready":
        warnings.append(f"github readiness: {github['state']} -- {github['reason']}")

    # G-58 forge readiness: a record-reading, warning-class row for the DSH
    # adapter only. It reports what the host's forge service saw (never a
    # doctor-side shell probe), is never an error or a tier input, and can
    # never render ready from an absent, corrupt or stale record. No bridge
    # decision consults it; this row is the whole consumer.
    forge: dict[str, Any] | None = None
    if adapter == "dsh":
        forge = _forge_readiness(effective_state.path / "pact-harness" / "forge-readiness.json")
        if forge["status"] in ("unauthenticated", "unavailable", "unknown", "stale"):
            warnings.append(f"forge readiness: {forge['status']} -- {forge['reason']}")

    if args.require_tier:
        try:
            required = Tier(args.require_tier)
        except ValueError:
            errors.append(f"--require-tier must be one of {[item.value for item in Tier]}")
        else:
            order = [Tier.T0, Tier.T1, Tier.T2, Tier.T3]
            if order.index(tier) < order.index(required):
                errors.append(
                    f"adapter {adapter!r} is {tier.value}, below the required {required.value}"
                )

    state_root_payload = effective_state.to_dict()
    if isinstance(state_root_payload.get("path"), str):
        state_root_payload["path"] = _sanitize_path_display(
            state_root_payload["path"], bound=512
        )
    compat_root_display = _sanitize_path_display(
        str(contract["compat_root"]), bound=512
    )
    compat_writes_display: dict[str, dict[str, Any]] = {}
    for class_id, entry in contract["compat_writes"].items():
        if isinstance(entry, dict):
            clean_entry = dict(entry)
            if isinstance(clean_entry.get("path"), str):
                clean_entry["path"] = _sanitize_path_display(
                    clean_entry["path"], bound=512
                )
            if isinstance(clean_entry.get("target"), str):
                clean_entry["target"] = _sanitize_path_display(
                    clean_entry["target"], bound=512
                )
            compat_writes_display[class_id] = clean_entry
        else:
            compat_writes_display[class_id] = entry
    if doctor_home is None:
        backlog_display: str | None = None
    else:
        try:
            backlog_display = _sanitize_path_display(
                str(resolve_backlog_dir(home=doctor_home)), bound=512
            )
        except (OSError, RuntimeError, ValueError):
            backlog_display = None
    plugin_root_display = (
        _sanitize_path_display(str(effective_plugin_root), bound=512)
        if effective_plugin_root is not None
        else None
    )
    agent_memory_root_display = (
        _sanitize_path_display(str(agent_memory_root), bound=512)
        if agent_memory_root is not None
        else None
    )

    payload = {
        "harness": __version__,
        "contract": CONTRACT_VERSION,
        "adapter": adapter,
        "adapter_implemented": implemented,
        "available_adapters": list(available_adapters()),
        "tier": tier.value,
        "capabilities": list(declared.sorted_names()),
        "python": python.runtime.to_dict() if python.runtime else None,
        "state_root": state_root_payload,
        "memory_dir": memory_display,
        "backlog_dir": backlog_display,
        "compat_root": compat_root_display,
        "compat_writes": compat_writes_display,
        "state_contract": contract["state_contract"],
        "contract_artifact": contract["contract_artifact"],
        "lifecycle": lifecycle,
        "wake_ledger": wake_ledger,
        "journal": journal_payload,
        "github_readiness": github,
        "task_mirror": mirror_payload,
        "worker_identity": worker_identity_payload,
        "agent_memory_root": agent_memory_root_display,
        "agent_memory": agent_memory,
        "plugin_root": plugin_root_display,
        "plugin_source": source,
        "plugin_dirty": plugin_dirty,
        "pin": pin_payload,
        "vendor": vendor_payload,
        "registry": registry_payload,
        "modules": modules_payload,
        "applicability": applicability_payload,
        "event_coverage": event_coverage_payload,
        "tool_catalog": tool_catalog_payload,
        "claim_matrix": claim_matrix_payload,
        "parity_matrix": parity_matrix_payload,
        "bundles": bundles_payload,
        "gates": gates_payload,
        "gate_matrix_error": matrix_error,
        "activation": (
            kimi_code_payload.get("activation")
            if kimi_code_payload is not None
            else activation_payload
        ),
        "activation_error": activation_error,
        "kimi_code": kimi_code_payload,
        "transport": {"cold": True, "warm": warm_supported()},
        "errors": errors,
        "warnings": warnings,
        "notes": notes,
    }
    if adapter == "antigravity":
        payload["antigravity_plugin"] = antigravity_plugin_payload
    if forge is not None:
        payload["forge_readiness"] = forge

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"pact-harness doctor  {__version__} (contract v{CONTRACT_VERSION})")
        label = adapter if implemented else f"{adapter} (not implemented in this build)"
        print(f"adapter      : {label}")
        print(f"tier         : {tier.value}")
        runtime = python.runtime
        if runtime:
            note = "" if runtime.certified else " (uncertified; upstream certifies 3.12)"
            print(f"python       : {runtime.version_text} at {runtime.executable} via {runtime.source}{note}")
        else:
            print("python       : none resolved")
        print(f"state root   : {state_root_payload['path']} ({effective_state.source})")
        print(f"memory       : {memory_display or 'unavailable'} (upstream-pinned)")
        print(f"compat root  : {compat_root_display}")
        print(
            f"state contract: {contract['contract_artifact']} "
            f"({len(contract['state_contract'])} rows, "
            f"{len(compat_writes_display)} compat writes)"
        )
        owners: dict[str, int] = {}
        for row in contract["state_contract"]:
            owner_name = str(row["owner"])
            owners[owner_name] = owners.get(owner_name, 0) + 1
        print("  owners       : " + ", ".join(f"{name} {count}" for name, count in sorted(owners.items())))
        for class_id, entry in compat_writes_display.items():
            target = f" -> {entry['target']}" if entry.get("target") else ""
            print(f"  compat {class_id:13}: {entry['path']} ({entry['kind']}){target}")
        source_suffix = "" if source == "vendored" else f" ({source})"
        dirty_suffix = ", dirty" if plugin_dirty else ""
        print(f"plugin root  : {plugin_root_display}{source_suffix}{dirty_suffix}")
        if registry_payload:
            print(
                "hook registry: "
                f"{registry_payload['registrations']} registrations, "
                f"{registry_payload['events']} events, "
                f"{registry_payload['modules']} modules"
            )
        if applicability_payload:
            counts: dict[str, int] = {}
            for row in applicability_payload:
                action = str(row.get("applies"))
                counts[action] = counts.get(action, 0) + 1
            summary = ", ".join(f"{value} {name}" for name, value in sorted(counts.items()))
            print(f"applicability: {summary}")
        if event_coverage_payload:
            reachable = event_coverage_payload["reachable"]
            registrations = event_coverage_payload["registrations"]
            declared_unsupported = event_coverage_payload.get("declared_unsupported")
            if not isinstance(declared_unsupported, int):
                coverage_rows = event_coverage_payload.get("rows")
                if isinstance(coverage_rows, list):
                    declared_unsupported = sum(
                        1
                        for row in coverage_rows
                        if isinstance(row, dict)
                        and row.get("verdict") == "DECLARE-UNSUPPORTED"
                    )
                else:
                    declared_unsupported = 0
            unsupported_events = event_coverage_payload.get("unsupported", [])
            unsupported_tools = event_coverage_payload.get("unsupported_tools", [])
            event_count = len(unsupported_events) if isinstance(unsupported_events, list) else 0
            tool_count = len(unsupported_tools) if isinstance(unsupported_tools, list) else 0
            breakdown = (
                f" ({event_count} events, {tool_count} tools)"
                if tool_count
                else ""
            )
            print(
                "event coverage: "
                f"{reachable}/{registrations} registrations reachable, "
                f"{declared_unsupported} declared unsupported{breakdown}"
            )
        if adapter == "dsh" and lifecycle is not None:
            print(f"lifecycle    : {lifecycle['stop']}")
            print(f"               {lifecycle['wake']}")
            print(f"               {lifecycle['precompact']}; {lifecycle['compact']}")
            ledger = payload["wake_ledger"]
            teams_text = ", ".join(
                f"{entry['team'] or 'legacy'}={entry['unconfirmed_count']}"
                for entry in ledger["ledgers"]
                if entry["unconfirmed_count"]
            )
            if ledger["unconfirmed_count"]:
                latest = ledger["unconfirmed"][-1]
                age = latest.get("age_seconds")
                age_text = f"{age}s" if isinstance(age, int) else "unknown age"
                per_team = f"; teams: {teams_text}" if teams_text else ""
                print(
                    f"wake ledger  : {ledger['path']} "
                    f"({len(ledger['ledgers'])} ledger(s), "
                    f"{ledger['unconfirmed_count']} unconfirmed, latest to={latest['to']} "
                    f"age={age_text}{per_team})"
                )
            else:
                print(
                    f"wake ledger  : {ledger['path']} "
                    f"({len(ledger['ledgers'])} ledger(s), 0 unconfirmed)"
                )
            stale = ledger["stale_unconfirmed"]
            if stale:
                oldest = max(stale, key=lambda row: row.get("age_seconds") or 0)
                print(
                    f"wake stale   : {len(stale)} unconfirmed wake(s) older than "
                    f"{_WAKE_STALE_SECONDS}s — oldest to={oldest['to']} "
                    f"team={oldest.get('team') or 'legacy'} "
                    f"age={oldest.get('age_seconds')}s (warning, not an error)"
                )
            memory_counts = payload["agent_memory"]
            if isinstance(memory_counts, dict):
                print(
                    f"agent memory : {payload['agent_memory_root']} "
                    f"({memory_counts['agents']} agent(s), {memory_counts['with_memory_index']} with MEMORY.md)"
                )
            else:
                print("agent memory : unavailable (cannot resolve home directory)")
            if mirror_payload is not None:
                print(
                    f"task mirror  : {mirror_payload['path']} "
                    f"(root {mirror_payload['root']}, {len(mirror_payload['teams'])} team dir(s))"
                )
                for team in mirror_payload["teams"]:
                    if team["state"] != "directory":
                        print(f"  team {team['name']}: {team['state']}")
        journal_text = payload["journal"]
        if isinstance(journal_text, dict):
            unreadable_rows = journal_text["unreadable"]
            unreadable_count = len(unreadable_rows) if isinstance(unreadable_rows, list) else 0
            scan_error = _forge_display_text(
                str(journal_text.get("scan_error") or "").strip(), bound=240
            )
            if journal_text["scanned"]:
                scan_suffix = ""
            elif scan_error:
                scan_suffix = f"; scan failed: {scan_error}"
            else:
                scan_suffix = "; scan failed"
            print(
                "journal      : "
                f"{_sanitize_path_display(str(journal_text['root']), bound=512)} "
                f"({journal_text['journals']} journal(s), "
                f"{journal_text['anchored']} anchored, "
                f"{journal_text['findings_total']} finding(s), "
                f"{journal_text['malformed_lines']} malformed line(s), "
                f"{unreadable_count} unreadable{scan_suffix})"
            )
        if tool_catalog_payload:
            catalog_summary = tool_catalog_payload["summary"]
            if isinstance(catalog_summary, dict):
                print(
                    "tool catalog : "
                    f"{catalog_summary['declared']} declared "
                    f"({catalog_summary['observed']} observed), "
                    f"{catalog_summary['mutating']} mutating, "
                    f"{catalog_summary['gated']} gated / {catalog_summary['exempt']} exempt, "
                    f"{catalog_summary['unverified']} unverified"
                )
        if gates_payload:
            gate_rows = gates_payload["rows"]
            enforced_rows = gates_payload["enforced"]
            gate_count = len(matrix_obj.gates()) if matrix_obj is not None else 0
            policy_count = len(matrix_obj.policies()) if matrix_obj is not None else 0
            raw_source = gates_payload.get("source")
            display_source = (
                "pact-config.json"
                if adapter == "antigravity" and raw_source == "profile"
                else raw_source
            )
            print(
                "gate matrix : "
                f"{len(gate_rows) if isinstance(gate_rows, list) else 0} controls "
                f"({gate_count} gates + {policy_count} policies), "
                f"{len(enforced_rows) if isinstance(enforced_rows, list) else 0} enforced, "
                f"{gates_payload['ineligible']} ineligible "
                f"(global mode source: {display_source})"
            )
            if isinstance(gate_rows, list):
                for row in gate_rows:
                    if not isinstance(row, dict):
                        continue
                    evidence = row.get("evidence")
                    evidence_text = (
                        "; ".join(str(item) for item in evidence)
                        if isinstance(evidence, list)
                        else ""
                    )
                    print(
                        f"  {str(row.get('gate', '')):28} {str(row.get('mode', '')):7} "
                        f"parity {str(row.get('parity', '')):8} {evidence_text}"
                    )
        if claim_matrix_payload:
            claim_summary = claim_matrix_payload["summary"]
            if isinstance(claim_summary, dict):
                rungs = claim_summary.get("rungs")
                rung_text = ""
                if isinstance(rungs, dict):
                    rung_text = " / ".join(
                        f"{rung} {count}"
                        for rung, count in rungs.items()
                        if isinstance(count, int) and count
                    )
                profile = claim_summary.get("evidence_profile")
                profile_text = ""
                if isinstance(profile, dict):
                    profile_text = (
                        f"{profile.get('profile')} @ {profile.get('dshVersion')}, "
                        f"{profile.get('captureScope')} capture"
                    )
                print(
                    "claim matrix : "
                    f"{claim_summary['rows']} rows "
                    f"({claim_summary['claimed']} claimed, "
                    f"{claim_summary['unproven']} unproven, "
                    f"{claim_summary['declared_unsupported']} declared-unsupported); "
                    f"rungs {rung_text}; evidence profile {profile_text}"
                )
            claim_rows = claim_matrix_payload.get("rows")
            if isinstance(claim_rows, list):
                for row in claim_rows:
                    if not isinstance(row, dict):
                        continue
                    print(
                        f"  {str(row.get('capability', '')):28} "
                        f"{str(row.get('rung', ''))} "
                        f"{str(row.get('evidenceClass', ''))} "
                        f"{str(row.get('status', ''))}"
                    )
        if modules_payload:
            print(f"hook modules : {len(modules_payload)}")
            if activation_payload is not None:
                if activation_payload:
                    mode_text = _forge_display_text(
                        str(activation_payload.get("mode")), bound=64
                    )
                    at_text = _forge_display_text(
                        str(activation_payload.get("activatedAt")), bound=80
                    )
                    print(f"activation   : mode {mode_text} at {at_text}")
                else:
                    print("activation   : recorded (no allowlisted fields)")
            elif activation_error:
                print(
                    f"activation   : error ({_forge_display_text(activation_error, bound=240)})"
                )
            else:
                print("activation   : none recorded for this adapter")
        if antigravity_plugin_payload is not None:
            plugin_dir_text = _sanitize_path_display(
                str(antigravity_plugin_payload.get("plugin_dir", "")), bound=240
            )
            if antigravity_plugin_payload.get("installed"):
                hooks_count = len(antigravity_plugin_payload.get("hooks_events", []))
                mcp_state = (
                    "enabled" if antigravity_plugin_payload.get("mcp_enabled") else "disabled"
                )
                link_count = len(antigravity_plugin_payload.get("skill_symlinks", []))
                other_link_count = sum(
                    len(antigravity_plugin_payload.get(k, []))
                    for k in (
                        "hook_symlinks",
                        "protocol_symlinks",
                        "reference_symlinks",
                        "agent_symlinks",
                        "rule_symlinks",
                        "script_symlinks",
                        "asset_symlinks",
                    )
                )
                extra_links_text = (
                    f", {other_link_count} bundled symlink(s)"
                    if other_link_count > 0
                    else ""
                )
                print(
                    "antigravity  : "
                    f"{plugin_dir_text} "
                    f"(installed, {hooks_count} hooks, mcp {mcp_state}, "
                    f"{link_count} skill symlink(s){extra_links_text})"
                )
            else:
                print(f"antigravity  : {plugin_dir_text} (not installed)")
        if kimi_code_payload is not None:
            activation = kimi_code_payload.get("activation", {})
            coverage = kimi_code_payload.get("coverage", {})
            tools = kimi_code_payload.get("tool_claims", {})
            print(
                "kimi install : "
                f"{kimi_code_payload.get('plugin_root')} "
                f"(mode {kimi_code_payload.get('mode', 'unknown')}, "
                f"active {activation.get('enabled', False) if isinstance(activation, dict) else False})"
            )
            if isinstance(coverage, dict):
                print(
                    "kimi hooks   : "
                    f"{coverage.get('registrations', 0)} registrations on "
                    f"{len(coverage.get('events', []))} events"
                )
            if isinstance(tools, dict) and tools:
                print(f"kimi MCP     : {len(tools.get('tools', []))} tools, healthy {tools.get('ok', False)}")
            for limitation in kimi_code_payload.get("host_limitations", []):
                print(f"host limit   : {limitation}")
        if bundles_payload is not None:
            print(
                "bundles      : "
                f"plugin market {_bundle_state(bundles_payload.get('plugin_market'))}; "
                f"plugin manager {_bundle_state(bundles_payload.get('plugin_manager'))} "
                "(PACT never invokes it)"
            )
        if vendor_payload:
            describe = vendor_payload.get("describe") or "no exact tag"
            suffix = "" if vendor_payload.get("at_pin") else ", not at pin"
            print(
                "vendor       : "
                f"{(vendor_payload.get('commit') or 'unknown')[:12]} ({describe}){suffix}"
            )
        print(
            "contract     : "
            + ("event.v1 + directive.v1 OK" if not schema_problems else "schema problems (see errors)")
        )
        print(
            "transport    : cold"
            + ("; warm available" if warm_supported() else "; warm unavailable on this platform")
        )
        print(f"github       : {github['state']} ({github['reason']})")
        if forge is not None:
            print(f"forge        : {forge['display']}")
        print(
            f"checks       : {len(errors)} error(s), {len(warnings)} warning(s), {len(notes)} note(s)"
        )
        for label_kind, items in (("error", errors), ("warning", warnings), ("note", notes)):
            for item in items:
                print(f"  {label_kind}: {_sanitize_path_display(str(item), bound=2048)}")

    return EXIT_PROBLEM if errors else EXIT_OK


def _cmd_install_generic(args: argparse.Namespace, *, uninstall: bool = False) -> int:
    """Write or remove the advisory surface for an AGENTS.md platform."""
    from .install.generic import (
        GenericInstallError,
        install_generic,
        uninstall_generic,
    )

    plugin_root, plugin_rc = _resolve_cli_plugin_root(getattr(args, "plugin_root", None))
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    target = Path(args.target or ".").expanduser()
    skills_root = Path(args.skills_root).expanduser() if getattr(args, "skills_root", None) else None
    try:
        if uninstall:
            result = uninstall_generic(target, plugin_root, skills_root=skills_root)
        else:
            result = install_generic(
                target,
                plugin_root,
                skills_root=skills_root,
                link_skills=not getattr(args, "no_skills", False),
            )
    except (GenericInstallError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    verb = "uninstalled" if uninstall else "installed"
    print(f"{verb} generic advisory surface")
    print(f"target      : {result.target}")
    print(f"agents.md   : {result.agents_md}")
    print(f"skills root : {result.skills_root}")
    print(f"skills      : {len(result.linked)} linked")
    for name in result.skipped:
        print(f"skipped     : {name}")
    for note in result.notes:
        print(f"note        : {note}")
    if not uninstall:
        print("next        : start the server with: pact mcp serve")
    return EXIT_OK


def _cmd_uninstall_generic(args: argparse.Namespace) -> int:
    """Remove the advisory surface."""
    return _cmd_install_generic(args, uninstall=True)


def _validate_antigravity_scope_args(args: argparse.Namespace, *, verb: str) -> int | None:
    """Reject conflicting --scope / --target / --antigravity-home combinations (BLK-14)."""
    scope = getattr(args, "scope", "global")
    raw_target = getattr(args, "target", None)
    raw_agy_home = getattr(args, "antigravity_home", None)
    if scope == "global" and raw_target is not None:
        print(
            f"pact: --target cannot be combined with --scope global for `{verb} antigravity`; "
            f"pass `--scope workspace --target {_forge_display_text(str(raw_target))}` for a workspace plugin, "
            "or omit --target (and use --antigravity-home DIR if needed) for a global plugin",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if scope == "workspace" and raw_agy_home is not None:
        print(
            f"pact: --antigravity-home cannot be combined with --scope workspace for "
            f"`{verb} antigravity`; pass `--scope global --antigravity-home DIR` for a global "
            "plugin, or `--scope workspace --target DIR` for a workspace plugin",
            file=sys.stderr,
        )
        return EXIT_USAGE
    return None


def _validate_antigravity_cli_path(
    raw_value: str | Path,
    field_name: str,
    *,
    leaf_parts: tuple[str, ...] = (),
) -> tuple[Path | None, str | None]:
    """Validate one CLI invocation path for Antigravity install preflight (R5-S2).

    Rejects empty strings, NUL bytes, ``..`` parent-traversal segments, a direct
    symlink at the specified path, or any symlinked install leaf subpath.
    Allows benign ``.`` segments (``./``, ``./ws``, ``./cfg``) and symlinked
    parent mount directories (matching ``_assert_contained_destination``) without
    emitting misleading ``--reset`` hints.
    """
    raw_text = str(raw_value)
    if _has_unsafe_path_controls(raw_text):
        return (
            None,
            f"{field_name} must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(raw_text)}",
        )
    text = raw_text.strip()
    if not text:
        return None, f"{field_name} must be a non-empty path"
    if raw_text != text:
        raw_expanded, raw_err = _expand_cli_tilde_path(raw_text)
        if raw_err is None and text.startswith("~"):
            _, raw_err = _expand_cli_tilde_path(text)
        if raw_err is not None or raw_expanded is None:
            return None, f"{field_name} {raw_err or 'cannot expand home directory'}"
        try:
            raw_is_symlink = raw_expanded.is_symlink()
        except OSError as exc:
            return (
                None,
                f"{field_name} cannot be inspected: {_forge_display_text(str(exc), bound=1024)}",
            )
        if raw_is_symlink:
            return (
                None,
                f"{field_name} must not be a symlink: {_forge_display_text(raw_text)}",
            )
    raw_parts = re.split(r"[/\\]", text)
    if ".." in raw_parts:
        return (
            None,
            f"{field_name} must not contain '..' segments: {_forge_display_text(text)}",
        )
    expanded, expand_err = _expand_cli_tilde_path(text)
    if expand_err is not None or expanded is None:
        return None, f"{field_name} {expand_err or 'cannot expand home directory'}"
    expanded_text = str(expanded)
    if _has_unsafe_path_controls(expanded_text):
        return (
            None,
            f"{field_name} must not contain NUL or control/bidi characters: "
            f"{_forge_display_text(expanded_text)}",
        )
    if ".." in re.split(r"[/\\]", expanded_text):
        return (
            None,
            f"{field_name} must not contain '..' segments: {_forge_display_text(expanded_text)}",
        )
    try:
        expanded_is_symlink = expanded.is_symlink()
    except OSError as exc:
        return (
            None,
            f"{field_name} cannot be inspected: {_forge_display_text(str(exc), bound=1024)}",
        )
    if expanded_is_symlink:
        return (
            None,
            f"{field_name} must not be a symlink: {_forge_display_text(str(expanded))}",
        )
    norm_path = Path(os.path.normpath(str(expanded)))
    try:
        if not norm_path.is_absolute():
            norm_path = Path(os.path.normpath(str(Path.cwd() / norm_path)))
        if norm_path.is_symlink():
            return (
                None,
                f"{field_name} must not be a symlink: {_forge_display_text(str(norm_path))}",
            )
        current = norm_path
        for part in leaf_parts:
            current = current / part
            if current.is_symlink():
                return (
                    None,
                    f"{field_name} install path must not be a symlink: "
                    f"{_forge_display_text(str(current))}",
                )
    except OSError as exc:
        return (
            None,
            f"{field_name} cannot be inspected: {_forge_display_text(str(exc), bound=1024)}",
        )
    return norm_path, None


@dataclass(frozen=True)
class _NormalizedAntigravityInstallArgs:
    """Validated and normalized CLI paths/options for Antigravity install (R11-B3)."""

    scope: str
    antigravity_home: Path | None
    target: Path | None
    plugin_root: Path | None
    state_root: Path | None
    python: str | None


def _preflight_antigravity_install_args(
    args: argparse.Namespace,
) -> tuple[_NormalizedAntigravityInstallArgs | None, str | None]:
    """Validate and normalize Antigravity install options and paths BEFORE ``ensure_venv`` runs (R4-C2/R4-C5/R5-S2/R11-B3)."""
    from .install.antigravity import (
        _MODES,
        _VALID_ROLES,
        PLUGIN_NAME,
        AntigravityInstallError,
        _normalize_config_path,
        _normalize_enforce_gates,
        _validate_known_enforce_gates,
        normalize_antigravity_python,
    )

    mode = getattr(args, "mode", None)
    if mode is not None and mode not in _MODES:
        return None, f"mode must be one of {sorted(_MODES)}, got {mode!r}"

    role = getattr(args, "role", None)
    if role is not None and role not in _VALID_ROLES:
        return None, f"default_role must be one of {sorted(_VALID_ROLES)}, got {role!r}"

    enforce_gates = getattr(args, "enforce_gate", None)
    if enforce_gates is not None:
        try:
            normalized_gates = _normalize_enforce_gates(enforce_gates)
            _validate_known_enforce_gates(normalized_gates)
        except AntigravityInstallError as exc:
            return None, str(exc)

    scope = getattr(args, "scope", "global")
    normalized_agy_home: Path | None = None
    normalized_target: Path | None = None
    if scope == "global":
        raw_agy_home = getattr(args, "antigravity_home", None)
        if raw_agy_home is not None:
            normalized_agy_home, home_err = _validate_antigravity_cli_path(
                raw_agy_home,
                "--antigravity-home",
                leaf_parts=("plugins", PLUGIN_NAME),
            )
            if home_err is not None:
                return None, home_err
        else:
            raw_env_agy_home = os.environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
            if _has_unsafe_path_controls(raw_env_agy_home):
                return (
                    None,
                    "ANTIGRAVITY_CONFIG_DIR must not contain NUL or control/bidi characters: "
                    f"{_forge_display_text(raw_env_agy_home)}",
                )
            if raw_env_agy_home.strip():
                normalized_agy_home, env_err = _validate_antigravity_cli_path(
                    raw_env_agy_home,
                    "ANTIGRAVITY_CONFIG_DIR",
                    leaf_parts=("plugins", PLUGIN_NAME),
                )
                if env_err is not None:
                    return None, env_err
    elif scope == "workspace":
        raw_target = getattr(args, "target", None)
        target_arg = "." if raw_target is None else raw_target
        normalized_target, target_err = _validate_antigravity_cli_path(
            target_arg,
            "--target",
            leaf_parts=(".agents", "plugins", PLUGIN_NAME),
        )
        if target_err is not None:
            return None, target_err

    normalized_python: str | None = None
    raw_python = getattr(args, "python", None)
    if raw_python is not None:
        try:
            normalized_python = normalize_antigravity_python(
                str(raw_python),
                scope=scope,
                label="--python",
            )
        except AntigravityInstallError as exc:
            return None, _forge_display_text(str(exc), bound=1024)

    normalized_plugin_root: Path | None = None
    raw_plugin_root = getattr(args, "plugin_root", None)
    if raw_plugin_root is not None:
        norm_plugin, plugin_err = _validate_antigravity_cli_path(
            raw_plugin_root, "--plugin-root"
        )
        if plugin_err is not None or norm_plugin is None:
            return None, plugin_err or "--plugin-root is invalid"
        try:
            plugin_is_dir = norm_plugin.is_dir()
        except OSError as exc:
            return None, f"--plugin-root cannot be inspected: {_forge_display_text(str(exc), bound=1024)}"
        if not plugin_is_dir:
            return None, f"--plugin-root {norm_plugin} is not an existing directory"
        try:
            resolved_plugin = _plugin_root_from(str(norm_plugin))
            has_hooks_json = (
                resolved_plugin is not None
                and (resolved_plugin / "hooks" / "hooks.json").is_file()
            )
        except (OSError, RuntimeError, ValueError) as exc:
            return None, f"--plugin-root cannot be inspected: {_forge_display_text(str(exc), bound=1024)}"
        if not has_hooks_json:
            return (
                None,
                f"--plugin-root {norm_plugin} is not a valid PACT plugin directory (missing hooks/hooks.json)",
            )
        normalized_plugin_root = resolved_plugin
    else:
        raw_env_plugin_root = os.environ.get("PACT_PLUGIN_ROOT") or ""
        if _has_unsafe_path_controls(raw_env_plugin_root):
            return (
                None,
                "PACT_PLUGIN_ROOT must not contain NUL or control/bidi characters: "
                f"{_forge_display_text(raw_env_plugin_root)}",
            )
        if raw_env_plugin_root.strip():
            norm_plugin, plugin_err = _validate_antigravity_cli_path(
                raw_env_plugin_root, "PACT_PLUGIN_ROOT"
            )
            if plugin_err is not None or norm_plugin is None:
                return None, plugin_err or "PACT_PLUGIN_ROOT is invalid"
            try:
                plugin_is_dir = norm_plugin.is_dir()
            except OSError as exc:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT cannot be inspected: {_forge_display_text(str(exc), bound=1024)}",
                )
            if not plugin_is_dir:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT {norm_plugin} is not an existing directory",
                )
            try:
                resolved_plugin = _plugin_root_from(str(norm_plugin))
                has_hooks_json = (
                    resolved_plugin is not None
                    and (resolved_plugin / "hooks" / "hooks.json").is_file()
                )
            except (OSError, RuntimeError, ValueError) as exc:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT cannot be inspected: {_forge_display_text(str(exc), bound=1024)}",
                )
            if not has_hooks_json:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT {norm_plugin} is not a valid PACT plugin directory (missing hooks/hooks.json)",
                )
            normalized_plugin_root = resolved_plugin

    normalized_state_root: Path | None = None
    raw_state_root = getattr(args, "state_root", None)
    if raw_state_root is not None:
        from .adapters.antigravity_bridge import _optional_path

        raw_sr_str = str(raw_state_root)
        stripped_sr_str = raw_sr_str.strip()
        if raw_sr_str.startswith("~") or stripped_sr_str.startswith("~"):
            sr_tilde_target = raw_sr_str if raw_sr_str.startswith("~") else stripped_sr_str
            _, sr_tilde_err = _expand_cli_tilde_path(sr_tilde_target)
            if sr_tilde_err is None and raw_sr_str != stripped_sr_str and stripped_sr_str.startswith("~"):
                _, sr_tilde_err = _expand_cli_tilde_path(stripped_sr_str)
            if sr_tilde_err is not None:
                return None, f"stateRoot {sr_tilde_err}"
        try:
            if stripped_sr_str:
                _optional_path(
                    raw_sr_str,
                    "stateRoot",
                    reject_dot_segments=True,
                    reject_symlink=True,
                    require_absolute=True,
                )
            normalized_state_root = _normalize_config_path(raw_state_root, "stateRoot")
            try:
                state_st: os.stat_result | None = os.lstat(normalized_state_root)
            except FileNotFoundError:
                state_st = None
        except (AntigravityInstallError, ValueError, OSError) as exc:
            return None, _forge_display_text(str(exc), bound=1024)
        if state_st is not None and not stat.S_ISDIR(state_st.st_mode):
            return (
                None,
                f"stateRoot {normalized_state_root} exists and is not a directory",
            )
    else:
        wants_venv = bool(getattr(args, "venv", False))
        is_reset = bool(getattr(args, "reset", False))
        needs_ambient_state_root = False
        if scope == "workspace":
            needs_ambient_state_root = wants_venv
        elif scope == "global":
            if is_reset:
                needs_ambient_state_root = True
            else:
                pinned_state_root = _peek_antigravity_pinned_state_root(
                    env=os.environ,
                    antigravity_home=normalized_agy_home,
                )
                needs_ambient_state_root = pinned_state_root is None
        if needs_ambient_state_root:
            env_state, pact_home_err, _ = _validate_pact_home_env()
            if pact_home_err is not None:
                return None, pact_home_err
            if env_state is None:
                raw_home_env = os.environ.get("HOME")
                if raw_home_env is not None:
                    if _has_unsafe_path_controls(raw_home_env):
                        return (
                            None,
                            "HOME must not contain NUL or control/bidi characters: "
                            f"{_forge_display_text(raw_home_env)}",
                        )
                    if not raw_home_env.strip():
                        return None, "HOME must be a non-empty absolute path"
                    if _has_dot_segments(raw_home_env):
                        return (
                            None,
                            "HOME must not contain '.' or '..' segments: "
                            f"{_forge_display_text(raw_home_env)}",
                        )
                    if not Path(raw_home_env).is_absolute():
                        return (
                            None,
                            "HOME must be an absolute path: "
                            f"{_forge_display_text(raw_home_env)}",
                        )

    return (
        _NormalizedAntigravityInstallArgs(
            scope=scope,
            antigravity_home=normalized_agy_home,
            target=normalized_target,
            plugin_root=normalized_plugin_root,
            state_root=normalized_state_root,
            python=normalized_python,
        ),
        None,
    )


def _resolve_default_antigravity_plugin_root() -> tuple[Path | None, str | None]:
    """Resolve the default Antigravity plugin root with graceful home-expansion fallback (R22-S2)."""
    try:
        resolved = _plugin_root_from(None)
    except (OSError, RuntimeError, ValueError) as exc:
        root = find_harness_root()
        if root is not None and (root / "vendor" / "pact-plugin").is_dir():
            return plugin_dir(root / "vendor" / "pact-plugin"), None
        return None, f"cannot resolve plugin root: {_forge_display_text(str(exc))}"
    if resolved is None:
        return None, "plugin root unresolved; pass --plugin-root or set PACT_PLUGIN_ROOT"
    return resolved, None


def _preflight_antigravity_venv_state(
    args: argparse.Namespace,
    *,
    normalized: _NormalizedAntigravityInstallArgs,
) -> tuple[Path | None, str | None]:
    """Validate destination/preserved config via ``preflight_install_destination`` and resolve venv state root BEFORE ``ensure_venv`` runs (R10-S1/R11-S2/R22-S2)."""
    from .install.antigravity import (
        AntigravityInstallError,
        _assert_non_symlink_config_path,
        preflight_install_destination,
    )

    if normalized.plugin_root is not None:
        plugin_root: Path | None = normalized.plugin_root
    else:
        plugin_root, plugin_err = _resolve_default_antigravity_plugin_root()
        if plugin_err is not None or plugin_root is None:
            return (
                None,
                plugin_err
                or "plugin root unresolved; pass --plugin-root or set PACT_PLUGIN_ROOT",
            )

    try:
        preserved_state_root = preflight_install_destination(
            scope=normalized.scope,
            target=normalized.target,
            antigravity_home=normalized.antigravity_home,
            plugin_root=plugin_root,
            reset=bool(getattr(args, "reset", False)),
            enforce_gates=getattr(args, "enforce_gate", None),
            explicit_state_root=normalized.state_root,
            explicit_python=normalized.python,
            include_mcp=not getattr(args, "no_mcp", False),
            include_skills=not getattr(args, "no_skills", False),
        )
    except (AntigravityInstallError, OSError) as exc:
        return None, str(exc)

    if normalized.state_root is not None:
        return normalized.state_root, None
    if preserved_state_root is not None:
        return preserved_state_root, None

    resolved_default, default_err, _, _ = _resolve_validated_state_root("antigravity")
    if default_err is not None or resolved_default is None:
        return None, default_err or "cannot resolve state root"
    default_state = resolved_default.path
    try:
        _assert_non_symlink_config_path(default_state, "stateRoot")
    except AntigravityInstallError as exc:
        return None, str(exc)
    if default_state.exists() and not default_state.is_dir():
        return None, f"stateRoot {default_state} exists and is not a directory"
    return default_state, None


def _cmd_install_antigravity(
    args: argparse.Namespace,
    *,
    normalized: _NormalizedAntigravityInstallArgs | None = None,
) -> int:
    """Install or update PACT as a native Antigravity plugin."""
    from .install.antigravity import AntigravityInstallError, install_antigravity

    if normalized is None:
        scope_error = _validate_antigravity_scope_args(args, verb="install")
        if scope_error is not None:
            return scope_error
        normalized, preflight_err = _preflight_antigravity_install_args(args)
        if preflight_err is not None or normalized is None:
            print(f"pact: {preflight_err or 'invalid install arguments'}", file=sys.stderr)
            return EXIT_PROBLEM

    if normalized.plugin_root is not None:
        plugin_root: Path | None = normalized.plugin_root
    else:
        plugin_root, plugin_err = _resolve_default_antigravity_plugin_root()
        if plugin_err is not None or plugin_root is None:
            print(
                f"pact: {plugin_err or 'plugin root unresolved; pass --plugin-root or set PACT_PLUGIN_ROOT'}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
    try:
        result = install_antigravity(
            plugin_root,
            scope=normalized.scope,
            target=normalized.target,
            antigravity_home=normalized.antigravity_home,
            mode=getattr(args, "mode", None),
            enforce_gates=getattr(args, "enforce_gate", None),
            default_role=getattr(args, "role", None),
            reset=getattr(args, "reset", False),
            include_mcp=not getattr(args, "no_mcp", False),
            include_skills=not getattr(args, "no_skills", False),
            python=normalized.python,
            state_root=normalized.state_root,
        )
    except (AntigravityInstallError, PactHarnessError, OSError) as exc:
        print(f"pact: {_forge_display_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    print(f"installed antigravity plugin ({result.scope})")
    print(f"plugin dir  : {result.plugin_dir}")
    print(f"config      : {result.config_path}")
    print(f"hooks       : {result.hooks_path}")
    print(f"rules       : {result.rules_path}")
    print(f"mcp         : {result.mcp_config_path or 'disabled (--no-mcp)'}")
    print(f"mode        : {result.mode}")
    if result.mode == "enforce":
        non_enforced = [
            f"{gate}={gate_mode}"
            for gate, gate_mode in sorted(result.gates.items())
            if gate_mode in ("shadow", "off")
        ]
        if non_enforced:
            enforcing_text = f"all matrix gates except {', '.join(non_enforced)}"
        else:
            enforcing_text = "all matrix gates"
    elif result.mode == "off":
        enforcing_text = "nothing"
    else:
        effective_shadow_enforced = sorted(
            (
                set(result.enforce_gates)
                - {g for g, m in result.gates.items() if m in ("shadow", "off")}
            )
            | {g for g, m in result.gates.items() if m == "enforce"}
        )
        enforcing_text = ", ".join(effective_shadow_enforced) or "nothing"
    print(f"enforcing   : {enforcing_text}")
    if result.gates:
        gates_text = ", ".join(
            f"{gate}={gate_mode}" for gate, gate_mode in sorted(result.gates.items())
        )
        print(f"gates       : {gates_text}")
    else:
        print("gates       : (none)")
    print(f"role        : {result.default_role}")
    if result.state_root is not None:
        print(f"state root  : {result.state_root}")
    if result.warm_socket is not None:
        print(f"warm socket : {result.warm_socket}")
    print(
        "contents    : "
        f"{len(result.agents)} agents, "
        f"{len(result.command_skills)} command skills, "
        f"{len(result.vendored_skills)} vendored skills"
    )
    for name in result.skipped_skills:
        print(f"skipped     : {name}")
    for note in result.notes:
        if note.startswith("warning:"):
            print(f"warning     : {note[len('warning:'):].strip()}")
        else:
            print(f"note        : {note}")
    print("next        : agy --agent pact-orchestrator")
    return EXIT_OK


def _cmd_uninstall_antigravity(args: argparse.Namespace) -> int:
    """Remove a native Antigravity plugin installed by this harness."""
    from .install.antigravity import (
        PLUGIN_NAME,
        AntigravityInstallError,
        uninstall_antigravity,
    )

    scope_error = _validate_antigravity_scope_args(args, verb="uninstall")
    if scope_error is not None:
        return scope_error

    scope = getattr(args, "scope", "global")
    effective_target: Path | None = None
    antigravity_home: Path | None = None
    if scope == "global":
        raw_agy_home = getattr(args, "antigravity_home", None)
        if raw_agy_home is not None:
            antigravity_home, home_err = _validate_antigravity_cli_path(
                raw_agy_home,
                "--antigravity-home",
                leaf_parts=("plugins", PLUGIN_NAME),
            )
            if home_err is not None:
                print(f"pact: {home_err}", file=sys.stderr)
                return EXIT_PROBLEM
        else:
            raw_env_agy_home = os.environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
            if _has_unsafe_path_controls(raw_env_agy_home):
                print(
                    "pact: ANTIGRAVITY_CONFIG_DIR must not contain NUL or control/bidi characters: "
                    f"{_forge_display_text(raw_env_agy_home)}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
            if raw_env_agy_home.strip():
                antigravity_home, env_err = _validate_antigravity_cli_path(
                    raw_env_agy_home,
                    "ANTIGRAVITY_CONFIG_DIR",
                    leaf_parts=("plugins", PLUGIN_NAME),
                )
                if env_err is not None:
                    print(f"pact: {env_err}", file=sys.stderr)
                    return EXIT_PROBLEM
    elif scope == "workspace":
        raw_target = getattr(args, "target", None)
        target_arg = "." if raw_target is None else raw_target
        effective_target, target_err = _validate_antigravity_cli_path(
            target_arg,
            "--target",
            leaf_parts=(".agents", "plugins", PLUGIN_NAME),
        )
        if target_err is not None:
            print(f"pact: {target_err}", file=sys.stderr)
            return EXIT_PROBLEM

    try:
        result = uninstall_antigravity(
            scope=scope,
            target=effective_target,
            antigravity_home=antigravity_home,
        )
    except (AntigravityInstallError, PactHarnessError, OSError) as exc:
        print(f"pact: {_forge_display_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    print(f"uninstalled antigravity plugin ({result.scope})")
    print(f"plugin dir  : {result.plugin_dir}")
    print(f"removed     : {'yes' if result.removed else 'no'}")
    for note in result.notes:
        print(f"note        : {note}")
    return EXIT_OK


def _cmd_install(args: argparse.Namespace) -> int:
    """Install the bridge into a host platform."""
    from .install.dsh import InstallError, install_dsh, is_gui_profile

    normalized_ag_args: _NormalizedAntigravityInstallArgs | None = None
    ag_venv_state_root: Path | None = None
    if args.platform == "antigravity":
        scope_error = _validate_antigravity_scope_args(args, verb="install")
        if scope_error is not None:
            return scope_error
        normalized_ag_args, preflight_err = _preflight_antigravity_install_args(args)
        if preflight_err is not None or normalized_ag_args is None:
            print(f"pact: {preflight_err or 'invalid install arguments'}", file=sys.stderr)
            return EXIT_PROBLEM
        if getattr(args, "venv", False):
            ag_venv_state_root, venv_preflight_err = _preflight_antigravity_venv_state(
                args, normalized=normalized_ag_args
            )
            if venv_preflight_err is not None:
                print(f"pact: {venv_preflight_err}", file=sys.stderr)
                return EXIT_PROBLEM

    if getattr(args, "venv", False):
        from .install.venv import VenvError, ensure_venv, venv_root

        if args.platform == "antigravity" and ag_venv_state_root is not None:
            venv_state = ag_venv_state_root
        elif getattr(args, "state_root", None):
            try:
                venv_state = Path(args.state_root).expanduser()
            except (OSError, RuntimeError, ValueError) as exc:
                print(
                    f"pact: --state-root cannot expand home directory: {_forge_display_text(str(exc))}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
        else:
            try:
                venv_state = resolve_state_root(adapter=args.platform).path
            except (OSError, RuntimeError, ValueError) as exc:
                print(
                    f"pact: cannot resolve state root: {_forge_display_text(str(exc))}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
        try:
            venv = ensure_venv(venv_root(state_root=venv_state))
        except (VenvError, OSError, RuntimeError, ValueError) as exc:
            print(f"pact: {_forge_display_text(str(exc))}", file=sys.stderr)
            return EXIT_PROBLEM
        state_word = "created" if venv.created else "reused"
        line = f"venv {state_word}: {venv.path} ({venv.python_version or 'unknown'})"
        print(line, file=sys.stderr if args.json else sys.stdout)

    if args.platform == "antigravity":
        return _cmd_install_antigravity(args, normalized=normalized_ag_args)
    if args.platform == "generic":
        return _cmd_install_generic(args)
    if args.platform == "claude-code":
        return _cmd_install_claude_code(args)
    if args.platform == "kimi-code":
        return _cmd_install_kimi_code(args)
    if args.platform != "dsh":
        print(f"pact: install for {args.platform!r} is not implemented yet", file=sys.stderr)
        return EXIT_PROBLEM
    from .install.modes import ModeTableError

    try:
        result = install_dsh(
            profile=args.profile,
            dsh_home=Path(args.dsh_home) if args.dsh_home else None,
            mode=args.mode,
            enforce_gates=args.enforce_gate,
            reset=args.reset,
            cli=args.dsh_cli,
            register=not args.no_register,
            base_profile=None if args.no_base_profile else args.base_profile,
        )
    except ModeTableError as exc:
        # A refused profile/id argument is a usage error, not a failed install.
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (InstallError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"installed {args.platform} into profile {result.profile!r}")
        print(f"profile dir : {result.profile_dir}")
        print(f"patch       : {result.patch_path}")
        print(f"mode        : {result.mode}")
        print(f"enforcing   : {', '.join(result.enforce_gates) or 'nothing'}")
        for note in result.notes:
            print(f"note        : {note}")
        if is_gui_profile(result.profile):
            # G-19: the desktop profile is app-managed; telling the user to dump
            # it from the CLI is exactly the boot the design forbids.
            print("next        : restart DeepSeek Harness to pick up the profile patch")
        else:
            print("next        : dsh --profile " + result.profile + " --dump-config | grep pact-dsh")
    return EXIT_OK


def _cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove the bridge from a host platform."""
    from .install.dsh import InstallError, uninstall_dsh

    if args.platform == "antigravity":
        return _cmd_uninstall_antigravity(args)
    if args.platform == "generic":
        return _cmd_uninstall_generic(args)
    if args.platform == "claude-code":
        return _cmd_uninstall_claude_code(args)
    if args.platform == "kimi-code":
        return _cmd_uninstall_kimi_code(args)
    if args.platform != "dsh":
        print(f"pact: uninstall for {args.platform!r} is not implemented yet", file=sys.stderr)
        return EXIT_PROBLEM
    try:
        result = uninstall_dsh(
            profile=args.profile,
            dsh_home=Path(args.dsh_home) if args.dsh_home else None,
            cli=args.dsh_cli,
            unregister=not args.no_unregister,
        )
    except (InstallError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"uninstalled {args.platform} from profile {result.profile!r}")
        print(f"patch       : {result.patch_path}")
        print(f"block       : {'removed' if result.block_removed else 'not present'}")
        for note in result.notes:
            print(f"note        : {note}")
    return EXIT_OK


def _cmd_mode(args: argparse.Namespace) -> int:
    """Read or edit the per-gate enforcement table in the DSH profile."""
    from .conformance.gates import (
        GateMatrixError,
        evaluate_matrix,
        harness_matrix_path,
        load_matrix,
    )
    from .install.dsh import resolve_dsh_home
    from .install.modes import (
        MODES,
        ModeTableError,
        edit_profile_table,
        read_profile_table,
        resolve_target,
        validate_gate_id,
    )

    adapter = args.adapter or "dsh"
    if adapter != "dsh":
        print(f"pact: pact mode supports only the dsh adapter, not {adapter!r}", file=sys.stderr)
        return EXIT_USAGE

    changes: dict[str, str] = {}
    if args.gate and args.all is not None:
        print("pact: --all cannot be combined with --gate", file=sys.stderr)
        return EXIT_USAGE
    for spec in args.gate or []:
        gate, separator, value = spec.partition("=")
        if not separator or not gate.strip() or not value.strip():
            print(f"pact: expected --gate ID=MODE, got {spec!r}", file=sys.stderr)
            return EXIT_USAGE
        value = value.strip()
        if value not in MODES:
            print(f"pact: mode must be one of {', '.join(sorted(MODES))}, got {value!r}", file=sys.stderr)
            return EXIT_USAGE
        changes[gate.strip()] = value
    all_mode = args.all
    if all_mode is not None and all_mode not in MODES:
        print(f"pact: mode must be one of {', '.join(sorted(MODES))}, got {all_mode!r}", file=sys.stderr)
        return EXIT_USAGE

    matrix = None
    matrix_error: str | None = None
    root = find_harness_root()
    if root is not None:
        try:
            matrix = load_matrix(harness_matrix_path(root))
        except GateMatrixError as exc:
            matrix_error = str(exc)
    else:
        matrix_error = "harness root not found; enter a harness checkout to validate gate ids"
    # Format/reserved-key validation comes first (even without a matrix): a
    # colliding id must be refused with its own message, not "unknown gate".
    for gate in changes:
        try:
            validate_gate_id(gate)
        except ModeTableError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_USAGE
    if matrix is not None:
        known = matrix.gate_ids()
        for gate in changes:
            if gate not in known:
                print(f'pact: unknown gate "{gate}"; known: {", ".join(known)}', file=sys.stderr)
                return EXIT_USAGE

    home = Path(args.dsh_home) if args.dsh_home else resolve_dsh_home()
    try:
        target = resolve_target(home, args.profile)
    except ModeTableError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_USAGE

    editing = bool(changes) or all_mode is not None
    if editing:
        if matrix is None:
            print(
                f"pact: note: gate matrix unavailable ({matrix_error}); "
                "gate ids are not validated against the matrix",
                file=sys.stderr,
            )
        protected_gates = (
            tuple(row.gate for row in matrix.rows if row.parity == "proven")
            if matrix is not None
            else ()
        )
        try:
            outcome = edit_profile_table(
                target,
                changes,
                all_mode=all_mode,
                matrix_ids=matrix.gate_ids() if matrix is not None else None,
                dry_run=args.dry_run,
                force=args.force,
                protected_gates=protected_gates,
            )
        except ModeTableError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_USAGE
        if args.json:
            print(json.dumps(outcome.to_dict(), indent=2, sort_keys=True))
        else:
            print(f"profile     : {outcome.profile}")
            print(f"patch       : {outcome.patch_path}")
            for line in outcome.diff or ("(no change)",):
                print(line)
            print(
                "dry run     : nothing written"
                if outcome.dry_run
                else "written     : gates table updated"
            )
        return EXIT_OK

    table = read_profile_table(target)
    if table is None:
        print(
            f"pact: no pact-harness block in {target.patch_path}; "
            f"run pact install dsh --profile {target.profile}",
            file=sys.stderr,
        )
        return EXIT_USAGE

    activation: dict[str, Any] | None = None
    state = resolve_state_root(adapter=adapter)
    activation_path = state.path / "pact-harness" / "dsh-activation.json"
    if activation_path.is_file():
        try:
            loaded = json.loads(activation_path.read_text(encoding="utf-8"))
            activation = loaded if isinstance(loaded, dict) else None
        except (OSError, ValueError):
            activation = None

    rows: list[Any] = []
    failures: Sequence[str] = ()
    warnings: Sequence[str] = ()
    if matrix is not None:
        gate_env = dict(os.environ)
        if isinstance(activation, dict):
            vendor_modes = activation.get("vendorModes")
            if isinstance(vendor_modes, dict):
                gate_env.update(
                    {
                        str(key): str(value)
                        for key, value in vendor_modes.items()
                        if isinstance(key, str) and isinstance(value, str)
                    }
                )
        report = evaluate_matrix(
            matrix,
            profile=table.settings(),
            activation=activation,
            env=gate_env,
        )
        rows = list(report.rows)
        failures = report.failures
        warnings = report.warnings

    if args.json:
        if matrix is None:
            gate_rows = [
                {
                    "gate": gate,
                    "mode": mode,
                    "source": "profile",
                    "event": [],
                    "control": None,
                    "parity": None,
                    "eligible": None,
                }
                for gate, mode in sorted(table.gates.items())
            ]
        else:
            gate_rows = [row.to_dict() for row in rows]
        payload: dict[str, object] = {
            "adapter": adapter,
            "profile": table.profile,
            "patch_path": str(table.patch_path),
            "source": "profile" if table.gates else "default",
            "mode": table.mode,
            "enforceGates": list(table.enforce_gates),
            "gates": gate_rows,
            "failures": list(failures),
            "warnings": list(warnings),
        }
        if matrix is None:
            payload["matrix"] = None
            payload["note"] = matrix_error
        print(json.dumps(payload, indent=2, sort_keys=True))
        return EXIT_PROBLEM if failures else EXIT_OK

    print(f"profile    : {table.profile} ({table.patch_path})")
    enforce_text = ", ".join(table.enforce_gates) if table.enforce_gates else "(none)"
    print(f"global     : mode {table.mode}, enforceGates: {enforce_text}")
    if matrix is None:
        print(f"matrix     : unavailable ({matrix_error})")
        print(f"{'gate':28} mode      source")
        for gate, mode in sorted(table.gates.items()):
            print(f"  {gate:26} {mode:8} profile")
        return EXIT_OK
    print(
        f"{'gate':28} {'event':22} {'control':7} {'mode':8} {'source':12} "
        f"{'parity':8} eligible"
    )
    for row in rows:
        events = " / ".join(row.events)
        print(
            f"  {row.gate:26} {events:22} {row.control:7} {row.mode:8} "
            f"{row.source:12} {row.parity:8} {'yes' if row.eligible else 'no'}"
        )
    for failure in failures:
        print(f"problem: {failure}", file=sys.stderr)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return EXIT_PROBLEM if failures else EXIT_OK


def _cmd_event(args: argparse.Namespace) -> int:
    """Evaluate one pact.event.v1 document from stdin and print its envelope."""
    from .adapters.registry import get_adapter
    from .contract import EventV1
    from .engine import config_for, evaluate

    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"pact: event stdin is not JSON: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    event = EventV1.from_dict(payload)
    adapter = get_adapter(args.adapter)
    event_plugin_root: Path | None = None
    if args.plugin_root:
        try:
            event_plugin_root = expand_tilde_path_strict(args.plugin_root)
        except (ValueError, RuntimeError, OSError) as exc:
            print(
                f"pact: invalid --plugin-root: {_forge_display_text(str(exc), bound=240)}",
                file=sys.stderr,
            )
            return EXIT_USAGE
    event_state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    config = config_for(
        adapter_id=args.adapter,
        plugin_root=event_plugin_root,
        state_root=event_state_root,
        python=args.python,
        base_env=dict(os.environ),
    )
    envelope = evaluate(event, config, adapter=adapter)
    print(json.dumps(envelope.to_dict(), ensure_ascii=False, separators=(",", ":")))
    return EXIT_OK


def _cmd_conformance(args: argparse.Namespace) -> int:
    """Run every registration against the corpus and report."""
    from .conformance.suite import run_conformance

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    extra_frames = ()
    recorded = getattr(args, "upstream_corpus", None)
    if recorded:
        from .conformance.upstream_corpus import UpstreamCorpusError, load_recorded_frames

        try:
            extra_frames = load_recorded_frames(Path(recorded))
        except UpstreamCorpusError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
    try:
        report = run_conformance(
            plugin_root,
            adapter_id=args.adapter,
            python=args.python,
            state_root=state_root,
            extra_frames=extra_frames,
        )
    except PactHarnessError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    parity = None
    if getattr(args, "parity", False):
        from .conformance.parity import run_parity

        try:
            parity = run_parity(
                plugin_root,
                adapter_id=args.adapter,
                python=args.python,
                extra_frames=extra_frames,
            )
        except PactHarnessError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
    if args.json:
        payload = report.to_dict()
        if parity is not None:
            payload["parity"] = parity.to_dict()
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"conformance  : {len(report.checks)} checks across {len(report.frames)} frames")
        print(
            "registrations: "
            f"{report.exercised}/{report.total_registrations} exercised"
        )
        print(f"failures     : {len(report.failures)}")
        for failure in report.failures:
            print(f"  failed: {failure}")
        for key in report.uncovered:
            print(f"  uncovered: {key}")
        if parity is not None:
            print(
                f"byte parity  : {len(parity.cells)} cells across {parity.frames} frames, "
                f"{parity.mismatched} mismatch(es)"
            )
            for failure in parity.failures:
                print(f"  diverged: {failure}")
    if not report.ok:
        return EXIT_PROBLEM
    if parity is not None and not parity.ok:
        return EXIT_PROBLEM
    return EXIT_OK


def _cmd_playbook_build(args: argparse.Namespace) -> int:
    """Compile PACT's artifacts for one platform."""
    from .playbook.compile import PlaybookError, compile_playbook
    from .vendor import VendorError, load_pin

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    pact_version = ""
    commit = ""
    harness = find_harness_root()
    if harness is not None:
        try:
            pin = load_pin(harness)
            pact_version = pin.pact_version
            commit = pin.commit
        except VendorError:
            pass
    try:
        playbook = compile_playbook(
            plugin_root,
            platform=args.platform,
            pact_version=pact_version,
            commit=commit,
        )
    except PlaybookError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM

    destination = Path(args.out)
    if destination.is_dir() or destination.suffix != ".json":
        destination.mkdir(parents=True, exist_ok=True)
        destination = destination / "playbook.json"
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(playbook.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if args.json:
        print(
            json.dumps(
                {
                    "out": str(destination),
                    "platform": playbook.platform,
                    "counts": playbook.to_dict()["counts"],
                    "notes": list(playbook.notes),
                    "warnings": list(playbook.warnings),
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        counts = playbook.to_dict()["counts"]
        print(f"playbook     : {destination}")
        print(f"platform     : {playbook.platform}")
        print(
            "contents     : "
            f"{counts['personas']} personas, {counts['commands']} commands, "
            f"{counts['skills']} skills, {counts['protocols']} protocols"
        )
        # G-15 follow-up: informational exclusions live on the notes channel, so
        # the build output must surface them instead of silently dropping them.
        for note in playbook.notes:
            print(f"note         : {note}")
        for warning in playbook.warnings:
            print(f"warning      : {warning}")
    return EXIT_OK


def _plugin_root_from(value: str | None) -> Path | None:
    """Resolve an explicit --plugin-root, accepting a repository or a plugin dir.

    A caller who clones upstream points at the repository, whose plugin lives in
    a directory of the same name. Accepting both means the flag matches what the
    caller sees in their editor. Explicit tilde prefixes expand strictly via
    ``expand_tilde_path_strict()`` (matching ``resolve_plugin_root()``).
    """
    if value:
        return plugin_dir(expand_tilde_path_strict(value))
    return resolve_plugin_root()


def _resolve_cli_plugin_root(
    value: str | None,
    *,
    missing_message: str = (
        "pact: plugin root unresolved; pass --plugin-root or set PACT_PLUGIN_ROOT"
    ),
) -> tuple[Path | None, int | None]:
    """Resolve a CLI plugin root, mapping explicit flag errors to EXIT_USAGE and env errors to EXIT_PROBLEM."""
    try:
        plugin_root = _plugin_root_from(value)
    except (ValueError, RuntimeError, OSError) as exc:
        if value:
            print(
                f"pact: invalid --plugin-root: {_forge_display_text(str(exc), bound=240)}",
                file=sys.stderr,
            )
            return None, EXIT_USAGE
        print(
            f"pact: invalid PACT_PLUGIN_ROOT: {_forge_display_text(str(exc), bound=240)}",
            file=sys.stderr,
        )
        return None, EXIT_PROBLEM
    if plugin_root is None:
        print(missing_message, file=sys.stderr)
        return None, EXIT_PROBLEM
    return plugin_root, None


def _resolve_cli_state_root(value: str | None) -> tuple[Path | None, int | None]:
    """Expand an explicit CLI --state-root strictly via ``expand_tilde_path_strict()``."""
    if not value:
        return None, None
    try:
        return expand_tilde_path_strict(value), None
    except (ValueError, RuntimeError, OSError) as exc:
        print(
            f"pact: invalid --state-root: {_forge_display_text(str(exc), bound=240)}",
            file=sys.stderr,
        )
        return None, EXIT_USAGE


def _load_surface_document(reference: str) -> dict[str, Any]:
    """Load a manifest from a JSON file or extract one from a tree."""
    from .upstream.inspect import inspect_surface
    from .vendor import VendorError, load_pin

    path = Path(reference)
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{reference}: manifest is not an object")
        return raw
    plugin_root = plugin_dir(path)
    version = commit = tag = ""
    harness = find_harness_root()
    if harness is not None:
        try:
            pin = load_pin(harness)
            version, commit, tag = pin.pact_version, pin.commit, pin.tag or ""
        except VendorError:
            pass
    return inspect_surface(plugin_root, pact_version=version, commit=commit, tag=tag).to_dict()


def _cmd_upstream_check(args: argparse.Namespace) -> int:
    """Report how far the pin is from the latest upstream release."""
    from .upstream.check import check_release
    from .vendor import VendorError, load_pin

    harness = find_harness_root()
    if harness is None:
        print("pact: harness root not found", file=sys.stderr)
        return EXIT_PROBLEM
    try:
        pin = load_pin(harness)
    except VendorError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    report = check_release(pin, repository=args.repository)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    elif not report.checked:
        print(f"upstream check failed: {report.error}", file=sys.stderr)
    else:
        print(f"pinned       : {report.pinned_version} ({report.pinned_commit[:12]})")
        print(f"latest       : {report.latest_version} ({report.latest_tag})")
        print(f"behind       : {report.behind}")
        for tag in report.newer_tags[:10]:
            print(f"  newer: {tag}")
    return EXIT_OK if report.checked or args.json else EXIT_PROBLEM


def _cmd_upstream_diff(args: argparse.Namespace) -> int:
    """Classify the difference between two surface documents."""
    from .upstream.diff import Level, diff_surfaces

    try:
        old = _load_surface_document(args.old)
        new = _load_surface_document(args.new)
    except (OSError, ValueError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    report = diff_surfaces(old, new)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"level        : {report.level.value} ({'automatic' if report.automatic else 'needs work'})")
        print(f"differences  : {len(report.differences)}")
        for difference in report.differences:
            detail = f" — {difference.detail}" if difference.detail else ""
            print(f"  {difference.level.value} {difference.kind}: {difference.identity}{detail}")
        facts = report.facts
        print(
            "registrations: "
            f"{facts['registrations']['old']} -> {facts['registrations']['new']}"
        )
    return EXIT_PROBLEM if report.level is Level.L4 else EXIT_OK


def _cmd_upstream(args: argparse.Namespace) -> int:
    """Inspect or verify the upstream surface."""
    from .upstream.inspect import InspectError, inspect_surface
    from .upstream.verify import verify_surface
    from .vendor import VendorError, load_pin

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    pact_version = ""
    commit = ""
    tag = ""
    harness = find_harness_root()
    if harness is not None:
        try:
            pin = load_pin(harness)
            pact_version, commit, tag = pin.pact_version, pin.commit, pin.tag or ""
        except VendorError:
            pass
    try:
        surface = inspect_surface(
            plugin_root, pact_version=pact_version, commit=commit, tag=tag
        )
    except InspectError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM

    if args.action == "inspect":
        document = surface.to_dict()
        if getattr(args, "portable", False):
            # A committed manifest should not carry the machine it was built on.
            document["plugin_root"] = "<plugin>"
        if args.out:
            destination = Path(args.out)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            print(f"surface      : {destination}")
            registry = document["registry"]
            print(
                "contents     : "
                f"{registry['registrations']} registrations, {registry['events']} events, "
                f"{registry['modules']} modules, {len(document['env_reads'])} env reads, "
                f"{len(document['artifacts'])} artifacts"
            )
        else:
            print(json.dumps(document, indent=2, sort_keys=True))
        return EXIT_OK

    report = verify_surface(surface, allow_unknown_env=getattr(args, "allow_unknown_env", False))
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        facts = report.facts
        print(f"registrations: {facts.get('registrations')}")
        print(f"env reads    : {facts.get('env_reads')}")
        print(f"artifacts    : {facts.get('artifacts')}")
        print(f"errors       : {len(report.errors)}")
        for item in report.errors:
            print(f"  error: {item}")
        for item in report.warnings:
            print(f"  warning: {item}")
    return EXIT_OK if report.ok else EXIT_PROBLEM


def _cmd_hook(args: argparse.Namespace) -> int:
    """Run one hook against one frame and print what it did."""
    from .adapters.base import AdapterContext
    from .adapters.registry import get_adapter
    from .contract import EventV1
    from .runtime.abi import run_hook
    from .runtime.registry import HookRegistry
    from .runtime.vocabulary import inject_target_for

    raw = sys.stdin.read()
    try:
        frame = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"pact: stdin is not JSON: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if not isinstance(frame, dict):
        print("pact: stdin must be a JSON object", file=sys.stderr)
        return EXIT_PROBLEM
    adapter = get_adapter(args.adapter)
    if "kind" in frame and "adapter" in frame:
        try:
            event = EventV1.from_dict(frame)
        except PactHarnessError as exc:
            print(f"pact: not a pact.event.v1 document: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
    else:
        try:
            event = adapter.normalize(frame)
        except Exception as exc:  # noqa: BLE001 -- a bad frame is a usage error
            print(f"pact: frame is neither pact.event.v1 nor a native event: {exc}", file=sys.stderr)
            return EXIT_PROBLEM

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    from .engine import manifest_event_for, tool_name_for

    manifest_event = manifest_event_for(event.kind)
    registry = HookRegistry.from_plugin_root(plugin_root)
    wanted = args.hook_id.removesuffix(".py")
    tool_name = tool_name_for(event)
    candidates = [
        registration
        for registration in registry.for_event(manifest_event, tool_name=tool_name)
        if registration.hook == wanted or registration.script.stem == wanted
    ]
    if not candidates:
        # Degenerate frames (upstream's own adversarial tests send these) can
        # yield a tool name that matches no matcher group, or none at all. The
        # host only runs a matcher-gated hook when its matcher already matched,
        # so running the named registration is the faithful thing to do;
        # refusing here would diverge from running the hook directly.
        candidates = [
            registration
            for registration in registry.for_event(manifest_event)
            if registration.hook == wanted or registration.script.stem == wanted
        ]
    if not candidates:
        modules = ", ".join(registry.modules())
        print(
            f"pact: no registration named {args.hook_id!r} on {manifest_event}; modules: {modules}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    registration = candidates[0]
    explicit_state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    state_root = (
        explicit_state_root
        if explicit_state_root is not None
        else resolve_state_root(adapter=args.adapter).path
    )
    # The shim must be transparent: a directive tells Claude Code to run
    # "python3 <script>", and the shim was started by that python3, so its child
    # runs on the same interpreter. Resolving independently could pick another
    # Python, which shows up as a byte difference the moment a hook reports it.
    interpreter = args.python or sys.executable
    context = AdapterContext(
        plugin_root=plugin_root,
        state_root=state_root,
        python=interpreter,
        base_env=dict(os.environ),
    )
    legacy = adapter.legacy_stdin(event)
    env = adapter.hook_env(event, context)
    run = run_hook(
        registration,
        legacy.data,
        env=env.values,
        python=interpreter,
        cwd=event.session.cwd,
        inject_target=inject_target_for(event.kind),
    )
    if args.passthrough:
        # The bridged mode is a shim, so it must not be a translator: the hook's
        # bytes and exit code pass through untouched.
        sys.stdout.buffer.write(run.result.stdout)
        sys.stdout.buffer.flush()
        sys.stderr.buffer.write(run.result.stderr)
        sys.stderr.buffer.flush()
        return int(run.result.exit) if run.result.exit is not None else EXIT_PROBLEM
    if args.raw:
        payload: dict[str, Any] = {
            "hook": registration.hook,
            "event": registration.event,
            "exit": run.result.exit,
            "duration_ms": run.result.duration_ms,
            "stdout": run.result.stdout_text,
            "stderr": run.result.stderr_text,
        }
    else:
        payload = run.to_dict()
    print(json.dumps(payload, indent=2, sort_keys=True))
    return EXIT_OK if run.decoded.problem is None else EXIT_PROBLEM


def _cmd_migrate_state(args: argparse.Namespace) -> int:
    """Move one state root to another, refusing partial moves."""
    import shutil

    adapter = args.adapter or detect_adapter()
    source = (
        Path(args.from_dir).expanduser()
        if args.from_dir
        else resolve_state_root(adapter=adapter).path
    )
    target = Path(args.to).expanduser()
    if not source.is_dir():
        print(f"pact: nothing to migrate: {source} does not exist")
        return EXIT_OK
    try:
        source_resolved = source.resolve()
        target_resolved = target.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        print(
            f"pact: cannot resolve migrate-state path: {_forge_display_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    # A-B2: if the pinned memory path is a compat symlink into this state root,
    # the move would leave it dangling. Record where it points (relative) and
    # re-point it atomically after the move.
    pinned = resolve_memory_dir() / "memory.db"
    link_relative: Path | None = None
    if pinned.is_symlink():
        try:
            link_relative = pinned.resolve().relative_to(source_resolved)
        except (OSError, RuntimeError, ValueError):
            link_relative = None
    if (
        target_resolved == source_resolved
        or source_resolved in target_resolved.parents
        or target_resolved in source_resolved.parents
    ):
        print("pact: source and target must not contain one another", file=sys.stderr)
        return EXIT_PROBLEM
    entries = sorted(source.iterdir())
    conflicts = [entry.name for entry in entries if (target / entry.name).exists()]
    if conflicts:
        print(
            "pact: refusing a partial move; target already has: " + ", ".join(conflicts),
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    if args.dry_run:
        print(f"would move {len(entries)} entries: {source} -> {target}")
        for entry in entries:
            print(f"  {entry.name}")
        return EXIT_OK
    target.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        shutil.move(str(entry), str(target / entry.name))
    if not any(source.iterdir()):
        source.rmdir()
    if link_relative is not None:
        moved_store = target_resolved / link_relative
        if not moved_store.is_file():
            print(
                f"pact: MIGRATE_STATE_LINK_FAILED: the moved memory store is missing at {moved_store}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        try:
            old_link = str(pinned.resolve())
        except (OSError, RuntimeError, ValueError) as exc:
            fallback_link: str | None = None
            if pinned.is_symlink():
                try:
                    fallback_link = os.readlink(pinned)
                except OSError:
                    fallback_link = None
            if not fallback_link:
                print(
                    "pact: MIGRATE_STATE_LINK_FAILED: cannot resolve existing compat link: "
                    f"{_forge_display_text(str(exc), bound=1024)}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
            old_link = fallback_link
        try:
            temporary = pinned.with_name(pinned.name + ".tmp")
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            os.symlink(str(moved_store), temporary)
            os.replace(temporary, pinned)
            if os.stat(pinned).st_ino != os.stat(moved_store).st_ino:
                raise OSError("the re-pointed compat link does not resolve to the moved store")
            plugin_root = _plugin_root_from(getattr(args, "plugin_root", None))
            if plugin_root is not None:
                from .memory import CliMemoryBackend

                status = CliMemoryBackend(
                    plugin_root=plugin_root, state_root=target_resolved
                ).status()
                if not status.exists or Path(status.location).resolve() != pinned.parent.resolve():
                    raise OSError(
                        "memory status does not resolve the moved store "
                        f"(location={status.location}, exists={status.exists})"
                    )
        except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
            try:
                restore = pinned.with_name(pinned.name + ".restore.tmp")
                try:
                    restore.unlink()
                except FileNotFoundError:
                    pass
                os.symlink(old_link, restore)
                os.replace(restore, pinned)
            except OSError:
                pass
            print(
                f"pact: MIGRATE_STATE_LINK_FAILED: {_forge_display_text(str(exc), bound=1024)}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        print(f"compat link re-pointed: {pinned} -> {moved_store}")
    print(f"moved {len(entries)} entries: {source} -> {target}")
    return EXIT_OK


def _cmd_migrate_memory(args: argparse.Namespace) -> int:
    """Migrate the home-pinned memory database into PACT_HOME (G-12)."""
    from .memory import CliMemoryBackend, MemoryBackendError
    from .memory_migration import (
        MemoryMigrationError,
        apply_migration,
        plan_migration,
        rollback_migration,
    )

    if args.apply and args.dry_run:
        print("pact: --apply and --dry-run are mutually exclusive", file=sys.stderr)
        return EXIT_USAGE
    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    adapter = args.adapter or detect_adapter()
    state = resolve_state_root(adapter=adapter)
    backend = CliMemoryBackend(
        plugin_root=plugin_root,
        python=args.python or "",
        state_root=state.path,
    )
    target = Path(args.to).expanduser() if args.to else None
    source_file = Path(args.from_file).expanduser() if args.from_file else None
    try:
        if args.rollback:
            report = rollback_migration(
                backup_dir=Path(args.rollback).expanduser(),
                backend=backend,
                apply=args.apply,
            )
        elif args.apply:
            report = apply_migration(
                target=target,
                source_file=source_file,
                backend=backend,
                state_root=state.path,
            )
        else:
            report = plan_migration(
                target=target,
                source_file=source_file,
                backend=backend,
                state_root=state.path,
            )
    except (MemoryMigrationError, MemoryBackendError) as exc:
        code = getattr(exc, "code", "")
        prefix = f"{code}: " if code else ""
        print(f"pact: {prefix}{exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    label = "dry run (nothing written)" if not report.applied else "applied"
    print(f"migrate-memory: {report.mode} {label}")
    rows = (
        ("source", report.source),
        ("pinned", report.pinned),
        ("canonical", report.canonical),
        ("backup", report.backup_dir),
        ("size", f"{report.size_bytes} bytes" if report.size_bytes is not None else None),
        ("sha256", report.sha256),
        ("free", f"{report.free_bytes} bytes" if report.free_bytes is not None else None),
        ("integrity", report.integrity_ok),
        ("rows", report.total_count),
    )
    for key, value in rows:
        if value is not None:
            print(f"  {key:9}: {value}")
    if report.rollback_command:
        print(f"  rollback : {report.rollback_command}")
    for note in report.notes:
        print(f"  note     : {note}")
    return EXIT_OK


def _cmd_install_kimi_code(args: argparse.Namespace) -> int:
    from .install.kimi_code import KimiCodeInstallError, install_kimi_code

    mode = args.mode
    if mode is not None and mode not in {"shadow", "enforce"}:
        print("pact: kimi-code mode must be shadow or enforce", file=sys.stderr)
        return EXIT_USAGE
    try:
        result = install_kimi_code(
            source=Path(args.adapter_root) if getattr(args, "adapter_root", None) else None,
            kimi_home=Path(args.kimi_home) if getattr(args, "kimi_home", None) else None,
            state_root=Path(args.state_root) if getattr(args, "state_root", None) else None,
            mode=mode,
            python=getattr(args, "python", None),
            main_agent=(
                "" if getattr(args, "main_agent", None) == "none"
                else getattr(args, "main_agent", None)
            ),
        )
    except (KimiCodeInstallError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"installed kimi-code in {result.mode} mode")
        print(f"Kimi home   : {result.kimi_home}")
        print(f"state root  : {result.state_root}")
        print(f"plugin root : {result.plugin_root}")
        print(f"MCP config  : {result.mcp_config}")
        print(f"Python      : {result.python}")
        print(f"main agent  : {result.main_agent or 'host default'}")
        print(f"assets      : {result.installed} tracked")
        for path in result.preserved:
            print(f"preserved   : {path}")
        for note in result.notes:
            print(f"note        : {note}")
    return EXIT_OK


def _cmd_uninstall_kimi_code(args: argparse.Namespace) -> int:
    from .install.kimi_code import KimiCodeInstallError, uninstall_kimi_code

    try:
        result = uninstall_kimi_code(
            kimi_home=Path(args.kimi_home) if getattr(args, "kimi_home", None) else None,
            state_root=Path(args.state_root) if getattr(args, "state_root", None) else None,
        )
    except (KimiCodeInstallError, PactHarnessError) as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"uninstalled kimi-code ({result.removed} owned assets removed)")
        print(f"plugin root : {result.plugin_root}")
        for path in result.preserved:
            print(f"preserved   : {path}")
        for note in result.notes:
            print(f"note        : {note}")
    return EXIT_OK


def _cmd_install_claude_code(args: argparse.Namespace) -> int:
    """Report or refuse a Claude Code install."""
    from .runtime.registry import HookRegistry

    mode = args.mode if args.mode in ("native", "bridged") else "native"
    plugin_root, plugin_rc = _resolve_cli_plugin_root(getattr(args, "plugin_root", None))
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    if mode == "bridged":
        from .install.claude_code import ClaudeCodeInstallError, install_bridged

        if not getattr(args, "target", None) or args.target == ".":
            print(
                "pact: bridged mode owns a directory; pass --target DIR",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        try:
            result = install_bridged(Path(args.target), plugin_root)
        except ClaudeCodeInstallError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
        if args.json:
            print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        else:
            print(f"bridged      : {result.target}")
            print(f"commands     : {result.commands} rewritten to call the shim")
            print(f"parity       : {result.parity_cells} cells byte-identical")
            for note in result.notes:
                print(f"note         : {note}")
        return EXIT_OK
    registry = HookRegistry.from_plugin_root(plugin_root)
    print("claude-code native: nothing to install")
    print(f"plugin root  : {plugin_root}")
    print(f"hook registry: {len(registry)} registrations on {len(registry.events)} events")
    print("note         : Claude Code keeps its own hooks; the harness reads the same tree")
    return EXIT_OK


def _cmd_uninstall_claude_code(args: argparse.Namespace) -> int:
    """Remove a bridged install, or report that a native one left nothing."""
    from .install.claude_code import ClaudeCodeInstallError, uninstall_bridged

    target = getattr(args, "target", None)
    if target and target != ".":
        try:
            manifest = uninstall_bridged(Path(target))
        except ClaudeCodeInstallError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
        if getattr(args, "json", False):
            print(json.dumps({"removed": manifest}, indent=2, sort_keys=True))
        else:
            print(f"removed      : {target}")
            print(f"had commands : {manifest.get('commands')}")
        return EXIT_OK
    print("claude-code native: nothing was installed, so there is nothing to remove")
    return EXIT_OK


def _cmd_corpus(args: argparse.Namespace) -> int:
    """Record or replay the corpus verdict matrix."""
    from .conformance.harvest import (
        HarvestError,
        harvest_corpus,
        load_harvest,
        replay_harvest,
        save_harvest,
    )
    from .vendor import VendorError, load_pin

    if args.action == "harvest-upstream":
        from .conformance.upstream_corpus import UpstreamCorpusError, harvest, load_recorded_frames

        try:
            if args.from_recorded:
                frames = load_recorded_frames(Path(args.from_recorded), limit=args.limit)
                document = {
                    "v": 1,
                    "source": "recorded upstream frames",
                    "frames": [
                        {"name": frame.name, "event": frame.event, "frame": frame.frame}
                        for frame in frames
                    ],
                }
                destination = Path(args.out)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
                print(f"corpus       : {destination}")
                print(f"frames       : {len(frames)}")
                return EXIT_OK
            if not args.repo:
                print("pact: harvest-upstream needs --repo or --from-recorded", file=sys.stderr)
                return EXIT_PROBLEM
            harness = find_harness_root()
            recorder = (
                Path(args.recorder)
                if args.recorder
                else (harness or Path.cwd()) / "tools" / "upstream_recorder"
            )
            code, count = harvest(
                Path(args.repo),
                out=Path(args.out),
                recorder=recorder,
                select=args.select,
                limit=args.limit,
            )
            print(f"corpus       : {args.out}")
            print(f"frames       : {count}")
            print(f"pytest exit  : {code}")
            return EXIT_OK if code == 0 else EXIT_PROBLEM
        except UpstreamCorpusError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM

    plugin_root, plugin_rc = _resolve_cli_plugin_root(getattr(args, "plugin_root", None))
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    version = commit = ""
    harness = find_harness_root()
    if harness is not None:
        try:
            pin = load_pin(harness)
            version, commit = pin.pact_version, pin.commit
        except VendorError:
            pass
    try:
        if args.action == "harvest":
            record = harvest_corpus(
                plugin_root, pact_version=version, pact_commit=commit
            )
            destination = save_harvest(Path(args.out), record)
            if args.json:
                print(json.dumps(record.to_dict(), indent=2, sort_keys=True))
            else:
                print(f"baseline     : {destination}")
                print(f"pact         : {version or 'unknown'}")
                print(f"cells        : {len(record.cells)}")
                print(f"hooks        : {len({cell.hook for cell in record.cells})}")
                print(f"frames       : {len({cell.frame for cell in record.cells})}")
            return EXIT_OK
        recorded = load_harvest(Path(args.file))
        report = replay_harvest(plugin_root, recorded, current_version=version)
    except HarvestError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"recorded     : {report.recorded_version or 'unknown'} ({report.cells} cells)")
        print(f"current      : {report.current_version or 'unknown'}")
        print(f"changes      : {len(report.changes)}")
        for change in report.changes[:20]:
            print(f"  changed: {change.key} {change.field}: {change.before!r} -> {change.after!r}")
        for key in report.added:
            print(f"  added  : {key}")
        for key in report.removed:
            print(f"  removed: {key}")
    return EXIT_OK if report.ok else EXIT_PROBLEM


def _cmd_dev(args: argparse.Namespace) -> int:
    """Link, unlink or report a development checkout."""
    from .dev import DevLinkError, link, status, unlink
    from .paths import dev_link_file

    if args.action == "link":
        if not args.plugin:
            print("pact: dev link needs --plugin DIR", file=sys.stderr)
            return EXIT_PROBLEM
        try:
            result = link(Path(args.plugin).expanduser())
        except DevLinkError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
        payload = result.to_dict()
        payload["link_file"] = str(dev_link_file())
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"linked       : {result.plugin_root}")
            print(f"version      : {result.version or 'unknown'}")
            print(f"dirty        : {'yes' if result.dirty else 'no' if result.dirty is False else 'not a git checkout'}")
            print("note         : PACT_PLUGIN_ROOT still wins for a single command")
        return EXIT_OK
    if args.action == "unlink":
        try:
            removed = unlink()
        except DevLinkError as exc:
            print(f"pact: {exc}", file=sys.stderr)
            return EXIT_PROBLEM
        if args.json:
            print(json.dumps({"removed": removed.to_dict() if removed else None}, indent=2, sort_keys=True))
        else:
            print(f"unlinked     : {removed.plugin_root}" if removed else "nothing was linked")
        return EXIT_OK
    payload = status()
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return EXIT_OK
    print(f"link file    : {payload['link_file']}")
    print(f"recorded     : {'yes' if payload['recorded'] else 'no'}")
    print(f"plugin root  : {payload['plugin_root'] or 'none'}")
    print(f"present      : {'yes' if payload['present'] else 'no'}")
    if payload["present"]:
        print(f"version      : {payload['version'] or 'unknown'}")
        dirty = payload["dirty"]
        print(f"dirty        : {'yes' if dirty else 'no' if dirty is False else 'unknown'}")
    return EXIT_OK


def _cmd_memory_status(args: argparse.Namespace) -> int:
    """Report the memory backend's location and presence."""
    from .memory import CliMemoryBackend, MemoryBackendError

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    backend = CliMemoryBackend(
        plugin_root=plugin_root,
        python=args.python or "",
        state_root=resolve_state_root(adapter=detect_adapter()).path,
    )
    try:
        status = backend.status()
    except MemoryBackendError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(status.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"backend      : {status.backend}")
        print(f"location     : {status.location}")
        print(f"present      : {'yes' if status.exists else 'no'}")
        if status.size_bytes is not None:
            print(f"size         : {status.size_bytes} bytes")
        print(f"detail       : {status.detail}")
    return EXIT_OK


def _cmd_mcp_serve(args: argparse.Namespace) -> int:
    """Serve PACT's advisory tools over MCP stdio."""
    from .mcp.server import McpServer
    from .mcp.tools import ToolOptions

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    adapter_id = (
        normalize_adapter_id(args.adapter)
        if isinstance(args.adapter, str)
        else args.adapter
    )
    options = ToolOptions(
        adapter_id=adapter_id,
        plugin_root=plugin_root,
        state_root=state_root,
        python=args.python,
    )
    return McpServer(options=options).serve()


def _cmd_serve(args: argparse.Namespace) -> int:
    """Run the warm hook worker until the process is terminated."""
    from .runtime.warm import WarmTransportError, serve

    idle_timeout = getattr(args, "idle_timeout", None)
    if idle_timeout is not None and (
        not math.isfinite(idle_timeout) or idle_timeout <= 0
    ):
        print(
            f"pact: --idle-timeout must be a finite number > 0, got {idle_timeout!r}",
            file=sys.stderr,
        )
        return EXIT_USAGE
    plugin_root, plugin_rc = _resolve_cli_plugin_root(
        args.plugin_root,
        missing_message=(
            "pact: no plugin root: pass --plugin-root, set PACT_PLUGIN_ROOT, "
            "or run from a checkout with the vendored tree"
        ),
    )
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    try:
        serve(args.socket, plugin_root, idle_timeout_s=idle_timeout)
    except (WarmTransportError, PermissionError, OSError) as exc:
        print(f"pact: {_forge_display_text(str(exc), bound=240)}", file=sys.stderr)
        return EXIT_PROBLEM
    return EXIT_OK


class _RecordAntigravityHookFlag(argparse.Action):
    """Store last-seen value on ``dest`` while preserving every raw flag occurrence in CLI order (R24-C-N2)."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        del parser
        setattr(namespace, self.dest, values)
        recorded = getattr(namespace, "_antigravity_hook_argv", None)
        if not isinstance(recorded, list):
            recorded = []
            setattr(namespace, "_antigravity_hook_argv", recorded)
        flag = option_string or self.option_strings[0]
        recorded.extend([flag, str(values)])


def _cmd_antigravity_hook(args: argparse.Namespace) -> int:
    """Evaluate one Antigravity hook stdin payload and print strict protojson."""
    from .adapters.antigravity_bridge import run_cli_hook

    recorded = getattr(args, "_antigravity_hook_argv", None)
    if isinstance(recorded, list):
        return int(run_cli_hook(list(recorded)))

    argv: list[str] = []
    if args.config is not None:
        argv.extend(["--config", args.config])
    if args.plugin_root is not None:
        argv.extend(["--plugin-root", args.plugin_root])
    if args.state_root is not None:
        argv.extend(["--state-root", args.state_root])
    if args.python is not None:
        argv.extend(["--python", args.python])
    warm_socket = getattr(args, "warm_socket", None)
    if warm_socket is not None:
        argv.extend(["--warm-socket", warm_socket])
    event = getattr(args, "event", None)
    if event is not None:
        argv.extend(["--event", event])
    return int(run_cli_hook(argv, event_hint=event))


def build_parser() -> argparse.ArgumentParser:
    """Build the harness argument parser."""
    parser = argparse.ArgumentParser(
        prog="pact",
        description=(
            "Run PACT on any agentic coding platform. With no subcommand, pact "
            "execs the upstream Claude Code launcher."
        ),
    )
    parser.add_argument("--version", action="version", version=f"pact-harness {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    version = subparsers.add_parser("version", help="print harness, contract and PACT versions")
    version.add_argument("--json", action="store_true", help="print JSON")
    version.set_defaults(func=_cmd_version)

    paths = subparsers.add_parser("paths", help="print every resolved path")
    paths.add_argument("--json", action="store_true", help="print JSON")
    paths.add_argument("--adapter", metavar="ID", help="resolve paths for this adapter")
    paths.set_defaults(func=_cmd_paths)

    capabilities = subparsers.add_parser(
        "capabilities", help="print the adapter's declared capabilities"
    )
    capabilities.add_argument("--json", action="store_true", help="print JSON")
    capabilities.add_argument("--adapter", metavar="ID", help="report this adapter")
    capabilities.set_defaults(func=_cmd_capabilities)

    doctor = subparsers.add_parser("doctor", help="report what is actually wired")
    doctor.add_argument("--json", action="store_true", help="print JSON")
    doctor.add_argument("--adapter", metavar="ID", help="report this adapter")
    doctor.add_argument(
        "--state-root",
        metavar="DIR",
        help="explicit PACT state root override (takes precedence over pact-config.json stateRoot)",
    )
    doctor.add_argument(
        "--require-tier",
        metavar="TIER",
        help="fail unless the adapter reaches this tier (T0, T1, T2, T3)",
    )
    doctor.add_argument(
        "--strict-journal",
        action="store_true",
        help="fail on session-journal lifecycle findings or unreadable journals",
    )
    doctor.set_defaults(func=_cmd_doctor)

    install = subparsers.add_parser("install", help="install the bridge into a host platform")
    install.add_argument(
        "platform",
        choices=["antigravity", "claude-code", "dsh", "generic", "kimi-code"],
        help="platform to install into",
    )
    install.add_argument(
        "--scope",
        choices=["global", "workspace"],
        default="global",
        help="Antigravity install scope: global (~/.gemini/config/plugins/pact) or workspace (.agents/plugins/pact)",
    )
    install.add_argument(
        "--antigravity-home",
        metavar="DIR",
        help=(
            "PACT installer destination root for Antigravity "
            "(overrides ANTIGRAVITY_CONFIG_DIR; agy loads ~/.gemini/config/plugins/ "
            "unless registered in plugins.json)"
        ),
    )
    install.add_argument(
        "--role",
        choices=["lead", "unknown"],
        default=None,
        help=(
            "Antigravity default actor role when hook stdin omits agent identity "
            "(default: unknown, preserved on reinstall)"
        ),
    )
    install.add_argument(
        "--no-mcp",
        action="store_true",
        help="omit mcp_config.json (antigravity)",
    )
    install.add_argument(
        "--target",
        default=None,
        help="project directory for workspace or generic installs",
    )
    install.add_argument("--kimi-home", metavar="DIR", help="Kimi data root (default: KIMI_CODE_HOME)")
    install.add_argument("--state-root", metavar="DIR", help="PACT state root (default: PACT_HOME)")
    install.add_argument("--adapter-root", metavar="DIR", help="Kimi host plugin source tree")
    install.add_argument("--python", metavar="PATH", help="Python 3.12 interpreter for installed hooks")
    install.add_argument(
        "--main-agent",
        choices=["pact-orchestrator", "none"],
        help="Kimi main agent explicitly launched by the user; omitted preserves the prior setting",
    )
    install.add_argument("--skills-root", metavar="DIR", help="shared skills root for generic installs")
    install.add_argument(
        "--no-skills",
        action="store_true",
        help="skip linking/installing skills (antigravity, generic)",
    )
    install.add_argument("--plugin-root", metavar="DIR", help="upstream tree to link or install from")
    install.add_argument("--profile", default="pact", help="DSH profile to create or update")
    install.add_argument("--dsh-home", metavar="DIR", help="DSH configuration root")
    install.add_argument("--dsh-cli", metavar="PATH", help="dsh executable to use")
    install.add_argument(
        "--mode",
        default=None,
        help=(
            "antigravity/dsh: off, shadow or enforce (default: shadow for a new install, "
            "preserved on reinstall); claude-code: native (default) or bridged; "
            "kimi-code: shadow for a new install, preserved on reinstall, or enforce"
        ),
    )
    install.add_argument(
        "--enforce-gate",
        action="append",
        metavar="GATE",
        help="gate to enforce in shadow mode (repeatable)",
    )
    install.add_argument(
        "--reset",
        action="store_true",
        help=(
            "reinstall: reset mode/enforceGates/gates/role to the flags/defaults instead of "
            "preserving existing values"
        ),
    )
    install.add_argument(
        "--no-register",
        action="store_true",
        help="skip dsh plugin add and only write the patch block",
    )
    install.add_argument(
        "--base-profile",
        default="headless",
        metavar="NAME",
        help="template used to create a bootable profile (default: headless)",
    )
    install.add_argument(
        "--no-base-profile",
        action="store_true",
        help="do not materialise a template; the caller owns the profile",
    )
    install.add_argument(
        "--venv",
        action="store_true",
        help="also create the memory CLI's virtual environment",
    )
    install.add_argument("--json", action="store_true", help="print JSON")
    install.set_defaults(func=_cmd_install)

    uninstall = subparsers.add_parser("uninstall", help="remove the bridge from a host platform")
    uninstall.add_argument(
        "platform",
        choices=["antigravity", "claude-code", "dsh", "generic", "kimi-code"],
        help="platform to uninstall from",
    )
    uninstall.add_argument(
        "--scope",
        choices=["global", "workspace"],
        default="global",
        help="Antigravity uninstall scope: global or workspace",
    )
    uninstall.add_argument(
        "--antigravity-home",
        metavar="DIR",
        help=(
            "PACT installer destination root for Antigravity "
            "(overrides ANTIGRAVITY_CONFIG_DIR; agy loads ~/.gemini/config/plugins/ "
            "unless registered in plugins.json)"
        ),
    )
    uninstall.add_argument(
        "--target",
        default=None,
        help="project directory for workspace or generic uninstalls",
    )
    uninstall.add_argument("--kimi-home", metavar="DIR", help="Kimi data root (default: KIMI_CODE_HOME)")
    uninstall.add_argument("--state-root", metavar="DIR", help="PACT state root (default: PACT_HOME)")
    uninstall.add_argument("--skills-root", metavar="DIR", help="shared skills root for generic uninstalls")
    uninstall.add_argument("--plugin-root", metavar="DIR", help="upstream tree whose links are removed")
    uninstall.add_argument("--profile", default="pact", help="DSH profile to update")
    uninstall.add_argument("--dsh-home", metavar="DIR", help="DSH configuration root")
    uninstall.add_argument("--dsh-cli", metavar="PATH", help="dsh executable to use")
    uninstall.add_argument(
        "--no-unregister",
        action="store_true",
        help="skip dsh plugin remove and only remove the patch block",
    )
    uninstall.add_argument("--json", action="store_true", help="print JSON")
    uninstall.set_defaults(func=_cmd_uninstall)

    mode = subparsers.add_parser(
        "mode", help="read or edit the per-gate enforcement table (DSH)"
    )
    mode.add_argument("--adapter", default="dsh", metavar="ID", help="adapter (only dsh)")
    mode.add_argument("--profile", metavar="NAME", help="DSH profile; required when several carry a block")
    mode.add_argument("--dsh-home", metavar="DIR", help="DSH configuration root")
    mode.add_argument(
        "--gate",
        action="append",
        metavar="ID=MODE",
        help="set one gate to off, shadow or enforce (repeatable)",
    )
    mode.add_argument("--all", metavar="MODE", help="set every matrix gate to this mode")
    mode.add_argument("--json", action="store_true", help="print JSON")
    mode.add_argument("--dry-run", action="store_true", help="print the diff without writing")
    mode.add_argument(
        "--force",
        action="store_true",
        help="allow switching a parity:proven gate to off",
    )
    mode.set_defaults(func=_cmd_mode)

    event = subparsers.add_parser("event", help="evaluate one pact.event.v1 document from stdin")
    event.add_argument("--adapter", required=True, metavar="ID", help="adapter to evaluate for")
    event.add_argument("--plugin-root", metavar="DIR", help="PACT tree to run")
    event.add_argument("--state-root", metavar="DIR", help="state root for this evaluation")
    event.add_argument("--python", metavar="PATH", help="interpreter for the hook children")
    event.set_defaults(func=_cmd_event)

    playbook = subparsers.add_parser("playbook", help="compile PACT's artifacts")
    playbook_actions = playbook.add_subparsers(dest="action", required=True)
    playbook_build = playbook_actions.add_parser("build", help="build the playbook for a platform")
    playbook_build.add_argument("--platform", default="dsh", metavar="ID")
    playbook_build.add_argument("--plugin-root", metavar="DIR")
    playbook_build.add_argument(
        "--out", required=True, metavar="PATH", help="file to write, or a directory"
    )
    playbook_build.add_argument("--json", action="store_true", help="print JSON")
    playbook_build.set_defaults(func=_cmd_playbook_build)

    conformance = subparsers.add_parser(
        "conformance", help="run every hook against the corpus and report"
    )
    conformance.add_argument("--adapter", default="claude-code", metavar="ID")
    conformance.add_argument("--plugin-root", metavar="DIR")
    conformance.add_argument("--state-root", metavar="DIR")
    conformance.add_argument("--python", metavar="PATH")
    conformance.add_argument(
        "--upstream-corpus",
        metavar="FILE",
        help="add frames recorded from PACT's own tests to the corpus and parity run",
    )
    conformance.add_argument("--json", action="store_true", help="print JSON")
    conformance.add_argument(
        "--parity",
        action="store_true",
        help="also prove the bridged shim is byte-identical to a direct hook run",
    )
    conformance.set_defaults(func=_cmd_conformance)

    hook = subparsers.add_parser("hook", help="run one hook against one frame")
    hook.add_argument("hook_id", metavar="HOOK")
    hook.add_argument("--adapter", default="claude-code", metavar="ID")
    hook.add_argument("--plugin-root", metavar="DIR")
    hook.add_argument("--state-root", metavar="DIR")
    hook.add_argument("--python", metavar="PATH")
    hook.add_argument("--raw", action="store_true", help="print the raw process result")
    hook.add_argument(
        "--passthrough",
        action="store_true",
        help="write the hook's own stdout/stderr and exit with its code (bridged mode)",
    )
    hook.set_defaults(func=_cmd_hook)

    migrate = subparsers.add_parser("migrate-state", help="move a state root")
    migrate.add_argument("--to", metavar="DIR", required=True)
    migrate.add_argument("--from", dest="from_dir", metavar="DIR")
    migrate.add_argument("--adapter", default=None, metavar="ID")
    migrate.add_argument("--dry-run", action="store_true")
    migrate.set_defaults(func=_cmd_migrate_state)

    migrate_memory = subparsers.add_parser(
        "migrate-memory",
        help="migrate the home-pinned memory database into PACT_HOME",
    )
    migrate_memory.add_argument(
        "--to", metavar="DIR",
        help="canonical memory directory (default: PACT_HOME/memory)",
    )
    migrate_memory.add_argument(
        "--from", dest="from_file", metavar="FILE",
        help="source database file (tests/ops only; default: the backend-reported store)",
    )
    migrate_memory.add_argument(
        "--rollback", metavar="BACKUP_DIR",
        help="restore the pinned path from a backup directory",
    )
    migrate_memory.add_argument(
        "--apply", action="store_true", help="write the change (default: dry run)",
    )
    migrate_memory.add_argument(
        "--dry-run", action="store_true", help="explicit dry run (the default)",
    )
    migrate_memory.add_argument("--adapter", default=None, metavar="ID")
    migrate_memory.add_argument("--plugin-root", metavar="DIR")
    migrate_memory.add_argument("--python", metavar="PATH")
    migrate_memory.add_argument("--json", action="store_true", help="print JSON")
    migrate_memory.set_defaults(func=_cmd_migrate_memory)

    corpus = subparsers.add_parser("corpus", help="record or replay the corpus verdict matrix")
    corpus_actions = corpus.add_subparsers(dest="action", required=True)
    corpus_harvest = corpus_actions.add_parser("harvest", help="record the matrix for this tree")
    corpus_harvest.add_argument("--out", metavar="PATH", required=True)
    corpus_harvest.add_argument("--plugin-root", metavar="DIR")
    corpus_harvest.add_argument("--json", action="store_true")
    corpus_harvest.set_defaults(func=_cmd_corpus)
    corpus_replay = corpus_actions.add_parser("replay", help="compare this tree with a matrix")
    corpus_replay.add_argument("file", metavar="FILE")
    corpus_replay.add_argument("--plugin-root", metavar="DIR")
    corpus_replay.add_argument("--json", action="store_true")
    corpus_replay.set_defaults(func=_cmd_corpus)
    corpus_upstream = corpus_actions.add_parser(
        "harvest-upstream",
        help="record PACT's own test frames as parity cells",
    )
    corpus_upstream.add_argument("--repo", metavar="DIR", help="upstream checkout root")
    corpus_upstream.add_argument("--out", metavar="PATH", required=True)
    corpus_upstream.add_argument(
        "--from-recorded",
        metavar="FILE",
        help="convert an existing recorder JSONL instead of running the suite",
    )
    corpus_upstream.add_argument(
        "--recorder",
        metavar="DIR",
        help="recorder directory (default: tools/upstream_recorder in the harness)",
    )
    corpus_upstream.add_argument("--select", metavar="EXPR", help="pytest -k expression")
    corpus_upstream.add_argument("--limit", type=int, default=2000)
    corpus_upstream.set_defaults(func=_cmd_corpus)

    dev = subparsers.add_parser("dev", help="run against a working checkout")
    dev_actions = dev.add_subparsers(dest="action", required=True)
    dev_link = dev_actions.add_parser("link", help="record a checkout as the tree to use")
    dev_link.add_argument("--plugin", metavar="DIR", required=True)
    dev_link.add_argument("--json", action="store_true")
    dev_link.set_defaults(func=_cmd_dev)
    dev_unlink = dev_actions.add_parser("unlink", help="remove the recorded checkout")
    dev_unlink.add_argument("--json", action="store_true")
    dev_unlink.set_defaults(func=_cmd_dev)
    dev_status = dev_actions.add_parser("status", help="report the recorded checkout")
    dev_status.add_argument("--json", action="store_true")
    dev_status.set_defaults(func=_cmd_dev)

    upstream = subparsers.add_parser("upstream", help="inspect or verify the upstream surface")
    upstream_actions = upstream.add_subparsers(dest="action", required=True)
    upstream_inspect = upstream_actions.add_parser("inspect", help="extract the surface manifest")
    upstream_inspect.add_argument("--plugin-root", metavar="DIR")
    upstream_inspect.add_argument("--out", metavar="PATH", help="write the manifest here")
    upstream_inspect.add_argument("--json", action="store_true", help="print JSON when no --out")
    upstream_inspect.add_argument(
        "--portable",
        action="store_true",
        help="write the plugin root as a placeholder instead of an absolute path",
    )
    upstream_inspect.set_defaults(func=_cmd_upstream)
    upstream_verify = upstream_actions.add_parser("verify", help="check the tree against the harness")
    upstream_verify.add_argument("--plugin-root", metavar="DIR")
    upstream_verify.add_argument("--json", action="store_true", help="print JSON")
    upstream_verify.add_argument(
        "--allow-unknown-env",
        action="store_true",
        help="report an unclassified environment read as a warning",
    )
    upstream_verify.set_defaults(func=_cmd_upstream)
    upstream_diff = upstream_actions.add_parser(
        "diff", help="classify the difference between two manifests"
    )
    upstream_diff.add_argument("old", metavar="OLD", help="manifest file or tree")
    upstream_diff.add_argument("new", metavar="NEW", help="manifest file or tree")
    upstream_diff.add_argument("--json", action="store_true", help="print JSON")
    upstream_diff.set_defaults(func=_cmd_upstream_diff)
    upstream_check = upstream_actions.add_parser(
        "check", help="report how far the pin is from the latest release"
    )
    upstream_check.add_argument("--repository", metavar="URL", help="override the upstream URL")
    upstream_check.add_argument("--json", action="store_true", help="print JSON")
    upstream_check.set_defaults(func=_cmd_upstream_check)

    memory = subparsers.add_parser("memory", help="inspect the memory backend")
    memory_actions = memory.add_subparsers(dest="action", required=True)
    memory_status = memory_actions.add_parser("status", help="report the backend's store")
    memory_status.add_argument("--plugin-root", metavar="DIR")
    memory_status.add_argument("--python", metavar="PATH")
    memory_status.add_argument("--json", action="store_true", help="print JSON")
    memory_status.set_defaults(func=_cmd_memory_status)

    mcp = subparsers.add_parser("mcp", help="advisory tools over the Model Context Protocol")
    mcp_actions = mcp.add_subparsers(dest="action", required=True)
    mcp_serve = mcp_actions.add_parser("serve", help="serve MCP over stdio")
    mcp_serve.add_argument("--adapter", default="mcp", metavar="ID")
    mcp_serve.add_argument("--plugin-root", metavar="DIR")
    mcp_serve.add_argument("--state-root", metavar="DIR")
    mcp_serve.add_argument("--python", metavar="PATH")
    mcp_serve.set_defaults(func=_cmd_mcp_serve)

    serve = subparsers.add_parser("serve", help="run the warm hook worker")
    serve.add_argument("--socket", required=True, metavar="PATH", help="unix socket to bind")
    serve.add_argument(
        "--plugin-root", metavar="DIR", help="vendored PACT tree to serve (default: resolve)"
    )
    serve.add_argument(
        "--idle-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="exit cleanly after this many idle seconds (must be finite and > 0)",
    )
    serve.set_defaults(func=_cmd_serve)

    antigravity = subparsers.add_parser("antigravity", help="Antigravity platform hook bridge")
    antigravity_actions = antigravity.add_subparsers(dest="action", required=True)
    antigravity_hook = antigravity_actions.add_parser(
        "hook",
        help="evaluate one Antigravity lifecycle hook payload from stdin",
        allow_abbrev=False,
    )
    antigravity_hook.add_argument(
        "--config",
        action=_RecordAntigravityHookFlag,
        metavar="FILE",
        help="path to pact-config.json",
    )
    antigravity_hook.add_argument(
        "--plugin-root",
        action=_RecordAntigravityHookFlag,
        metavar="DIR",
        help="vendored PACT tree",
    )
    antigravity_hook.add_argument(
        "--state-root",
        action=_RecordAntigravityHookFlag,
        metavar="DIR",
        help="state root for this hook",
    )
    antigravity_hook.add_argument(
        "--python",
        action=_RecordAntigravityHookFlag,
        metavar="PATH",
        help="interpreter for hook children",
    )
    antigravity_hook.add_argument(
        "--warm-socket",
        action=_RecordAntigravityHookFlag,
        metavar="PATH",
        help="warm worker unix socket",
    )
    antigravity_hook.add_argument(
        "--event",
        action=_RecordAntigravityHookFlag,
        metavar="EVENT",
        help="Antigravity hook event hint for fail-closed handling (e.g. PreToolUse)",
    )
    antigravity_hook.set_defaults(func=_cmd_antigravity_hook, _antigravity_hook_argv=None)

    return parser


def _is_antigravity_hook_help_request(hook_args: Sequence[str]) -> bool:
    """Return True iff ``hook_args`` requests ``-h``/``--help`` with zero CLI option errors (R11-B1)."""
    from .adapters.antigravity_bridge import is_clean_hook_help_request

    return is_clean_hook_help_request(hook_args)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns a process exit code."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if _should_passthrough(arguments):
        return _launch_claude(arguments)
    if (
        len(arguments) >= 2
        and arguments[0] == "antigravity"
        and arguments[1] == "hook"
    ):
        hook_args = arguments[2:]
        if not _is_antigravity_hook_help_request(hook_args):
            # R10-B1 / R11-B1: forward verbatim to run_cli_hook() without lossy
            # build_parser().parse_args() re-parsing so sticky blank/dangling
            # --config, bogus flags with --help, and fail-closed PreToolUse
            # handling share one single source of truth.
            from .adapters.antigravity_bridge import run_cli_hook

            return int(run_cli_hook(hook_args))
    parser = build_parser()
    args = parser.parse_args(arguments)
    try:
        return int(args.func(args))
    except PactHarnessError as exc:
        print(f"pact: {exc}", file=sys.stderr)
        return EXIT_PROBLEM


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
