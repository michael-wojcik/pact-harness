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
import json
import math
import os
import secrets
import shutil
import subprocess
import sys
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
    expand_tilde_path_strict,  # noqa: F401  # re-export: monkeypatch seam for _validate_explicit_cli_path
    find_harness_root,
    plugin_dir,
    plugin_source,
    read_dev_link,
    resolve_backlog_dir,
    resolve_compat_root,
    resolve_kimi_code_home,
    resolve_memory_dir,
    resolve_plugin_root,
    resolve_python,
    resolve_reject_eloop as _resolve_reject_eloop,
    resolve_safe_home,
    resolve_state_root,
)
from .runtime.record_read import RecordReadError, read_regular_file
from .runtime.registry import HookRegistry, RegistryError
from .runtime.transport import warm_supported
from .vendor import inspect_vendor, load_pin

from .cli_antigravity import (  # noqa: F401 -- backwards-compatible re-exports
    EXIT_OK,
    EXIT_PROBLEM,
    EXIT_USAGE,
    _ANTIGRAVITY_ACTIVATION_FIELDS,
    _ANTIGRAVITY_FLAT_HOOK_EVENTS,
    _ANTIGRAVITY_GROUPED_HOOK_EVENTS,
    _ANTIGRAVITY_HOOK_SAFE_PY_FLAGS,
    _ANTIGRAVITY_HOOK_SHELL_OPS,
    _ANTIGRAVITY_HOOK_SHIM_FLAGS,
    _ANTIGRAVITY_MCP_ALLOWED_OPTIONS,
    _ANTIGRAVITY_MCP_CONFIG_ALLOWED_ENV_KEYS,
    _ANTIGRAVITY_MCP_PROBE_TIMEOUT_S,
    _ANTIGRAVITY_MCP_SAFE_ENV_KEYS,
    _ANTIGRAVITY_OS_ROOT_SYMLINKS,
    _ANTIGRAVITY_PLUGIN_JSON_MAX_BYTES,
    _ANTIGRAVITY_REQUIRED_HOOKS,
    _ANTIGRAVITY_VALID_MODES,
    _AntigravityPluginPaths,
    _DIAGNOSTIC_CONTROL_RE,
    _MAX_ACTIVATION_BYTES,
    _NormalizedAntigravityInstallArgs,
    _PATH_ANSI_ESCAPE_RE,
    _RecordAntigravityHookFlag,
    _UNSAFE_PATH_CONTROL_RE,
    _ancestors_root_owned_and_unwritable,
    _cmd_antigravity_hook,
    _cmd_install_antigravity,
    _cmd_uninstall_antigravity,
    _command_references_hook_shim,
    _doctor_antigravity_plugin,
    _doctor_antigravity_plugin_with_paths,
    _entry_exists_at,
    _expand_antigravity_tokens,
    _expand_cli_tilde_path,
    _explicit_warm_socket_stale_findings,
    _extract_mcp_arg_option,
    _forge_display_text,
    _forge_scrub_surrogates,
    _format_whitespace_display,
    _has_dot_segments,
    _has_only_trusted_mount_symlinks,
    _has_unsafe_hook_shell_syntax,
    _has_unsafe_path_controls,
    _is_antigravity_hook_help_request,
    _is_plugin_hook_shim_token,
    _is_trusted_parent_alias,
    _lstat_non_symlink_dir,
    _path_is_inside_untrusted,
    _peek_antigravity_pinned_state_root,
    _preflight_antigravity_install_args,
    _preflight_antigravity_venv_state,
    _probe_antigravity_mcp_server,
    _read_antigravity_activation,
    _read_plugin_json_nofollow,
    _resolve_antigravity_default_socket,
    _resolve_default_antigravity_plugin_root,
    _resolve_validated_env_plugin_root,
    _resolve_validated_state_root,
    _sanitize_diagnostic_text,
    _sanitize_path_display,
    _sanitize_projected_value,
    _scan_symlinks_at,
    _trusted_pact_harness_src,
    _validate_antigravity_cli_path,
    _validate_antigravity_event_handlers,
    _validate_antigravity_flat_hook_handler,
    _validate_antigravity_grouped_hook_entry,
    _validate_antigravity_mcp_args,
    _validate_antigravity_mcp_command,
    _validate_antigravity_mcp_cwd,
    _validate_antigravity_mcp_env,
    _validate_antigravity_parity_matrix,
    _validate_antigravity_scope_args,
    _validate_cli_state_root_flag,
    _validate_explicit_cli_path,
    _validate_hook_shim_command,
    _validate_pact_home_env,
    _validate_strict_dir_path,
    _verify_antigravity_hook_shim_nofollow,
    _verify_direct_hook_shim_executable_nofollow,
)

PASSTHROUGH_AGENT = "PACT:pact-orchestrator"

_HARNESS_HELP_FLAGS = frozenset({"-h", "--help", "-V", "--version"})

_SCHEMA_DIR = Path(__file__).resolve().parent / "contract" / "schema"

_UNSET = object()
_PATHS_RESOLVE_PLUGIN_ROOT = resolve_plugin_root


def _safe_print(line: str, *, file: Any = None) -> None:
    """Print ``line`` without crashing on strict-ASCII streams (R104-COD-N2)."""
    try:
        if file is None:
            print(line)
        else:
            print(line, file=file)
    except UnicodeEncodeError:
        stream = sys.stdout if file is None else file
        encoding = getattr(stream, "encoding", None) or "ascii"
        try:
            safe_line = line.encode(encoding, errors="replace").decode(encoding, errors="replace")
        except LookupError:
            safe_line = line.encode("ascii", errors="replace").decode("ascii")
        if file is None:
            print(safe_line)
        else:
            print(safe_line, file=file)


def _has_lone_surrogate(value: str) -> bool:
    """Return True when ``value`` contains a lone UTF-16 surrogate (U+D800..U+DFFF)."""
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)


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
        _safe_print(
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
        _safe_print(text)


def _cmd_version(args: argparse.Namespace) -> int:
    root = find_harness_root()
    pin_text = "unknown"
    if root is not None:
        try:
            pin = load_pin(root)
            pin_text = f"v{pin.pact_version} ({pin.commit[:12]})"
        except VendorError as exc:
            pin_text = f"unknown ({_sanitize_diagnostic_text(str(exc), bound=240)})"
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
    try:
        root = find_harness_root()
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    plugin, plugin_rc = _resolve_cli_plugin_root(
        None, allow_missing=True, harness_root=root
    )
    if plugin_rc is not None:
        return plugin_rc
    try:
        state = resolve_state_root(adapter=adapter)
        source = plugin_source()
        memory_dir = resolve_memory_dir()
        backlog_dir = resolve_backlog_dir()
        resolved_home = resolve_safe_home()
        cwd = Path.cwd()
        contract = contract_payload(
            state_root=state.path, env=os.environ, home=resolved_home, cwd=cwd
        )
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    payload = {
        "adapter": adapter,
        "harness_root": str(root) if root else None,
        "plugin_root": str(plugin) if plugin else None,
        "plugin_source": source,
        "state_root": str(state.path),
        "state_root_source": state.source,
        "memory_dir": str(memory_dir),
        "backlog_dir": str(backlog_dir),
        "project_dir": str(cwd),
    }
    # P3 (G-11): the same state-contract payload the doctor reports.
    payload.update(contract)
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
            problems.append(
                f"contract schema missing: {_sanitize_path_display(str(path), bound=512)}"
            )
            continue
        except (OSError, ValueError, RecursionError) as exc:
            problems.append(
                f"contract schema unreadable: {_sanitize_path_display(str(path), bound=512)}: "
                f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
            continue
        if raw.get("$id") != schema_id:
            problems.append(
                f"contract schema {name} has $id {_forge_display_text(repr(raw.get('$id')), bound=120)}, "
                f"expected {schema_id!r}"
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
                except (ValueError, RecursionError):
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
        target_display = _sanitize_path_display(str(target), bound=512)
        try:
            # is_symlink() is the lstat-based check; it is False for an absent
            # path, so a dangling or planted link is still classified as a link.
            if target.is_symlink():
                errors.append(
                    f"task mirror {label} is a symlink, not a directory: {target_display}"
                )
                return "symlink"
            if not target.exists():
                return "absent"
            if not target.is_dir():
                errors.append(f"task mirror {label} is not a directory: {target_display}")
                return "not-a-directory"
            return "directory"
        except OSError as exc:
            errors.append(
                f"task mirror {label} is not inspectable: {target_display}: "
                f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
            return "error"

    root_state = classify(tasks, "root")
    if root_state == "directory":
        try:
            children = sorted(tasks.iterdir())
        except OSError as exc:
            errors.append(
                f"task mirror root is not readable: {_sanitize_path_display(str(tasks), bound=512)}: "
                f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
            children = []
        for child in children:
            safe_name = _sanitize_diagnostic_text(child.name, bound=240)
            teams.append({"name": safe_name, "state": classify(child, "team " + safe_name)})
    return {
        "path": _sanitize_path_display(str(tasks), bound=512),
        "root": root_state,
        "teams": teams,
        "errors": errors,
    }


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
        detail = _sanitize_diagnostic_text(str(exc), bound=240)
        error = f"{type(exc).__name__}: {detail}" if detail.strip() else type(exc).__name__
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

    Routes through ``_forge_display_text`` so lone surrogates, terminal control
    sequences, weak bidi (U+061C/U+200E/U+200F), and zero-width characters
    (U+200B/U+2060/U+FEFF) are stripped before bounding, and collapses newlines
    so the row stays one line (R101-SEC-S3).
    """
    return _forge_display_text(raw, bound=240)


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
    safe_command = _sanitize_path_display(command, bound=512)
    resolved = shutil.which(command)
    if resolved is None:
        return {
            "state": "unavailable",
            "command": safe_command,
            "reason": (
                "gh is not installed "
                f"({_format_whitespace_display(command, bound=240)} is not an executable on PATH)"
            ),
        }

    code, text, timed_out = _github_probe(resolved, ("auth", "status"), timeout_seconds)
    if timed_out:
        return {
            "state": "unreachable",
            "command": safe_command,
            "reason": f"gh auth status timed out after {timeout_seconds:g}s",
        }
    if code is None:
        return {
            "state": "unavailable",
            "command": safe_command,
            "reason": f"gh could not be executed: {text or 'no output'}",
        }
    if code != 0:
        auth_text = text or f"gh auth status exited {code}"
        verdict, reach = _github_reachability(resolved, timeout_seconds)
        if verdict == "reachable":
            return {
                "state": "unauthenticated",
                "command": safe_command,
                "reason": (
                    f"gh is not authenticated: {auth_text}; "
                    f"GitHub is reachable ({reach})"
                ),
            }
        if verdict == "unreachable":
            return {
                "state": "unreachable",
                "command": safe_command,
                "reason": (
                    "gh auth failed and GitHub could not be reached: "
                    f"{reach}; auth output: {auth_text}"
                ),
            }
        if verdict == "unavailable":
            return {
                "state": "unavailable",
                "command": safe_command,
                "reason": (
                    f"gh could not be executed for the reachability probe: {reach}; "
                    f"auth output: {auth_text}"
                ),
            }
        if verdict == "no-credentials":
            return {
                "state": "unauthenticated",
                "command": safe_command,
                "reason": (
                    f"gh has no credentials: {auth_text}; "
                    "reachability was not tested"
                ),
            }
        return {
            "state": "unreachable",
            "command": safe_command,
            "reason": (
                "gh auth failed and reachability is ambiguous: "
                f"{reach}; treated as unreachable"
            ),
        }

    verdict, reach = _github_reachability(resolved, timeout_seconds)
    if verdict == "unavailable":
        return {
            "state": "unavailable",
            "command": safe_command,
            "reason": f"gh could not be executed for the readiness probe: {reach}",
        }
    if verdict != "reachable":
        return {
            "state": "unreachable",
            "command": safe_command,
            "reason": f"gh api failed after a successful auth check: {reach}",
        }
    return {
        "state": "ready",
        "command": safe_command,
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


def _dsh_tool_capture(payload: object) -> tuple[object, object]:
    """Return the activation record's raw (names, scope) tool-capture fields."""
    tools_record = payload.get("tools") if isinstance(payload, dict) else None
    if not isinstance(tools_record, dict):
        return None, None
    return tools_record.get("names"), tools_record.get("scope")


def _dsh_task_tool_readiness_errors(
    adapter_definition: object | None, activation_payload: object
) -> list[str]:
    """G-21: readiness requires the lead's agent-scoped capture to name every host tool.

    The check fails closed: absent, unreadable, or incomplete activation
    evidence cannot prove the host mounted a task board with the required
    tools in the lead's view. No mode label exempts a record: ``apply()``
    returns in ``off`` mode before task-board wiring or any activation-record
    write, so an off-mode start writes no record and, with none present,
    reports the missing-record error below. A record carrying
    ``mode == "off"`` gets no special treatment: it must prove the same
    readiness evidence as any other record.
    """
    required = tuple(getattr(adapter_definition, "required_agent_tools", ()))
    required_text = ", ".join(required)
    required_hint = (" -- required tools: " + required_text) if required_text else ""
    if not isinstance(activation_payload, dict) or activation_payload.get("unreadable") is True:
        return [
            "task tool readiness unverified: no readable DSH activation record "
            "was found for this state root; start or restart a PACT DSH session "
            "and re-run `pact doctor`" + required_hint
        ]
    services = activation_payload.get("services")
    if not isinstance(services, dict):
        return [
            "task tool readiness unverified: the DSH activation record has no "
            "services block, so a mounted task board is not proven; restart a "
            "PACT DSH session and re-run `pact doctor`" + required_hint
        ]
    if "agentTeams" not in services:
        return [
            "task tool readiness unverified: the DSH activation record does not "
            "report services.agentTeams, so a mounted task board is not "
            "proven; restart a PACT DSH session and re-run `pact doctor`"
            + required_hint
        ]
    agent_teams = services.get("agentTeams")
    if agent_teams is False:
        return [
            (
                "task board unavailable: agentTeams is not mounted; "
                "PACT provides no fallback task tools (G-21)"
            )
        ]
    if agent_teams is not True:
        return [
            "task tool readiness unverified: the DSH activation record's "
            "services.agentTeams observation is not a boolean, so a mounted "
            "task board is not proven; restart a PACT DSH session and re-run "
            "`pact doctor`" + required_hint
        ]
    if not required:
        return []
    names, scope = _dsh_tool_capture(activation_payload)
    if not isinstance(names, list):
        return [
            "task tool readiness unverified: the activation record has no "
            "agent-scoped tool capture; restart a PACT DSH session and re-run "
            "`pact doctor` -- required tools: " + required_text
        ]
    if scope != "agent":
        return [
            "task tool readiness unverified: the tool capture scope is "
            f"{scope!r} instead of 'agent'; the lead's own tool list was not "
            "inspected -- required tools: " + required_text
        ]
    visible = {str(name) for name in names}
    missing = [tool for tool in required if tool not in visible]
    if missing:
        return [
            "task tool readiness failed: the lead's agent-scoped tool list "
            "is missing required host tool(s): "
            + ", ".join(missing)
            + "; PACT supplies no fallback for them (G-21)"
        ]
    return []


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
        raw_env_pr = os.environ.get("PACT_PLUGIN_ROOT") or ""
        source = (
            "env"
            if raw_env_pr.strip() or any(ch != " " and ch.isspace() for ch in raw_env_pr)
            else "vendored"
        )
    if root is None:
        errors.append("harness root not found (no harness/pact-pin.json above this package)")
    else:
        try:
            pin = load_pin(root)
            pin_payload = pin.to_dict()
            vendor = inspect_vendor(root, pin)
            vendor_payload = vendor.to_dict()
            if isinstance(vendor_payload.get("path"), str):
                vendor_payload["path"] = _sanitize_path_display(
                    vendor_payload["path"], bound=512
                )
            raw_vendor_problems = vendor_payload.get("problems")
            if isinstance(raw_vendor_problems, (list, tuple)):
                vendor_payload["problems"] = [
                    _sanitize_diagnostic_text(str(problem), bound=512)
                    for problem in raw_vendor_problems
                ]
            if not vendor.exists:
                errors.append(
                    f"vendored PACT tree missing: {_sanitize_path_display(str(vendor.path), bound=512)}"
                )
            for problem in vendor.problems:
                safe_problem = _sanitize_diagnostic_text(str(problem), bound=512)
                if "uncommitted changes" in safe_problem:
                    warnings.append(safe_problem)
                else:
                    errors.append(safe_problem)
        except VendorError as exc:
            errors.append(_sanitize_diagnostic_text(str(exc), bound=512))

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
    invalid_state_root_source = "--state-root"
    cli_state_root, invalid_state_root_err, invalid_state_root_display = (
        _validate_cli_state_root_flag(raw_cli_state_root)
    )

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
                    f"invalid_state_root: cannot resolve state root: {_sanitize_diagnostic_text(str(exc))}"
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
            _safe_print(f"pact: {early_errors[-1]}", file=sys.stderr)
        return EXIT_PROBLEM

    effective_state_root = effective_state.path
    kimi_code_payload: dict[str, Any] | None = None
    if adapter == "kimi-code":
        from .install.kimi_code import doctor_kimi_code

        try:
            resolved_kimi_home = resolve_kimi_code_home()
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(
                f"invalid_kimi_code_home: {_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
        else:
            kimi_code_payload = doctor_kimi_code(
                kimi_home=resolved_kimi_home,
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
            errors.append(_sanitize_diagnostic_text(str(exc), bound=512))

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
                _sanitize_diagnostic_text(item, bound=512)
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
            safe_exc = _sanitize_diagnostic_text(str(exc), bound=240)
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
                    safe_exc = _sanitize_diagnostic_text(str(exc), bound=512)
                    if adapter == "dsh":
                        # An installed wheel need not ship adapters/dsh, and node may be
                        # absent: the evidence is unreadable, not the platform broken. One
                        # warning keeps the doctor usable while saying the check did not run.
                        warnings.append(f"event coverage unavailable: {safe_exc}")
                    else:
                        errors.append(f"event_coverage_load_failed: {safe_exc}")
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
                errors.append(
                    f"event_coverage_load_failed: {_sanitize_diagnostic_text(str(exc), bound=512)}"
                )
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
                matrix_error = _sanitize_diagnostic_text(str(exc), bound=512)
                errors.append(f"gate_matrix_load_failed: {matrix_error}")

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
                activation_error = (
                    f"cannot read {_sanitize_path_display(str(activation_path), bound=512)}: "
                    f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
                )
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
                capture_names, scope_value = _dsh_tool_capture(activation_payload)
                if isinstance(capture_names, list):
                    live_tools = [str(name) for name in capture_names]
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
                safe_exc = _sanitize_diagnostic_text(str(exc), bound=512)
                if adapter == "dsh":
                    warnings.append(f"tool catalog unavailable: {safe_exc}")
                else:
                    errors.append(f"tool_catalog_load_failed: {safe_exc}")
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
                        "claim matrix unsupported declaration unavailable: "
                        f"{_sanitize_path_display(str(unsupported_file), bound=512)}"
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
                safe_exc = _sanitize_diagnostic_text(str(exc), bound=512)
                if adapter == "dsh":
                    warnings.append(f"claim matrix unavailable: {safe_exc}")
                else:
                    errors.append(f"claim_matrix_load_failed: {safe_exc}")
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

    if adapter == "dsh":
        errors.extend(
            _dsh_task_tool_readiness_errors(adapter_definition, activation_payload)
        )

    doctor_home: Path | None
    doctor_home_err: str | None = None
    try:
        doctor_home = resolve_safe_home()
    except (OSError, RuntimeError, ValueError) as exc:
        doctor_home = None
        doctor_home_err = _sanitize_diagnostic_text(str(exc))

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
                f"{_sanitize_diagnostic_text(str(exc))}"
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

    from .state_contract import (
        CONTRACT,
        CONTRACT_ARTIFACT,
        canonical_contract_problems,
        contract_payload,
        contract_problems,
    )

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
        # R115-SEC-L3: HOME-independent checks (canonical memory store integrity and
        # PACT_TEST_MEMORY_DIR guard) must still run and fail closed even when HOME is invalid.
        try:
            contract_issues = canonical_contract_problems(
                state_root=effective_state.path,
                env=os.environ,
            )
        except (PactHarnessError, OSError, RuntimeError, ValueError) as exc:
            contract_issues = []
            errors.append(
                f"state_contract_error: {_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
    else:
        doctor_cwd: Path | None = None
        try:
            doctor_cwd = Path.cwd()
            contract = contract_payload(
                state_root=effective_state.path,
                env=os.environ,
                home=doctor_home,
                cwd=doctor_cwd,
            )
        except PactHarnessError as exc:
            contract = _fallback_contract()
            errors.append(
                f"state_contract_error: {_sanitize_diagnostic_text(str(exc), bound=240)}"
            )
        except (OSError, RuntimeError, ValueError) as exc:
            contract = _fallback_contract()
            notes.append(
                "state contract checks skipped: compat_writes unavailable: "
                f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
            )

        # COLD-R114-S1: contract_problems() is independent of cwd / CLAUDE_PROJECT_DIR;
        # always run it and fail closed into errors rather than downgrading to a note.
        try:
            contract_issues = contract_problems(
                state_root=effective_state.path,
                env=os.environ,
                home=doctor_home,
                cwd=doctor_cwd,
            )
        except (PactHarnessError, OSError, RuntimeError, ValueError) as exc:
            contract_issues = []
            errors.append(
                f"state_contract_error: {_sanitize_diagnostic_text(str(exc), bound=240)}"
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
                f"{_sanitize_diagnostic_text(doctor_home_err or 'invalid HOME', bound=240)}"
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

    python_payload: dict[str, Any] | None = None
    if python.runtime is not None:
        python_payload = dict(python.runtime.to_dict())
        if isinstance(python_payload.get("executable"), str):
            python_payload["executable"] = _sanitize_path_display(
                python_payload["executable"], bound=512
            )

    payload = {
        "harness": __version__,
        "contract": CONTRACT_VERSION,
        "adapter": adapter,
        "adapter_implemented": implemented,
        "available_adapters": list(available_adapters()),
        "tier": tier.value,
        "capabilities": list(declared.sorted_names()),
        "python": python_payload,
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
        _safe_print(f"pact-harness doctor  {__version__} (contract v{CONTRACT_VERSION})")
        label = adapter if implemented else f"{adapter} (not implemented in this build)"
        _safe_print(f"adapter      : {label}")
        _safe_print(f"tier         : {tier.value}")
        runtime = python.runtime
        if runtime:
            note = "" if runtime.certified else " (uncertified; upstream certifies 3.12)"
            _safe_print(
                f"python       : {runtime.version_text} at "
                f"{_sanitize_path_display(str(runtime.executable), bound=512)} "
                f"via {runtime.source}{note}"
            )
        else:
            _safe_print("python       : none resolved")
        _safe_print(f"state root   : {state_root_payload['path']} ({effective_state.source})")
        _safe_print(f"memory       : {memory_display or 'unavailable'} (upstream-pinned)")
        _safe_print(f"compat root  : {compat_root_display}")
        _safe_print(
            f"state contract: {contract['contract_artifact']} "
            f"({len(contract['state_contract'])} rows, "
            f"{len(compat_writes_display)} compat writes)"
        )
        owners: dict[str, int] = {}
        for row in contract["state_contract"]:
            owner_name = str(row["owner"])
            owners[owner_name] = owners.get(owner_name, 0) + 1
        _safe_print("  owners       : " + ", ".join(f"{name} {count}" for name, count in sorted(owners.items())))
        for class_id, entry in compat_writes_display.items():
            target = f" -> {entry['target']}" if entry.get("target") else ""
            _safe_print(f"  compat {class_id:13}: {entry['path']} ({entry['kind']}){target}")
        source_suffix = "" if source == "vendored" else f" ({source})"
        dirty_suffix = ", dirty" if plugin_dirty else ""
        _safe_print(f"plugin root  : {plugin_root_display}{source_suffix}{dirty_suffix}")
        if registry_payload:
            _safe_print(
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
            _safe_print(f"applicability: {summary}")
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
            _safe_print(
                "event coverage: "
                f"{reachable}/{registrations} registrations reachable, "
                f"{declared_unsupported} declared unsupported{breakdown}"
            )
        if adapter == "dsh" and lifecycle is not None:
            _safe_print(f"lifecycle    : {lifecycle['stop']}")
            _safe_print(f"               {lifecycle['wake']}")
            _safe_print(f"               {lifecycle['precompact']}; {lifecycle['compact']}")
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
                _safe_print(
                    f"wake ledger  : {ledger['path']} "
                    f"({len(ledger['ledgers'])} ledger(s), "
                    f"{ledger['unconfirmed_count']} unconfirmed, latest to={latest['to']} "
                    f"age={age_text}{per_team})"
                )
            else:
                _safe_print(
                    f"wake ledger  : {ledger['path']} "
                    f"({len(ledger['ledgers'])} ledger(s), 0 unconfirmed)"
                )
            stale = ledger["stale_unconfirmed"]
            if stale:
                oldest = max(stale, key=lambda row: row.get("age_seconds") or 0)
                _safe_print(
                    f"wake stale   : {len(stale)} unconfirmed wake(s) older than "
                    f"{_WAKE_STALE_SECONDS}s — oldest to={oldest['to']} "
                    f"team={oldest.get('team') or 'legacy'} "
                    f"age={oldest.get('age_seconds')}s (warning, not an error)"
                )
            memory_counts = payload["agent_memory"]
            if isinstance(memory_counts, dict):
                _safe_print(
                    f"agent memory : {payload['agent_memory_root']} "
                    f"({memory_counts['agents']} agent(s), {memory_counts['with_memory_index']} with MEMORY.md)"
                )
            else:
                _safe_print("agent memory : unavailable (cannot resolve home directory)")
            if mirror_payload is not None:
                _safe_print(
                    f"task mirror  : {_sanitize_path_display(str(mirror_payload['path']), bound=512)} "
                    f"(root {mirror_payload['root']}, {len(mirror_payload['teams'])} team dir(s))"
                )
                for team in mirror_payload["teams"]:
                    if team["state"] != "directory":
                        _safe_print(
                            f"  team {_sanitize_diagnostic_text(str(team['name']), bound=240)}: "
                            f"{team['state']}"
                        )
        journal_text = payload["journal"]
        if isinstance(journal_text, dict):
            unreadable_rows = journal_text["unreadable"]
            unreadable_count = len(unreadable_rows) if isinstance(unreadable_rows, list) else 0
            scan_error = _sanitize_diagnostic_text(
                str(journal_text.get("scan_error") or "").strip(), bound=240
            )
            if journal_text["scanned"]:
                scan_suffix = ""
            elif scan_error:
                scan_suffix = f"; scan failed: {scan_error}"
            else:
                scan_suffix = "; scan failed"
            _safe_print(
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
                _safe_print(
                    "tool catalog : "
                    f"{catalog_summary['declared']} declared "
                    f"({catalog_summary['observed']} observed), "
                    f"{catalog_summary['mutating']} mutating, "
                    f"{catalog_summary['gated']} gated / {catalog_summary['exempt']} exempt, "
                    f"{catalog_summary['unverified']} unverified"
                )
                alias_payload = tool_catalog_payload.get("aliases")
                alias_rows = alias_payload if isinstance(alias_payload, list) else []
                if adapter == "dsh" or alias_rows:
                    alias_names = ", ".join(
                        f"{row.get('native')} -> {row.get('canonical')}"
                        for row in alias_rows
                        if isinstance(row, dict)
                    )
                    _safe_print(
                        "tool aliases : "
                        f"{len(alias_rows)} declared ({alias_names or 'none'}); "
                        "static export agreement only, live validation unavailable"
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
            _safe_print(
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
                    _safe_print(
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
                _safe_print(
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
                    _safe_print(
                        f"  {str(row.get('capability', '')):28} "
                        f"{str(row.get('rung', ''))} "
                        f"{str(row.get('evidenceClass', ''))} "
                        f"{str(row.get('status', ''))}"
                    )
        if modules_payload:
            _safe_print(f"hook modules : {len(modules_payload)}")
            if activation_payload is not None:
                if activation_payload:
                    mode_text = _forge_display_text(
                        str(activation_payload.get("mode")), bound=64
                    )
                    at_text = _forge_display_text(
                        str(activation_payload.get("activatedAt")), bound=80
                    )
                    _safe_print(f"activation   : mode {mode_text} at {at_text}")
                else:
                    _safe_print("activation   : recorded (no allowlisted fields)")
            elif activation_error:
                _safe_print(
                    f"activation   : error ({_sanitize_diagnostic_text(activation_error, bound=240)})"
                )
            else:
                _safe_print("activation   : none recorded for this adapter")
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
                _safe_print(
                    "antigravity  : "
                    f"{plugin_dir_text} "
                    f"(installed, {hooks_count} hooks, mcp {mcp_state}, "
                    f"{link_count} skill symlink(s){extra_links_text})"
                )
            else:
                _safe_print(f"antigravity  : {plugin_dir_text} (not installed)")
        if kimi_code_payload is not None:
            activation = kimi_code_payload.get("activation", {})
            coverage = kimi_code_payload.get("coverage", {})
            tools = kimi_code_payload.get("tool_claims", {})
            _safe_print(
                "kimi install : "
                f"{kimi_code_payload.get('plugin_root')} "
                f"(mode {kimi_code_payload.get('mode', 'unknown')}, "
                f"active {activation.get('enabled', False) if isinstance(activation, dict) else False})"
            )
            if isinstance(coverage, dict):
                _safe_print(
                    "kimi hooks   : "
                    f"{coverage.get('registrations', 0)} registrations on "
                    f"{len(coverage.get('events', []))} events"
                )
            if isinstance(tools, dict) and tools:
                _safe_print(f"kimi MCP     : {len(tools.get('tools', []))} tools, healthy {tools.get('ok', False)}")
            for limitation in kimi_code_payload.get("host_limitations", []):
                _safe_print(f"host limit   : {limitation}")
        if bundles_payload is not None:
            _safe_print(
                "bundles      : "
                f"plugin market {_bundle_state(bundles_payload.get('plugin_market'))}; "
                f"plugin manager {_bundle_state(bundles_payload.get('plugin_manager'))} "
                "(PACT never invokes it)"
            )
        if vendor_payload:
            describe = vendor_payload.get("describe") or "no exact tag"
            suffix = "" if vendor_payload.get("at_pin") else ", not at pin"
            _safe_print(
                "vendor       : "
                f"{(vendor_payload.get('commit') or 'unknown')[:12]} ({describe}){suffix}"
            )
        _safe_print(
            "contract     : "
            + ("event.v1 + directive.v1 OK" if not schema_problems else "schema problems (see errors)")
        )
        _safe_print(
            "transport    : cold"
            + ("; warm available" if warm_supported() else "; warm unavailable on this platform")
        )
        _safe_print(f"github       : {github['state']} ({github['reason']})")
        if forge is not None:
            _safe_print(f"forge        : {forge['display']}")
        _safe_print(
            f"checks       : {len(errors)} error(s), {len(warnings)} warning(s), {len(notes)} note(s)"
        )
        for label_kind, items in (("error", errors), ("warning", warnings), ("note", notes)):
            for item in items:
                _safe_print(f"  {label_kind}: {_sanitize_path_display(str(item), bound=2048)}")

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
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    verb = "uninstalled" if uninstall else "installed"
    _safe_print(f"{verb} generic advisory surface")
    _safe_print(f"target      : {result.target}")
    _safe_print(f"agents.md   : {result.agents_md}")
    _safe_print(f"skills root : {result.skills_root}")
    _safe_print(f"skills      : {len(result.linked)} linked")
    for name in result.skipped:
        _safe_print(f"skipped     : {name}")
    for note in result.notes:
        _safe_print(f"note        : {note}")
    if not uninstall:
        _safe_print("next        : start the server with: pact mcp serve")
    return EXIT_OK


def _cmd_uninstall_generic(args: argparse.Namespace) -> int:
    """Remove the advisory surface."""
    return _cmd_install_generic(args, uninstall=True)


def _cmd_install(args: argparse.Namespace) -> int:
    """Install the bridge into a host platform."""
    from .install.dsh import InstallError, install_dsh, is_gui_profile

    canonical_platform = normalize_adapter_id(args.platform)
    normalized_ag_args: _NormalizedAntigravityInstallArgs | None = None
    ag_venv_state_root: Path | None = None
    if canonical_platform == "antigravity":
        scope_error = _validate_antigravity_scope_args(args, verb="install")
        if scope_error is not None:
            return scope_error
        normalized_ag_args, preflight_err = _preflight_antigravity_install_args(args)
        if preflight_err is not None or normalized_ag_args is None:
            _safe_print(f"pact: {preflight_err or 'invalid install arguments'}", file=sys.stderr)
            return EXIT_PROBLEM
        if getattr(args, "venv", False):
            ag_venv_state_root, venv_preflight_err = _preflight_antigravity_venv_state(
                args, normalized=normalized_ag_args
            )
            if venv_preflight_err is not None:
                _safe_print(f"pact: {venv_preflight_err}", file=sys.stderr)
                return EXIT_PROBLEM

    if getattr(args, "venv", False):
        from .install.venv import VenvError, ensure_venv, venv_root

        if canonical_platform == "antigravity" and ag_venv_state_root is not None:
            venv_state = ag_venv_state_root
        elif getattr(args, "state_root", None) is not None:
            venv_state_resolved, state_err = _resolve_cli_state_root(args.state_root)
            if state_err is not None or venv_state_resolved is None:
                return state_err if state_err is not None else EXIT_USAGE
            venv_state = venv_state_resolved
        else:
            try:
                venv_state = resolve_state_root(adapter=canonical_platform).path
            except (OSError, RuntimeError, ValueError) as exc:
                _safe_print(
                    f"pact: cannot resolve state root: {_sanitize_diagnostic_text(str(exc))}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
        try:
            venv = ensure_venv(venv_root(state_root=venv_state))
        except (VenvError, OSError, RuntimeError, ValueError) as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc))}", file=sys.stderr)
            return EXIT_PROBLEM
        state_word = "created" if venv.created else "reused"
        line = f"venv {state_word}: {venv.path} ({venv.python_version or 'unknown'})"
        _safe_print(line, file=sys.stderr if args.json else sys.stdout)

    if canonical_platform == "antigravity":
        return _cmd_install_antigravity(args, normalized=normalized_ag_args)
    if canonical_platform == "mcp":
        return _cmd_install_generic(args)
    if canonical_platform == "claude-code":
        return _cmd_install_claude_code(args)
    if canonical_platform == "kimi-code":
        return _cmd_install_kimi_code(args)
    if canonical_platform != "dsh":
        _safe_print(f"pact: install for {args.platform!r} is not implemented yet", file=sys.stderr)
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
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_USAGE
    except (InstallError, PactHarnessError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"installed {args.platform} into profile {result.profile!r}")
        _safe_print(f"profile dir : {result.profile_dir}")
        _safe_print(f"patch       : {result.patch_path}")
        _safe_print(f"mode        : {result.mode}")
        _safe_print(f"enforcing   : {', '.join(result.enforce_gates) or 'nothing'}")
        for note in result.notes:
            _safe_print(f"note        : {note}")
        if is_gui_profile(result.profile):
            # G-19: the desktop profile is app-managed; telling the user to dump
            # it from the CLI is exactly the boot the design forbids.
            _safe_print("next        : restart DeepSeek Harness to pick up the profile patch")
        else:
            _safe_print("next        : dsh --profile " + result.profile + " --dump-config | grep pact-dsh")
    return EXIT_OK


def _cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove the bridge from a host platform."""
    from .install.dsh import InstallError, uninstall_dsh

    canonical_platform = normalize_adapter_id(args.platform)
    if canonical_platform == "antigravity":
        return _cmd_uninstall_antigravity(args)
    if canonical_platform == "mcp":
        return _cmd_uninstall_generic(args)
    if canonical_platform == "claude-code":
        return _cmd_uninstall_claude_code(args)
    if canonical_platform == "kimi-code":
        return _cmd_uninstall_kimi_code(args)
    if canonical_platform != "dsh":
        _safe_print(f"pact: uninstall for {args.platform!r} is not implemented yet", file=sys.stderr)
        return EXIT_PROBLEM
    try:
        result = uninstall_dsh(
            profile=args.profile,
            dsh_home=Path(args.dsh_home) if args.dsh_home else None,
            cli=args.dsh_cli,
            unregister=not args.no_unregister,
        )
    except (InstallError, PactHarnessError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"uninstalled {args.platform} from profile {result.profile!r}")
        _safe_print(f"patch       : {result.patch_path}")
        _safe_print(f"block       : {'removed' if result.block_removed else 'not present'}")
        for note in result.notes:
            _safe_print(f"note        : {note}")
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

    adapter = normalize_adapter_id(args.adapter or "dsh")
    if adapter != "dsh":
        _safe_print(f"pact: pact mode supports only the dsh adapter, not {adapter!r}", file=sys.stderr)
        return EXIT_USAGE

    changes: dict[str, str] = {}
    if args.gate and args.all is not None:
        _safe_print("pact: --all cannot be combined with --gate", file=sys.stderr)
        return EXIT_USAGE
    for spec in args.gate or []:
        gate, separator, value = spec.partition("=")
        if not separator or not gate.strip() or not value.strip():
            _safe_print(f"pact: expected --gate ID=MODE, got {spec!r}", file=sys.stderr)
            return EXIT_USAGE
        value = value.strip()
        if value not in MODES:
            _safe_print(f"pact: mode must be one of {', '.join(sorted(MODES))}, got {value!r}", file=sys.stderr)
            return EXIT_USAGE
        changes[gate.strip()] = value
    all_mode = args.all
    if all_mode is not None and all_mode not in MODES:
        _safe_print(f"pact: mode must be one of {', '.join(sorted(MODES))}, got {all_mode!r}", file=sys.stderr)
        return EXIT_USAGE

    matrix = None
    matrix_error: str | None = None
    root = find_harness_root()
    if root is not None:
        try:
            matrix = load_matrix(harness_matrix_path(root))
        except GateMatrixError as exc:
            matrix_error = _sanitize_diagnostic_text(str(exc), bound=1024)
    else:
        matrix_error = "harness root not found; enter a harness checkout to validate gate ids"
    # Format/reserved-key validation comes first (even without a matrix): a
    # colliding id must be refused with its own message, not "unknown gate".
    for gate in changes:
        try:
            validate_gate_id(gate)
        except ModeTableError as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_USAGE
    if matrix is not None:
        known = matrix.gate_ids()
        for gate in changes:
            if gate not in known:
                _safe_print(f'pact: unknown gate "{gate}"; known: {", ".join(known)}', file=sys.stderr)
                return EXIT_USAGE

    try:
        home = Path(args.dsh_home) if args.dsh_home else resolve_dsh_home()
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    try:
        target = resolve_target(home, args.profile)
    except ModeTableError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_USAGE

    editing = bool(changes) or all_mode is not None
    if editing:
        if matrix is None:
            _safe_print(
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
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_USAGE
        if args.json:
            print(json.dumps(outcome.to_dict(), indent=2, sort_keys=True))
        else:
            _safe_print(f"profile     : {outcome.profile}")
            _safe_print(f"patch       : {outcome.patch_path}")
            for line in outcome.diff or ("(no change)",):
                _safe_print(line)
            _safe_print(
                "dry run     : nothing written"
                if outcome.dry_run
                else "written     : gates table updated"
            )
        return EXIT_OK

    table = read_profile_table(target)
    if table is None:
        _safe_print(
            f"pact: no pact-harness block in {target.patch_path}; "
            f"run pact install dsh --profile {target.profile}",
            file=sys.stderr,
        )
        return EXIT_USAGE

    activation: dict[str, Any] | None = None
    try:
        state = resolve_state_root(adapter=adapter)
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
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

    _safe_print(f"profile    : {table.profile} ({table.patch_path})")
    enforce_text = ", ".join(table.enforce_gates) if table.enforce_gates else "(none)"
    _safe_print(f"global     : mode {table.mode}, enforceGates: {enforce_text}")
    if matrix is None:
        _safe_print(f"matrix     : unavailable ({matrix_error})")
        _safe_print(f"{'gate':28} mode      source")
        for gate, mode in sorted(table.gates.items()):
            _safe_print(f"  {gate:26} {mode:8} profile")
        return EXIT_OK
    _safe_print(
        f"{'gate':28} {'event':22} {'control':7} {'mode':8} {'source':12} "
        f"{'parity':8} eligible"
    )
    for row in rows:
        events = " / ".join(row.events)
        _safe_print(
            f"  {row.gate:26} {events:22} {row.control:7} {row.mode:8} "
            f"{row.source:12} {row.parity:8} {'yes' if row.eligible else 'no'}"
        )
    for failure in failures:
        _safe_print(f"problem: {failure}", file=sys.stderr)
    for warning in warnings:
        _safe_print(f"warning: {warning}", file=sys.stderr)
    return EXIT_PROBLEM if failures else EXIT_OK


def _cmd_event(args: argparse.Namespace) -> int:
    """Evaluate one pact.event.v1 document from stdin and print its envelope."""
    from .adapters.registry import get_adapter
    from .contract import EventV1
    from .engine import config_for, evaluate

    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        _safe_print(
            f"pact: event stdin is not JSON: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    event = EventV1.from_dict(payload)
    adapter = get_adapter(args.adapter)
    event_plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or event_plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    event_state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    try:
        config = config_for(
            adapter_id=adapter.id,
            plugin_root=event_plugin_root,
            state_root=event_state_root,
            python=args.python,
            base_env=dict(os.environ),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    envelope = evaluate(event, config, adapter=adapter)

    def _scrub_json_surrogates(value: Any) -> Any:
        if isinstance(value, str):
            return _forge_scrub_surrogates(value)
        if isinstance(value, dict):
            return {
                (
                    _forge_scrub_surrogates(key) if isinstance(key, str) else key
                ): _scrub_json_surrogates(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [_scrub_json_surrogates(item) for item in value]
        if isinstance(value, tuple):
            return tuple(_scrub_json_surrogates(item) for item in value)
        return value

    safe_envelope = _scrub_json_surrogates(envelope.to_dict())
    encoded = json.dumps(safe_envelope, ensure_ascii=False, separators=(",", ":"))
    try:
        print(encoded)
    except UnicodeEncodeError:
        print(json.dumps(safe_envelope, ensure_ascii=True, separators=(",", ":")))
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
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
    canonical_adapter = normalize_adapter_id(args.adapter)
    try:
        report = run_conformance(
            plugin_root,
            adapter_id=canonical_adapter,
            python=args.python,
            state_root=state_root,
            extra_frames=extra_frames,
        )
    except PactHarnessError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    parity = None
    if getattr(args, "parity", False):
        from .conformance.parity import run_parity

        try:
            parity = run_parity(
                plugin_root,
                adapter_id=canonical_adapter,
                python=args.python,
                extra_frames=extra_frames,
            )
        except PactHarnessError as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
    if args.json:
        payload = report.to_dict()
        if parity is not None:
            payload["parity"] = parity.to_dict()
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        _safe_print(f"conformance  : {len(report.checks)} checks across {len(report.frames)} frames")
        _safe_print(
            "registrations: "
            f"{report.exercised}/{report.total_registrations} exercised"
        )
        _safe_print(f"failures     : {len(report.failures)}")
        for failure in report.failures:
            _safe_print(f"  failed: {failure}")
        for key in report.uncovered:
            _safe_print(f"  uncovered: {key}")
        if parity is not None:
            _safe_print(
                f"byte parity  : {len(parity.cells)} cells across {parity.frames} frames, "
                f"{parity.mismatched} mismatch(es)"
            )
            for failure in parity.failures:
                _safe_print(f"  diverged: {failure}")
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
            platform=normalize_adapter_id(args.platform),
            pact_version=pact_version,
            commit=commit,
        )
    except PlaybookError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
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
        _safe_print(f"playbook     : {destination}")
        _safe_print(f"platform     : {playbook.platform}")
        _safe_print(
            "contents     : "
            f"{counts['personas']} personas, {counts['commands']} commands, "
            f"{counts['skills']} skills, {counts['protocols']} protocols"
        )
        # G-15 follow-up: informational exclusions live on the notes channel, so
        # the build output must surface them instead of silently dropping them.
        for note in playbook.notes:
            _safe_print(f"note         : {note}")
        for warning in playbook.warnings:
            _safe_print(f"warning      : {warning}")
    return EXIT_OK


def _plugin_root_from(
    value: str | None, *, harness_root: Any = _UNSET
) -> Path | None:
    """Resolve an explicit --plugin-root, accepting a repository or a plugin dir.

    A caller who clones upstream points at the repository, whose plugin lives in
    a directory of the same name. Accepting both means the flag matches what the
    caller sees in their editor. Explicit values validate controls/whitespace
    and expand tilde prefixes strictly via ``expand_tilde_path_strict()``
    (matching ``_resolve_cli_state_root()`` and ``resolve_plugin_root()``).
    """
    if value is not None:
        expanded, err = _validate_explicit_cli_path(value)
        if err is not None or expanded is None:
            raise ValueError(err or "invalid --plugin-root")
        return plugin_dir(expanded)
    if harness_root is _UNSET:
        return resolve_plugin_root()
    if harness_root is not None:
        return resolve_plugin_root(harness_root=harness_root)
    # Explicit harness_root=None (R109-COD-S1): caller already ran find_harness_root()
    # and received None. Preserve any monkeypatched cli.resolve_plugin_root seam or
    # non-ASCII-space-only PACT_PLUGIN_ROOT override, and otherwise check read_dev_link()
    # directly so paths.resolve_plugin_root() does not perform a redundant second walk.
    if resolve_plugin_root is not _PATHS_RESOLVE_PLUGIN_ROOT:
        return resolve_plugin_root(harness_root=None)
    if (os.environ.get("PACT_PLUGIN_ROOT") or "").strip(" "):
        return resolve_plugin_root(harness_root=None)
    return read_dev_link(env=os.environ)


def _resolve_cli_plugin_root(
    value: str | None,
    *,
    missing_message: str = (
        "pact: plugin root unresolved; pass --plugin-root or set PACT_PLUGIN_ROOT"
    ),
    allow_missing: bool = False,
    harness_root: Any = _UNSET,
) -> tuple[Path | None, int | None]:
    """Resolve a CLI plugin root, mapping explicit flag errors to EXIT_USAGE and env errors to EXIT_PROBLEM."""
    env_label = "plugin root"
    if value is None:
        raw_env = os.environ.get("PACT_PLUGIN_ROOT") or ""
        if _has_unsafe_path_controls(raw_env):
            _safe_print(
                "pact: invalid PACT_PLUGIN_ROOT: must not contain NUL or control/bidi characters: "
                f"{_sanitize_diagnostic_text(raw_env, bound=240)}",
                file=sys.stderr,
            )
            return None, EXIT_PROBLEM
        if _has_lone_surrogate(raw_env):
            _safe_print(
                "pact: invalid PACT_PLUGIN_ROOT: must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(raw_env, bound=240)}",
                file=sys.stderr,
            )
            return None, EXIT_PROBLEM
        if any(ch != " " and ch.isspace() for ch in raw_env):
            _safe_print(
                "pact: invalid PACT_PLUGIN_ROOT: must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(raw_env, bound=240)}",
                file=sys.stderr,
            )
            return None, EXIT_PROBLEM
        if raw_env.strip():
            env_label = "PACT_PLUGIN_ROOT"
    try:
        plugin_root = (
            _plugin_root_from(value)
            if harness_root is _UNSET
            else _plugin_root_from(value, harness_root=harness_root)
        )
    except (ValueError, RuntimeError, OSError) as exc:
        if value is not None:
            _safe_print(
                f"pact: invalid --plugin-root: {_sanitize_diagnostic_text(str(exc), bound=320)}",
                file=sys.stderr,
            )
            return None, EXIT_USAGE
        _safe_print(
            f"pact: invalid {env_label}: {_sanitize_diagnostic_text(str(exc), bound=240)}",
            file=sys.stderr,
        )
        return None, EXIT_PROBLEM
    if plugin_root is None:
        if allow_missing:
            return None, None
        _safe_print(missing_message, file=sys.stderr)
        return None, EXIT_PROBLEM

    def _reject_invalid_path_text(path_text: str, *, resolved: bool) -> int | None:
        source_prefix = (
            f"pact: invalid --plugin-root: {'resolved' if resolved else 'expanded'} path"
            if value is not None
            else (
                f"pact: invalid {env_label}: resolved path"
                if resolved
                else f"pact: invalid {env_label}:"
            )
        )
        rc = EXIT_USAGE if value is not None else EXIT_PROBLEM
        if _has_unsafe_path_controls(path_text):
            _safe_print(
                f"{source_prefix} must not contain NUL or control/bidi characters: "
                f"{_sanitize_diagnostic_text(path_text, bound=240)}",
                file=sys.stderr,
            )
            return rc
        if _has_lone_surrogate(path_text):
            _safe_print(
                f"{source_prefix} must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(path_text, bound=240)}",
                file=sys.stderr,
            )
            return rc
        if any(ch != " " and ch.isspace() for ch in path_text):
            _safe_print(
                f"{source_prefix} must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(path_text, bound=240)}",
                file=sys.stderr,
            )
            return rc
        return None

    bad_rc = _reject_invalid_path_text(str(plugin_root), resolved=False)
    if bad_rc is not None:
        return None, bad_rc
    try:
        canonical = _resolve_reject_eloop(plugin_root)
    except (OSError, RuntimeError, ValueError) as exc:
        if value is not None:
            _safe_print(
                "pact: invalid --plugin-root: cannot resolve path: "
                f"{_sanitize_diagnostic_text(str(exc), bound=320)}",
                file=sys.stderr,
            )
            return None, EXIT_USAGE
        _safe_print(
            f"pact: invalid {env_label}: cannot resolve path: "
            f"{_sanitize_diagnostic_text(str(exc), bound=240)}",
            file=sys.stderr,
        )
        return None, EXIT_PROBLEM
    canonical_rc = _reject_invalid_path_text(str(canonical), resolved=True)
    if canonical_rc is not None:
        return None, canonical_rc
    return plugin_root, None


def _resolve_cli_state_root(
    value: str | None, *, flag: str = "--state-root"
) -> tuple[Path | None, int | None]:
    """Expand an explicit CLI state-root flag strictly via ``expand_tilde_path_strict()`` (COLD-R93-N1/R94-WARM-S4/COLD-R94-N1/R95-COD-N1)."""
    if value is None:
        return None, None
    expanded, err = _validate_explicit_cli_path(value)
    if err is not None or expanded is None:
        _safe_print(f"pact: invalid {flag}: {err}", file=sys.stderr)
        return None, EXIT_USAGE
    return expanded, None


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
        _safe_print("pact: harness root not found", file=sys.stderr)
        return EXIT_PROBLEM
    try:
        pin = load_pin(harness)
    except VendorError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    report = check_release(pin, repository=args.repository)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    elif not report.checked:
        _safe_print(
            f"upstream check failed: {_sanitize_diagnostic_text(str(report.error), bound=1024)}",
            file=sys.stderr,
        )
    else:
        _safe_print(f"pinned       : {report.pinned_version} ({report.pinned_commit[:12]})")
        _safe_print(f"latest       : {report.latest_version} ({report.latest_tag})")
        _safe_print(f"behind       : {report.behind}")
        for tag in report.newer_tags[:10]:
            _safe_print(f"  newer: {tag}")
    return EXIT_OK if report.checked or args.json else EXIT_PROBLEM


def _cmd_upstream_diff(args: argparse.Namespace) -> int:
    """Classify the difference between two surface documents."""
    from .upstream.diff import Level, diff_surfaces

    try:
        old = _load_surface_document(args.old)
        new = _load_surface_document(args.new)
    except (OSError, ValueError, PactHarnessError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    report = diff_surfaces(old, new)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"level        : {report.level.value} ({'automatic' if report.automatic else 'needs work'})")
        _safe_print(f"differences  : {len(report.differences)}")
        for difference in report.differences:
            detail = f" — {difference.detail}" if difference.detail else ""
            _safe_print(f"  {difference.level.value} {difference.kind}: {difference.identity}{detail}")
        facts = report.facts
        _safe_print(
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
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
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
            _safe_print(f"surface      : {destination}")
            registry = document["registry"]
            _safe_print(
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
        _safe_print(f"registrations: {facts.get('registrations')}")
        _safe_print(f"env reads    : {facts.get('env_reads')}")
        _safe_print(f"artifacts    : {facts.get('artifacts')}")
        _safe_print(f"errors       : {len(report.errors)}")
        for item in report.errors:
            _safe_print(f"  error: {item}")
        for item in report.warnings:
            _safe_print(f"  warning: {item}")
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
    except (ValueError, RecursionError) as exc:
        _safe_print(
            f"pact: stdin is not JSON: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    if not isinstance(frame, dict):
        _safe_print("pact: stdin must be a JSON object", file=sys.stderr)
        return EXIT_PROBLEM
    adapter = get_adapter(args.adapter)
    if "kind" in frame and "adapter" in frame:
        try:
            event = EventV1.from_dict(frame)
        except PactHarnessError as exc:
            _safe_print(
                f"pact: not a pact.event.v1 document: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
    else:
        try:
            event = adapter.normalize(frame)
        except Exception as exc:  # noqa: BLE001 -- a bad frame is a usage error
            _safe_print(
                "pact: frame is neither pact.event.v1 nor a native event: "
                f"{_sanitize_diagnostic_text(str(exc), bound=1024)}",
                file=sys.stderr,
            )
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
        _safe_print(
            f"pact: no registration named {args.hook_id!r} on {manifest_event}; modules: {modules}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    registration = candidates[0]
    explicit_state_root, state_rc = _resolve_cli_state_root(args.state_root)
    if state_rc is not None:
        return state_rc
    if explicit_state_root is not None:
        state_root = explicit_state_root
    else:
        try:
            state_root = resolve_state_root(adapter=adapter.id).path
        except (OSError, RuntimeError, ValueError) as exc:
            _safe_print(
                f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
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
    adapter = normalize_adapter_id(args.adapter or detect_adapter())
    try:
        source = (
            expand_tilde_path_strict(args.from_dir)
            if args.from_dir
            else resolve_state_root(adapter=adapter).path
        )
        target = expand_tilde_path_strict(args.to)
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: cannot resolve migrate-state path: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    if not source.is_dir():
        _safe_print(f"pact: nothing to migrate: {source} does not exist")
        return EXIT_OK
    try:
        source_resolved = _resolve_reject_eloop(source)
        target_resolved = _resolve_reject_eloop(target)
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: cannot resolve migrate-state path: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    # A-B2: if the pinned memory path is a compat symlink into this state root,
    # the move would leave it dangling. Record where it points (relative) and
    # re-point it atomically after the move.
    try:
        pinned = resolve_memory_dir() / "memory.db"
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(
            f"pact: cannot resolve memory directory: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    link_relative: Path | None = None
    if pinned.is_symlink():
        try:
            link_relative = _resolve_reject_eloop(pinned).relative_to(source_resolved)
        except (OSError, RuntimeError, ValueError):
            link_relative = None
    if (
        target_resolved == source_resolved
        or source_resolved in target_resolved.parents
        or target_resolved in source_resolved.parents
    ):
        _safe_print("pact: source and target must not contain one another", file=sys.stderr)
        return EXIT_PROBLEM
    entries = sorted(source.iterdir())
    conflicts = [entry.name for entry in entries if (target / entry.name).exists()]
    if conflicts:
        _safe_print(
            "pact: refusing a partial move; target already has: " + ", ".join(conflicts),
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    verified_plugin_root: Path | None = None
    if link_relative is not None:
        verified_plugin_root, plugin_rc = _resolve_cli_plugin_root(
            getattr(args, "plugin_root", None), allow_missing=True
        )
        if plugin_rc is not None:
            return plugin_rc
    if args.dry_run:
        _safe_print(f"would move {len(entries)} entries: {source} -> {target}")
        for entry in entries:
            _safe_print(f"  {entry.name}")
        return EXIT_OK
    target.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        shutil.move(str(entry), str(target / entry.name))
    if not any(source.iterdir()):
        source.rmdir()
    if link_relative is not None:
        moved_store = target_resolved / link_relative
        if not moved_store.is_file():
            _safe_print(
                f"pact: MIGRATE_STATE_LINK_FAILED: the moved memory store is missing at {moved_store}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        try:
            old_link = str(_resolve_reject_eloop(pinned))
        except (OSError, RuntimeError, ValueError) as exc:
            fallback_link: str | None = None
            if pinned.is_symlink():
                try:
                    fallback_link = os.readlink(pinned)
                except OSError:
                    fallback_link = None
            if not fallback_link:
                _safe_print(
                    "pact: MIGRATE_STATE_LINK_FAILED: cannot resolve existing compat link: "
                    f"{_sanitize_diagnostic_text(str(exc), bound=1024)}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
            old_link = fallback_link

        def _atomic_replace_symlink(target_str: str, *, kind: str = "") -> None:
            tag = f".{kind}" if kind else ""
            temp_path: Path | None = None
            for _ in range(16):
                candidate = pinned.with_name(
                    f"{pinned.name}{tag}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
                )
                try:
                    os.symlink(target_str, candidate)
                except FileExistsError:
                    continue
                temp_path = candidate
                break
            if temp_path is None:
                raise OSError(
                    f"unable to allocate unique temporary symlink next to {pinned}"
                )
            try:
                os.replace(temp_path, pinned)
            except BaseException:
                try:
                    temp_path.unlink()
                except OSError:
                    pass
                raise

        try:
            _atomic_replace_symlink(str(moved_store))
            if os.stat(pinned).st_ino != os.stat(moved_store).st_ino:
                raise OSError("the re-pointed compat link does not resolve to the moved store")
            if verified_plugin_root is not None:
                from .memory import CliMemoryBackend

                status = CliMemoryBackend(
                    plugin_root=verified_plugin_root, state_root=target_resolved
                ).status()
                if not status.exists or _resolve_reject_eloop(
                    Path(status.location)
                ) != _resolve_reject_eloop(pinned.parent):
                    raise OSError(
                        "memory status does not resolve the moved store "
                        f"(location={status.location}, exists={status.exists})"
                    )
        except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
            try:
                _atomic_replace_symlink(old_link, kind="restore")
            except OSError:
                pass
            _safe_print(
                f"pact: MIGRATE_STATE_LINK_FAILED: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        _safe_print(f"compat link re-pointed: {pinned} -> {moved_store}")
    _safe_print(f"moved {len(entries)} entries: {source} -> {target}")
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
        _safe_print("pact: --apply and --dry-run are mutually exclusive", file=sys.stderr)
        return EXIT_USAGE
    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    adapter = normalize_adapter_id(args.adapter or detect_adapter())
    try:
        state = resolve_state_root(adapter=adapter)
        target = expand_tilde_path_strict(args.to) if args.to else None
        source_file = expand_tilde_path_strict(args.from_file) if args.from_file else None
        rollback_dir = expand_tilde_path_strict(args.rollback) if args.rollback else None
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    backend = CliMemoryBackend(
        plugin_root=plugin_root,
        python=args.python or "",
        state_root=state.path,
    )
    try:
        if rollback_dir is not None:
            report = rollback_migration(
                backup_dir=rollback_dir,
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
    except (MemoryMigrationError, MemoryBackendError, OSError, RuntimeError, ValueError) as exc:
        code = getattr(exc, "code", "")
        prefix = f"{code}: " if code else ""
        _safe_print(
            f"pact: {prefix}{_sanitize_diagnostic_text(str(exc), bound=1024)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    label = "dry run (nothing written)" if not report.applied else "applied"
    _safe_print(f"migrate-memory: {report.mode} {label}")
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
            _safe_print(f"  {key:9}: {value}")
    if report.rollback_command:
        _safe_print(f"  rollback : {report.rollback_command}")
    for note in report.notes:
        _safe_print(f"  note     : {note}")
    return EXIT_OK


def _cmd_install_kimi_code(args: argparse.Namespace) -> int:
    from .install.kimi_code import KimiCodeInstallError, install_kimi_code

    mode = args.mode
    if mode is not None and mode not in {"shadow", "enforce"}:
        _safe_print("pact: kimi-code mode must be shadow or enforce", file=sys.stderr)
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
    except (KimiCodeInstallError, PactHarnessError, OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"installed kimi-code in {result.mode} mode")
        _safe_print(f"Kimi home   : {result.kimi_home}")
        _safe_print(f"state root  : {result.state_root}")
        _safe_print(f"plugin root : {result.plugin_root}")
        _safe_print(f"MCP config  : {result.mcp_config}")
        _safe_print(f"Python      : {result.python}")
        _safe_print(f"main agent  : {result.main_agent or 'host default'}")
        _safe_print(f"assets      : {result.installed} tracked")
        for path in result.preserved:
            _safe_print(f"preserved   : {path}")
        for note in result.notes:
            _safe_print(f"note        : {note}")
    return EXIT_OK


def _cmd_uninstall_kimi_code(args: argparse.Namespace) -> int:
    from .install.kimi_code import KimiCodeInstallError, uninstall_kimi_code

    try:
        result = uninstall_kimi_code(
            kimi_home=Path(args.kimi_home) if getattr(args, "kimi_home", None) else None,
            state_root=Path(args.state_root) if getattr(args, "state_root", None) else None,
        )
    except (KimiCodeInstallError, PactHarnessError, OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"uninstalled kimi-code ({result.removed} owned assets removed)")
        _safe_print(f"plugin root : {result.plugin_root}")
        for path in result.preserved:
            _safe_print(f"preserved   : {path}")
        for note in result.notes:
            _safe_print(f"note        : {note}")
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
            _safe_print(
                "pact: bridged mode owns a directory; pass --target DIR",
                file=sys.stderr,
            )
            return EXIT_PROBLEM
        try:
            result = install_bridged(Path(args.target), plugin_root)
        except ClaudeCodeInstallError as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
        if args.json:
            print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        else:
            _safe_print(f"bridged      : {result.target}")
            _safe_print(f"commands     : {result.commands} rewritten to call the shim")
            _safe_print(f"parity       : {result.parity_cells} cells byte-identical")
            for note in result.notes:
                _safe_print(f"note         : {note}")
        return EXIT_OK
    registry = HookRegistry.from_plugin_root(plugin_root)
    _safe_print("claude-code native: nothing to install")
    _safe_print(f"plugin root  : {plugin_root}")
    _safe_print(f"hook registry: {len(registry)} registrations on {len(registry.events)} events")
    _safe_print("note         : Claude Code keeps its own hooks; the harness reads the same tree")
    return EXIT_OK


def _cmd_uninstall_claude_code(args: argparse.Namespace) -> int:
    """Remove a bridged install, or report that a native one left nothing."""
    from .install.claude_code import ClaudeCodeInstallError, uninstall_bridged

    target = getattr(args, "target", None)
    if target and target != ".":
        try:
            manifest = uninstall_bridged(Path(target))
        except ClaudeCodeInstallError as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
        if getattr(args, "json", False):
            print(json.dumps({"removed": manifest}, indent=2, sort_keys=True))
        else:
            _safe_print(f"removed      : {target}")
            _safe_print(f"had commands : {manifest.get('commands')}")
        return EXIT_OK
    _safe_print("claude-code native: nothing was installed, so there is nothing to remove")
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
                _safe_print(f"corpus       : {destination}")
                _safe_print(f"frames       : {len(frames)}")
                return EXIT_OK
            if not args.repo:
                _safe_print("pact: harvest-upstream needs --repo or --from-recorded", file=sys.stderr)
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
            _safe_print(f"corpus       : {args.out}")
            _safe_print(f"frames       : {count}")
            _safe_print(f"pytest exit  : {code}")
            return EXIT_OK if code == 0 else EXIT_PROBLEM
        except UpstreamCorpusError as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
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
                _safe_print(f"baseline     : {destination}")
                _safe_print(f"pact         : {version or 'unknown'}")
                _safe_print(f"cells        : {len(record.cells)}")
                _safe_print(f"hooks        : {len({cell.hook for cell in record.cells})}")
                _safe_print(f"frames       : {len({cell.frame for cell in record.cells})}")
            return EXIT_OK
        recorded = load_harvest(Path(args.file))
        report = replay_harvest(plugin_root, recorded, current_version=version)
    except HarvestError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"recorded     : {report.recorded_version or 'unknown'} ({report.cells} cells)")
        _safe_print(f"current      : {report.current_version or 'unknown'}")
        _safe_print(f"changes      : {len(report.changes)}")
        for change in report.changes[:20]:
            _safe_print(f"  changed: {change.key} {change.field}: {change.before!r} -> {change.after!r}")
        for key in report.added:
            _safe_print(f"  added  : {key}")
        for key in report.removed:
            _safe_print(f"  removed: {key}")
    return EXIT_OK if report.ok else EXIT_PROBLEM


def _cmd_dev(args: argparse.Namespace) -> int:
    """Link, unlink or report a development checkout."""
    from .dev import DevLinkError, link, status, unlink
    from .paths import dev_link_file

    if args.action == "link":
        if not args.plugin:
            _safe_print("pact: dev link needs --plugin DIR", file=sys.stderr)
            return EXIT_PROBLEM
        try:
            result = link(expand_tilde_path_strict(args.plugin))
            link_path = dev_link_file()
        except (DevLinkError, OSError, RuntimeError, ValueError) as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
        payload = result.to_dict()
        payload["link_file"] = str(link_path)
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            _safe_print(f"linked       : {result.plugin_root}")
            _safe_print(f"version      : {result.version or 'unknown'}")
            _safe_print(f"dirty        : {'yes' if result.dirty else 'no' if result.dirty is False else 'not a git checkout'}")
            _safe_print("note         : PACT_PLUGIN_ROOT still wins for a single command")
        return EXIT_OK
    if args.action == "unlink":
        try:
            removed = unlink()
        except (DevLinkError, OSError, RuntimeError, ValueError) as exc:
            _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
            return EXIT_PROBLEM
        if args.json:
            print(json.dumps({"removed": removed.to_dict() if removed else None}, indent=2, sort_keys=True))
        else:
            _safe_print(f"unlinked     : {removed.plugin_root}" if removed else "nothing was linked")
        return EXIT_OK
    try:
        payload = status()
    except (DevLinkError, OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return EXIT_OK
    _safe_print(f"link file    : {payload['link_file']}")
    _safe_print(f"recorded     : {'yes' if payload['recorded'] else 'no'}")
    _safe_print(f"plugin root  : {payload['plugin_root'] or 'none'}")
    _safe_print(f"present      : {'yes' if payload['present'] else 'no'}")
    if payload["present"]:
        _safe_print(f"version      : {payload['version'] or 'unknown'}")
        dirty = payload["dirty"]
        _safe_print(f"dirty        : {'yes' if dirty else 'no' if dirty is False else 'unknown'}")
    return EXIT_OK


def _cmd_memory_status(args: argparse.Namespace) -> int:
    """Report the memory backend's location and presence."""
    from .memory import CliMemoryBackend, MemoryBackendError

    plugin_root, plugin_rc = _resolve_cli_plugin_root(args.plugin_root)
    if plugin_rc is not None or plugin_root is None:
        return plugin_rc if plugin_rc is not None else EXIT_PROBLEM
    try:
        state_root = resolve_state_root(adapter=detect_adapter()).path
    except (OSError, RuntimeError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    backend = CliMemoryBackend(
        plugin_root=plugin_root,
        python=args.python or "",
        state_root=state_root,
    )
    try:
        status = backend.status()
    except MemoryBackendError as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if args.json:
        print(json.dumps(status.to_dict(), indent=2, sort_keys=True))
    else:
        _safe_print(f"backend      : {status.backend}")
        _safe_print(f"location     : {status.location}")
        _safe_print(f"present      : {'yes' if status.exists else 'no'}")
        if status.size_bytes is not None:
            _safe_print(f"size         : {status.size_bytes} bytes")
        _safe_print(f"detail       : {status.detail}")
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
    from .runtime.warm import MAX_IDLE_TIMEOUT_S, WarmTransportError, serve
    from .runtime.worker_identity import PrivateDirError

    idle_timeout = getattr(args, "idle_timeout", None)
    if idle_timeout is not None and (
        not math.isfinite(idle_timeout)
        or idle_timeout <= 0
        or idle_timeout > MAX_IDLE_TIMEOUT_S
    ):
        _safe_print(
            f"pact: --idle-timeout must be a finite number > 0 and <= {MAX_IDLE_TIMEOUT_S:g}, "
            f"got {idle_timeout!r}",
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
    if _has_lone_surrogate(str(args.socket)):
        _safe_print(
            "pact: invalid --socket: must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(str(args.socket), bound=240)}",
            file=sys.stderr,
        )
        return EXIT_PROBLEM
    adapter_state_root = getattr(args, "adapter_state_root", None)
    resolved_adapter_sr: Path | None = None
    if adapter_state_root is not None:
        resolved_adapter_sr, adapter_sr_rc = _resolve_cli_state_root(
            adapter_state_root, flag="--adapter-state-root"
        )
        if adapter_sr_rc is not None:
            return adapter_sr_rc
    try:
        if resolved_adapter_sr is not None:
            serve(
                args.socket,
                plugin_root,
                idle_timeout_s=idle_timeout,
                adapter_state_root=resolved_adapter_sr,
            )
        else:
            serve(args.socket, plugin_root, idle_timeout_s=idle_timeout)
    except (WarmTransportError, PrivateDirError, PermissionError, OSError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    return EXIT_OK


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
        choices=["agy", "antigravity", "claude-code", "dsh", "generic", "kimi-code"],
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
        help=(
            "gate to enforce in shadow mode, or opt in an auto-shadowed gate "
            "under --mode enforce (repeatable)"
        ),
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
        choices=["agy", "antigravity", "claude-code", "dsh", "generic", "kimi-code"],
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
        help="exit cleanly after this many idle seconds (must be finite, > 0, and <= 86400)",
    )
    serve.add_argument(
        "--adapter-state-root",
        metavar="DIR",
        default=None,
        help=argparse.SUPPRESS,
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
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
