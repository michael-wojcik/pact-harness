"""Runtime hook bridge between Antigravity hooks.json and the PACT harness.

Location: python/src/pact_harness/adapters/antigravity_bridge.py
Summary: Translates Antigravity lifecycle hook stdin payloads into pact.event.v1
         events, evaluates them via lazy detached warm worker or cold engine,
         manages deterministic rootConversationId / child-UUID role resolution,
         safe team/queue state, and MCP board drain/ack across concurrent hook
         subprocesses, and emits strict Antigravity protojson.
Used by: scripts/pact-hook.py shim (installed by install/antigravity.py),
         `pact antigravity hook` CLI subcommand (cli.py), install/antigravity.py,
         and unit/integration tests.

Antigravity executes command hooks synchronously on stdin/stdout using strict
protojson schemas:

  SessionStart   -> {} or {"injectSteps": [...]}
  PreInvocation  -> {} or {"injectSteps": [...]} (plus "terminationBehavior": "terminate" on block)
  PostInvocation -> {} or {"injectSteps": [...]} (allows "terminate" | "force_continue" when set)
  PreToolUse     -> {"decision": "allow" | "deny" | "ask", "reason": ...}
  PostToolUse    -> {} (never injectSteps; visible injections are queued for next invocation)
  Stop           -> {"decision": "allow"} or {"decision": "continue", "reason": ...}

Antigravity fails open if a user/workspace hook exits non-zero or emits an
unrecognised top-level JSON key. Therefore the CLI entrypoint always emits
strict, single-line protojson to stdout and exits 0 for valid hook handling,
failing closed on PreToolUse via an explicit ``{"decision": "deny", ...}``
response whenever any gate is enforced and evaluation or argument parsing fails.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as _datetime
import errno
import hashlib
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence, TextIO

try:
    import fcntl
except ImportError:  # pragma: no cover -- non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from ..contract import Directive, EnvelopeV1, EventV1
from ..engine import config_for, evaluate as engine_evaluate
from ..errors import PactHarnessError
from ..mcp.board import is_lead_impersonating_value
from ..paths import (
    expand_tilde_path_strict,
    is_cwd_or_home,
    plugin_dir,
    resolve_plugin_root,
    resolve_safe_home,
    resolve_state_root,
)
from ..runtime.decode import (
    BLOCK_REASON_MAX_CHARS,
    CONTEXT_MAX_CHARS,
    DENY_REASON_MAX_CHARS,
    SYSTEM_MESSAGE_MAX_CHARS,
    sanitize_directive_text,
)
from ..runtime.transport import warm_supported
from ..runtime.warm import WARM_PER_REQUEST_ENV_KEYS, WarmTransport
from ..runtime.worker_identity import _pid_owns_record, identity_record_path
from .antigravity import (
    LEAD_AGENT_TYPE,
    TEAMMATE_FALLBACK_AGENT_TYPE,
    AntigravityAdapter,
    ClaudeMdSimulationError,
    _extract_conversation_leaf,
    _extract_subagent_specs,
    canonicalize_tool,
    conversation_ids_differ,
    is_child_conversation,
    is_lead_agent_type,
    normalize_tool_arguments,
    resolve_frame_project_dir,
    root_conversation_id,
    sanitize_session_id,
)

#: Default enforcement mode on a fresh installation.
DEFAULT_MODE = "shadow"

#: Default gates promoted to enforce while global mode is shadow.
#: merge_guard_pre is deliberately omitted from the default list because
#: interactive ask_question reply wire syntax remains unverified (Probe E3),
#: so merge_guard_post cannot reliably mint merge approval tokens.
DEFAULT_ENFORCE_GATES: tuple[str, ...] = ("git_commit_check",)

#: Default actor role when hook stdin omits agent identity and no pinned role exists.
#: Fail-safe "unknown" keeps non-PACT Antigravity conversations quiet until they
#: explicitly bootstrap (/pact-bootstrap) or opt into --role lead.
DEFAULT_ROLE = "unknown"

#: Gates incompatible with hard enforcement on Antigravity Tier T2:
#: - acceptance_stall_launcher: missing native task board and scheduler channels.
#: - dispatch_gate: Antigravity has no native task board (TaskCreate/TaskUpdate).
#: - merge_guard_pre: interactive ask_question reply wire format is unverified so
#:   merge_guard_post cannot reliably mint merge approval tokens.
INCOMPATIBLE_ENFORCE_GATES: tuple[str, ...] = (
    "acceptance_stall_launcher",
    "dispatch_gate",
    "merge_guard_pre",
)

#: Activation record filename under <state_root>/pact-harness/.
ACTIVATION_FILENAME = "antigravity-activation.json"

#: Default Antigravity warm worker socket & startup lock filenames under
#: <state_root>/pact-harness/.
WARM_SOCKET_FILENAME = "antigravity.sock"
WARM_START_LOCK_FILENAME = ".antigravity-worker.start.lock"
LEGACY_PROJECTION_LOCK_FILENAME = ".legacy-projection.lock"
WARM_ENV_VAR = "PACT_ANTIGRAVITY_WARM"
WARM_SPAWN_TIMEOUT_S = 2.5
WARM_STALE_WAIT_S = 0.5
WARM_IDLE_TIMEOUT_S = 600
_AF_UNIX_MAX_PATH_BYTES = 100

#: Strict OS/runtime/TLS/XDG environment allowlist copied into a spawned
#: detached warm worker so per-session secrets and ambient host variables never
#: leak across sessions sharing a global warm worker (SEC-B2-RES).
#: Per-request git discovery variables (``GIT_CEILING_DIRECTORIES``,
#: ``GIT_DISCOVERY_ACROSS_FILESYSTEM``) are deliberately excluded here and
#: forwarded strictly per-request via ``WARM_PER_REQUEST_ENV_KEYS`` (R47-C-S2).
_WARM_WORKER_ALLOWED_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "VIRTUAL_ENV",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)

#: OS-standard root symlinks resolved before descending unanchored user directories
#: (longest prefix first so /var/run resolves ahead of /var).
_OS_ROOT_SYMLINKS: tuple[Path, ...] = (
    Path("/var/run"),
    Path("/tmp"),
    Path("/var"),
    Path("/etc"),
)

#: Strict board member slug regex matching mcp/board.py::_slug.
_BOARD_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")

#: Vendored pact_context.py::generate_team_name() output shape (R24-C-S2).
#: Allows non-UUID trailing-hyphen names like ``session--e-`` up to 64 chars total
#: so bridge mirroring stays 100% aligned with vendored hooks.
_VENDORED_SESSION_TEAM_RE = re.compile(r"^session-[a-f0-9-]{1,56}$")

#: Tag written into bridge-mirrored teams/<team>/config.json so the MCP board
#: can safely adopt bridge-created mirrors while refusing foreign directories.
MIRRORED_BY_TAG = "antigravity-bridge"

#: Prefix for per-session queued injection files under <state_root>/pact-harness/.
PENDING_PREFIX = "antigravity-pending-"

#: Shared advisory lock file synchronizing pending queue enqueue/drain across sessions.
PENDING_LOCK_FILENAME = ".antigravity-pending.lock"

#: Shadow-mode audit log filename under <state_root>/pact-harness/.
SHADOW_LOG_FILENAME = "antigravity-shadow.jsonl"

#: Per-conversation role pinning and active spawn-window state file under
#: <state_root>/pact-harness/.
ROLES_FILENAME = "antigravity-roles.json"

#: Supported enforcement modes.
GATE_MODES: frozenset[str] = frozenset({"off", "shadow", "enforce"})

#: Supported default roles when Antigravity stdin omits agent identity.
DEFAULT_ROLES: frozenset[str] = frozenset({"lead", "unknown"})

#: Strict per-hook terminationBehavior allowlists verified by Probe B:
#: PreInvocation rejects "force_continue" with RC=3; PostInvocation accepts it.
PRE_INVOCATION_TERMINATION_BEHAVIORS: frozenset[str] = frozenset({"", "terminate"})
POST_INVOCATION_TERMINATION_BEHAVIORS: frozenset[str] = frozenset(
    {"", "terminate", "force_continue"}
)

#: Stop terminationReason values under which {"decision": "continue"} is allowed (F-03).
_STOP_CONTINUE_REASONS: frozenset[str] = frozenset({"", "NO_TOOL_CALL"})

#: All 13 hook gate ids from the PACT conformance matrix (used for any_gate_enforced).
MATRIX_GATE_IDS: tuple[str, ...] = (
    "merge_guard_pre",
    "git_commit_check",
    "bootstrap_gate",
    "wait_filler_gate",
    "dispatch_gate",
    "worktree_guard",
    "pin_staleness_gate",
    "pin_caps_gate",
    "task_claim_gate",
    "handoff_ordering_gate",
    "stop_background_gate",
    "validate_handoff",
    "acceptance_stall_launcher",
)

#: Pseudo-rule representing harness/worker unavailability (mirrors DSH P5).
HARNESS_FAILURE_RULE = "pact-harness"

#: Warm worker client timeouts aligned with Antigravity hooks.json budgets
#: (60s for PreToolUse, 30s for other events). WarmTransport._roundtrip adds
#: RESPONSE_GRACE_S = 5.0s, so 50.0s / 20.0s keep total client wait at
#: 55.0s / 25.0s — leaving 5.0s headroom below hooks.json's hard cutoffs.
PRE_TOOL_WARM_TIMEOUT_S = 50.0
DEFAULT_WARM_TIMEOUT_S = 20.0

#: Duration (seconds) after a lead PreToolUse(invoke_subagent) call during which
#: newly observed untyped conversations are immutably pinned as teammates.
DEFAULT_SPAWN_WINDOW_SECONDS = 5.0

#: Maximum tracked session records kept in antigravity-roles.json.
MAX_ROLES_ENTRIES = 200

#: Maximum stdin payload size read by run_cli_hook (8 MiB).
MAX_STDIN_BYTES = 8 * 1024 * 1024

#: Maximum JSON config / state file size read into memory (256 KiB).
MAX_CONFIG_BYTES = 256 * 1024

#: Maximum pending injection queue file size drained in one turn (256 KiB).
MAX_QUEUE_BYTES = 256 * 1024

#: Maximum unread pending queue tail retained on disk across turns (1 MiB, R70-Cold-S1).
MAX_PENDING_QUEUE_FILE_BYTES = 1024 * 1024

#: Chunk size for streaming pending-queue tail rewrites (64 KiB, O(1) memory).
_QUEUE_STREAM_CHUNK_BYTES = 64 * 1024

#: Maximum pending injection steps returned in one PreInvocation.
MAX_QUEUE_STEPS = 64

#: Rotation threshold for antigravity-shadow.jsonl (2 MiB).
MAX_SHADOW_LOG_BYTES = 2 * 1024 * 1024

#: Maximum character length for a shadow-log reason entry after redaction.
MAX_SHADOW_REASON_CHARS = 500

#: Prefix bytes retained from oversized/malformed stdin to detect PreToolUse.
_STDIN_PREFIX_BYTES = 4096

_SAFE_PATH_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_UNSAFE_SLUG_CHARS_RE = re.compile(r"[^A-Za-z0-9_-]+")
_BOOTSTRAP_PROMPT_RE = re.compile(
    r"^/(?:pact-bootstrap|pact:bootstrap|pact:pact-bootstrap)(?:\s|$)",
    re.IGNORECASE,
)
_BOOTSTRAP_SKILL_NAMES: frozenset[str] = frozenset(
    {"pact-bootstrap", "pact:bootstrap", "pact:pact-bootstrap"}
)
_PRETOOLUSE_HINT_RE = re.compile(r'"hookEventName"\s*:\s*"\s*PreToolUse\s*"')
_STOP_HINT_RE = re.compile(r'"hookEventName"\s*:\s*"\s*Stop\s*"')
_SPAWN_CHILD_JSON_ID_RE = re.compile(
    r'"(?:conversation|session)(?:Id|_id)"\s*:\s*"([^"]+)"', re.IGNORECASE
)
_SPAWN_CHILD_TEXT_ID_RE = re.compile(
    r"\b(?:conversation|session)[_ -]?id\s*[:=]\s*([A-Za-z0-9/_-]+)", re.IGNORECASE
)
_SPAWN_ENVELOPE_LINE_RE = re.compile(
    r"^\s*(?:"
    r"spawned\b[^\n]{0,80}?\b(?:(?:child[_ -]?)?conversation|session|agent)[_ -]?id"
    r"|(?:child[_ -]?)?conversation[_ -]?id"
    r")\s*[:=]\s*([A-Za-z0-9/_-]+)",
    re.IGNORECASE,
)
_TEXT_CHILD_ID_SHAPE_RE = re.compile(r"[0-9/_-]")
_CANONICAL_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_NON_CHILD_ID_PLACEHOLDERS: frozenset[str] = frozenset(
    {
        "none",
        "null",
        "nil",
        "true",
        "false",
        "unknown",
        "undefined",
        "na",
        "n/a",
        "n-a",
        "empty",
        "pending",
        "session",
    }
)
_MAX_PING_RESPONSE_BYTES = 65_536
_CONNECT_ERRNO_RE = re.compile(
    rf"\berrno\s+(?:{errno.ECONNREFUSED}|{errno.ENOENT}|111|61|2)\b"
)
_SECRETARY_AGENT_TYPE = "pact-secretary"
_SECRETARY_MEMBER_NAME = "secretary"

_SECRET_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\bsk_(?:live|test)_[0-9A-Za-z]{12,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?"),
)
_ASSIGNMENT_REDACTION_RE = re.compile(
    r"(?im)\b([A-Za-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|account[_-]?key)"
    r"[A-Za-z0-9_-]*)\s*([=:])\s*(?:'[^'\r\n]*(?:'|$)|\"[^\"\r\n]*(?:\"|$)|[^\s,;\]})]+)"
)

#: Type for a custom event evaluator hook (mainly for testing).
Evaluator = Callable[[EventV1], Sequence[Directive]]


class AntigravityBridgeError(PactHarnessError):
    """Raised when the Antigravity hook bridge cannot evaluate or persist state."""


class UnsafeStatePathError(AntigravityBridgeError):
    """Raised when a harness state directory, file, or socket is unsafe."""


def _utc_now_iso() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _assert_no_dot_segments(
    value: str | Path,
    *,
    error_cls: type[Exception] = UnsafeStatePathError,
    label: str = "state path",
) -> None:
    """Reject ``.`` or ``..`` path traversal segments before any path resolution."""
    raw = os.fspath(value)
    if not isinstance(raw, str):
        raise error_cls(f"invalid {label}: {value!r}")
    segments = [seg for seg in raw.replace("\\", "/").split("/") if seg]
    if any(seg in (".", "..") for seg in segments) or any(
        part in (".", "..") for part in Path(raw).parts
    ):
        raise error_cls(f"refusing relative dot segment in {label}: {raw!r}")


_FORBIDDEN_PATH_UNICODE_CONTROLS: frozenset[str] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u2028",
        "\u2029",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


def _assert_no_control_chars_in_path(raw: str, name: str) -> None:
    """Reject NUL, C0/DEL/C1, line-separator, and bidi control chars in paths (R7-B2/R7-B3)."""
    for ch in raw:
        code = ord(ch)
        if (
            code < 0x20
            or code == 0x7F
            or 0x80 <= code <= 0x9F
            or ch in _FORBIDDEN_PATH_UNICODE_CONTROLS
        ):
            raise ValueError(
                f"{name} must not contain NUL, control, line-separator, or bidi characters (found U+{code:04X})"
            )


def _expand_path_strict(
    raw_text: str,
    *,
    label: str,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Expand ``~`` in ``raw_text`` via ``paths.expand_tilde_path_strict`` (R50-C-S2 / R51-B-S1 / R52-B1 / R55-C-S2)."""
    try:
        return expand_tilde_path_strict(raw_text, env=env)
    except ValueError as exc:
        raise ValueError(
            f"invalid {label} path: unexpandable home prefix {raw_text!r}"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"invalid {label} path: {exc}") from exc


_BARE_PYTHON_EXE_RE = re.compile(
    r"^python(?:3(?:\.\d+)*[a-z]?)?(?:\.exe)?$", re.IGNORECASE
)


def _normalize_python_setting(
    value: Any, *, env: Mapping[str, str] | None = None
) -> str | None:
    """Validate and expand ``BridgeConfig.python`` (R61-C-S1 / R62-B1).

    Accepts ``None``, blank/whitespace (normalized to ``None``), an absolute or
    strictly tilde-expanded path without ``.``/``..`` segments whose basename
    (and resolved regular-file target, whenever the path exists on disk) matches
    ``_BARE_PYTHON_EXE_RE``, or a bare ``python*`` executable name. Rejects
    control chars, dot segments, trailing path separators, relative paths with
    separators, directories/non-regular files, broken symlinks, symlinks to
    non-python targets, and non-python executable names.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("python must be a string or None")
    _assert_no_control_chars_in_path(value, "python")
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith(("/", "\\")):
        raise ValueError(
            f"python must name a Python executable, not a directory: {cleaned!r}"
        )
    raw_segments = re.split(r"[/\\]", cleaned)
    if "." in raw_segments or ".." in raw_segments:
        raise ValueError(f"python must not contain '.' or '..' segments: {cleaned!r}")
    if cleaned.startswith("~"):
        expanded = _expand_path_strict(cleaned, label="python", env=env)
        expanded_str = str(expanded)
        _assert_no_control_chars_in_path(expanded_str, "python")
        if expanded_str.endswith(("/", "\\")):
            raise ValueError(
                f"python must name a Python executable, not a directory: {cleaned!r}"
            )
        exp_segments = re.split(r"[/\\]", expanded_str)
        if "." in exp_segments or ".." in exp_segments or not expanded.is_absolute():
            raise ValueError(f"python expanded to invalid path: {cleaned!r}")
        candidate = expanded_str
    elif Path(cleaned).is_absolute():
        candidate = cleaned
    else:
        if "/" in cleaned or "\\" in cleaned:
            raise ValueError(
                f"python must be an absolute path or bare executable name, got relative path: {cleaned!r}"
            )
        if not _BARE_PYTHON_EXE_RE.fullmatch(cleaned):
            raise ValueError(
                f"python bare executable name must be a python interpreter name, got: {cleaned!r}"
            )
        return cleaned

    cand_path = Path(candidate)
    if not _BARE_PYTHON_EXE_RE.fullmatch(cand_path.name):
        raise ValueError(
            f"python executable basename must be a python interpreter name, got: {cleaned!r}"
        )
    try:
        exists_on_disk = os.path.lexists(candidate)
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"python executable path could not be inspected: {cleaned!r} ({exc})"
        ) from exc
    if exists_on_disk:
        try:
            resolved = cand_path.resolve()
            resolved_st = os.lstat(resolved)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(
                f"python executable path could not be resolved: {cleaned!r} ({exc})"
            ) from exc
        if not stat.S_ISREG(resolved_st.st_mode):
            raise ValueError(
                f"python must resolve to a regular executable file, got non-regular target: {cleaned!r}"
            )
        if not _BARE_PYTHON_EXE_RE.fullmatch(resolved.name):
            raise ValueError(
                f"python resolved target basename must be a python interpreter name, got: {resolved.name!r} (from {cleaned!r})"
            )
    return candidate


def _optional_path(
    value: Any,
    name: str,
    *,
    reject_dot_segments: bool = False,
    reject_symlink: bool = False,
    reject_parent_symlink: bool = False,
    require_absolute: bool = False,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, (str, Path)):
        raise ValueError(f"{name} must be a path string or None, got {type(value).__name__}")
    raw_text = str(value)
    _assert_no_control_chars_in_path(raw_text, name)
    if not raw_text.strip():
        return None
    if reject_dot_segments:
        _assert_no_dot_segments(raw_text, error_cls=ValueError, label=name)
    expanded = _expand_path_strict(raw_text, label=name, env=env)
    _assert_no_control_chars_in_path(str(expanded), name)
    if reject_dot_segments:
        _assert_no_dot_segments(expanded, error_cls=ValueError, label=name)
    if require_absolute and not expanded.is_absolute():
        raise ValueError(f"{name} must be an absolute path: {raw_text!r}")
    if reject_symlink:
        try:
            expanded_is_symlink = expanded.is_symlink()
        except OSError as exc:
            raise ValueError(f"invalid {name} path: {exc}") from exc
        if expanded_is_symlink:
            raise ValueError(
                f"{name} path {expanded} is a symlink; refusing symlinked path"
            )
    if reject_parent_symlink:
        try:
            parent_is_symlink = expanded.parent.is_symlink()
        except OSError as exc:
            raise ValueError(f"invalid {name} parent path: {exc}") from exc
        if parent_is_symlink:
            raise ValueError(
                f"{name} parent {expanded.parent} is a symlink; refusing symlinked path"
            )
    return expanded


def _redact_secrets(text: str) -> str:
    """Replace common secret/credential patterns in ``text`` with ``[REDACTED]``."""
    redacted = text
    for pattern in _SECRET_REDACTION_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    redacted = _ASSIGNMENT_REDACTION_RE.sub(r"\1\2[REDACTED]", redacted)
    return redacted


def _stderr_log(stream: TextIO | None, message: str) -> None:
    """Emit a secret-redacted, sanitized, single-line diagnostic to ``stream`` when non-None."""
    if stream is not None:
        sanitized = sanitize_directive_text(
            _redact_secrets(str(message)[:4096]), bound=1024
        )
        single_line = " ".join(sanitized.splitlines()).strip()
        if len(single_line) > 1024:
            single_line = single_line[:1024].rstrip()
        if single_line:
            print(single_line, file=stream)


def _sanitize_reason(
    text: str | None,
    *,
    bound: int = DENY_REASON_MAX_CHARS,
    fallback: str = "",
) -> str:
    """Redact credentials (before newline collapse) and head-bound reason text via G-63/G-66."""
    if not isinstance(text, str) or not text:
        return fallback
    capped = text[: max(bound * 8, 8192)]
    redacted = _redact_secrets(capped)
    cleaned = sanitize_directive_text(redacted, bound=bound)
    return cleaned if cleaned else fallback


def _redact_shadow_reason(text: str | None) -> str:
    """Redact common credential patterns (before newline collapse) and bound shadow-log text."""
    if not isinstance(text, str) or not text:
        return ""
    capped = text[: max(MAX_SHADOW_REASON_CHARS * 8, 8192)]
    cleaned = sanitize_directive_text(
        _redact_secrets(capped), bound=MAX_SHADOW_REASON_CHARS * 4
    )
    if len(cleaned) > MAX_SHADOW_REASON_CHARS:
        return cleaned[: MAX_SHADOW_REASON_CHARS - 3] + "..."
    return cleaned


@dataclass(frozen=True, slots=True)
class BridgeConfig:
    """Runtime configuration for the Antigravity hook bridge."""

    mode: str = DEFAULT_MODE
    enforce_gates: tuple[str, ...] = DEFAULT_ENFORCE_GATES
    gates: Mapping[str, str] = field(default_factory=dict)
    default_role: str = DEFAULT_ROLE
    plugin_root: Path | None = None
    state_root: Path | None = None
    python: str | None = None
    warm_socket: Path | None = None
    warm_worker: bool = True
    config_dir: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or self.mode not in GATE_MODES:
            raise ValueError(
                f"mode must be one of {sorted(GATE_MODES)}, got {self.mode!r}"
            )
        if not isinstance(self.default_role, str) or self.default_role not in DEFAULT_ROLES:
            raise ValueError(
                f"default_role must be one of {sorted(DEFAULT_ROLES)}, "
                f"got {self.default_role!r}"
            )
        if isinstance(self.enforce_gates, (str, bytes)) or not isinstance(
            self.enforce_gates, (tuple, list)
        ):
            raise ValueError("enforce_gates must be a sequence of gate name strings")
        normalized_enforced: list[str] = []
        for item in self.enforce_gates:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"invalid gate name in enforce_gates: {item!r}")
            normalized_enforced.append(item.strip())
        object.__setattr__(self, "enforce_gates", tuple(normalized_enforced))

        if not isinstance(self.gates, Mapping):
            raise ValueError("gates must be a mapping of gate name -> mode")
        normalized_gates: dict[str, str] = {}
        for gate_name, gate_mode in self.gates.items():
            if not isinstance(gate_name, str) or not gate_name.strip():
                raise ValueError(f"invalid gate key: {gate_name!r}")
            if not isinstance(gate_mode, str) or gate_mode not in GATE_MODES:
                raise ValueError(
                    f"gate {gate_name!r} mode must be one of {sorted(GATE_MODES)}, "
                    f"got {gate_mode!r}"
                )
            normalized_gates[gate_name.strip()] = gate_mode
        object.__setattr__(self, "gates", normalized_gates)

        object.__setattr__(
            self,
            "plugin_root",
            _optional_path(
                self.plugin_root,
                "plugin_root",
                reject_dot_segments=True,
                reject_symlink=True,
                require_absolute=True,
            ),
        )
        object.__setattr__(
            self,
            "state_root",
            _optional_path(
                self.state_root,
                "state_root",
                reject_dot_segments=True,
                reject_symlink=True,
                require_absolute=True,
            ),
        )
        object.__setattr__(
            self,
            "warm_socket",
            _optional_path(
                self.warm_socket,
                "warm_socket",
                reject_dot_segments=True,
                reject_symlink=True,
                reject_parent_symlink=True,
                require_absolute=True,
            ),
        )
        object.__setattr__(self, "python", _normalize_python_setting(self.python))
        if not isinstance(self.warm_worker, bool):
            raise ValueError(
                f"warm_worker must be a bool, got {type(self.warm_worker).__name__}"
            )
        object.__setattr__(
            self, "config_dir", _optional_path(self.config_dir, "config_dir")
        )


def _open_read_regular_safe(
    path: Path,
    *,
    max_bytes: int = MAX_CONFIG_BYTES,
    dir_fd: int | None = None,
) -> bytes:
    """Read a regular file without following symlinks, blocking on FIFOs, or leaking fds."""
    if dir_fd is None and path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked file: {path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    open_target = path.name if dir_fd is not None else str(path)
    try:
        fd = os.open(open_target, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafeStatePathError(f"refusing symlinked file: {path}") from exc
        if exc.errno == errno.ENXIO:
            raise UnsafeStatePathError(f"refusing non-regular file (FIFO/device): {path}") from exc
        if exc.errno == errno.EISDIR:
            raise UnsafeStatePathError(f"path is a directory: {path}") from exc
        raise

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular file: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"file {path} exceeds maximum allowed size ({max_bytes} bytes)")
        handle = os.fdopen(fd, "rb")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    with handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"file {path} exceeds maximum allowed size ({max_bytes} bytes)")
    return raw


def parse_bridge_config(
    data: Mapping[str, Any],
    *,
    config_dir: Path | None = None,
    source: str = "pact-config.json",
    env: Mapping[str, str] | None = None,
) -> BridgeConfig:
    """Validate and construct a ``BridgeConfig`` from an already-parsed JSON mapping.

    Shared by :func:`load_bridge_config` and ``pact doctor`` so already-loaded
    ``dir_fd``-pinned config documents validate with identical semantics (including
    treating empty/whitespace optional path strings as unset ``None``) without
    re-opening the path.
    """
    if not isinstance(data, Mapping):
        raise ValueError(f"config in {source} must be a JSON object")

    mode = data.get("mode", DEFAULT_MODE)
    if "enforceGates" in data:
        raw_enforced = data["enforceGates"]
    elif "enforce_gates" in data:
        raw_enforced = data["enforce_gates"]
    else:
        raw_enforced = DEFAULT_ENFORCE_GATES
    if raw_enforced is None:
        raw_enforced = ()

    gates = data.get("gates")
    if gates is None:
        gates = {}

    default_role = data.get("defaultRole", data.get("default_role", DEFAULT_ROLE))
    plugin_root = data.get("pluginRoot", data.get("plugin_root"))
    state_root = data.get("stateRoot", data.get("state_root"))
    python = data.get("python")
    warm_socket = data.get("warmSocket", data.get("warm_socket"))
    raw_warm_worker = data.get("warmWorker", data.get("warm_worker", True))
    warm_worker = True if raw_warm_worker is None else raw_warm_worker

    if env is not None:
        # R55-C-S2: pre-expand tilde paths against caller-supplied env before
        # BridgeConfig.__post_init__ runs so ambient os.environ["HOME"] is never consulted.
        plugin_root = _optional_path(
            plugin_root,
            "plugin_root",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=env,
        )
        state_root = _optional_path(
            state_root,
            "state_root",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=env,
        )
        warm_socket = _optional_path(
            warm_socket,
            "warm_socket",
            reject_dot_segments=True,
            reject_symlink=True,
            reject_parent_symlink=True,
            require_absolute=True,
            env=env,
        )
        python = _normalize_python_setting(python, env=env)
        config_dir = _optional_path(config_dir, "config_dir", env=env)

    return BridgeConfig(
        mode=mode,
        enforce_gates=tuple(raw_enforced) if isinstance(raw_enforced, list) else raw_enforced,
        gates=gates,
        default_role=default_role,
        plugin_root=plugin_root,
        state_root=state_root,
        python=python,
        warm_socket=warm_socket,
        warm_worker=warm_worker,
        config_dir=config_dir,
    )


def load_bridge_config(
    path: Path | str,
    *,
    env: Mapping[str, str] | None = None,
) -> BridgeConfig:
    """Load and validate a BridgeConfig from a regular, bounded JSON config file."""
    raw_text_path = str(path)
    _assert_no_control_chars_in_path(raw_text_path, "config")
    config_path = _expand_path_strict(raw_text_path, label="config", env=env)
    _assert_no_control_chars_in_path(str(config_path), "config")
    raw_bytes = _open_read_regular_safe(config_path, max_bytes=MAX_CONFIG_BYTES)
    raw_text = raw_bytes.decode("utf-8")
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"invalid JSON in {config_path}: {exc}") from exc

    resolved_config_dir: Path | None
    try:
        resolved_config_dir = (
            None if config_path.parent.is_symlink() else config_path.resolve().parent
        )
    except (OSError, ValueError, RuntimeError):
        resolved_config_dir = config_path.parent

    return parse_bridge_config(
        data,
        config_dir=resolved_config_dir,
        source=str(config_path),
        env=env,
    )


# ─── Mode resolution (matching adapters/dsh/lib/decisions.js) ────────────────


def directive_gate(directive: Directive | None) -> str | None:
    """Return the gate/rule attribution carried by one directive."""
    if directive is None:
        return None
    if directive.gate is not None:
        return directive.gate
    return directive.rule


def any_gate_enforced(config: BridgeConfig) -> bool:
    """Whether ANY gate is effectively enforcing under this configuration."""
    if config.mode == "off":
        return False
    candidates = set(MATRIX_GATE_IDS) | set(config.gates) | set(config.enforce_gates)
    candidates.discard(HARNESS_FAILURE_RULE)
    return any(mode_of(gate, config) == "enforce" for gate in candidates)


def _any_gate_active(config: BridgeConfig) -> bool:
    """Whether global mode is active (mode='off' short-circuits all overrides per F-15)."""
    return config.mode != "off"


def mode_of(rule: str | None, config: BridgeConfig) -> str:
    """Resolve the effective mode ('off' | 'shadow' | 'enforce') for one gate.

    Precedence (matching conformance/gates.py FIX 3 / F-15):
      1. Global ``config.mode == "off"`` short-circuits every gate and override.
      2. ``pact-harness`` pseudo-rule enforces if ANY gate is enforced.
      3. Explicit per-gate entry in ``config.gates`` wins (so global
         ``mode="enforce"`` with ``gates={"dispatch_gate": "shadow", ...}``
         keeps incompatible gates shadowed).
      4. Global ``config.mode`` decides, with ``config.enforce_gates`` promoting
         matching gates while global mode is ``shadow``.
    """
    if config.mode == "off":
        return "off"
    if rule == HARNESS_FAILURE_RULE and any_gate_enforced(config):
        return "enforce"
    if rule is not None and rule in config.gates:
        return config.gates[rule]
    if config.mode == "enforce":
        return "enforce"
    if rule is not None and rule in config.enforce_gates:
        return "enforce"
    return "shadow"


def should_enforce(rule: str | None, config: BridgeConfig) -> bool:
    """Whether a refusal or block from ``rule`` should actively block execution."""
    return mode_of(rule, config) == "enforce"


def visible_directives(
    directives: Sequence[Directive], config: BridgeConfig
) -> list[Directive]:
    """Drop directives whose governing gate is 'off'.

    ``Directive(kind="ask")`` carries no gate/rule in ``pact.directive.v1``, so
    a gate-less ``ask`` remains visible whenever any gate is active (i.e., when
    ``mode`` is ``"shadow"`` or ``"enforce"`` with individual gates set to
    ``"off"``, while global ``mode="off"`` short-circuits hooks before
    evaluation).
    """
    active = _any_gate_active(config)
    result: list[Directive] = []
    for directive in directives:
        gate = directive_gate(directive)
        if directive.kind == "ask" and gate is None:
            if active:
                result.append(directive)
        elif mode_of(gate, config) != "off":
            result.append(directive)
    return result


# ─── Symlink-safe & locked state I/O ─────────────────────────────────────────


def harness_state_dir(state_root: Path) -> Path:
    """Directory holding bridge-owned files under the state root."""
    return Path(state_root) / "pact-harness"


def _dir_open_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _path_is_lexically_under(path: Path, anchor: Path) -> tuple[bool, tuple[str, ...]]:
    _assert_no_dot_segments(path, label="state directory")
    _assert_no_dot_segments(anchor, label="state root")
    try:
        rel = path.relative_to(anchor)
        return True, rel.parts
    except ValueError:
        return False, ()


def _resolve_os_root_prefix(target: Path) -> tuple[Path, tuple[str, ...]]:
    """Resolve OS-standard root symlinks (/var/run, macOS /tmp, /var, /etc) for unanchored paths."""
    if not target.is_absolute():
        return Path("."), target.parts
    for os_link in _OS_ROOT_SYMLINKS:
        if target == os_link or os_link in target.parents:
            if os_link.is_symlink():
                try:
                    return os_link.resolve(), target.relative_to(os_link).parts
                except (OSError, RuntimeError):
                    continue
    return Path(target.anchor), target.parts[1:]


def _assert_no_special_mode_bits(mode: int, label: str, path: Path) -> None:
    """Refuse sticky/setgid/setuid (``0o7000``) bits on pre-existing private dirs (R27-S2)."""
    if (mode & 0o7000) != 0:
        if mode & stat.S_ISVTX:
            raise UnsafeStatePathError(
                f"refusing sticky {label} mode {oct(mode)}: {path}"
            )
        raise UnsafeStatePathError(
            f"refusing {label} with special mode bits {oct(mode)}: {path}"
        )


def _assert_safe_regular_state_file(
    st: os.stat_result,
    label: str,
    path: Path,
    *,
    strict_mode: bool = False,
) -> None:
    """Refuse symlinked, non-regular, foreign-UID, special-bit, or overly permissive state files (R29-B1 / R33-S5)."""
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStatePathError(f"refusing symlinked {label}: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-regular {label}: {path}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise UnsafeStatePathError(f"refusing {label} owned by uid {st.st_uid}: {path}")
    file_mode = stat.S_IMODE(st.st_mode)
    _assert_no_special_mode_bits(file_mode, label, path)
    if strict_mode:
        if (file_mode & 0o077) != 0:
            raise UnsafeStatePathError(
                f"refusing overly permissive {label} mode {oct(file_mode)}: {path}"
            )
    elif (file_mode & 0o022) != 0:
        raise UnsafeStatePathError(
            f"refusing overly permissive group/world-writable {label} mode {oct(file_mode)}: {path}"
        )


def _validate_existing_anchored_dir(
    cur_fd: int,
    cur_st: os.stat_result,
    cur_path: Path,
    *,
    create: bool,
    allow_tighten_preexisting: bool,
    allow_legacy_read_exec_roots: frozenset[str],
    dedicated_root: str | None,
    strict_leaf_name_for_legacy_read: bool,
) -> None:
    """Validate (and when permitted on create=True, tighten) an existing anchored state dir (R28-B1 / R29-B1)."""
    cur_mode = stat.S_IMODE(cur_st.st_mode)
    if hasattr(os, "getuid") and cur_st.st_uid != os.getuid():
        raise UnsafeStatePathError(
            f"refusing state directory owned by uid {cur_st.st_uid}: {cur_path}"
        )
    _assert_no_special_mode_bits(cur_mode, "state directory", cur_path)
    if (cur_mode & 0o022) != 0:
        raise UnsafeStatePathError(
            f"refusing overly permissive group/world-writable state directory mode {oct(cur_mode)}: {cur_path}"
        )
    if (cur_mode & 0o077) == 0:
        return
    if _is_cwd_or_home(cur_path):
        raise UnsafeStatePathError(
            f"refusing overly permissive state directory (CWD or HOME) mode {oct(cur_mode)}: {cur_path}"
        )
    if create:
        if not (allow_tighten_preexisting and dedicated_root is not None):
            raise UnsafeStatePathError(
                f"refusing overly permissive state directory mode {oct(cur_mode)}: {cur_path}"
            )
        os.fchmod(cur_fd, 0o700)
        post_st = os.fstat(cur_fd)
        if stat.S_IMODE(post_st.st_mode) != 0o700:
            raise UnsafeStatePathError(
                f"unable to secure state directory to 0700: {cur_path}"
            )
        return
    if (
        dedicated_root is not None
        and dedicated_root in allow_legacy_read_exec_roots
        and (not strict_leaf_name_for_legacy_read or cur_path.name == dedicated_root)
    ):
        return
    raise UnsafeStatePathError(
        f"refusing overly permissive state directory mode {oct(cur_mode)}: {cur_path}"
    )


def _open_safe_dir_fd(
    directory: Path,
    *,
    anchor: Path | None = None,
    create: bool,
    created_leaf: list[bool] | None = None,
    allow_tighten_preexisting: bool = True,
    allow_legacy_read_exec_roots: frozenset[str] = frozenset(),
) -> int | None:
    """Open (and optionally create) ``directory`` via component-by-component O_DIRECTORY|O_NOFOLLOW walk.

    Returns an open directory file descriptor on success, or ``None`` when
    ``create=False`` and the directory (or an ancestor) does not exist.
    Rejects ``.``/``..`` segments, symlinks, and non-directories at every
    component before any mkdir/chmod runs. In unanchored mode (``anchor=None``),
    only newly created directories are ``fchmod(0o700)``'d so shared system
    directories like ``/tmp`` are never modified.
    """
    _assert_no_dot_segments(directory, label="state directory")
    target = Path(directory)
    if anchor is not None:
        _assert_no_dot_segments(anchor, label="state root")

    if target.is_symlink() and not (anchor is None and target in _OS_ROOT_SYMLINKS):
        raise UnsafeStatePathError(f"refusing symlinked state directory: {target}")

    dir_flags = _dir_open_flags()
    anchored = False
    rel_parts: tuple[str, ...] = ()
    start: Path

    if anchor is not None:
        base = Path(anchor)
        if base.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked state root: {base}")
        is_under, rel_parts = _path_is_lexically_under(target, base)
        if is_under:
            anchored = True
            start = base
        else:
            start, rel_parts = _resolve_os_root_prefix(target)
    else:
        start, rel_parts = _resolve_os_root_prefix(target)

    created_start = False
    if anchored and create:
        try:
            os.mkdir(str(start), 0o700)
            created_start = True
        except FileExistsError:
            created_start = False
        except FileNotFoundError:
            start.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.mkdir(str(start), 0o700)
                created_start = True
            except FileExistsError:
                created_start = False
        if start.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked state root: {start}")

    try:
        cur_fd = os.open(str(start), dir_flags)
    except FileNotFoundError:
        if not create:
            return None
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            label = f"state root: {start}" if anchored else f"state directory: {target}"
            raise UnsafeStatePathError(f"refusing unsafe {label}") from exc
        raise

    try:
        start_st = os.fstat(cur_fd)
        if not stat.S_ISDIR(start_st.st_mode):
            raise UnsafeStatePathError(
                f"state path is not a directory: {start if anchored else target}"
            )
        leaf_created = created_start
        if anchored and not rel_parts:
            if create and created_start:
                os.fchmod(cur_fd, 0o700)
                if stat.S_IMODE(os.fstat(cur_fd).st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure state directory to 0700: {start}"
                    )
            else:
                start_dedicated = (
                    "pact-harness"
                    if (start.name == "pact-harness" and start != Path("."))
                    else None
                )
                _validate_existing_anchored_dir(
                    cur_fd,
                    start_st,
                    start,
                    create=create,
                    allow_tighten_preexisting=allow_tighten_preexisting,
                    allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
                    dedicated_root=start_dedicated,
                    strict_leaf_name_for_legacy_read=True,
                )

        cur_path = start
        for part in rel_parts:
            created = False
            if create and anchored:
                try:
                    os.mkdir(part, 0o700, dir_fd=cur_fd)
                    created = True
                except FileExistsError:
                    pass
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
            elif create:
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    try:
                        os.mkdir(part, 0o700, dir_fd=cur_fd)
                        created = True
                    except FileExistsError:
                        pass
                    try:
                        next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                    except OSError as exc:
                        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                            raise UnsafeStatePathError(
                                f"refusing unsafe state directory component {part!r} in {target}"
                            ) from exc
                        raise
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
            else:
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    return None
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise

            os.close(cur_fd)
            cur_fd = next_fd
            cur_path = cur_path / part
            leaf_created = created
            cur_st = os.fstat(cur_fd)
            if not stat.S_ISDIR(cur_st.st_mode):
                raise UnsafeStatePathError(f"state path is not a directory: {cur_path}")
            if create and created:
                os.fchmod(cur_fd, 0o700)
                post_st = os.fstat(cur_fd)
                if stat.S_IMODE(post_st.st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure state directory to 0700: {cur_path}"
                    )
            elif anchored:
                step_dedicated = (
                    rel_parts[0]
                    if (rel_parts and rel_parts[0] in ("pact-harness", "teams"))
                    else None
                )
                _validate_existing_anchored_dir(
                    cur_fd,
                    cur_st,
                    cur_path,
                    create=create,
                    allow_tighten_preexisting=allow_tighten_preexisting,
                    allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
                    dedicated_root=step_dedicated,
                    strict_leaf_name_for_legacy_read=(step_dedicated == "pact-harness"),
                )

        if created_leaf is not None:
            created_leaf.append(leaf_created)
        fd_to_return = cur_fd
        cur_fd = -1
        return fd_to_return
    finally:
        if cur_fd >= 0:
            try:
                os.close(cur_fd)
            except OSError:
                pass


@contextlib.contextmanager
def _safe_dir_fd(
    directory: Path,
    *,
    anchor: Path | None = None,
    create: bool,
    created_leaf: list[bool] | None = None,
    allow_tighten_preexisting: bool = True,
    allow_legacy_read_exec_roots: frozenset[str] = frozenset(),
) -> Iterator[int | None]:
    """Context manager yielding an open safe ``dir_fd`` (or ``None`` when absent and ``create=False``)."""
    dir_fd = _open_safe_dir_fd(
        directory,
        anchor=anchor,
        create=create,
        created_leaf=created_leaf,
        allow_tighten_preexisting=allow_tighten_preexisting,
        allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
    )
    try:
        yield dir_fd
    finally:
        if dir_fd is not None:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _verify_existing_safe_dir(directory: Path, *, anchor: Path | None = None) -> bool:
    """Verify an existing state directory chain has no symlinks (without creating anything)."""
    with _safe_dir_fd(directory, anchor=anchor, create=False) as dir_fd:
        return dir_fd is not None


def _ensure_safe_dir(directory: Path, *, anchor: Path | None = None) -> Path:
    """Create ``directory`` (0700) safely via component-by-component O_DIRECTORY|O_NOFOLLOW walk."""
    with _safe_dir_fd(directory, anchor=anchor, create=True):
        return Path(directory)


@contextlib.contextmanager
def _exclusive_file_lock(
    lock_path: Path, *, dir_fd: int | None = None
) -> Iterator[None]:
    """Hold an advisory exclusive lock on a symlink-checked 0600 regular file."""
    if dir_fd is None and lock_path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked lock file: {lock_path}")
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    open_target = lock_path.name if dir_fd is not None else str(lock_path)
    try:
        fd = os.open(open_target, flags, 0o600, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafeStatePathError(f"refusing symlinked lock file: {lock_path}") from exc
        if exc.errno in (errno.ENXIO, errno.EISDIR):
            raise UnsafeStatePathError(f"refusing non-regular lock file: {lock_path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular lock file: {lock_path}")
        os.fchmod(fd, 0o600)
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _open_append_safe(path: Path, *, dir_fd: int | None = None) -> int:
    """Open ``path`` for 0600 append without following symlinks or blocking on FIFOs."""
    if dir_fd is None and path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state file: {path}")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    open_target = path.name if dir_fd is not None else str(path)
    try:
        fd = os.open(open_target, flags, 0o600, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafeStatePathError(f"refusing symlinked state file: {path}") from exc
        if exc.errno in (errno.ENXIO, errno.EISDIR):
            raise UnsafeStatePathError(f"refusing non-regular state file: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular state file: {path}")
        os.fchmod(fd, 0o600)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return fd


def _assert_target_regular_or_missing(
    target: Path, *, dir_fd: int | None = None
) -> None:
    try:
        st = (
            os.stat(target.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(str(target))
        )
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStatePathError(f"refusing symlinked state file: {target}")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-regular state file: {target}")


def _write_json_atomic_safe(
    target: Path,
    payload: Mapping[str, Any],
    *,
    dir_fd: int | None = None,
) -> None:
    """Atomically write a JSON object to ``target`` (mode 0600), refusing symlinks/non-regulars.

    When ``dir_fd`` is supplied, opens the temp file and executes ``os.replace``
    strictly via ``dir_fd`` so ancestor-swap TOCTOU races cannot escape the
    verified directory descriptor.
    """
    _assert_target_regular_or_missing(target, dir_fd=dir_fd)
    body = json.dumps(dict(payload), indent=2, sort_keys=False) + "\n"
    if dir_fd is not None:
        tmp_name = f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
        handle: TextIO | None = None
        try:
            os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        try:
            with handle:
                handle.write(body)
                handle.flush()
            _assert_target_regular_or_missing(target, dir_fd=dir_fd)
            os.replace(tmp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        return

    fd, tmp_full = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_full)
    handle = None
    try:
        os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    try:
        with handle:
            handle.write(body)
            handle.flush()
        _assert_target_regular_or_missing(target)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _read_json_safe(
    path: Path,
    *,
    max_bytes: int = MAX_CONFIG_BYTES,
    dir_fd: int | None = None,
) -> dict[str, Any] | None:
    """Read a regular bounded JSON object file without following symlinks, else None."""
    if dir_fd is None:
        if path.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked state file: {path}")
        if not path.exists():
            return None
    try:
        raw_bytes = _open_read_regular_safe(path, max_bytes=max_bytes, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except UnsafeStatePathError:
        raise
    except (OSError, ValueError):
        return None
    try:
        parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _validate_and_sanitize_step(raw: Any) -> dict[str, Any] | None:
    """Accept ONLY strict ``systemMessage`` steps with optional ``metadata.user_markdown``.

    Allowed shapes (verified via Probe A on agy 1.6.0):
      - ``{"systemMessage": {"systemMessage": <non-empty str>}}``
      - ``{"systemMessage": {"systemMessage": <str>, "metadata": {"user_markdown": <non-empty str>}}}``
    Any unknown outer, inner, or metadata keys are rejected.
    """
    if not isinstance(raw, Mapping) or set(raw.keys()) != {"systemMessage"}:
        return None
    inner = raw.get("systemMessage")
    if not isinstance(inner, Mapping):
        return None
    inner_keys = set(inner.keys())
    if "systemMessage" not in inner_keys or not inner_keys.issubset(
        {"systemMessage", "metadata"}
    ):
        return None
    msg = inner.get("systemMessage")
    if not isinstance(msg, str):
        return None

    if "metadata" in inner:
        metadata = inner.get("metadata")
        if not isinstance(metadata, Mapping) or set(metadata.keys()) != {"user_markdown"}:
            return None
        raw_md = metadata.get("user_markdown")
        if not isinstance(raw_md, str) or not raw_md.strip():
            return None
        cleaned_md = sanitize_directive_text(raw_md, bound=SYSTEM_MESSAGE_MAX_CHARS)
        if not cleaned_md:
            return None
        cleaned_msg = (
            sanitize_directive_text(msg, bound=CONTEXT_MAX_CHARS) if msg.strip() else ""
        )
        return {
            "systemMessage": {
                "systemMessage": cleaned_msg,
                "metadata": {"user_markdown": cleaned_md},
            }
        }

    if not msg.strip():
        return None
    cleaned = sanitize_directive_text(msg, bound=CONTEXT_MAX_CHARS)
    if not cleaned:
        return None
    return {"systemMessage": {"systemMessage": cleaned}}


def pending_queue_path(state_root: Path, session_id: str) -> Path:
    """Per-session pending PostToolUse injection file path (collision-resistant via ``_role_session_key``)."""
    safe_id = _role_session_key(session_id)
    return harness_state_dir(state_root) / f"{PENDING_PREFIX}{safe_id}.jsonl"


def _pending_queue_lock_path(state_root: Path) -> Path:
    return harness_state_dir(state_root) / PENDING_LOCK_FILENAME


def enqueue_pending_steps(
    state_root: Path,
    session_id: str,
    steps: Sequence[Mapping[str, Any]],
) -> Path | None:
    """Append sanitized protojson step objects to the session's pending queue (mode 0600).

    Synchronized with ``drain_pending_steps`` via an exclusive lock so concurrent
    hook subprocesses cannot lose steps to rename-while-open races.
    """
    validated = [
        step
        for item in steps
        if (step := _validate_and_sanitize_step(item)) is not None
    ]
    if not validated:
        return None
    state_dir = harness_state_dir(state_root)
    path = pending_queue_path(state_root, session_id)
    lock_path = _pending_queue_lock_path(state_root)
    lines = "".join(
        json.dumps(step, ensure_ascii=False, separators=(",", ":")) + "\n"
        for step in validated
    )
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            fd = _open_append_safe(path, dir_fd=dir_fd)
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                handle.write(lines)
                handle.flush()
    return path


def _drain_pending_steps_with_ack(
    state_root: Path,
    session_id: str,
    *,
    stderr: TextIO | None = None,
) -> tuple[list[dict[str, Any]], Callable[[], None] | None]:
    """Read, validate, and sanitize queued step objects and return a deferred ack callback.

    Synchronized with ``enqueue_pending_steps`` via a shared exclusive lock,
    short-circuits without creating any lock file when no queue exists, unlinks
    0-byte queues in-lock, refuses symlinks/directories/FIFOs via open ``dir_fd``,
    enforces a per-turn drain cap (``MAX_QUEUE_BYTES`` = 256 KiB, ``MAX_QUEUE_STEPS``
    = 64 steps, preserving overflow across turns) and a retained-file cap
    (``MAX_PENDING_QUEUE_FILE_BYTES`` = 1 MiB, streaming the newest complete
    newline-delimited lines with a stderr warning if unread bytes exceed 1 MiB),
    and defers unlinking/trimming ``path.name`` until the returned ``ack_cb``
    executes (after stdout flushes in ``run_cli_hook``, R68-Cold-S3 / R69-C-B1 /
    R69-Cold-S1 / R70-Cold-S1 / R71-C-N1). Verifies both ``(st_dev, st_ino)`` and the SHA-256
    digest of the consumed prefix before unlinking or trimming so Linux ext4 inode
    reuse never destroys or corrupts replacement advisories.
    """
    state_dir = harness_state_dir(state_root)
    path = pending_queue_path(state_root, session_id)
    lock_path = _pending_queue_lock_path(state_root)
    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )

    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return [], None
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return [], None
        _assert_safe_regular_state_file(pre_st, "pending queue file", path)

        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            try:
                fd = os.open(path.name, open_flags, dir_fd=dir_fd)
            except FileNotFoundError:
                return [], None
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise UnsafeStatePathError(
                        f"refusing symlinked pending queue file: {path}"
                    ) from exc
                if exc.errno in (errno.ENXIO, errno.EISDIR):
                    raise UnsafeStatePathError(
                        f"refusing non-regular pending queue file: {path}"
                    ) from exc
                raise
            try:
                st = os.fstat(fd)
                _assert_safe_regular_state_file(st, "pending queue file", path)
                consumed_dev = st.st_dev
                consumed_ino = st.st_ino
                file_size = st.st_size
                handle = os.fdopen(fd, "rb")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                raw_bytes = handle.read(MAX_QUEUE_BYTES)
            if not raw_bytes:
                # R70-Cold-S1 (Q07b): unlink 0-byte queue file in-lock so there is
                # zero lock-gap race and consumed_bytes > 0 is guaranteed below.
                try:
                    os.unlink(path.name, dir_fd=dir_fd)
                except FileNotFoundError:
                    pass
                return [], lambda: None

    # Split strictly on b"\n" so byte offsets remain exact for prefix digest &
    # overflow preservation (never splitting on stray b"\r").
    raw_lines: list[bytes] = []
    pos = 0
    raw_len = len(raw_bytes)
    while pos < raw_len:
        nl_pos = raw_bytes.find(b"\n", pos)
        if nl_pos == -1:
            raw_lines.append(raw_bytes[pos:])
            break
        raw_lines.append(raw_bytes[pos : nl_pos + 1])
        pos = nl_pos + 1

    steps: list[dict[str, Any]] = []
    consumed_bytes = 0
    last_idx = len(raw_lines) - 1
    for idx, raw_line in enumerate(raw_lines):
        if len(steps) >= MAX_QUEUE_STEPS:
            break
        if idx == last_idx and file_size > raw_len and not raw_line.endswith(b"\n"):
            if consumed_bytes > 0:
                # Leave this complete line starting at consumed_bytes intact for the next turn.
                break
            # Single line exceeds MAX_QUEUE_BYTES and can never fit: advance past
            # the capped prefix with an explicit warning so drains always make progress.
            _stderr_log(
                stderr,
                f"pact-antigravity: pending queue line exceeded {MAX_QUEUE_BYTES} bytes; "
                "truncating oversized line prefix",
            )
            consumed_bytes = raw_len
            break
        consumed_bytes += len(raw_line)
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, RecursionError):
            continue
        validated = _validate_and_sanitize_step(parsed)
        if validated is not None:
            steps.append(validated)

    consumed_digest = hashlib.sha256(raw_bytes[:consumed_bytes]).digest()
    acked = False

    def _ack_pending() -> None:
        nonlocal acked
        if acked:
            return
        acked = True

        def _open_tmp_queue(ack_dir_fd: int) -> tuple[str, Any]:
            name = f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
            flags = (
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0)
            )
            tfd = os.open(name, flags, 0o600, dir_fd=ack_dir_fd)
            try:
                os.fchmod(tfd, 0o600)
                return name, os.fdopen(tfd, "wb")
            except BaseException:
                try:
                    os.close(tfd)
                except OSError:
                    pass
                try:
                    os.unlink(name, dir_fd=ack_dir_fd)
                except OSError:
                    pass
                raise

        try:
            with _safe_dir_fd(
                state_dir,
                anchor=Path(state_root),
                create=False,
                allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
            ) as ack_dir_fd:
                if ack_dir_fd is None:
                    return
                with _exclusive_file_lock(lock_path, dir_fd=ack_dir_fd):
                    try:
                        cur_fd = os.open(path.name, open_flags, dir_fd=ack_dir_fd)
                    except FileNotFoundError:
                        return
                    except OSError as exc:
                        if exc.errno == errno.ELOOP:
                            raise UnsafeStatePathError(
                                f"refusing symlinked pending queue file: {path}"
                            ) from exc
                        if exc.errno in (errno.ENXIO, errno.EISDIR):
                            raise UnsafeStatePathError(
                                f"refusing non-regular pending queue file: {path}"
                            ) from exc
                        raise
                    should_unlink = False
                    tmp_name: str | None = None
                    tmp_handle: Any = None
                    written_bytes = 0
                    truncated = False
                    try:
                        cur_st = os.fstat(cur_fd)
                        _assert_safe_regular_state_file(
                            cur_st, "pending queue file", path
                        )
                        if (cur_st.st_dev, cur_st.st_ino) != (
                            consumed_dev,
                            consumed_ino,
                        ) or cur_st.st_size < consumed_bytes:
                            return
                        cur_handle = os.fdopen(cur_fd, "rb")
                        cur_fd = -1
                        with cur_handle:
                            prefix = cur_handle.read(consumed_bytes)
                            if (
                                len(prefix) != consumed_bytes
                                or hashlib.sha256(prefix).digest() != consumed_digest
                            ):
                                return
                            if cur_st.st_size == consumed_bytes:
                                should_unlink = True
                            else:
                                remaining = cur_st.st_size - consumed_bytes
                                # R71-C-N1: Account for any trailing newline byte
                                # that will be appended before deciding Case A vs
                                # Case B so rewritten files never exceed 1 MiB.
                                cur_handle.seek(cur_st.st_size - 1)
                                tail_last_byte = cur_handle.read(1)
                                needs_trailing_nl = tail_last_byte != b"\n"
                                effective_remaining = remaining + (
                                    1 if needs_trailing_nl else 0
                                )
                                truncated = (
                                    effective_remaining
                                    > MAX_PENDING_QUEUE_FILE_BYTES
                                )
                                if truncated:
                                    window_bytes = MAX_PENDING_QUEUE_FILE_BYTES - (
                                        1 if needs_trailing_nl else 0
                                    )
                                    stream_start = max(
                                        consumed_bytes,
                                        cur_st.st_size - window_bytes,
                                    )
                                else:
                                    stream_start = consumed_bytes
                                # Unconditional seek: peeking cur_st.st_size - 1
                                # moved cur_handle to EOF.
                                cur_handle.seek(stream_start)
                                bytes_left = cur_st.st_size - stream_start
                                found_nl = not truncated
                                last_byte = b""
                                while bytes_left > 0:
                                    chunk = cur_handle.read(
                                        min(_QUEUE_STREAM_CHUNK_BYTES, bytes_left)
                                    )
                                    if not chunk:
                                        break
                                    bytes_left -= len(chunk)
                                    if not found_nl:
                                        nl_idx = chunk.find(b"\n")
                                        if nl_idx == -1:
                                            continue
                                        found_nl = True
                                        chunk = chunk[nl_idx + 1 :]
                                        if not chunk:
                                            continue
                                    if tmp_handle is None:
                                        tmp_name, tmp_handle = _open_tmp_queue(
                                            ack_dir_fd
                                        )
                                    tmp_handle.write(chunk)
                                    written_bytes += len(chunk)
                                    last_byte = chunk[-1:]
                                if tmp_handle is not None:
                                    if last_byte != b"\n":
                                        tmp_handle.write(b"\n")
                                        written_bytes += 1
                                    tmp_handle.flush()
                                    tmp_handle.close()
                                    tmp_handle = None
                                if written_bytes == 0:
                                    should_unlink = True
                    except BaseException:
                        if tmp_handle is not None:
                            try:
                                tmp_handle.close()
                            except OSError:
                                pass
                        if tmp_name is not None:
                            try:
                                os.unlink(tmp_name, dir_fd=ack_dir_fd)
                            except OSError:
                                pass
                        raise
                    finally:
                        if cur_fd >= 0:
                            try:
                                os.close(cur_fd)
                            except OSError:
                                pass

                    if should_unlink:
                        if truncated:
                            _stderr_log(
                                stderr,
                                "pact-antigravity: pending queue tail exceeded "
                                f"{MAX_PENDING_QUEUE_FILE_BYTES} bytes with no complete "
                                "lines in retained window; unlinking",
                            )
                        try:
                            os.unlink(path.name, dir_fd=ack_dir_fd)
                        except FileNotFoundError:
                            pass
                        return
                    if tmp_name is None:
                        return

                    if truncated:
                        _stderr_log(
                            stderr,
                            "pact-antigravity: pending queue tail exceeded "
                            f"{MAX_PENDING_QUEUE_FILE_BYTES} bytes; retaining newest "
                            "lines on newline boundary",
                        )
                    try:
                        _assert_target_regular_or_missing(path, dir_fd=ack_dir_fd)
                        os.replace(
                            tmp_name,
                            path.name,
                            src_dir_fd=ack_dir_fd,
                            dst_dir_fd=ack_dir_fd,
                        )
                    except BaseException:
                        try:
                            os.unlink(tmp_name, dir_fd=ack_dir_fd)
                        except OSError:
                            pass
                        raise
        except (OSError, UnsafeStatePathError) as exc:
            _stderr_log(stderr, f"pact-antigravity: pending queue ack skipped: {exc}")

    if not steps:
        _ack_pending()
        return [], lambda: None
    return steps, _ack_pending


def drain_pending_steps(state_root: Path, session_id: str) -> list[dict[str, Any]]:
    """Atomically drain, validate, and sanitize queued step objects for ``session_id``."""
    steps, ack_cb = _drain_pending_steps_with_ack(state_root, session_id)
    if ack_cb is not None:
        ack_cb()
    return steps


def _combine_ack_callbacks(
    *callbacks: Callable[[], None] | None,
    stderr: TextIO | None = None,
) -> Callable[[], None] | None:
    """Combine independent post-flush ack callbacks so failure in one never skips another."""
    active = [cb for cb in callbacks if cb is not None]
    if not active:
        return None
    if len(active) == 1:
        return active[0]

    def _run_all() -> None:
        for cb in active:
            try:
                cb()
            except Exception as exc:  # noqa: BLE001 -- post-flush acks are independent best-effort
                _stderr_log(stderr, f"pact-antigravity: post-flush ack error: {exc}")

    return _run_all


def write_activation_record(state_root: Path, config: BridgeConfig) -> Path:
    """Atomically write the Antigravity activation record (mode 0600)."""
    state_dir = harness_state_dir(state_root)
    target = state_dir / ACTIVATION_FILENAME
    record = {
        "schemaVersion": 1,
        "adapter": "antigravity",
        "mode": config.mode,
        "enforceGates": list(config.enforce_gates),
        "gates": dict(config.gates),
        "defaultRole": config.default_role,
        "activatedAt": _utc_now_iso(),
    }
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        _write_json_atomic_safe(target, record, dir_fd=dir_fd)
    return target


def append_shadow_log(state_root: Path, entry: Mapping[str, Any]) -> Path:
    """Append one redacted shadowed verdict record to antigravity-shadow.jsonl (0600).

    Rotates to ``antigravity-shadow.jsonl.1`` once the active log reaches 2 MiB.
    """
    state_dir = harness_state_dir(state_root)
    path = state_dir / SHADOW_LOG_FILENAME
    rotated = state_dir / f"{SHADOW_LOG_FILENAME}.1"
    lock_path = state_dir / f".{SHADOW_LOG_FILENAME}.lock"

    sanitized_entry = dict(entry)
    if "reason" in sanitized_entry:
        sanitized_entry["reason"] = _redact_shadow_reason(
            str(sanitized_entry["reason"]) if sanitized_entry["reason"] is not None else ""
        )
    line = json.dumps(sanitized_entry, ensure_ascii=False, separators=(",", ":")) + "\n"

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            try:
                rot_st = os.stat(rotated.name, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                rot_st = None
            if rot_st is not None:
                if stat.S_ISLNK(rot_st.st_mode):
                    raise UnsafeStatePathError(f"refusing symlinked rotated shadow log: {rotated}")
                if not stat.S_ISREG(rot_st.st_mode):
                    raise UnsafeStatePathError(f"refusing non-regular rotated shadow log: {rotated}")
            try:
                st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None:
                if stat.S_ISLNK(st.st_mode):
                    raise UnsafeStatePathError(f"refusing symlinked shadow log: {path}")
                if not stat.S_ISREG(st.st_mode):
                    raise UnsafeStatePathError(f"refusing non-regular shadow log: {path}")
                if st.st_size >= MAX_SHADOW_LOG_BYTES:
                    os.replace(path.name, rotated.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)

            fd = _open_append_safe(path, dir_fd=dir_fd)
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                handle.write(line)
                handle.flush()
    return path


# ─── Per-conversation role pinning & spawn-window state (BLK-12) ─────────────


def roles_state_path(state_root: Path) -> Path:
    """Path to ``antigravity-roles.json`` under ``<state_root>/pact-harness/``."""
    return harness_state_dir(state_root) / ROLES_FILENAME


def _roles_lock_path(state_root: Path) -> Path:
    return harness_state_dir(state_root) / f".{ROLES_FILENAME}.lock"


def _role_session_key(raw_session_id: str) -> str:
    """Return a collision-resistant <=64-char lookup key for ``antigravity-roles.json``.

    Standard ASCII ``[A-Za-z0-9][A-Za-z0-9_-]{0,63}`` leaves (including UUIDs)
    satisfy ``clean == leaf`` and ``len(leaf) <= 64``, mapping identically to
    ``sanitize_session_id`` for 100% backward compatibility. Leaves >64 chars
    or leaves modified by sanitization (e.g. punctuation such as ``"conv.1"``
    vs ``"conv:1"`` or leading underscore ``"_abc"`` vs ``"x_abc"``) append an
    8-hex SHA-256 digest of the raw leaf so distinct IDs never collide (R30-N2 / R42-C-S1).
    """
    leaf = _extract_conversation_leaf(raw_session_id) if isinstance(raw_session_id, str) else ""
    clean = sanitize_session_id(raw_session_id)
    if leaf and (clean != leaf or len(leaf) > 64):
        digest = hashlib.sha256(leaf.encode("utf-8")).hexdigest()[:8]
        return f"{clean[:55]}-{digest}"
    return clean


def _is_synthetic_session_key(raw_session_id: str | None, session_key: str) -> bool:
    """True when ``raw_session_id`` is missing/blank or collapses to synthetic ``"session"`` (R6-S2)."""
    return (
        not isinstance(raw_session_id, str)
        or not raw_session_id.strip()
        or not session_key
        or session_key == "session"
    )


def _normalize_project_key(project_dir: str | None) -> str | None:
    if not isinstance(project_dir, str) or not project_dir.strip():
        return None
    if project_dir == "." or any(ord(ch) < 32 or ord(ch) == 127 for ch in project_dir):
        return None
    try:
        candidate = Path(project_dir)
    except (OSError, ValueError):
        return None
    if not candidate.is_absolute() or ".." in candidate.parts:
        return None
    try:
        return str(candidate.resolve())
    except (OSError, RuntimeError, ValueError):
        return project_dir


def _projects_match(window_project: str | None, incoming_project: str | None) -> bool:
    """Match when projects agree or either side is unscoped."""
    if not window_project or not incoming_project:
        return True
    return window_project == incoming_project


def _empty_roles_state() -> dict[str, Any]:
    return {"schemaVersion": 1, "sessions": {}, "spawnWindows": []}


def _load_roles_state_locked(
    path: Path, *, dir_fd: int | None = None
) -> dict[str, Any]:
    try:
        st = (
            os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(path)
        )
    except FileNotFoundError:
        return _empty_roles_state()
    _assert_safe_regular_state_file(st, "roles state file", path)
    data = _read_json_safe(path, max_bytes=MAX_CONFIG_BYTES, dir_fd=dir_fd)
    if not isinstance(data, dict):
        return _empty_roles_state()
    sessions = data.get("sessions")
    windows = data.get("spawnWindows")
    return {
        "schemaVersion": 1,
        "sessions": dict(sessions) if isinstance(sessions, dict) else {},
        "spawnWindows": list(windows) if isinstance(windows, list) else [],
    }


def _prune_roles_state(state: dict[str, Any], now: float) -> None:
    windows = [
        win
        for win in state.get("spawnWindows", [])
        if isinstance(win, dict)
        and isinstance(win.get("until"), (int, float))
        and float(win["until"]) >= now
        and isinstance(win.get("leadSessionId"), str)
        and win["leadSessionId"]
    ]
    state["spawnWindows"] = windows[-32:]

    sessions = state.get("sessions")
    if isinstance(sessions, dict) and len(sessions) > MAX_ROLES_ENTRIES:
        ordered = sorted(
            (
                (sid, entry)
                for sid, entry in sessions.items()
                if isinstance(sid, str) and isinstance(entry, dict)
            ),
            key=lambda item: float(item[1].get("updatedAt", 0.0))
            if isinstance(item[1].get("updatedAt"), (int, float))
            else 0.0,
            reverse=True,
        )
        state["sessions"] = dict(ordered[:MAX_ROLES_ENTRIES])


def _sanitize_teammate_agent_type(value: Any) -> str | None:
    """Return a safe non-lead specialist agentType, or None if absent/lead-typed."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or is_lead_impersonating_value(cleaned):
        return None
    return cleaned


def _sanitize_project_dir(value: Any) -> str | None:
    """Return a validated absolute project directory string without control chars or ``..``, or None (R36-S2 / R60-C-S1)."""
    if not isinstance(value, str) or not value.strip():
        return None
    if value == "." or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    try:
        path = Path(value)
    except (ValueError, OSError):
        return None
    if not path.is_absolute() or ".." in path.parts:
        return None
    return value


@dataclass(frozen=True, slots=True)
class _ResolvedIdentity:
    """Internal resolved actor identity for one hook invocation.

    ``root_session_id`` always carries the contract/board/team session ID
    (``sanitize_session_id``), whereas ``root_role_key`` carries the
    collision-resistant ``antigravity-roles.json`` key (``_role_session_key``).
    ``project_dir`` carries the persisted root/spawn project directory from
    ``antigravity-roles.json`` so worktree/subdirectory teammates can fall back
    to their parent's board and session context cleanly (R36-S2).
    """

    role: str
    agent_type: str | None = None
    agent_name: str | None = None
    agent_name_source: str | None = None
    root_session_id: str | None = None
    root_role_key: str | None = None
    project_dir: str | None = None
    bootstrapped: bool = False
    resolved: bool = True
    identity_source: str = "direct"


def _entry_root_role_key(entry: Mapping[str, Any]) -> str | None:
    raw = entry.get("rootRoleKey") or entry.get("rootSessionId") or entry.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        key = _role_session_key(raw)
        if not _is_synthetic_session_key(raw, key):
            return key
    return None


def _entry_root_session_id(entry: Mapping[str, Any]) -> str | None:
    raw = entry.get("rootSessionId") or entry.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        key = _role_session_key(raw)
        if not _is_synthetic_session_key(raw, key):
            return sanitize_session_id(raw)
    return None


def _window_lead_role_key(win: Mapping[str, Any]) -> str | None:
    raw = win.get("leadRoleKey") or win.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        return _role_session_key(raw)
    return None


_AGENT_NAME_SOURCES: frozenset[str] = frozenset(
    {"explicit", "explicit_blocked", "role", "default_secretary"}
)

_PERSISTED_IDENTITY_SOURCES: frozenset[str] = frozenset(
    {"lead_claim", "post_tool_use", "spawn_window", "placeholder", "unresolved"}
)

_AUTHORITATIVE_PROFILE_DRAIN_SOURCES: frozenset[str] = frozenset(
    {"post_tool_use", "stdin_explicit", "direct"}
)


def _sanitize_agent_name_source(value: Any) -> str | None:
    """Return a valid ``agentNameSource`` provenance tag, or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _AGENT_NAME_SOURCES else None


def _sanitize_persisted_identity_source(value: Any) -> str | None:
    """Return a valid persisted ``identitySource`` tag, or None (R47-C-B1/R47-C-B2)."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _PERSISTED_IDENTITY_SOURCES else None


def _is_lead_impersonating_name(value: Any) -> bool:
    """Return True if ``value`` impersonates a lead persona across NFKC/namespace/slug forms (R52 Cluster A SSOT)."""
    return is_lead_impersonating_value(value)


def _sanitize_teammate_agent_name(value: Any) -> str | None:
    """Return a safe non-lead teammate display/member name for hook projection, or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or is_lead_impersonating_value(cleaned):
        return None
    return cleaned


def _read_persisted_teammate_identity(
    existing: Mapping[str, Any] | None,
) -> tuple[str | None, str | None, str | None, bool]:
    """Return ``(agent_type, agent_name, agent_name_source, blocked)`` for a persisted teammate record (R52-C-B2 SSOT).

    Inspects raw persisted ``agentType`` and ``agentName`` with ``is_lead_impersonating_value``
    BEFORE sanitizing so tampered on-disk lead-impersonating values fail closed with
    ``blocked=True`` and ``agent_name_source="explicit_blocked"`` instead of degrading
    into ``TEAMMATE_FALLBACK_AGENT_TYPE`` or unique-profile fallback.
    """
    if not isinstance(existing, Mapping):
        return None, None, None, False
    raw_stored_type = existing.get("agentType")
    raw_stored_name = existing.get("agentName")
    raw_stored_source = _sanitize_agent_name_source(existing.get("agentNameSource"))
    stored_type_blocked = is_lead_impersonating_value(raw_stored_type)
    stored_name_blocked = is_lead_impersonating_value(raw_stored_name)
    blocked = (
        stored_type_blocked
        or stored_name_blocked
        or raw_stored_source == "explicit_blocked"
    )
    if blocked:
        safe_type = (
            None if stored_type_blocked else _sanitize_teammate_agent_type(raw_stored_type)
        )
        return safe_type, None, "explicit_blocked", True
    agent_type = _sanitize_teammate_agent_type(raw_stored_type)
    agent_name = _sanitize_teammate_agent_name(raw_stored_name)
    agent_name_source = raw_stored_source if agent_name is not None else None
    return agent_type, agent_name, agent_name_source, False


@dataclass(frozen=True, slots=True)
class _SpawnedChildSlot:
    """One extracted spawn result entry carrying optional explicit identity metadata (R40-C-S1 / R44-C-B1 / R52-C-B1)."""

    child_id: str | None
    agent_name: str | None = None
    agent_type: str | None = None
    structured: bool = False
    from_prose_fallback: bool = False
    name_blocked: bool = False
    type_blocked: bool = False


def _result_type_and_name(
    mapping: Mapping[str, Any],
) -> tuple[str | None, str | None, bool, bool]:
    """Extract sanitized ``(agent_type, agent_name, name_blocked, type_blocked)`` from a structured spawn result mapping."""
    raw_type = _first_nonblank(
        mapping,
        ("TypeName", "typeName", "subagent_type", "type_name", "agentType", "agent_type"),
    )
    type_blocked = bool(raw_type is not None and is_lead_impersonating_value(raw_type))
    agent_type = None if type_blocked else _sanitize_teammate_agent_type(raw_type)
    raw_explicit = _first_nonblank(mapping, ("Name", "name", "agentName", "agent_name"))
    if raw_explicit is not None:
        if is_lead_impersonating_value(raw_explicit):
            return agent_type, None, True, type_blocked
        return agent_type, raw_explicit.strip(), False, type_blocked
    raw_role = _first_nonblank(mapping, ("Role", "role"))
    if raw_role is not None and is_lead_impersonating_value(raw_role):
        return agent_type, None, True, type_blocked
    if (
        agent_type is not None
        and _strip_pact_namespace(agent_type).strip().lower() == _SECRETARY_AGENT_TYPE
    ):
        return agent_type, _SECRETARY_MEMBER_NAME, False, type_blocked
    if raw_role is not None:
        return agent_type, raw_role.strip(), False, type_blocked
    return agent_type, None, False, type_blocked


def _extract_spawned_child_slots(
    result_value: Any, *, exclude_id: str | None = None, _depth: int = 0
) -> list[_SpawnedChildSlot]:
    """Extract child spawn entries with optional explicit identity metadata from PostToolUse results.

    Carries optional structured ``agent_name`` / ``agent_type`` hints and distinguishes
    Tier 2 prose regex fallback entries (``from_prose_fallback=True``) from explicit
    Tier 1a/1b/1c host outputs so ``record_spawned_children()`` can enforce strict
    explicit-only matching on heterogeneous multi-spec batches (S5 Option A / R44-C-B1).
    """
    exclude_key = _role_session_key(exclude_id) if exclude_id else None

    def _classify_candidate(raw: str) -> tuple[str | None, bool]:
        """Return ``(valid_child_key, is_excluded_slot)`` for one raw ID string (R37-S1)."""
        raw_clean = raw.strip()
        if not raw_clean:
            return None, False
        raw_leaf = _extract_conversation_leaf(raw_clean)
        if (
            raw_clean.lower() in _NON_CHILD_ID_PLACEHOLDERS
            or raw_leaf.lower() in _NON_CHILD_ID_PLACEHOLDERS
        ):
            return None, False
        child_key = _role_session_key(raw_clean)
        if not child_key or child_key.lower() in _NON_CHILD_ID_PLACEHOLDERS:
            return None, False
        if exclude_key is not None and child_key == exclude_key:
            return None, True
        return child_key, False

    def _filter_flat_candidates(
        raw_candidates: Sequence[str], *, from_prose_fallback: bool = False
    ) -> list[_SpawnedChildSlot]:
        ordered: list[_SpawnedChildSlot] = []
        for raw in raw_candidates:
            child_key, _ = _classify_candidate(raw)
            if child_key is None:
                continue
            ordered.append(
                _SpawnedChildSlot(
                    child_id=child_key,
                    structured=False,
                    from_prose_fallback=from_prose_fallback,
                )
            )
        return ordered

    def _collect_from_mapping(
        obj: Mapping[str, Any],
        dest: list[_SpawnedChildSlot],
        *,
        depth: int = 0,
        emit_empty_slot: bool = False,
    ) -> bool:
        # Inspect nested child containers first (R36-S1 / R37-S1 / R40-C-S1): buffer
        # nested slots and only commit them (suppressing outer wrapper IDs) when at
        # least one nested container carried a valid or excluded ID slot.
        nested_saw_id_slot = False
        nested_slots: list[_SpawnedChildSlot] = []
        if depth + 1 < 8:
            for list_key in ("subagents", "Subagents", "workers", "agents"):
                nested = obj.get(list_key)
                if isinstance(nested, list):
                    key_slots: list[_SpawnedChildSlot] = []
                    if _collect_from_json_value(
                        nested, key_slots, depth=depth + 1, allow_bare_uuid_str=True
                    ):
                        nested_slots.extend(key_slots)
                        nested_saw_id_slot = True
        if nested_saw_id_slot:
            dest.extend(nested_slots)
            return True
        # On a leaf child object, emit at most ONE slot in priority order so multi-ID
        # dicts never shift slots, while tracking excluded/failed slots cleanly.
        res_type, res_name, res_name_blocked, res_type_blocked = _result_type_and_name(obj)
        saw_excluded = False
        for key in (
            "childConversationId",
            "child_conversation_id",
            "conversationId",
            "conversation_id",
            "sessionId",
            "session_id",
            "agent_id",
        ):
            val = obj.get(key)
            if isinstance(val, str):
                valid_key, is_excluded = _classify_candidate(val)
                if valid_key is not None:
                    dest.append(
                        _SpawnedChildSlot(
                            child_id=valid_key,
                            agent_name=res_name,
                            agent_type=res_type,
                            structured=True,
                            name_blocked=res_name_blocked,
                            type_blocked=res_type_blocked,
                        )
                    )
                    return True
                if is_excluded:
                    saw_excluded = True
        if emit_empty_slot:
            dest.append(
                _SpawnedChildSlot(
                    child_id=None,
                    agent_name=res_name,
                    agent_type=res_type,
                    structured=True,
                    name_blocked=res_name_blocked,
                    type_blocked=res_type_blocked,
                )
            )
        return saw_excluded

    def _collect_from_json_value(
        parsed: Any,
        dest: list[_SpawnedChildSlot],
        *,
        depth: int,
        allow_bare_uuid_str: bool = False,
    ) -> bool:
        if isinstance(parsed, Mapping):
            return _collect_from_mapping(parsed, dest, depth=depth, emit_empty_slot=False)
        if isinstance(parsed, list) and depth < 8:
            saw_slot = False
            for item in parsed:
                if isinstance(item, Mapping):
                    if _collect_from_mapping(
                        item, dest, depth=depth + 1, emit_empty_slot=True
                    ):
                        saw_slot = True
                elif isinstance(item, str):
                    stripped_item = item.strip()
                    if not stripped_item:
                        dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                    elif allow_bare_uuid_str and _CANONICAL_UUID_RE.fullmatch(stripped_item):
                        valid_key, is_excluded = _classify_candidate(stripped_item)
                        if valid_key is not None:
                            dest.append(_SpawnedChildSlot(child_id=valid_key, structured=True))
                            saw_slot = True
                        else:
                            dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                            if is_excluded:
                                saw_slot = True
                    else:
                        # Inside a JSON array, a non-list string element represents AT MOST ONE
                        # batch slot (R42-C-B1(b)) so multiple IDs inside one string never shift
                        # subsequent array elements out of their slot indices.
                        parsed_nested_list = False
                        if stripped_item[:1] == "[":
                            try:
                                parsed_nested_list = isinstance(json.loads(stripped_item), list)
                            except (ValueError, RecursionError):
                                parsed_nested_list = False
                        sub_slots, sub_saw_slot = _extract_with_slot(
                            stripped_item, depth=depth + 1
                        )
                        if sub_slots:
                            if parsed_nested_list:
                                dest.extend(sub_slots)
                            else:
                                first_slot = next(
                                    (s for s in sub_slots if s.child_id is not None),
                                    sub_slots[0],
                                )
                                dest.append(
                                    _SpawnedChildSlot(
                                        child_id=first_slot.child_id,
                                        agent_name=first_slot.agent_name,
                                        agent_type=first_slot.agent_type,
                                        structured=first_slot.structured,
                                        from_prose_fallback=False,
                                        name_blocked=first_slot.name_blocked,
                                        type_blocked=first_slot.type_blocked,
                                    )
                                )
                        else:
                            dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                        if sub_saw_slot:
                            saw_slot = True
                elif isinstance(item, list):
                    if _collect_from_json_value(
                        item,
                        dest,
                        depth=depth + 1,
                        allow_bare_uuid_str=allow_bare_uuid_str,
                    ):
                        saw_slot = True
                else:
                    dest.append(_SpawnedChildSlot(child_id=None, structured=True))
            return saw_slot
        return False

    def _extract_with_slot(val: Any, *, depth: int) -> tuple[list[_SpawnedChildSlot], bool]:
        local_slots: list[_SpawnedChildSlot] = []
        if isinstance(val, Mapping):
            saw_slot = _collect_from_mapping(val, local_slots, depth=depth)
            has_valid = any(slot.child_id is not None for slot in local_slots)
            return local_slots, has_valid or saw_slot
        if isinstance(val, list):
            saw_slot = _collect_from_json_value(val, local_slots, depth=depth)
            has_valid = any(slot.child_id is not None for slot in local_slots)
            return local_slots, has_valid or saw_slot
        if isinstance(val, str) and val.strip():
            stripped_result = val.strip()
            # Tier 1a: whole-string JSON object or array.
            parsed_whole: Any = None
            if stripped_result[:1] in ("{", "["):
                try:
                    parsed_whole = json.loads(stripped_result)
                except (ValueError, RecursionError):
                    parsed_whole = None
            if isinstance(parsed_whole, (Mapping, list)):
                whole_slots: list[_SpawnedChildSlot] = []
                saw_slot = _collect_from_json_value(parsed_whole, whole_slots, depth=depth)
                has_valid = any(slot.child_id is not None for slot in whole_slots)
                return whole_slots, has_valid or saw_slot

            # Tier 1b (explicit host spawn-envelope lines) strictly precedes
            # Tier 1c (standalone JSON/NDJSON lines) in multiline non-JSON text (R23-C-N1).
            envelope_candidates: list[str] = []
            envelope_saw_excluded = False
            json_line_slots: list[_SpawnedChildSlot] = []
            json_line_saw_slot = False
            saw_non_empty = False
            all_lines_structured_json = True
            for line in val.splitlines():
                stripped_line = line.strip()
                if not stripped_line:
                    continue
                saw_non_empty = True
                if stripped_line[:1] in ("{", "["):
                    try:
                        parsed_line = json.loads(stripped_line)
                    except (ValueError, RecursionError):
                        parsed_line = None
                    if isinstance(parsed_line, Mapping):
                        if _collect_from_mapping(
                            parsed_line,
                            json_line_slots,
                            depth=depth,
                            emit_empty_slot=True,
                        ):
                            json_line_saw_slot = True
                        continue
                    if isinstance(parsed_line, list):
                        if _collect_from_json_value(
                            parsed_line, json_line_slots, depth=depth
                        ):
                            json_line_saw_slot = True
                        continue
                all_lines_structured_json = False
                env_match = _SPAWN_ENVELOPE_LINE_RE.match(stripped_line)
                if env_match is not None:
                    env_val = env_match.group(1)
                    if _TEXT_CHILD_ID_SHAPE_RE.search(env_val):
                        valid_key, is_excluded = _classify_candidate(env_val)
                        if valid_key is not None:
                            envelope_candidates.append(env_val)
                        elif is_excluded:
                            envelope_saw_excluded = True

            envelope_ordered = _filter_flat_candidates(
                envelope_candidates, from_prose_fallback=False
            )
            if envelope_ordered:
                return envelope_ordered, True
            json_line_has_valid = any(slot.child_id is not None for slot in json_line_slots)
            if json_line_has_valid or (saw_non_empty and all_lines_structured_json):
                return json_line_slots, json_line_has_valid or json_line_saw_slot

            # Tier 2: embedded prose regex fallback when Tiers 1a-1c yield nothing.
            positioned: list[tuple[int, str]] = []
            tier2_saw_excluded = False
            for match in _SPAWN_CHILD_JSON_ID_RE.finditer(val):
                m_val = match.group(1)
                valid_key, is_excluded = _classify_candidate(m_val)
                if valid_key is not None:
                    positioned.append((match.start(), m_val))
                elif is_excluded:
                    tier2_saw_excluded = True
            for match in _SPAWN_CHILD_TEXT_ID_RE.finditer(val):
                m_val = match.group(1)
                if _TEXT_CHILD_ID_SHAPE_RE.search(m_val):
                    valid_key, is_excluded = _classify_candidate(m_val)
                    if valid_key is not None:
                        positioned.append((match.start(), m_val))
                    elif is_excluded:
                        tier2_saw_excluded = True
            positioned.sort(key=lambda item: item[0])
            ordered = _filter_flat_candidates(
                [m_val for _, m_val in positioned], from_prose_fallback=True
            )
            return ordered, (
                bool(ordered)
                or envelope_saw_excluded
                or json_line_saw_slot
                or tier2_saw_excluded
            )

        return [], False

    return _extract_with_slot(result_value, depth=_depth)[0]


def _extract_spawned_child_ids(
    result_value: Any, *, exclude_id: str | None = None, _depth: int = 0
) -> list[str]:
    """Extract deduplicated spawned child conversation IDs from PostToolUse(invoke_subagent|swarm) result.

    Applies strict 4-tier precedence on string results (R22-C-S1 / R23-C-N1 / R32-S3 / R33-S4)
    backed by :func:`_extract_spawned_child_slots`.
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for slot in _extract_spawned_child_slots(
        result_value, exclude_id=exclude_id, _depth=_depth
    ):
        if slot.child_id is None or slot.child_id in seen:
            continue
        seen.add(slot.child_id)
        ordered.append(slot.child_id)
    return ordered


def _first_nonblank(mapping: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    """Return the first non-blank string value for ``keys`` in ``mapping`` (R37-N1)."""
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


def _spec_type_name_and_source(
    spec: Mapping[str, Any],
) -> tuple[str | None, str | None, str | None]:
    """Extract sanitized ``(agent_type, agent_name, agent_name_source)`` from one spawn spec.

    Records explicit provenance (R46-C-B1 / R47-C-B2) so ``_drain_board_messages`` never
    allows an explicit ``Name`` (even non-slug like ``"Backend 1"`` or ``"secretary"``) or
    lead-impersonating ``Name``/``Role`` (tagged ``"explicit_blocked"`` BEFORE sanitizing)
    to fall back to profile-only board draining, while display ``Role`` and synthesized
    ``default_secretary`` names continue to fall back cleanly to a unique active board member.
    """
    raw_type = _first_nonblank(
        spec, ("TypeName", "subagent_type", "type_name", "agentType", "agent_type")
    )
    if raw_type is not None and is_lead_impersonating_value(raw_type):
        return None, None, "explicit_blocked"
    agent_type = _sanitize_teammate_agent_type(raw_type)
    raw_explicit = _first_nonblank(spec, ("Name", "name", "agentName", "agent_name"))
    if raw_explicit is not None:
        if is_lead_impersonating_value(raw_explicit):
            return agent_type, None, "explicit_blocked"
        return agent_type, raw_explicit.strip(), "explicit"
    raw_role = _first_nonblank(spec, ("Role", "role"))
    if raw_role is not None and is_lead_impersonating_value(raw_role):
        return agent_type, None, "explicit_blocked"
    if (
        agent_type is not None
        and _strip_pact_namespace(agent_type).strip().lower() == _SECRETARY_AGENT_TYPE
    ):
        return agent_type, _SECRETARY_MEMBER_NAME, "default_secretary"
    if raw_role is not None:
        return agent_type, raw_role.strip(), "role"
    return agent_type, None, None


def _spec_type_and_name(spec: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Extract sanitized (agent_type, agent_name) from one spawn spec."""
    agent_type, agent_name, _source = _spec_type_name_and_source(spec)
    return agent_type, agent_name


def record_spawned_children(
    state_root: Path,
    *,
    root_session_id: str,
    child_specs: Sequence[Mapping[str, Any]],
    result_text: Any,
    project_dir: str | None = None,
    now: float | None = None,
) -> list[str]:
    """Persist spawned child UUID -> (agentType, agentName) mappings in antigravity-roles.json.

    Enforces Lead-Authoritative Spec Identity (R45-C-B1 / R45-S1 / R49-C-S2) and
    strict explicit-only attribution for ALL multi-spec batches (S5 Option A):
      - Every resolved ``(agentType, agentName)`` persisted comes strictly from the
        lead-authored ``child_specs`` — untrusted ``PostToolUse.result`` hints are
        NEVER adopted or promoted into ``antigravity-roles.json``.
      - Empty ``child_specs`` pins every extracted child safely as unresolved
        non-lead (``agentType="pact-teammate"``, ``agentName=None``, ``resolved=False``).
      - Single-spec spawns (``len(child_specs) == 1``) bind deterministically when
        a single child is returned (unless an explicit ``typeName`` or self-conflict
        triggers an unresolved pin); when ``>1`` child slots appear on a single-spec
        spawn with structured names/types, disambiguates strictly by unique matching
        slot and refuses positional ``pos == 0`` misattribution on conflicting names.
      - ALL multi-spec batches (``len(child_specs) > 1``, including identical
        nameless or duplicate-name specs) bind a child to a lead-authored spec IF
        AND ONLY IF its structured result carries an explicit, unambiguous, globally
        1-to-1 ``agentName`` or ``agentType`` match (rejecting self-conflicting
        duplicate events and cross-field named+nameless fallbacks). Unnamed or
        ambiguous children are never guessed by array index and are pinned safely as
        unresolved non-lead teammates.

    Merges cleanly into any placeholder entry written earlier during the ~23ms
    child SessionStart / parent PostToolUse race (Probe D2 / F-08) without ever
    demoting an existing lead record.
    """
    raw_root_key = _role_session_key(root_session_id)
    if _is_synthetic_session_key(root_session_id, raw_root_key):
        # Never persist synthetic "session" as rootSessionId/rootRoleKey/leadSessionId (R9-S1).
        root_key: str | None = None
        root_clean: str | None = None
    else:
        root_key = raw_root_key
        root_clean = sanitize_session_id(root_session_id)
    raw_slots = _extract_spawned_child_slots(result_text, exclude_id=root_key)
    slots_by_key: dict[str, list[_SpawnedChildSlot]] = {}
    canonical_id_by_key: dict[str, str] = {}
    for slot in raw_slots:
        if slot.child_id is None:
            continue
        child_key = _role_session_key(slot.child_id)
        if not child_key:
            continue
        if child_key not in slots_by_key:
            slots_by_key[child_key] = []
            canonical_id_by_key[child_key] = slot.child_id
        slots_by_key[child_key].append(slot)
    if not slots_by_key:
        return []

    def _type_norm(val: str | None) -> str | None:
        return _strip_pact_namespace(val).strip().lower() if val else None

    def _names_match_exact(a: str | None, b: str | None) -> bool:
        return bool(a and b and a.strip().lower() == b.strip().lower())

    def _names_match_slug(a: str | None, b: str | None) -> bool:
        return bool(a and b and _normalize_member_name(a) == _normalize_member_name(b))

    def _names_conflict(a: str | None, b: str | None) -> bool:
        return bool(
            a and b and not _names_match_exact(a, b) and not _names_match_slug(a, b)
        )

    def _types_conflict(a: str | None, b: str | None) -> bool:
        na, nb = _type_norm(a), _type_norm(b)
        return bool(na and nb and na != nb)

    def _merge_child_hints(
        key_slots: Sequence[_SpawnedChildSlot],
    ) -> tuple[str | None, str | None, bool, bool, bool, bool, bool]:
        """Merge explicit identity hints across all events for one child_key."""
        merged_type: str | None = None
        merged_name: str | None = None
        conflicted = False
        name_blocked = False
        type_blocked = False
        has_structured = any(s.structured for s in key_slots)
        only_prose = all(s.from_prose_fallback for s in key_slots)
        for slot in key_slots:
            if not slot.structured:
                continue
            if slot.name_blocked:
                name_blocked = True
            if slot.type_blocked:
                type_blocked = True
            if slot.agent_name is not None:
                if merged_name is not None and _names_conflict(merged_name, slot.agent_name):
                    conflicted = True
                elif merged_name is None:
                    merged_name = slot.agent_name
            if slot.agent_type is not None:
                if merged_type is not None and _types_conflict(merged_type, slot.agent_type):
                    conflicted = True
                elif merged_type is None:
                    merged_type = slot.agent_type
        if conflicted:
            return None, None, True, has_structured, only_prose, name_blocked, type_blocked
        return (
            merged_type,
            merged_name,
            False,
            has_structured,
            only_prose,
            name_blocked,
            type_blocked,
        )

    spec_infos: list[tuple[str | None, str | None, str | None]] = [
        _spec_type_name_and_source(spec) if isinstance(spec, Mapping) else (None, None, None)
        for spec in child_specs
    ]

    def _match_explicit_spec(
        hint_type: str | None, hint_name: str | None
    ) -> tuple[int | None, bool, bool]:
        """Return ``(unique_spec_idx_or_None, explicit_conflict, matched_by_name)`` for ``(hint_type, hint_name)``."""
        if hint_name is not None:
            exact = [
                s_idx
                for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos)
                if _names_match_exact(hint_name, s_name)
                and not _types_conflict(hint_type, s_type)
            ]
            candidates = exact or [
                s_idx
                for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos)
                if _names_match_slug(hint_name, s_name)
                and not _types_conflict(hint_type, s_type)
            ]
            if candidates:
                return (
                    (candidates[0] if len(candidates) == 1 else None),
                    False,
                    len(candidates) == 1,
                )
            if hint_type is not None:
                # R45-S1: if hint_name matches any named spec in child_specs, this child
                # carries a cross-field conflict (named Spec A + conflicting typeName B)
                # and must NOT fall back onto a nameless spec or poison spec_claim_counts.
                hint_claims_named_spec = any(
                    _names_match_exact(hint_name, s_name)
                    or _names_match_slug(hint_name, s_name)
                    for _s_type, s_name, _s_src in spec_infos
                )
                if hint_claims_named_spec:
                    return None, True, False
                # Never steal a spec whose Name explicitly differs from hint_name or was
                # tagged explicit_blocked; allow type-only fallback strictly against
                # genuinely nameless specs (s_name is None and s_src is None).
                candidates = [
                    s_idx
                    for s_idx, (s_type, s_name, s_src) in enumerate(spec_infos)
                    if s_name is None
                    and s_src is None
                    and s_type is not None
                    and not _types_conflict(hint_type, s_type)
                ]
                if not candidates and all(
                    s_type is not None and _types_conflict(hint_type, s_type)
                    for s_type, _s_name, _s_src in spec_infos
                ):
                    return None, True, False
                return (candidates[0] if len(candidates) == 1 else None), False, False
            return None, False, False
        if hint_type is not None:
            candidates = [
                s_idx
                for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos)
                if s_type is not None and not _types_conflict(hint_type, s_type)
            ]
            if not candidates and all(
                s_type is not None and _types_conflict(hint_type, s_type)
                for s_type, _s_name, _s_src in spec_infos
            ):
                return None, True, False
            return (candidates[0] if len(candidates) == 1 else None), False, False
        return None, False, False

    def _collect_bad_child_claims(
        key_slots: Sequence[_SpawnedChildSlot],
    ) -> tuple[set[int], set[int]]:
        """Return ``(strong_contested, type_contested)`` spec indices claimed by a bad child (R60-A-S1/C-S3)."""
        strong_contested: set[int] = set()
        type_contested: set[int] = set()
        for raw_slot in key_slots:
            if not raw_slot.structured:
                continue
            matched_named_spec = False
            if raw_slot.agent_name is not None:
                for s_idx, (_s_type, s_name, _s_src) in enumerate(spec_infos):
                    if s_name is not None and (
                        _names_match_exact(raw_slot.agent_name, s_name)
                        or _names_match_slug(raw_slot.agent_name, s_name)
                    ):
                        strong_contested.add(s_idx)
                        type_contested.add(s_idx)
                        matched_named_spec = True
            if raw_slot.agent_type is not None:
                if raw_slot.agent_name is None and not raw_slot.name_blocked:
                    for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos):
                        if s_type is not None and not _types_conflict(
                            raw_slot.agent_type, s_type
                        ):
                            strong_contested.add(s_idx)
                            type_contested.add(s_idx)
                elif not matched_named_spec:
                    for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos):
                        if s_type is not None and not _types_conflict(
                            raw_slot.agent_type, s_type
                        ):
                            type_contested.add(s_idx)
        return strong_contested, type_contested

    # Each entry: (child_id, lead_spec_type, lead_spec_name, lead_name_source, is_conflict)
    resolved_assignments: list[tuple[str, str | None, str | None, str | None, bool]] = []
    if not spec_infos:
        # Lead-Authoritative Spec Identity (R45-C-B1): empty child_specs NEVER adopts
        # untrusted agentType/agentName from PostToolUse.result.
        for child_key in slots_by_key:
            resolved_assignments.append((canonical_id_by_key[child_key], None, None, None, False))
    else:
        single_spec = len(spec_infos) == 1
        if single_spec:
            # Single-spec spawn (len(spec_infos) == 1, R49-C-S2):
            # - Single extracted child: bind strictly to lead-authored
            #   (shared_type, shared_name, shared_source) unless conflicted or explicit
            #   m_type conflicts (preserving benign single-child domain JSON "name" fields).
            # - Multiple extracted children (>1 slots): disambiguate structured named/typed
            #   results cleanly and refuse positional pos==0 misattribution when structured
            #   names are present without a unique match to shared_name!
            shared_type, shared_name, shared_source = spec_infos[0]
            merged_single: dict[
                str, tuple[str | None, str | None, bool, bool, bool, bool, bool]
            ] = {
                child_key: _merge_child_hints(key_slots)
                for child_key, key_slots in slots_by_key.items()
            }
            if len(merged_single) == 1:
                child_key, (
                    m_type,
                    _m_name,
                    conflicted,
                    _has_struct,
                    _only_prose,
                    name_blocked,
                    type_blocked,
                ) = next(iter(merged_single.items()))
                cid = canonical_id_by_key[child_key]
                if (
                    conflicted
                    or name_blocked
                    or type_blocked
                    or (m_type is not None and _types_conflict(m_type, shared_type))
                ):
                    resolved_assignments.append((cid, None, None, None, True))
                else:
                    resolved_assignments.append(
                        (cid, shared_type, shared_name, shared_source, False)
                    )
            else:
                # R50-S1 / R52-C-B1: compute any_named / any_typed from PRE-MERGE structured
                # entries in slots_by_key (including name_blocked / type_blocked) plus
                # any_conflicted because _merge_child_hints clears hints on conflict.
                any_named = any(
                    s.structured and (s.agent_name is not None or s.name_blocked)
                    for key_slots in slots_by_key.values()
                    for s in key_slots
                )
                any_typed = any(
                    s.structured and (s.agent_type is not None or s.type_blocked)
                    for key_slots in slots_by_key.values()
                    for s in key_slots
                )
                any_conflicted = any(
                    has_struct and (conflicted or name_blocked or type_blocked)
                    for _mt, _mn, conflicted, has_struct, _op, name_blocked, type_blocked in merged_single.values()
                )
                single_strong_contested: set[int] = set()
                single_type_contested: set[int] = set()
                for ck, (
                    m_type,
                    m_name,
                    conflicted,
                    has_struct,
                    _op,
                    name_blocked,
                    type_blocked,
                ) in merged_single.items():
                    if has_struct and (conflicted or name_blocked or type_blocked):
                        s_strong, s_type_c = _collect_bad_child_claims(slots_by_key[ck])
                        single_strong_contested.update(s_strong)
                        single_type_contested.update(s_type_c)
                    elif (
                        has_struct
                        and shared_name is not None
                        and m_name is not None
                        and m_type is not None
                        and _types_conflict(m_type, shared_type)
                        and (
                            _names_match_exact(m_name, shared_name)
                            or _names_match_slug(m_name, shared_name)
                        )
                    ):
                        # R62-S3: A clean cross-field sibling that explicitly claims the
                        # single spec's name with a conflicting type contests the named
                        # spec strongly (symmetric with multi-spec strong_contested_specs).
                        single_strong_contested.add(0)
                        single_type_contested.add(0)
                winner_key: str | None = None
                use_winner_mode = False
                if shared_name is not None and any_named:
                    use_winner_mode = True
                    exact_matches = [
                        ck
                        for ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is not None
                        and not (m_type is not None and _types_conflict(m_type, shared_type))
                        and _names_match_exact(m_name, shared_name)
                    ]
                    matched_keys = exact_matches or [
                        ck
                        for ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is not None
                        and not (m_type is not None and _types_conflict(m_type, shared_type))
                        and _names_match_slug(m_name, shared_name)
                    ]
                    other_clean_nameless_claims_type = any(
                        has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is None
                        and m_type is not None
                        and shared_type is not None
                        and not _types_conflict(m_type, shared_type)
                        for _ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _op,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                    )
                    if (
                        len(matched_keys) == 1
                        and 0 not in single_strong_contested
                        and not other_clean_nameless_claims_type
                    ):
                        winner_key = matched_keys[0]
                elif shared_type is not None and any_typed:
                    use_winner_mode = True
                    type_matched = [
                        ck
                        for ck, (
                            m_type,
                            _m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_type is not None
                        and not _types_conflict(m_type, shared_type)
                    ]
                    if len(type_matched) == 1 and 0 not in single_type_contested:
                        winner_key = type_matched[0]
                elif any_named or any_typed or any_conflicted:
                    # Nameless single-spec spawn returned >1 children carrying structured
                    # names/types without a disambiguating match, or any structured slot
                    # self-conflicted/blocked: refuse positional pos==0 guessing (R50-S1 / R52-C-B1).
                    use_winner_mode = True

                for pos, (
                    child_key,
                    (
                        m_type,
                        _m_name,
                        conflicted,
                        _has_struct,
                        only_prose,
                        name_blocked,
                        type_blocked,
                    ),
                ) in enumerate(merged_single.items()):
                    cid = canonical_id_by_key[child_key]
                    is_slot_conflict = (
                        conflicted
                        or name_blocked
                        or type_blocked
                        or (m_type is not None and _types_conflict(m_type, shared_type))
                    )
                    if use_winner_mode:
                        if child_key == winner_key:
                            resolved_assignments.append(
                                (cid, shared_type, shared_name, shared_source, False)
                            )
                        elif not only_prose or pos < 1:
                            resolved_assignments.append(
                                (cid, None, None, None, is_slot_conflict)
                            )
                    elif pos < 1:
                        if is_slot_conflict:
                            resolved_assignments.append((cid, None, None, None, True))
                        else:
                            resolved_assignments.append(
                                (cid, shared_type, shared_name, shared_source, False)
                            )
                    elif not only_prose:
                        # Excess explicit Tier 1a/1b/1c spawned child: pin as unresolved
                        # non-lead teammate while keeping Tier 2 prose regex bounded to 1.
                        resolved_assignments.append((cid, None, None, None, is_slot_conflict))
        else:
            # Multi-spec batch (len(spec_infos) > 1, S5 Option A / R45-C-B1 / R45-S1 /
            # R47-C-B2 / R49-C-S2 / R52-C-B1): Pass 1 ONLY (strict explicit unambiguous
            # identity match with global 1-to-1 uniqueness and self-conflict/lead-impersonation
            # rejection), including identical nameless or duplicate-name batches. Every
            # unmatched or ambiguous child pins safely as unresolved non-lead.
            merged_by_key: dict[
                str, tuple[str | None, str | None, bool, bool, bool, bool, bool]
            ] = {
                child_key: _merge_child_hints(key_slots)
                for child_key, key_slots in slots_by_key.items()
            }
            proposed_spec_by_key: dict[str, tuple[int, bool]] = {}
            spec_conflict_by_key: dict[str, bool] = {}
            spec_claim_counts: dict[int, int] = {}
            strong_contested_specs: set[int] = set()
            type_contested_specs: set[int] = set()
            for child_key, (
                m_type,
                m_name,
                conflicted,
                has_struct,
                _only_prose,
                name_blocked,
                type_blocked,
            ) in merged_by_key.items():
                if not has_struct:
                    continue
                if conflicted or name_blocked or type_blocked:
                    if name_blocked or type_blocked:
                        # R47-C-B2 / R52-C-B1: lead-impersonating Name/Role/TypeName in result
                        # MUST NOT strip hint_name/hint_type to None and fall back to spec matching.
                        spec_conflict_by_key[child_key] = True
                    # R59-C-B1 / R60-A-S1 / R60-C-S3: Unified two-tier pre-merge claim
                    # contestation matching single-spec semantics.
                    s_strong, s_type_c = _collect_bad_child_claims(slots_by_key[child_key])
                    strong_contested_specs.update(s_strong)
                    type_contested_specs.update(s_type_c)
                    continue
                matched_idx, spec_conflict, matched_by_name = _match_explicit_spec(
                    m_type, m_name
                )
                if spec_conflict:
                    spec_conflict_by_key[child_key] = True
                if matched_idx is not None:
                    proposed_spec_by_key[child_key] = (matched_idx, matched_by_name)
                    spec_claim_counts[matched_idx] = spec_claim_counts.get(matched_idx, 0) + 1
                else:
                    # R61-C-S2: Clean unmatched-named or cross-field sibling still contests
                    # matching NAMED specs via type_contested_specs (blocking nameless type-only
                    # siblings from stealing that spec while keeping matched_by_name=True winners
                    # and nameless specs such as R45-S1 unaffected).
                    if m_type is not None:
                        for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos):
                            if (
                                s_name is not None
                                and s_type is not None
                                and not _types_conflict(m_type, s_type)
                            ):
                                type_contested_specs.add(s_idx)
                    if m_name is not None:
                        for s_idx, (_s_type, s_name, _s_src) in enumerate(spec_infos):
                            if s_name is not None and (
                                _names_match_exact(m_name, s_name)
                                or _names_match_slug(m_name, s_name)
                            ):
                                # R62-S3: An explicit duplicate-name claim by a clean
                                # unmatched/cross-field sibling contests the named spec
                                # strongly (symmetric with _collect_bad_child_claims).
                                strong_contested_specs.add(s_idx)
                                type_contested_specs.add(s_idx)

            for pos, (
                child_key,
                (
                    _m_type,
                    _m_name,
                    conflicted,
                    _has_struct,
                    only_prose,
                    _name_blocked,
                    _type_blocked,
                ),
            ) in enumerate(merged_by_key.items()):
                cid = canonical_id_by_key[child_key]
                proposed = proposed_spec_by_key.get(child_key)
                if proposed is not None:
                    matched_idx, matched_by_name = proposed
                    is_contested = (
                        matched_idx in strong_contested_specs
                        if matched_by_name
                        else matched_idx in type_contested_specs
                    )
                else:
                    matched_idx = None
                    is_contested = False
                if (
                    not conflicted
                    and matched_idx is not None
                    and spec_claim_counts.get(matched_idx, 0) == 1
                    and not is_contested
                ):
                    s_type, s_name, s_src = spec_infos[matched_idx]
                    resolved_assignments.append((cid, s_type, s_name, s_src, False))
                elif not only_prose or pos < len(spec_infos):
                    is_child_conflict = conflicted or spec_conflict_by_key.get(child_key, False)
                    resolved_assignments.append((cid, None, None, None, is_child_conflict))

    if not resolved_assignments:
        return []

    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)

    recorded_ids: list[str] = []
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            for (
                child_id,
                spec_type,
                spec_name,
                spec_name_source,
                is_conflict,
            ) in resolved_assignments:
                child_key = _role_session_key(child_id)
                existing = sessions.get(child_key)
                if isinstance(existing, dict):
                    if existing.get("role") == "lead":
                        continue
                    existing_root_key = _entry_root_role_key(existing)
                    if (
                        existing.get("role") == "teammate"
                        and existing_root_key is not None
                        and existing_root_key != root_key
                    ):
                        # Refuse cross-root overwrite of another root session's teammate.
                        continue
                existing_identity_source = (
                    _sanitize_persisted_identity_source(existing.get("identitySource"))
                    if isinstance(existing, dict)
                    else None
                )
                prev_type, prev_name, prev_name_source, prev_blocked = (
                    _read_persisted_teammate_identity(
                        existing if isinstance(existing, dict) else None
                    )
                )
                if prev_type == TEAMMATE_FALLBACK_AGENT_TYPE:
                    prev_type = None
                was_resolved = (
                    (not prev_blocked)
                    and bool(isinstance(existing, dict) and existing.get("resolved", False))
                    and existing_identity_source != "spawn_window"
                )
                was_authoritative = (
                    existing_identity_source == "post_tool_use" and was_resolved
                ) or (
                    existing_identity_source is None
                    and was_resolved
                    and prev_name is not None
                )
                spec_type_blocked = (
                    (not is_conflict)
                    and spec_type is None
                    and spec_name is None
                    and spec_name_source == "explicit_blocked"
                )
                has_spec_binding = (not is_conflict) and (
                    spec_type is not None or spec_name is not None
                )
                if spec_type_blocked:
                    # R52-C-B2(b),(e): lead-impersonating TypeName spec (or typeless
                    # lead-impersonating Name spec) fails closed with BOTH resolved=False
                    # AND agentNameSource="explicit_blocked" so Gates 2.1 & 2.2 refuse drain.
                    effective_type = TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = None
                    effective_name_source = "explicit_blocked"
                    effective_identity_source = "unresolved"
                    resolved_now = False
                elif has_spec_binding:
                    # Case T1 (R47-C-B1 / R47-C-B2): authoritative spec binding; zero
                    # provisional carryover from spawn_window / placeholder / unresolved.
                    if was_authoritative:
                        effective_type = spec_type or prev_type or TEAMMATE_FALLBACK_AGENT_TYPE
                        if spec_name is not None or spec_name_source == "explicit_blocked":
                            effective_name = spec_name
                            effective_name_source = spec_name_source
                        else:
                            effective_name = prev_name
                            effective_name_source = prev_name_source
                    else:
                        effective_type = spec_type or TEAMMATE_FALLBACK_AGENT_TYPE
                        effective_name = spec_name
                        effective_name_source = spec_name_source
                    effective_identity_source = "post_tool_use"
                    resolved_now = True
                elif was_authoritative and (
                    not is_conflict or (prev_name is not None and not prev_blocked)
                ):
                    # Case T2a: preserve an already-authoritative committed teammate.
                    effective_type = prev_type or TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = prev_name
                    effective_name_source = prev_name_source
                    effective_identity_source = existing_identity_source or "post_tool_use"
                    resolved_now = True
                else:
                    # Case T2b (R47-C-B1 Path B): unconditionally reset ALL non-authoritative
                    # entries (spawn_window, placeholder, unresolved, nameless legacy) and
                    # conflicted nameless/blocked entries regardless of is_conflict.
                    effective_type = TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = None
                    effective_name_source = None
                    effective_identity_source = "unresolved"
                    resolved_now = False
                pinned_at = (
                    float(existing["pinnedAt"])
                    if isinstance(existing, dict)
                    and isinstance(existing.get("pinnedAt"), (int, float))
                    else ts
                )
                root_entry = sessions.get(root_key) if root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                existing_proj = (
                    _sanitize_project_dir(existing.get("projectDir"))
                    if isinstance(existing, dict)
                    else None
                )
                sessions[child_key] = {
                    "role": "teammate",
                    "agentType": effective_type,
                    "agentName": effective_name,
                    "agentNameSource": effective_name_source,
                    "identitySource": effective_identity_source,
                    "rootSessionId": root_clean,
                    "rootRoleKey": root_key,
                    "leadSessionId": root_clean,
                    "projectDir": proj_key or root_proj or existing_proj,
                    "pinnedAt": pinned_at,
                    "updatedAt": ts,
                    "resolved": resolved_now,
                    "bootstrappedSessionInit": False,
                }
                recorded_ids.append(child_key)
            if recorded_ids:
                _prune_roles_state(state, ts)
                _write_json_atomic_safe(path, state, dir_fd=dir_fd)
    return recorded_ids


def record_spawn_window(
    state_root: Path,
    *,
    lead_session_id: str,
    project_dir: str | None = None,
    agent_type: str | None = None,
    window_seconds: float = DEFAULT_SPAWN_WINDOW_SECONDS,
    now: float | None = None,
) -> Path:
    """Record an active lead spawn window so newly starting subagents pin as teammates."""
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lead_key = _role_session_key(lead_session_id)
    if _is_synthetic_session_key(lead_session_id, lead_key):
        return path
    lock_path = _roles_lock_path(state_root)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    lead_clean = sanitize_session_id(lead_session_id)

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            lead_entry = state["sessions"].get(lead_key)
            if isinstance(lead_entry, dict):
                lead_entry["updatedAt"] = ts
            _prune_roles_state(state, ts)
            state["spawnWindows"].append(
                {
                    "leadSessionId": lead_clean,
                    "leadRoleKey": lead_key,
                    "projectDir": proj_key,
                    "agentType": _sanitize_teammate_agent_type(agent_type),
                    "until": ts + max(float(window_seconds), 0.0),
                }
            )
            _prune_roles_state(state, ts)
            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
    return path


def _resolve_conversation_identity(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    default_role: str = DEFAULT_ROLE,
    root_session_id: str | None = None,
    now: float | None = None,
) -> _ResolvedIdentity:
    """Resolve full conversation identity using rootConversationId + antigravity-roles.json.

    Precedence (F-08):
      1. Deterministic child check: when ``root_session_id`` is present and
         ``session_id != root_session_id``, role is deterministically ``teammate``,
         treating host-supplied ``root_session_id`` as authoritative over any
         stale/foreign stored root, re-reading ``antigravity-roles.json`` for
         upgraded persona/name from parent ``PostToolUse(invoke_subagent|swarm)``,
         refreshing ``updatedAt`` on activity, and persisting a placeholder entry
         if child hooks arrive during the ~23ms race window.
      2. Known root session (``root_session_id == session_id``): consults persisted
         role entry (never hijacked by another session's 5s spawn window), else
         falls back to ``default_role``.
      3. Legacy frame without ``rootConversationId``: preserves any existing
         persisted role entry without overwriting it; only unpinned sessions
         consult the 5s spawn window fallback.
    """
    session_key = _role_session_key(session_id)
    root_key = _role_session_key(root_session_id) if root_session_id else None
    root_clean = sanitize_session_id(root_session_id) if root_session_id else None
    if _is_synthetic_session_key(session_id, session_key):
        # Never read or persist the synthetic "session" fallback key in
        # antigravity-roles.json (R6-S2); still honor deterministic child check.
        if conversation_ids_differ(session_id, root_session_id):
            return _ResolvedIdentity(
                role="teammate",
                agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                agent_name=None,
                root_session_id=root_clean,
                root_role_key=root_key,
                bootstrapped=False,
                resolved=False,
                identity_source="unresolved",
            )
        return _ResolvedIdentity(
            role=default_role,
            root_session_id=root_clean,
            root_role_key=root_key,
            resolved=False,
            identity_source="unresolved",
        )
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    state_dir = harness_state_dir(state_root)

    # 1. Deterministic subagent: unified leaf + sanitized comparison (COLD-N10)
    if conversation_ids_differ(session_id, root_session_id):
        path = state_dir / ROLES_FILENAME
        lock_path = _roles_lock_path(state_root)
        with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
            assert dir_fd is not None
            with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
                state = _load_roles_state_locked(path, dir_fd=dir_fd)
                sessions = state["sessions"]
                existing = sessions.get(session_key)
                root_entry = sessions.get(root_key) if root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                if isinstance(existing, dict) and existing.get("role") == "teammate":
                    existing_root_key = _entry_root_role_key(existing)
                    # Host-supplied root_key is authoritative over stored rootRoleKey.
                    if existing_root_key is None or existing_root_key == root_key:
                        (
                            stored_type,
                            stored_name,
                            stored_name_source,
                            stored_blocked,
                        ) = _read_persisted_teammate_identity(existing)
                        stored_identity_source = (
                            _sanitize_persisted_identity_source(existing.get("identitySource"))
                            or "legacy_untagged"
                        )
                        is_resolved = (
                            False
                            if (stored_blocked or stored_identity_source == "spawn_window")
                            else bool(existing.get("resolved", False))
                        )
                        entry_proj = _sanitize_project_dir(existing.get("projectDir"))
                        resolved_proj = (
                            (entry_proj or root_proj)
                            if is_resolved
                            else (root_proj or entry_proj)
                        )
                        prev_updated = existing.get("updatedAt")
                        dirty = False
                        if (
                            existing.get("rootRoleKey") != root_key
                            or existing.get("rootSessionId") != root_clean
                            or existing.get("leadSessionId") != root_clean
                        ):
                            existing["rootRoleKey"] = root_key
                            existing["rootSessionId"] = root_clean
                            existing["leadSessionId"] = root_clean
                            dirty = True
                        if not is_resolved and root_proj and entry_proj != root_proj:
                            existing["projectDir"] = root_proj
                            dirty = True
                        if not isinstance(prev_updated, (int, float)) or (ts - float(prev_updated)) > 60.0:
                            existing["updatedAt"] = ts
                            dirty = True
                        if dirty:
                            _prune_roles_state(state, ts)
                            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                        return _ResolvedIdentity(
                            role="teammate",
                            agent_type=stored_type or TEAMMATE_FALLBACK_AGENT_TYPE,
                            agent_name=stored_name,
                            agent_name_source=stored_name_source,
                            root_session_id=root_clean,
                            root_role_key=root_key,
                            project_dir=resolved_proj,
                            bootstrapped=False,
                            resolved=is_resolved,
                            identity_source=stored_identity_source,
                        )

                placeholder_proj = root_proj or _sanitize_project_dir(proj_key)
                if isinstance(existing, dict) and existing.get("role") == "lead":
                    # Defense-in-depth (R42-C-S1): never overwrite or demote a pinned lead record.
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                        agent_name=None,
                        root_session_id=root_clean,
                        root_role_key=root_key,
                        project_dir=placeholder_proj,
                        bootstrapped=False,
                        resolved=False,
                        identity_source="unresolved",
                    )
                sessions[session_key] = {
                    "role": "teammate",
                    "agentType": TEAMMATE_FALLBACK_AGENT_TYPE,
                    "agentName": None,
                    "agentNameSource": None,
                    "identitySource": "placeholder",
                    "rootSessionId": root_clean,
                    "rootRoleKey": root_key,
                    "leadSessionId": root_clean,
                    "projectDir": placeholder_proj or proj_key,
                    "pinnedAt": ts,
                    "updatedAt": ts,
                    "resolved": False,
                    "bootstrappedSessionInit": False,
                }
                _prune_roles_state(state, ts)
                _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                return _ResolvedIdentity(
                    role="teammate",
                    agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                    agent_name=None,
                    root_session_id=root_clean,
                    root_role_key=root_key,
                    project_dir=placeholder_proj,
                    bootstrapped=False,
                    resolved=False,
                    identity_source="placeholder",
                )

    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return _ResolvedIdentity(
                role=default_role,
                root_session_id=root_clean,
                root_role_key=root_key,
                resolved=False,
                identity_source="unresolved",
            )
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return _ResolvedIdentity(
                role=default_role,
                root_session_id=root_clean,
                root_role_key=root_key,
                resolved=False,
                identity_source="unresolved",
            )
        _assert_safe_regular_state_file(pre_st, "roles state file", path)

        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            existing = sessions.get(session_key)
            if isinstance(existing, dict) and existing.get("role") in ("lead", "teammate"):
                role = str(existing["role"])
                stored_type = existing.get("agentType")
                raw_ident_src = _sanitize_persisted_identity_source(
                    existing.get("identitySource")
                )
                if role == "teammate":
                    (
                        agent_type,
                        agent_name,
                        agent_name_source,
                        stored_blocked,
                    ) = _read_persisted_teammate_identity(existing)
                    stored_identity_source = raw_ident_src or "legacy_untagged"
                    default_resolved = False if agent_name is None else True
                    is_resolved = (
                        False
                        if (stored_blocked or stored_identity_source == "spawn_window")
                        else bool(existing.get("resolved", default_resolved))
                    )
                else:
                    agent_type = (
                        stored_type.strip()
                        if isinstance(stored_type, str) and stored_type.strip()
                        else None
                    )
                    agent_name = None
                    agent_name_source = None
                    stored_identity_source = raw_ident_src or "lead_claim"
                    is_resolved = bool(existing.get("resolved", True))
                stored_root_clean = _entry_root_session_id(existing) or root_clean
                stored_root_key = _entry_root_role_key(existing) or root_key
                root_entry = sessions.get(stored_root_key) if stored_root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                entry_proj = _sanitize_project_dir(existing.get("projectDir"))
                resolved_proj = (
                    ((entry_proj or root_proj) if is_resolved else (root_proj or entry_proj))
                    if role == "teammate"
                    else entry_proj
                )
                bootstrapped = bool(existing.get("bootstrappedSessionInit", False))
                prev_updated = existing.get("updatedAt")
                if not isinstance(prev_updated, (int, float)) or (ts - float(prev_updated)) > 60.0:
                    existing["updatedAt"] = ts
                    _prune_roles_state(state, ts)
                    _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                return _ResolvedIdentity(
                    role=role,
                    agent_type=agent_type,
                    agent_name=agent_name,
                    agent_name_source=agent_name_source,
                    root_session_id=stored_root_clean,
                    root_role_key=stored_root_key,
                    project_dir=resolved_proj,
                    bootstrapped=bootstrapped,
                    resolved=is_resolved,
                    identity_source=stored_identity_source,
                )

            # Known root session (conversationId == rootConversationId) is NEVER
            # misclassified by another session's legacy 5s spawn window.
            if root_key is not None and root_key == session_key:
                return _ResolvedIdentity(
                    role=default_role,
                    root_session_id=root_clean,
                    root_role_key=root_key,
                    resolved=False,
                    identity_source="unresolved",
                )

            # Legacy fallback when rootConversationId is absent: only pin if no entry exists.
            if existing is None:
                matching_windows = [
                    win
                    for win in state["spawnWindows"]
                    if isinstance(win, dict)
                    and isinstance(win.get("until"), (int, float))
                    and float(win["until"]) >= ts
                    and isinstance(win.get("leadSessionId"), str)
                    and _window_lead_role_key(win) != session_key
                    and _projects_match(win.get("projectDir"), proj_key)
                ]
                if matching_windows:
                    window_types = [
                        _sanitize_teammate_agent_type(win.get("agentType"))
                        for win in matching_windows
                    ]
                    if all(t is not None for t in window_types) and len(set(window_types)) == 1:
                        inferred_type = window_types[0]
                    else:
                        inferred_type = None
                    latest = matching_windows[-1]
                    latest_lead_clean = sanitize_session_id(latest["leadSessionId"])
                    latest_lead_key = _window_lead_role_key(latest) or _role_session_key(
                        latest["leadSessionId"]
                    )
                    lead_entry = sessions.get(latest_lead_key)
                    lead_proj = (
                        _sanitize_project_dir(lead_entry.get("projectDir"))
                        if isinstance(lead_entry, dict)
                        else None
                    )
                    win_proj = _sanitize_project_dir(latest.get("projectDir"))
                    resolved_proj = lead_proj or win_proj or _sanitize_project_dir(proj_key)
                    sessions[session_key] = {
                        "role": "teammate",
                        "agentType": inferred_type,
                        "agentName": None,
                        "agentNameSource": None,
                        "identitySource": "spawn_window",
                        "rootSessionId": latest_lead_clean,
                        "rootRoleKey": latest_lead_key,
                        "leadSessionId": latest_lead_clean,
                        "projectDir": resolved_proj or proj_key,
                        "pinnedAt": ts,
                        "updatedAt": ts,
                        "resolved": False,
                        "bootstrappedSessionInit": False,
                    }
                    _prune_roles_state(state, ts)
                    _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=inferred_type,
                        agent_name=None,
                        root_session_id=latest_lead_clean,
                        root_role_key=latest_lead_key,
                        project_dir=resolved_proj,
                        bootstrapped=False,
                        resolved=False,
                        identity_source="spawn_window",
                    )

    return _ResolvedIdentity(
        role=default_role,
        root_session_id=root_clean,
        root_role_key=root_key,
        resolved=False,
        identity_source="unresolved",
    )


def resolve_conversation_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    default_role: str = DEFAULT_ROLE,
    root_session_id: str | None = None,
    now: float | None = None,
) -> tuple[str, str | None, bool]:
    """Resolve ``(role, agent_type, bootstrapped_session_init)`` for an untyped conversation."""
    ident = _resolve_conversation_identity(
        state_root,
        session_id=session_id,
        project_dir=project_dir,
        default_role=default_role,
        root_session_id=root_session_id,
        now=now,
    )
    return ident.role, ident.agent_type, ident.bootstrapped


def _lookup_pinned_role(
    state_root: Path, session_id: str
) -> tuple[str | None, str | None, bool]:
    """Read an already-persisted role without consulting or consuming spawn windows."""
    session_key = _role_session_key(session_id)
    if _is_synthetic_session_key(session_id, session_key):
        return None, None, False
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return None, None, False
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None, None, False
        _assert_safe_regular_state_file(pre_st, "roles state file", path)

        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            existing = state["sessions"].get(session_key)
            if isinstance(existing, dict) and existing.get("role") in ("lead", "teammate"):
                role = str(existing["role"])
                stored_type = existing.get("agentType")
                if role == "teammate":
                    agent_type = _sanitize_teammate_agent_type(stored_type)
                else:
                    agent_type = (
                        stored_type.strip()
                        if isinstance(stored_type, str) and stored_type.strip()
                        else None
                    )
                bootstrapped = bool(existing.get("bootstrappedSessionInit", False))
                return role, agent_type, bootstrapped
    return None, None, False


def _lookup_session_project_dir(
    state_root: Path, role_key: str | None
) -> str | None:
    """Read an already-persisted sanitized ``projectDir`` for ``role_key`` without creating state (R36-S2)."""
    if not role_key or role_key == "session":
        return None
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return None
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        _assert_safe_regular_state_file(pre_st, "roles state file", path)
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            entry = state["sessions"].get(role_key)
            if isinstance(entry, dict):
                return _sanitize_project_dir(entry.get("projectDir"))
    return None


def claim_lead_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    mark_session_init: bool = True,
    root_session_id: str | None = None,
    now: float | None = None,
) -> tuple[str, bool]:
    """Promote an unpinned root conversation to ``lead``; NEVER promotes a teammate.

    Returns ``(effective_role, should_run_late_session_init)``. When
    ``mark_session_init=False``, promotes to ``lead`` while leaving
    ``bootstrappedSessionInit`` unchanged so the caller only marks it ``True``
    after late ``SessionStart`` succeeds.
    """
    session_key = _role_session_key(session_id)
    session_clean = sanitize_session_id(session_id)
    if conversation_ids_differ(session_id, root_session_id):
        return "teammate", False
    if _is_synthetic_session_key(session_id, session_key):
        return "unknown", False

    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    proj_key = _normalize_project_key(project_dir)
    ts = time.time() if now is None else float(now)

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            existing = sessions.get(session_key)
            if isinstance(existing, dict) and existing.get("role") == "teammate":
                # Immutability invariant: a pinned teammate can NEVER become lead.
                return "teammate", False

            already_init = bool(
                isinstance(existing, dict) and existing.get("bootstrappedSessionInit", False)
            )
            existing_proj = (
                _sanitize_project_dir(existing.get("projectDir"))
                if isinstance(existing, dict)
                else None
            )
            should_run = not already_init
            sessions[session_key] = {
                "role": "lead",
                "agentType": LEAD_AGENT_TYPE,
                "identitySource": "lead_claim",
                "leadSessionId": None,
                "rootSessionId": session_clean,
                "rootRoleKey": session_key,
                "projectDir": proj_key or existing_proj,
                "pinnedAt": float(existing["pinnedAt"])
                if isinstance(existing, dict) and isinstance(existing.get("pinnedAt"), (int, float))
                else ts,
                "updatedAt": ts,
                "resolved": True,
                "bootstrappedSessionInit": already_init or mark_session_init,
            }
            _prune_roles_state(state, ts)
            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
            return "lead", should_run


def _frame_has_explicit_identity(payload: Mapping[str, Any]) -> bool:
    for key in ("parentConversationId", "agentType", "role"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def _project_dir_from_payload(payload: Mapping[str, Any]) -> str | None:
    return resolve_frame_project_dir(payload)


def _is_bootstrap_prompt_trigger(payload: Mapping[str, Any]) -> bool:
    inv_num = payload.get("invocationNum")
    if inv_num is not None and (isinstance(inv_num, bool) or inv_num != 0):
        return False
    text = payload.get("lastUserInput")
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(_BOOTSTRAP_PROMPT_RE.match(text.strip()))


def _normalize_compare_path(path: Path) -> str:
    return os.path.normpath(str(path).replace("\\", "/")).replace("\\", "/")


def _bootstrap_allowed_plugin_roots(
    payload: Mapping[str, Any],
    *,
    plugin_root: Path | None = None,
    project_dir: str | None = None,
    config_dir: Path | None = None,
) -> list[Path]:
    """Return the trusted PACT plugin roots eligible for Read-based bootstrap claim."""
    roots: list[Path] = []

    def _add(candidate: Path | str | None, *, expand: bool = True) -> None:
        if candidate is None:
            return
        text = str(candidate)
        if not text.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            return
        if expand:
            try:
                path = _expand_path_strict(text.replace("\\", "/"), label="plugin_root")
            except ValueError:
                return
        else:
            path = Path(text)
        path_text = str(path)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in path_text) or not path.is_absolute():
            return
        if path not in roots:
            roots.append(path)

    if plugin_root is not None:
        _add(plugin_root)
    else:
        raw_pact_pr = os.environ.get("PACT_PLUGIN_ROOT")
        if isinstance(raw_pact_pr, str) and raw_pact_pr.strip():
            # Validate raw PACT_PLUGIN_ROOT without .strip() so leading-space values
            # like " /tmp/x" stay relative and are rejected (R61-S1 / NIT-R62-01 Q25).
            if not any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_pact_pr):
                try:
                    raw_pr_path = _expand_path_strict(
                        raw_pact_pr.replace("\\", "/"), label="plugin_root"
                    )
                    if raw_pr_path.is_absolute():
                        _add(plugin_dir(raw_pr_path), expand=False)
                except (OSError, ValueError, RuntimeError):
                    pass
        else:
            try:
                resolved = resolve_plugin_root()
            except (OSError, ValueError, RuntimeError, PactHarnessError):
                resolved = None
            _add(resolved, expand=False)

    _add(config_dir)
    _add(os.environ.get("PLUGIN_ROOT"))
    _add(os.environ.get("ANTIGRAVITY_PLUGIN_ROOT"))
    try:
        home_path = resolve_safe_home()
        _add(home_path / ".gemini" / "config" / "plugins" / "pact", expand=False)
    except (OSError, ValueError, RuntimeError):
        pass
    ag_cfg_dir = os.environ.get("ANTIGRAVITY_CONFIG_DIR")
    if (
        isinstance(ag_cfg_dir, str)
        and ag_cfg_dir.strip()
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in ag_cfg_dir)
    ):
        try:
            expanded_cfg = _expand_path_strict(
                ag_cfg_dir.replace("\\", "/"), label="ANTIGRAVITY_CONFIG_DIR"
            )
        except ValueError:
            expanded_cfg = None
        if expanded_cfg is not None and expanded_cfg.is_absolute():
            _add(expanded_cfg / "plugins" / "pact", expand=False)

    for base in (payload.get("cwd"), project_dir):
        if (
            isinstance(base, str)
            and base.strip()
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in base)
        ):
            base_norm_sep = base.replace("\\", "/")
            if ".." in base_norm_sep.split("/"):
                continue
            try:
                expanded_base = _expand_path_strict(
                    base_norm_sep, label="project_dir"
                )
            except ValueError:
                continue
            if not expanded_base.is_absolute() or ".." in expanded_base.parts:
                continue
            ws_agents = expanded_base / ".agents"
            ws_plugins = ws_agents / "plugins"
            ws_pact = ws_plugins / "pact"
            try:
                if any(p.is_symlink() for p in (ws_agents, ws_plugins, ws_pact)):
                    continue
            except (OSError, ValueError, RuntimeError):
                continue
            _add(ws_pact, expand=False)
    return roots


def _os_prefix_normalized(path: Path) -> str:
    """Normalize a path while resolving only OS-standard root symlinks (/tmp, /var, /etc, /var/run)."""
    norm = Path(_normalize_compare_path(path))
    if not norm.is_absolute():
        return _normalize_compare_path(norm)
    start, rel = _resolve_os_root_prefix(norm)
    return _normalize_compare_path(start.joinpath(*rel) if rel else start)


def _is_bootstrap_read_trigger(
    payload: Mapping[str, Any],
    *,
    plugin_root: Path | None = None,
    project_dir: str | None = None,
    config_dir: Path | None = None,
) -> bool:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, Mapping):
        return False
    native_name = tool_call.get("name")
    if not isinstance(native_name, str):
        return False
    raw_args = tool_call.get("args")
    if not isinstance(raw_args, Mapping):
        return False
    if native_name == "lookup_skill":
        for key in ("skill_name", "name", "skill"):
            val = raw_args.get(key)
            if isinstance(val, str) and val.strip().lower() in _BOOTSTRAP_SKILL_NAMES:
                return True
        return False
    if native_name == "lookup_skills":
        names = raw_args.get("skill_names")
        if isinstance(names, str) and names.strip().lower() in _BOOTSTRAP_SKILL_NAMES:
            return True
        if isinstance(names, list):
            for entry in names:
                if isinstance(entry, str) and entry.strip().lower() in _BOOTSTRAP_SKILL_NAMES:
                    return True
        return False
    if native_name not in ("read_file", "view_file"):
        return False
    normalized_args = normalize_tool_arguments(native_name, raw_args, "Read")
    file_path = normalized_args.get("file_path")
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in file_path):
        return False
    cleaned = file_path.replace("\\", "/")
    cleaned_parts = cleaned.split("/")
    if cleaned_parts[-1] in ("", ".") or ".." in cleaned_parts:
        return False
    try:
        raw_path = _expand_path_strict(cleaned, label="file_path")
    except ValueError:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(raw_path)) or ".." in raw_path.parts:
        return False
    if not raw_path.is_absolute():
        base_dir = payload.get("cwd")
        if not isinstance(base_dir, str) or not base_dir.strip():
            base_dir = project_dir
        if not isinstance(base_dir, str) or not base_dir.strip():
            return False
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in base_dir):
            return False
        base_cleaned = base_dir.replace("\\", "/")
        if ".." in base_cleaned.split("/"):
            return False
        try:
            expanded_base = _expand_path_strict(base_cleaned, label="cwd")
        except ValueError:
            return False
        if not expanded_base.is_absolute() or ".." in expanded_base.parts:
            return False
        raw_path = expanded_base / raw_path
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(raw_path)) or ".." in raw_path.parts:
            return False

    norm_path = Path(_normalize_compare_path(raw_path))
    if len(norm_path.parts) < 4 or norm_path.parts[-3:] != (
        "skills",
        "pact-bootstrap",
        "SKILL.md",
    ):
        return False

    candidate_root = norm_path.parents[2]
    # R63-C-S1: Refuse symlinks on SKILL.md, pact-bootstrap, skills, candidate_root,
    # and (for workspace-local .agents/plugins/pact roots) .agents/plugins and .agents
    # without rejecting benign OS-level prefix symlinks (e.g. /var -> /private/var).
    symlink_check_paths: list[Path] = [
        norm_path,
        norm_path.parent,
        norm_path.parents[1],
        candidate_root,
    ]
    if len(candidate_root.parts) >= 4 and candidate_root.parts[-3:] == (
        ".agents",
        "plugins",
        "pact",
    ):
        symlink_check_paths.append(candidate_root.parent)
        symlink_check_paths.append(candidate_root.parents[1])
    try:
        if any(p.is_symlink() for p in symlink_check_paths):
            return False
        candidate_norm = _normalize_compare_path(candidate_root)
        candidate_os_norm = _os_prefix_normalized(candidate_root)
    except (OSError, ValueError, RuntimeError):
        return False

    for allowed_root in _bootstrap_allowed_plugin_roots(
        payload,
        plugin_root=plugin_root,
        project_dir=project_dir,
        config_dir=config_dir,
    ):
        try:
            if candidate_norm == _normalize_compare_path(allowed_root):
                return True
            if candidate_os_norm == _os_prefix_normalized(allowed_root):
                return True
        except (OSError, ValueError, RuntimeError):
            continue
        try:
            allowed_resolved = _normalize_compare_path(allowed_root.resolve())
        except (OSError, ValueError, RuntimeError):
            allowed_resolved = None
        if allowed_resolved and candidate_os_norm == allowed_resolved:
            return True
    return False


def _with_resolved_role(
    payload: Mapping[str, Any],
    role: str,
    agent_type: str | None = None,
    *,
    agent_name: str | None = None,
    team_name: str | None = None,
) -> dict[str, Any]:
    updated = dict(payload)
    updated["role"] = role
    if role == "teammate":
        safe_type = _sanitize_teammate_agent_type(agent_type)
        if safe_type:
            updated["agentType"] = safe_type
        elif is_lead_impersonating_value(updated.get("agentType")):
            updated.pop("agentType", None)
        safe_name = _sanitize_teammate_agent_name(agent_name)
        if safe_name:
            updated["agentName"] = safe_name
        else:
            updated.pop("agentName", None)
    elif role != "lead":
        if is_lead_impersonating_value(updated.get("agentType")):
            updated.pop("agentType", None)
        if is_lead_impersonating_value(updated.get("agentName")):
            updated.pop("agentName", None)
        safe_type = _sanitize_teammate_agent_type(agent_type)
        if safe_type:
            updated["agentType"] = safe_type
    elif agent_type:
        updated["agentType"] = agent_type
    if (
        team_name
        and not (isinstance(updated.get("teamName"), str) and updated["teamName"].strip())
        and not (isinstance(updated.get("team_name"), str) and updated["team_name"].strip())
    ):
        updated["teamName"] = team_name
    return updated


def _synthesize_session_start_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    synthesized: dict[str, Any] = {
        "hookEventName": "SessionStart",
        "source": "startup",
        "role": "lead",
    }
    for key in ("conversationId", "cwd", "workspacePaths", "transcriptPath", "teamName", "team_name"):
        if key in payload:
            synthesized[key] = payload[key]
    return synthesized


# ─── Team & specialist mirroring (BLK-10, BLK-13, MIN-03) ────────────────────


def _normalize_team_name(raw_name: str) -> str:
    """Validate path safety and normalize a team name for bridge/vendored parity.

    Refuses unsafe path components (``/``, ``..``, control chars, etc.) with
    ``ValueError``. Preserves already-valid ``board_legacy.py`` SAFE_COMPONENT
    slugs (``^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$``, <= 64 chars) AND vendored
    ``generate_team_name()`` outputs (``^session-[a-f0-9-]{1,56}$``, e.g.
    ``session--e-`` for non-UUID session IDs) verbatim so bridge mirroring never
    diverges from vendored hooks (R22-C-B1 / R24-C-S2). Real UUID team names
    (``session-xxxxxxxx``) satisfy both vendored ``generate_team_name()`` and
    ``board_legacy.SAFE_COMPONENT``. Non-conforming safe identifiers (e.g.
    ``Session_ABC_123`` -> ``session-abc-123``) normalize to ``_BOARD_SLUG_RE``
    (COLD-N8).
    """
    if (
        not isinstance(raw_name, str)
        or not raw_name
        or not _SAFE_PATH_COMPONENT_RE.fullmatch(raw_name)
    ):
        raise ValueError(f"unsafe team name: {raw_name!r}")
    if len(raw_name) <= 64 and (
        _BOARD_SLUG_RE.fullmatch(raw_name)
        or _VENDORED_SESSION_TEAM_RE.fullmatch(raw_name)
    ):
        return raw_name
    slug = re.sub(r"[^a-z0-9-]+", "-", raw_name.lower()).strip("-")[:64].rstrip("-")
    if slug and _BOARD_SLUG_RE.fullmatch(slug):
        return slug
    digest = hashlib.sha256(raw_name.encode("utf-8")).hexdigest()[:8]
    return f"session-{digest}"


def _normalize_member_name(raw_name: str, *, fallback_prefix: str = "agent") -> str:
    """Normalize a specialist name to a strict ``board_legacy.py`` SAFE_COMPONENT slug (R14-B1).

    NFKC-normalizes, strips, lowercases, replaces runs of non-``[a-z0-9-]`` with
    ``-``, collapses repeated hyphens, and trims leading/trailing hyphens. Empty
    results or slugs >64 chars fall back to a deterministic SHA-256 suffixed slug
    guaranteed to satisfy ``^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$`` and ``<= 64`` chars.
    """
    normalized = unicodedata.normalize("NFKC", str(raw_name or "")).strip()
    slug = re.sub(r"[^a-z0-9-]+", "-", normalized.lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug:
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
        return f"{fallback_prefix}-{digest}"
    if len(slug) > 64:
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
        prefix = slug[:55].rstrip("-") or fallback_prefix
        return f"{prefix}-{digest}"
    if _BOARD_SLUG_RE.fullmatch(slug):
        return slug
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    return f"{fallback_prefix}-{digest}"


def team_name_for_session(session_id: str) -> str:
    """Derive the session team name matching vendored ``generate_team_name`` (R22-C-B1 / R24-C-S2).

    Matches ``pact_context.py::generate_team_name()`` character-for-character
    for all non-empty ``[a-f0-9-]`` prefixes (including non-UUID trailing-hyphen
    names such as ``my-test-1`` -> ``session--e-``); real UUIDs (``session-xxxxxxxx``)
    satisfy both vendored hooks and ``board_legacy.SAFE_COMPONENT``.
    """
    cleaned = str(session_id or "")
    suffix = re.sub(r"[^a-f0-9-]", "", cleaned[:8])
    return f"session-{suffix}" if suffix else "session-00000000"


def _project_slug(project_dir: str | None) -> str:
    if not project_dir:
        return ""
    try:
        name = Path(project_dir).resolve().name
    except (OSError, RuntimeError, ValueError):
        name = Path(project_dir).name
    return _UNSAFE_SLUG_CHARS_RE.sub("_", name) if name else ""


def _path_chain_has_symlink(root: Path, *parts: str) -> bool:
    """Return True if any intermediate component below ``root`` is a symlink."""
    current = Path(root)
    for part in parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def resolve_session_team_name(
    state_root: Path,
    session_id: str,
    project_dir: str | None = None,
    *,
    fallback_project_dir: str | None = None,
) -> str:
    """Return the session's persisted ``team_name`` when available, else derive it.

    Verifies every intermediate path component under ``<state_root>/pact-sessions``
    is not a symlink before reading ``pact-session-context.json``. Checks
    ``fallback_project_dir`` (R36-S2) when ``project_dir`` has no session context.
    """
    safe_sid = _UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id or ""))
    if safe_sid:
        root = Path(state_root)
        seen_slugs: set[str] = set()
        for candidate_dir in (project_dir, _sanitize_project_dir(fallback_project_dir)):
            slug = _project_slug(candidate_dir)
            if not slug or slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            if _path_chain_has_symlink(
                root, "pact-sessions", slug, safe_sid, "pact-session-context.json"
            ):
                continue
            ctx_path = (
                root
                / "pact-sessions"
                / slug
                / safe_sid
                / "pact-session-context.json"
            )
            try:
                data = _read_json_safe(ctx_path)
            except UnsafeStatePathError:
                data = None
            if isinstance(data, dict):
                persisted = data.get("team_name")
                if (
                    isinstance(persisted, str)
                    and persisted
                    and _SAFE_PATH_COMPONENT_RE.fullmatch(persisted)
                ):
                    return _normalize_team_name(persisted)
    return team_name_for_session(session_id)


def _strip_pact_namespace(value: str) -> str:
    return value[5:] if len(value) >= 5 and value[:5].lower() == "pact:" else value


def _is_kimi_legacy_owned(state_root: Path) -> bool:
    """True when the Kimi Code MCP board owns legacy PACT_HOME/teams & tasks."""
    root = Path(state_root)
    if root.is_symlink():
        return False
    kimi_dir = root / "kimi-code"
    if kimi_dir.is_symlink():
        return False
    marker = kimi_dir / "legacy-project.json"
    if marker.is_symlink():
        return False
    return marker.exists()


def _is_team_board_owned(state_root: Path, normalized_team: str) -> bool:
    """Per-team ownership check for Antigravity bridge writes (R5-B3(a)).

    Must be called while holding ``_acquire_legacy_projection_lock(state_root)``.
    1. If ``<state_root>/kimi-code/legacy-project.json`` exists -> True (preserve
       Kimi Code full yield untouched).
    2. Inspect ``<state_root>/teams/<normalized_team>/config.json`` via
       ``O_NOFOLLOW`` / ``dir_fd``:
       - Missing team dir or missing ``config.json`` -> False (new session team
         not yet owned by MCP Board; allow bridge mirroring for ``/pact-bootstrap``).
       - Regular JSON dict carrying ``mirroredBy == "antigravity-bridge"`` -> False
         (still owned by the bridge).
       - Symlink or non-regular file (e.g. FIFO) -> raises ``UnsafeStatePathError``.
       - Corrupt/unreadable non-empty file -> returns False so ``_ensure_team_locked``
         raises ``AntigravityBridgeError`` without clobbering it.
       - Valid JSON dict WITHOUT ``mirroredBy == "antigravity-bridge"`` -> True
         (owned by MCP Board ``pact_team_create`` or Claude Code; YIELD).
    """
    root = Path(state_root)
    if _is_kimi_legacy_owned(root):
        return True

    team_dir = root / "teams" / normalized_team
    config_path = team_dir / "config.json"
    with _safe_dir_fd(
        team_dir,
        anchor=root,
        create=False,
        allow_legacy_read_exec_roots=frozenset({"teams"}),
    ) as team_fd:
        if team_fd is None:
            return False
        try:
            st = os.stat(config_path.name, dir_fd=team_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        _assert_safe_regular_state_file(st, "team config", config_path)
        if st.st_size == 0:
            return False
        try:
            raw_bytes = _open_read_regular_safe(
                config_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=team_fd
            )
            doc = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except UnsafeStatePathError:
            raise
        except (OSError, ValueError, RecursionError):
            # Preserve fail-closed behavior in _ensure_team_locked (raises
            # AntigravityBridgeError without clobbering corrupt/oversized files).
            return False
        if not isinstance(doc, dict):
            return False
        return doc.get("mirroredBy") != MIRRORED_BY_TAG


def _is_same_session_antigravity_board_team(
    state_root: Path,
    normalized_team: str,
    *,
    session_id: str,
    cwd: str,
) -> Path | None:
    """Verify ``teams/<normalized_team>`` belongs to this project & session's Antigravity MCP board (R13-S3 / R14-B2 / R14-N1).

    Must be called while holding ``_acquire_legacy_projection_lock(state_root)``.
    Returns the verified canonical project ``Path`` on success, or ``None`` (fail
    closed) on Kimi/Claude-owned teams, missing/malformed ``antigravity/legacy-project.json``
    (including missing or mismatched mandatory ``legacy_root``), permissive directory/file
    modes (>0700 / >0600), foreign UID, symlinks, non-existent/non-directory/cross-project
    ``cwd``, or mismatched ``leadSessionId``.
    """
    session_id_str = str(session_id or "").strip()
    if not session_id_str or _is_synthetic_session_key(
        session_id_str, _role_session_key(session_id_str)
    ):
        return None

    root = Path(state_root)
    euid = os.geteuid() if hasattr(os, "geteuid") else None

    # 1. Validate <state_root>/antigravity (0700, non-symlink, same UID) and
    #    legacy-project.json (0600, regular non-symlink, same UID, project match).
    ag_dir = root / "antigravity"
    marker_path = ag_dir / "legacy-project.json"
    try:
        with _safe_dir_fd(ag_dir, anchor=root, create=False) as ag_fd:
            if ag_fd is None:
                return None
            ag_st = os.fstat(ag_fd)
            if not stat.S_ISDIR(ag_st.st_mode) or stat.S_IMODE(ag_st.st_mode) & 0o7077:
                return None
            if euid is not None and ag_st.st_uid != euid:
                return None
            try:
                m_st = os.stat(marker_path.name, dir_fd=ag_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if (
                stat.S_ISLNK(m_st.st_mode)
                or not stat.S_ISREG(m_st.st_mode)
                or stat.S_IMODE(m_st.st_mode) & 0o7077
            ):
                return None
            if euid is not None and m_st.st_uid != euid:
                return None
            marker_bytes = _open_read_regular_safe(
                marker_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=ag_fd
            )
            marker = json.loads(marker_bytes.decode("utf-8"))
    except (OSError, ValueError, RecursionError, UnsafeStatePathError):
        return None

    if not isinstance(marker, dict):
        return None
    marker_v = marker.get("v")
    if isinstance(marker_v, bool) or marker_v != 1:
        return None
    project_id = marker.get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        return None
    if marker.get("namespace") not in (None, "antigravity"):
        return None
    canonical_raw = marker.get("canonical_path")
    if (
        not isinstance(canonical_raw, str)
        or not canonical_raw.strip()
        or not Path(canonical_raw).is_absolute()
    ):
        return None
    legacy_root_raw = marker.get("legacy_root")
    if (
        not isinstance(legacy_root_raw, str)
        or not legacy_root_raw.strip()
        or not Path(legacy_root_raw).is_absolute()
    ):
        return None
    try:
        if Path(legacy_root_raw).resolve(strict=True) != root.resolve(strict=True):
            return None
        canonical_project = Path(canonical_raw).resolve(strict=True)
        resolved_cwd = Path(_normalize_team_cwd(cwd)).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    if not canonical_project.is_dir() or not resolved_cwd.is_dir():
        return None
    if not resolved_cwd.is_relative_to(canonical_project):
        return None

    # 2. Validate <state_root>/teams/<normalized_team> (0700, non-symlink, same UID)
    #    and config.json (0600, regular non-symlink, same UID, same team & leadSessionId).
    team_dir = root / "teams" / normalized_team
    config_path = team_dir / "config.json"
    try:
        with _safe_dir_fd(team_dir, anchor=root, create=False) as team_fd:
            if team_fd is None:
                return None
            t_st = os.fstat(team_fd)
            if not stat.S_ISDIR(t_st.st_mode) or stat.S_IMODE(t_st.st_mode) & 0o7077:
                return None
            if euid is not None and t_st.st_uid != euid:
                return None
            try:
                c_st = os.stat(config_path.name, dir_fd=team_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if (
                stat.S_ISLNK(c_st.st_mode)
                or not stat.S_ISREG(c_st.st_mode)
                or stat.S_IMODE(c_st.st_mode) & 0o7077
            ):
                return None
            if euid is not None and c_st.st_uid != euid:
                return None
            cfg_bytes = _open_read_regular_safe(
                config_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=team_fd
            )
            doc = json.loads(cfg_bytes.decode("utf-8"))
    except (OSError, ValueError, RecursionError, UnsafeStatePathError):
        return None

    if not isinstance(doc, dict):
        return None
    if doc.get("mirroredBy") == MIRRORED_BY_TAG:
        return None
    if doc.get("name") != normalized_team:
        return None
    if doc.get("leadSessionId") != session_id_str:
        return None
    return canonical_project if isinstance(doc.get("members"), list) else None


@contextlib.contextmanager
def _acquire_legacy_projection_lock(state_root: Path) -> Iterator[None]:
    """Acquire ``<state_root>/pact-harness/.legacy-projection.lock`` shared with ``mcp/board_legacy.py``."""
    root = Path(state_root)
    state_dir = harness_state_dir(root)
    lock_path = state_dir / LEGACY_PROJECTION_LOCK_FILENAME
    with _safe_dir_fd(state_dir, anchor=root, create=True) as state_fd:
        assert state_fd is not None
        with _exclusive_file_lock(lock_path, dir_fd=state_fd):
            yield


def _normalize_team_cwd(cwd: str | None) -> str:
    """Resolve empty or relative team member ``cwd`` to an absolute path without stripping spaces (R6-B2 / R60-C-S1)."""
    raw = cwd if isinstance(cwd, str) else ""
    if not raw.strip():
        try:
            return str(Path.cwd().resolve())
        except (OSError, RuntimeError):
            return "."
    try:
        return str(_expand_path_strict(raw, label="cwd").resolve())
    except (OSError, ValueError, RuntimeError):
        try:
            return os.path.abspath(raw)
        except OSError:
            return raw


def _ensure_team_locked(
    team_dir: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
    dir_fd: int | None = None,
) -> dict[str, Any] | None:
    """Create or read ``config.json`` under an already-held team lock.

    Refuses to overwrite an existing non-empty ``config.json`` on read/parse error
    so transient failures or manual edits cannot wipe an active roster.
    Returns ``None`` when an existing ``config.json`` belongs to a different
    ``leadSessionId`` or team name so colliding 8-hex session prefixes never
    corrupt another session's mirror (R22-C-B1).
    Omits ephemeral hook ``leadProcess`` (F-20) and tags ``mirroredBy`` (§4.6).
    """
    config_path = team_dir / "config.json"
    existing_size: int | None = None
    try:
        st = (
            os.stat(config_path.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(str(config_path))
        )
    except FileNotFoundError:
        st = None
    if st is not None:
        if stat.S_ISLNK(st.st_mode):
            raise UnsafeStatePathError(f"refusing symlinked team config: {config_path}")
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular team config: {config_path}")
        existing_size = st.st_size

    existing = _read_json_safe(config_path, dir_fd=dir_fd)
    if existing is not None and isinstance(existing.get("members"), list):
        expected_sid = str(session_id or "").strip()
        existing_sid = (
            existing.get("leadSessionId").strip()
            if isinstance(existing.get("leadSessionId"), str)
            else ""
        )
        if (
            not expected_sid
            or not existing_sid
            or existing.get("name") != team_name
            or existing_sid != expected_sid
        ):
            return None
        return existing
    if existing_size is not None and existing_size > 0:
        raise AntigravityBridgeError(
            f"refusing to overwrite unreadable existing team config: {config_path}"
        )

    clean_session_id = str(session_id or "").strip()
    now_ms = int(time.time() * 1000)
    config: dict[str, Any] = {
        "name": team_name,
        "createdAt": now_ms,
        "leadAgentId": f"team-lead@{team_name}",
        "leadSessionId": clean_session_id,
        "mirroredBy": MIRRORED_BY_TAG,
        "members": [
            {
                "agentId": f"team-lead@{team_name}",
                "name": "team-lead",
                "agentType": "team-lead",
                "joinedAt": now_ms,
                "tmuxPaneId": "leader",
                "cwd": _normalize_team_cwd(cwd),
                "subscriptions": [],
                "backendType": "in-process",
                "leadSessionId": clean_session_id,
            }
        ],
    }
    _write_json_atomic_safe(config_path, config, dir_fd=dir_fd)
    return config


def ensure_team(
    state_root: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
) -> dict[str, Any] | None:
    """Create the Claude-shaped session team mirror if absent (locked & idempotent).

    Acquires ``<state_root>/pact-harness/.legacy-projection.lock`` (shared with
    ``mcp/board_legacy.py``) and yields ownership without writing when
    ``<state_root>/kimi-code/legacy-project.json`` exists, when
    ``teams/<team_name>/config.json`` already exists without
    ``mirroredBy == "antigravity-bridge"`` (R5-B3(a) / §4.6), or when an
    existing bridge-mirrored config belongs to a different ``leadSessionId``
    (R22-C-B1).
    """
    if not team_name:
        return None
    normalized_team = _normalize_team_name(team_name)
    root = Path(state_root)
    with _acquire_legacy_projection_lock(root):
        if _is_team_board_owned(root, normalized_team):
            return None
        team_dir = root / "teams" / normalized_team
        inboxes_dir = team_dir / "inboxes"
        with _safe_dir_fd(team_dir, anchor=root, create=True) as team_fd:
            assert team_fd is not None
            lock_path = team_dir / ".config.lock"
            with _exclusive_file_lock(lock_path, dir_fd=team_fd):
                with _safe_dir_fd(
                    inboxes_dir,
                    anchor=root,
                    create=False,
                    allow_legacy_read_exec_roots=frozenset({"teams"}),
                ):
                    pass
                config = _ensure_team_locked(
                    team_dir,
                    team_name=normalized_team,
                    session_id=session_id,
                    cwd=cwd,
                    dir_fd=team_fd,
                )
                if config is None:
                    return None
                with _safe_dir_fd(inboxes_dir, anchor=root, create=True):
                    pass
                return config


def record_team_member(
    state_root: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
    name: str,
    agent_type: str,
) -> dict[str, Any] | None:
    """Mirror one spawned specialist into ``config.json`` and ``inboxes/<name>.json``.

    Acquires ``<state_root>/pact-harness/.legacy-projection.lock`` (shared with
    ``mcp/board_legacy.py``) and holds an exclusive team lock across
    read-modify-write so concurrent ``PostToolUse`` subprocesses never drop
    sibling members from ``config.json``. Normalizes ``name`` to a strict
    board-safe slug (``R14-B1``) and refuses to overwrite or duplicate the team
    lead. On same-session, same-project Antigravity MCP board-owned teams
    (``R13-S3`` / ``R14-B2``), appends per-member ``"mirroredBy": "antigravity-bridge"``
    entries using the verified canonical project ``cwd`` and ensures
    ``inboxes/<name>.json`` while leaving top-level ``config.json`` board-owned.
    Yields without writing on Kimi Code, Claude Code, cross-session, or
    cross-project board-owned teams.
    """
    raw_name = str(name or "").strip()
    if not team_name or not raw_name:
        return None
    normalized_team = _normalize_team_name(team_name)
    member_name = _normalize_member_name(raw_name)
    if (
        member_name == "team-lead"
        or is_lead_impersonating_value(raw_name)
        or is_lead_impersonating_value(member_name)
    ):
        return None
    raw_agent_type = str(agent_type or "").strip()
    clean_agent_type = (
        _strip_pact_namespace(raw_agent_type).strip() if raw_agent_type else ""
    )
    if is_lead_impersonating_value(raw_agent_type) or is_lead_impersonating_value(
        clean_agent_type
    ):
        clean_agent_type = TEAMMATE_FALLBACK_AGENT_TYPE
    effective_agent_type = clean_agent_type or (
        TEAMMATE_FALLBACK_AGENT_TYPE
        if is_lead_impersonating_value(member_name)
        else member_name
    )

    root = Path(state_root)
    with _acquire_legacy_projection_lock(root):
        board_owned = _is_team_board_owned(root, normalized_team)
        board_canonical_project: Path | None = None
        if board_owned:
            if _is_kimi_legacy_owned(root):
                return None
            board_canonical_project = _is_same_session_antigravity_board_team(
                root, normalized_team, session_id=session_id, cwd=cwd
            )
            if board_canonical_project is None:
                return None
        team_dir = root / "teams" / normalized_team
        inboxes_dir = team_dir / "inboxes"
        config_path = team_dir / "config.json"
        lock_path = team_dir / ".config.lock"

        with _safe_dir_fd(team_dir, anchor=root, create=not board_owned) as team_fd:
            if team_fd is None:
                return None
            with _exclusive_file_lock(lock_path, dir_fd=team_fd):
                if board_owned:
                    config = _read_json_safe(config_path, dir_fd=team_fd)
                    if (
                        not isinstance(config, dict)
                        or config.get("name") != normalized_team
                        or config.get("leadSessionId") != str(session_id or "").strip()
                        or not isinstance(config.get("members"), list)
                    ):
                        return None
                else:
                    # Pre-validate any already-existing inboxes/ dir before creating
                    # a brand-new config.json so tampered inboxes/ never leaves partial state.
                    with _safe_dir_fd(
                        inboxes_dir,
                        anchor=root,
                        create=False,
                        allow_legacy_read_exec_roots=frozenset({"teams"}),
                    ):
                        pass
                    config = _ensure_team_locked(
                        team_dir,
                        team_name=normalized_team,
                        session_id=session_id,
                        cwd=cwd,
                        dir_fd=team_fd,
                    )
                    if config is None:
                        return None
                lead_agent_id = config.get("leadAgentId")
                lead_prefix = (
                    lead_agent_id.split("@", 1)[0].strip().lower()
                    if isinstance(lead_agent_id, str) and "@" in lead_agent_id
                    else ""
                )
                if lead_prefix and member_name == lead_prefix:
                    return None
                members = config.get("members")
                if not isinstance(members, list):
                    members = []
                    config["members"] = members
                known = any(
                    isinstance(member, dict) and member.get("name") == member_name
                    for member in members
                )
                if not known:
                    member_cwd = (
                        str(board_canonical_project)
                        if board_owned and board_canonical_project is not None
                        else _normalize_team_cwd(cwd)
                    )
                    member_entry: dict[str, Any] = {
                        "agentId": f"{member_name}@{normalized_team}",
                        "name": member_name,
                        "agentType": effective_agent_type,
                        "joinedAt": int(time.time() * 1000),
                        "cwd": member_cwd,
                        "subscriptions": [],
                        "backendType": "in-process",
                    }
                    if board_owned:
                        member_entry["mirroredBy"] = MIRRORED_BY_TAG
                    members.append(member_entry)
                    stopped = config.get("stopped")
                    if isinstance(stopped, list):
                        remaining = [
                            entry
                            for entry in stopped
                            if not (
                                isinstance(entry, dict)
                                and entry.get("name") == member_name
                            )
                        ]
                        if remaining:
                            config["stopped"] = remaining
                        else:
                            config.pop("stopped", None)

                # Validate/open inboxes/ and any pre-existing inbox file BEFORE writing
                # config.json so tampered inboxes/ or inbox files never leave partial mutation (R29-B1).
                with _safe_dir_fd(
                    inboxes_dir,
                    anchor=root,
                    create=True,
                    allow_tighten_preexisting=not board_owned,
                ) as inboxes_fd:
                    assert inboxes_fd is not None
                    inbox_path = inboxes_dir / f"{member_name}.json"
                    try:
                        inbox_st = os.stat(
                            inbox_path.name, dir_fd=inboxes_fd, follow_symlinks=False
                        )
                    except FileNotFoundError:
                        inbox_st = None
                    if inbox_st is not None:
                        _assert_safe_regular_state_file(
                            inbox_st, "inbox file", inbox_path, strict_mode=True
                        )
                    if not known:
                        _write_json_atomic_safe(config_path, config, dir_fd=team_fd)
                    if inbox_st is None:
                        _write_json_atomic_safe(
                            inbox_path,
                            {"name": member_name, "team": normalized_team, "messages": []},
                            dir_fd=inboxes_fd,
                        )
                return config


def _team_name_for_event(state_root: Path, event: EventV1) -> str:
    """Honor explicit ``event.team.name`` when safe, else resolve session team name."""
    if (
        event.team is not None
        and isinstance(event.team.name, str)
        and event.team.name
        and _SAFE_PATH_COMPONENT_RE.fullmatch(event.team.name)
    ):
        return _normalize_team_name(event.team.name)
    project_dir = event.session.project_dir or event.session.cwd
    return resolve_session_team_name(state_root, event.session.id, project_dir)


def _mirror_session_team(
    state_root: Path,
    event: EventV1,
    *,
    stderr: TextIO | None = None,
) -> None:
    if event.actor.role != "lead":
        return
    project_dir = event.session.project_dir or event.session.cwd
    team_name = _team_name_for_event(state_root, event)
    try:
        ensure_team(
            state_root,
            team_name=team_name,
            session_id=event.session.id,
            cwd=project_dir,
        )
    except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
        _stderr_log(stderr, f"pact-antigravity: team mirror skipped: {exc}")


def _mirror_spawned_member(
    state_root: Path,
    event: EventV1,
    *,
    stderr: TextIO | None = None,
) -> None:
    if (
        event.kind != "tool.post"
        or event.actor.role != "lead"
        or event.tool is None
        or event.tool.canonical != "Agent"
    ):
        return
    tool_input = event.tool.input
    raw_type = tool_input.get("subagent_type")
    subagent_type = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else ""
    raw_name = tool_input.get("name")
    member_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else ""
    if member_name and is_lead_impersonating_value(member_name):
        return
    type_was_lead = bool(subagent_type and is_lead_impersonating_value(subagent_type))
    if type_was_lead:
        subagent_type = TEAMMATE_FALLBACK_AGENT_TYPE
        if not member_name:
            return

    stripped_type = _strip_pact_namespace(subagent_type).strip() if subagent_type else ""
    stripped_type_lower = stripped_type.lower()
    # Do not mirror anonymous/cold-reviewer general-purpose subagents into the PACT roster.
    if stripped_type_lower == "general-purpose" or (
        not stripped_type_lower and member_name.lower() == "general-purpose"
    ):
        return

    if not member_name:
        member_name = (
            _SECRETARY_MEMBER_NAME
            if stripped_type_lower == _SECRETARY_AGENT_TYPE
            else stripped_type
        )
    if not member_name:
        return

    project_dir = event.session.project_dir or event.session.cwd
    team_name = _team_name_for_event(state_root, event)
    try:
        record_team_member(
            state_root,
            team_name=team_name,
            session_id=event.session.id,
            cwd=project_dir,
            name=member_name,
            agent_type=subagent_type or member_name,
        )
    except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
        _stderr_log(stderr, f"pact-antigravity: specialist mirror skipped: {exc}")


def _enqueue_pending_safe(
    state_root: Path,
    session_id: str,
    steps: Sequence[Mapping[str, Any]],
    *,
    stderr: TextIO | None = None,
) -> None:
    if not steps:
        return
    try:
        enqueue_pending_steps(state_root, session_id, steps)
    except Exception as exc:  # noqa: BLE001 -- advisory side effect must never break hook decisions
        _stderr_log(stderr, f"pact-antigravity: pending queue skipped: {exc}")


# ─── Strict Antigravity protojson step/decision helpers ──────────────────────


def directives_to_inject_steps(directives: Sequence[Directive]) -> list[dict[str, Any]]:
    """Convert visible inject/notify directives into sanitized Antigravity injectSteps.

    Verified via Probe A on agy 1.6.0 (F-21):
      - ``inject`` directives emit model-visible
        ``{"systemMessage": {"systemMessage": cleaned}}`` (``CONTEXT_MAX_CHARS`` = 8,000).
      - ``notify`` directives emit user-facing markdown via
        ``{"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": cleaned}}}``
        (``SYSTEM_MESSAGE_MAX_CHARS`` = 2,000).
    """
    steps: list[dict[str, Any]] = []
    for directive in directives:
        if directive.kind == "inject" and directive.text:
            cleaned = sanitize_directive_text(directive.text, bound=CONTEXT_MAX_CHARS)
            if cleaned:
                steps.append({"systemMessage": {"systemMessage": cleaned}})
        elif directive.kind == "notify" and directive.text:
            cleaned = sanitize_directive_text(
                directive.text, bound=SYSTEM_MESSAGE_MAX_CHARS
            )
            if cleaned:
                steps.append(
                    {
                        "systemMessage": {
                            "systemMessage": "",
                            "metadata": {"user_markdown": cleaned},
                        }
                    }
                )
    return steps


def _build_invocation_response(
    hook_event: str,
    *,
    steps: Sequence[Mapping[str, Any]] = (),
    termination_behavior: str = "",
) -> dict[str, Any]:
    """Construct a strict PreInvocation/PostInvocation response with Probe B allowlists.

    - ``PreInvocation`` accepts ONLY ``{"", "terminate"}`` (``"force_continue"`` aborts with RC=3).
    - ``PostInvocation`` accepts ONLY ``{"", "terminate", "force_continue"}``.
    Omits ``terminationBehavior`` when empty and omits ``injectSteps`` when empty.
    """
    if hook_event == "PreInvocation":
        allowed = PRE_INVOCATION_TERMINATION_BEHAVIORS
    elif hook_event == "PostInvocation":
        allowed = POST_INVOCATION_TERMINATION_BEHAVIORS
    else:
        raise ValueError(f"unsupported invocation hook event: {hook_event!r}")

    if not isinstance(termination_behavior, str) or termination_behavior not in allowed:
        raise ValueError(
            f"invalid terminationBehavior {termination_behavior!r} for {hook_event}; "
            f"allowed: {sorted(allowed)}"
        )

    response: dict[str, Any] = {}
    if steps:
        response["injectSteps"] = list(steps)
    if termination_behavior:
        response["terminationBehavior"] = termination_behavior
    return response


def default_antigravity_socket_path(
    state_root: Path, plugin_root: Path | None = None
) -> Path:
    """Default Antigravity warm worker Unix socket under ``<state_root>/pact-harness/``.

    When ``plugin_root`` is supplied, isolates the socket filename per resolved
    plugin tree (``ag-<sha256[:12]>.sock``) so concurrent worktrees or plugin
    checkouts never share a warm worker.
    """
    if plugin_root is not None:
        try:
            resolved_plugin_key = str(Path(plugin_root).resolve())
        except (OSError, RuntimeError, ValueError):
            try:
                resolved_plugin_key = os.path.normpath(
                    os.path.abspath(str(plugin_root))
                )
            except OSError:
                resolved_plugin_key = str(plugin_root)
        tag = hashlib.sha256(resolved_plugin_key.encode("utf-8")).hexdigest()[:12]
        return harness_state_dir(state_root) / f"ag-{tag}.sock"
    return harness_state_dir(state_root) / WARM_SOCKET_FILENAME


def _socket_path_too_long(socket_path: Path) -> bool:
    """True when ``socket_path`` exceeds the portable AF_UNIX sun_path byte budget."""
    return len(str(socket_path).encode("utf-8")) > _AF_UNIX_MAX_PATH_BYTES


def _warm_env_override() -> bool | None:
    raw = os.environ.get(WARM_ENV_VAR)
    if raw is None:
        return None
    cleaned = raw.strip().lower()
    if cleaned in ("0", "false", "no", "off"):
        return False
    if cleaned in ("1", "true", "yes", "on"):
        return True
    return None


def _auto_spawn_enabled(config: BridgeConfig) -> bool:
    if not warm_supported():
        return False
    override = _warm_env_override()
    if override is not None:
        return override
    return bool(config.warm_worker)


def _is_stale_tree_error(error_msg: str) -> bool:
    lowered = error_msg.strip().lower()
    return lowered == "stale-tree" or lowered.startswith(
        "warm worker outlived its plugin tree"
    )


def _is_worker_exiting_error(error_msg: str) -> bool:
    lowered = error_msg.strip().lower()
    return lowered.startswith("warm worker exiting before dispatch")


def _is_pre_dispatch_worker_exit(
    response: Mapping[str, Any], error_msg: str
) -> bool:
    """True when the warm worker reported a pre-dispatch exit (safe to respawn/fallback)."""
    return (
        response.get("status") == "stale-tree"
        or response.get("pre_dispatch") is True
        or _is_stale_tree_error(error_msg)
        or _is_worker_exiting_error(error_msg)
    )


def _is_socket_connect_failure(error_msg: str) -> bool:
    """True when WarmTransport failed to connect (portable across Linux and macOS/BSD)."""
    lowered = error_msg.lower()
    if "warm worker unreachable:" not in lowered:
        return False
    if "connection refused" in lowered or "no such file or directory" in lowered:
        return True
    return bool(_CONNECT_ERRNO_RE.search(lowered))


def _validate_runtime_state_root(value: str | Path, *, label: str) -> Path:
    """Validate an explicit or env-derived runtime state root (R40-C-B1)."""
    try:
        validated = _optional_path(
            value,
            label,
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
        )
    except ValueError as exc:
        raise UnsafeStatePathError(str(exc)) from exc
    if validated is None:
        raise UnsafeStatePathError(f"{label} resolved to an empty path")
    try:
        st = os.lstat(validated)
    except FileNotFoundError:
        return validated
    except OSError as exc:
        raise UnsafeStatePathError(f"cannot inspect {label} path {validated}: {exc}") from exc
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafeStatePathError(f"{label} path {validated} exists and is not a directory")
    return validated


def _resolve_state_root(config: BridgeConfig) -> Path:
    if config.state_root is not None:
        return _validate_runtime_state_root(config.state_root, label="state_root")

    raw_pact_home = os.environ.get("PACT_HOME")
    if raw_pact_home is not None:
        try:
            _assert_no_control_chars_in_path(raw_pact_home, "PACT_HOME")
        except ValueError as exc:
            raise UnsafeStatePathError(str(exc)) from exc
        if raw_pact_home.strip():
            return _validate_runtime_state_root(raw_pact_home, label="PACT_HOME")

    raw_home = os.environ.get("HOME")
    if raw_home is not None:
        try:
            _assert_no_control_chars_in_path(raw_home, "HOME")
        except ValueError as exc:
            raise UnsafeStatePathError(str(exc)) from exc

    try:
        validated_home = resolve_safe_home()
        _assert_no_control_chars_in_path(str(validated_home), "HOME")
        _assert_no_dot_segments(validated_home, error_cls=ValueError, label="HOME")
        default_root = resolve_state_root(adapter="antigravity", home=validated_home).path
    except (OSError, RuntimeError, ValueError) as exc:
        raise UnsafeStatePathError(f"cannot resolve default state root: {exc}") from exc
    return _validate_runtime_state_root(default_root, label="state_root")


_is_cwd_or_home = is_cwd_or_home


def _warm_socket_parent_anchor(parent_dir: Path, state_root: Path | None) -> Path:
    """Anchor warm-socket parent walks at ``state_root`` (when inside it) or ``parent_dir``.

    Allows mount-level symlink ancestors above ``state_root`` or an explicit
    custom ``warmSocket`` parent while still refusing direct symlinks at
    ``parent_dir`` itself and any symlink inside ``state_root``.
    """
    if state_root is not None:
        is_under, _ = _path_is_lexically_under(parent_dir, Path(state_root))
        if is_under:
            return Path(state_root)
    if parent_dir.is_symlink():
        raise UnsafeStatePathError(
            f"refusing symlinked warm socket parent directory: {parent_dir}"
        )
    return parent_dir


def _is_tightenable_warm_parent(
    parent_dir: Path,
    *,
    same_parent: bool,
    created_parent: bool,
    parent_mode: int | None = None,
) -> bool:
    """True when an owned permissive warm-socket parent dir may be tightened to ``0700``.

    Mirrors ``runtime/warm.py`` and ``mcp/board_legacy.py`` (R25-C-S4): refuses
    pre-existing group/world-writable (``0o022``) directories; only newly
    created directories or user-owned legacy read/exec-only (``0o055``)
    dedicated ``pact-harness`` directories (never CWD, ``$HOME``, or arbitrary
    shared dirs) may be automatically tightened via ``fchmod(0o700)``.
    """
    if not created_parent and parent_mode is not None and (parent_mode & 0o022) != 0:
        return False
    return not _is_cwd_or_home(parent_dir) and (
        created_parent
        or same_parent
        or (parent_dir.name == "pact-harness" and parent_dir != Path("."))
    )


def _is_missing_or_legacy_private_socket(dir_fd: int, socket_name: str) -> bool:
    """True when ``socket_name`` is absent OR is a real user-owned private (0600) socket (R28-S2)."""
    try:
        st = os.stat(socket_name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISSOCK(st.st_mode):
        return False
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return False
    return (stat.S_IMODE(st.st_mode) & 0o077) == 0


def _validate_warm_socket(
    socket_path: Path,
    *,
    state_root: Path | None = None,
    allow_missing_permissive_owned_parent: bool = False,
) -> bool:
    """Verify a warm socket and its parent directory are safe, same-UID, non-sticky, and ``0700``/``0600``-only.

    Returns ``True`` when the socket exists and is safe to connect, ``False``
    when the socket path or its parent directory does not exist (or when
    ``allow_missing_permissive_owned_parent`` is ``True``, the parent is a
    tightenable dedicated ``pact-harness`` directory other than CWD/``$HOME``,
    and ``socket_path.name`` does not yet exist so ``_ensure_warm_worker`` can
    tighten it to ``0700`` before spawning), and raises ``UnsafeStatePathError``
    when any parent component or the socket is a symlink,
    non-directory/non-socket, owned by another user, sticky, or group/world
    accessible.
    """
    _assert_no_dot_segments(socket_path, label="warm socket path")
    anchor = _warm_socket_parent_anchor(socket_path.parent, state_root)
    same_parent = (
        state_root is not None
        and socket_path.parent == harness_state_dir(state_root)
    )
    with _safe_dir_fd(
        socket_path.parent,
        anchor=anchor,
        create=False,
        allow_legacy_read_exec_roots=(
            frozenset({"pact-harness"})
            if allow_missing_permissive_owned_parent
            else frozenset()
        ),
    ) as parent_fd:
        if parent_fd is None:
            return False
        parent_st = os.fstat(parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-directory warm socket parent: {socket_path.parent}"
            )
        if hasattr(os, "getuid") and parent_st.st_uid != os.getuid():
            raise UnsafeStatePathError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_path.parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        _assert_no_special_mode_bits(
            parent_mode, "warm socket parent directory", socket_path.parent
        )
        if parent_mode & 0o077 != 0:
            if (
                allow_missing_permissive_owned_parent
                and _is_tightenable_warm_parent(
                    socket_path.parent,
                    same_parent=same_parent,
                    created_parent=False,
                    parent_mode=parent_mode,
                )
                and _is_missing_or_legacy_private_socket(parent_fd, socket_path.name)
            ):
                return False
            raise UnsafeStatePathError(
                f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
            )
        try:
            st = os.stat(socket_path.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(st.st_mode):
            raise UnsafeStatePathError(f"refusing symlinked warm socket: {socket_path}")
        if not stat.S_ISSOCK(st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-socket warm_socket path: {socket_path}"
            )
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise UnsafeStatePathError(
                f"refusing warm socket owned by uid {st.st_uid}: {socket_path}"
            )
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o077 != 0:
            raise UnsafeStatePathError(
                f"refusing overly permissive warm socket mode {oct(mode)}: {socket_path}"
            )
        return True


def _plugin_roots_match(recorded: Any, expected_plugin_root: Path) -> bool:
    if not isinstance(recorded, str) or not recorded.strip():
        return False
    try:
        expected = str(Path(expected_plugin_root).resolve())
        if recorded == expected:
            return True
        return str(Path(recorded).resolve()) == expected
    except (OSError, RuntimeError, ValueError):
        return False


def _ping_warm_socket_info(
    socket_path: Path, *, timeout_s: float = 0.25
) -> tuple[str, dict[str, Any] | None]:
    """Send a short JSONL ping to ``socket_path``; return ``(status, reply)``.

    ``status`` distinguishes:
      - ``"ok"``: worker responded with a JSON object
      - ``"busy"``: socket exists and timed out or backlog-throttled (live worker)
      - ``"dead"``: socket refused connection or vanished (safe to reap if PID dead)
    """
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout_s)
            client.connect(str(socket_path))
            client.sendall(b'{"type":"ping"}\n')
            chunks: list[bytes] = []
            total_bytes = 0
            while True:
                chunk = client.recv(4096)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > _MAX_PING_RESPONSE_BYTES:
                    newline_pos = chunk.find(b"\n")
                    if (
                        newline_pos == -1
                        or (total_bytes - len(chunk) + newline_pos)
                        > _MAX_PING_RESPONSE_BYTES
                    ):
                        return "busy", None
                    chunks.append(chunk[: newline_pos + 1])
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
    except (TimeoutError, socket.timeout):
        return "busy", None
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.ETIMEDOUT):
            return "busy", None
        return "dead", None
    if not chunks:
        return "busy", None
    try:
        raw = b"".join(chunks).split(b"\n", 1)[0]
        reply = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return "busy", None
    return ("ok", reply) if isinstance(reply, dict) else ("busy", None)


def _identity_pid_state(
    socket_path: Path, *, state_root: Path | None = None
) -> tuple[int | None, bool]:
    """Read ``identity_record_path(socket_path)`` safely and return ``(pid, is_alive)``."""
    ident_path = identity_record_path(socket_path)
    record: dict[str, Any] | None = None
    try:
        anchor = _warm_socket_parent_anchor(ident_path.parent, state_root)
        with _safe_dir_fd(ident_path.parent, anchor=anchor, create=False) as parent_fd:
            if parent_fd is not None:
                record = _read_json_safe(
                    ident_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=parent_fd
                )
    except (OSError, UnsafeStatePathError):
        return None, False
    if not isinstance(record, dict):
        return None, False
    raw_pid = record.get("pid")
    if (
        not isinstance(raw_pid, int)
        or isinstance(raw_pid, bool)
        or raw_pid <= 0
        or raw_pid > 2**31 - 1
    ):
        return None, False
    # Verify actual worker process ownership (socket path + cmdline) via
    # worker_identity._pid_owns_record so a recycled unrelated PID never wedges
    # dead-socket cleanup (R12-S2). Backfill "socket" when absent in record.
    ownership_record: Mapping[str, Any] = record
    raw_socket = record.get("socket")
    if not isinstance(raw_socket, str) or not raw_socket.strip():
        ownership_record = {**record, "socket": str(socket_path)}
    return raw_pid, _pid_owns_record(ownership_record)


def _ping_warm_socket(
    socket_path: Path,
    *,
    timeout_s: float = 0.25,
    expected_plugin_root: Path | None = None,
) -> bool:
    """Send a short JSONL ping to ``socket_path``; True iff worker replies ok (and matches plugin_root)."""
    status, reply = _ping_warm_socket_info(socket_path, timeout_s=timeout_s)
    if status != "ok" or not isinstance(reply, dict) or reply.get("status") != "ok":
        return False
    if expected_plugin_root is not None:
        return _plugin_roots_match(reply.get("plugin_root"), expected_plugin_root)
    return True


def _socket_matches_plugin_root(
    socket_path: Path,
    expected_plugin_root: Path | None,
    *,
    state_root: Path | None = None,
) -> bool | None:
    """Verify an existing warm socket serves ``expected_plugin_root``.

    Reads ``identity_record_path(socket_path)`` safely (``O_NOFOLLOW | O_NONBLOCK``)
    before connecting. If the identity record is absent, falls back to a ping
    probe:
      - ``True``: verified match
      - ``False``: verified mismatch or unverified live/busy socket (do NOT execute hooks against it)
      - ``None``: identity record absent and socket unreachable (stale/dead)
    """
    if expected_plugin_root is None:
        return True
    ident_path = identity_record_path(socket_path)
    anchor = _warm_socket_parent_anchor(ident_path.parent, state_root)
    with _safe_dir_fd(ident_path.parent, anchor=anchor, create=False) as parent_fd:
        if parent_fd is not None:
            try:
                st = os.stat(ident_path.name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None:
                if stat.S_ISLNK(st.st_mode):
                    raise UnsafeStatePathError(
                        f"refusing symlinked warm worker identity: {ident_path}"
                    )
                if not stat.S_ISREG(st.st_mode):
                    raise UnsafeStatePathError(
                        f"refusing non-regular warm worker identity: {ident_path}"
                    )
                record = _read_json_safe(
                    ident_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=parent_fd
                )
                if isinstance(record, dict) and _plugin_roots_match(
                    record.get("plugin_root"), expected_plugin_root
                ):
                    return True
                # Mismatched or corrupt .identity.json (R5-S1): never unlink a
                # live worker belonging to another plugin_root, but return None
                # when both PID and socket are dead so _ensure_warm_worker can
                # reap the stale custom warmSocket and spawn for expected_plugin_root.
                rec_pid, pid_alive = _identity_pid_state(
                    socket_path, state_root=state_root
                )
                if rec_pid is not None and pid_alive:
                    return False
                ping_status, _ping_reply = _ping_warm_socket_info(
                    socket_path, timeout_s=0.2
                )
                if ping_status == "dead":
                    return None
                return False

    status, reply = _ping_warm_socket_info(socket_path, timeout_s=0.2)
    if status == "dead":
        return None
    if (
        status == "ok"
        and isinstance(reply, dict)
        and reply.get("status") == "stale-tree"
    ):
        return None
    if status != "ok" or not isinstance(reply, dict) or reply.get("status") != "ok":
        return False
    return _plugin_roots_match(reply.get("plugin_root"), expected_plugin_root)


_DETACHED_LAUNCHER_CODE = (
    "import json, os, subprocess, sys\n"
    "def _stat_start(pid):\n"
    "    try:\n"
    "        with open(f'/proc/{pid}/stat', 'rb') as fh:\n"
    "            raw = fh.read()\n"
    "        rp = raw.rfind(b')')\n"
    "        if rp != -1:\n"
    "            parts = raw[rp + 1:].split()\n"
    "            if len(parts) > 19:\n"
    "                return int(parts[19])\n"
    "    except Exception:\n"
    "        pass\n"
    "    return None\n"
    "try:\n"
    "    cmd = json.loads(sys.stdin.read())\n"
    "    proc = subprocess.Popen(\n"
    "        cmd,\n"
    "        stdin=subprocess.DEVNULL,\n"
    "        stdout=subprocess.DEVNULL,\n"
    "        stderr=subprocess.DEVNULL,\n"
    "        start_new_session=True,\n"
    "        close_fds=True,\n"
    "    )\n"
    "    sys.stdout.write(\n"
    "        json.dumps({'pid': proc.pid, 'starttime': _stat_start(proc.pid)}) + '\\n'\n"
    "    )\n"
    "    sys.stdout.flush()\n"
    "    os._exit(0)\n"
    "except (OSError, ValueError) as exc:\n"
    "    sys.stdout.write(\n"
    "        json.dumps({'errno': getattr(exc, 'errno', None), 'error': str(exc)}) + '\\n'\n"
    "    )\n"
    "    sys.stdout.flush()\n"
    "    os._exit(1)\n"
)


def _read_proc_stat(pid: int) -> tuple[str, int] | None:
    """Return ``(state, starttime)`` from Linux ``/proc/<pid>/stat``, or ``None``."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    rparen = raw.rfind(b")")
    if rparen == -1:
        return None
    parts = raw[rparen + 1 :].split()
    if len(parts) <= 19:
        return None
    try:
        state = parts[0].decode("ascii", errors="replace")
        starttime = int(parts[19])
    except ValueError:
        return None
    return state, starttime


class _DetachedWorkerHandle:
    """Lightweight handle for a reparented detached warm worker (R79-Cold-B1).

    Unlike ``subprocess.Popen``, this object owns no child process or open
    pipes, so dropping it once the worker is ready emits zero
    ``ResourceWarning`` and leaves zero zombie children when the worker exits.
    """

    __slots__ = ("pid", "_starttime", "_exited")

    def __init__(self, pid: int, starttime: int | None = None) -> None:
        self.pid = int(pid)
        self._starttime = starttime
        self._exited = self.pid <= 0

    def _is_same_live_process(self) -> bool:
        if self._exited:
            return False
        try:
            os.kill(self.pid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            self._exited = True
            return False
        proc_stat = _read_proc_stat(self.pid)
        if proc_stat is not None:
            state, cur_starttime = proc_stat
            if state == "Z":
                self._exited = True
                return False
            if self._starttime is not None and cur_starttime != self._starttime:
                self._exited = True
                return False
        return True

    def poll(self) -> int | None:
        return None if self._is_same_live_process() else 0

    def terminate(self) -> None:
        if not self._is_same_live_process():
            return
        try:
            os.kill(self.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            self._exited = True

    def kill(self) -> None:
        if not self._is_same_live_process():
            return
        try:
            os.kill(self.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            self._exited = True

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + max(timeout, 0.0)
        while self._is_same_live_process():
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    cmd=f"detached-worker:{self.pid}", timeout=timeout
                )
            time.sleep(0.02)
        return 0


def _spawn_warm_worker_detached(
    *,
    python_exe: str,
    plugin_root: Path,
    state_root: Path,
    socket_path: Path,
) -> _DetachedWorkerHandle:
    """Spawn a reparented ``pact serve`` worker with strict env allowlist and idle timeout.

    Spawns via a short-lived stdlib launcher subprocess that starts the
    grandchild ``pact serve`` with ``stdin/stdout/stderr=DEVNULL``,
    ``start_new_session=True``, and ``close_fds=True``, prints its PID and
    Linux ``/proc/<pid>/stat`` starttime, and exits via ``os._exit(0)``. The
    parent reaps the launcher synchronously via ``communicate()``, so the
    long-lived worker immediately reparents away from the hook process with
    zero ``ResourceWarning`` and zero zombie children on exit (R79-Cold-B1),
    while constructing the environment strictly from
    ``_WARM_WORKER_ALLOWED_ENV_KEYS`` and pinning ``PYTHONPATH`` to
    ``pact_harness``'s own package root (F-06 / SEC-B2-RES / R6-B1).
    """
    cmd = [
        python_exe,
        "-P",
        "-m",
        "pact_harness",
        "serve",
        "--socket",
        str(socket_path),
        "--plugin-root",
        str(plugin_root),
        "--idle-timeout",
        str(WARM_IDLE_TIMEOUT_S),
    ]
    env: dict[str, str] = {}
    for key in _WARM_WORKER_ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PACT_HOME"] = str(state_root)
    env["CLAUDE_CONFIG_DIR"] = str(state_root)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])

    payload = json.dumps(cmd).encode("utf-8")
    with subprocess.Popen(
        [sys.executable, "-P", "-c", _DETACHED_LAUNCHER_CODE],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as launcher:
        try:
            stdout_bytes, _ = launcher.communicate(input=payload, timeout=5.0)
        except subprocess.TimeoutExpired as exc:
            launcher.kill()
            launcher.communicate()
            raise OSError("detached warm worker launcher timed out") from exc
        launcher_rc = launcher.returncode

    text = stdout_bytes.decode("utf-8", errors="replace").strip()
    try:
        info = json.loads(text) if text else {}
    except ValueError as exc:
        raise OSError(
            f"detached warm worker launcher returned invalid output: {text[:200]!r}"
        ) from exc
    if not isinstance(info, dict):
        raise OSError("detached warm worker launcher returned non-object payload")
    if launcher_rc != 0 or "error" in info:
        err_msg = str(info.get("error") or f"launcher exited {launcher_rc}")
        err_no = info.get("errno")
        if isinstance(err_no, int):
            raise OSError(err_no, err_msg)
        raise OSError(err_msg)
    raw_pid = info.get("pid")
    if not isinstance(raw_pid, int) or isinstance(raw_pid, bool) or raw_pid <= 0:
        raise OSError(f"detached warm worker launcher returned invalid pid: {raw_pid!r}")
    raw_start = info.get("starttime")
    starttime = (
        raw_start
        if isinstance(raw_start, int) and not isinstance(raw_start, bool)
        else None
    )
    return _DetachedWorkerHandle(raw_pid, starttime=starttime)


def _wait_for_socket_release(
    socket_path: Path,
    *,
    max_wait_s: float = WARM_STALE_WAIT_S,
    previous_inode: tuple[int, int] | None = None,
) -> None:
    """Wait briefly for an exiting warm worker to unlink or rotate ``socket_path`` (R56-C-B1)."""
    deadline = time.monotonic() + max(max_wait_s, 0.0)
    while time.monotonic() < deadline:
        try:
            cur_st = os.lstat(str(socket_path))
        except FileNotFoundError:
            return
        except OSError:
            return
        if previous_inode is not None and (cur_st.st_dev, cur_st.st_ino) != previous_inode:
            return
        time.sleep(0.025)


def _ensure_warm_worker(
    socket_path: Path,
    *,
    config: BridgeConfig,
    plugin_root: Path,
    state_root: Path,
    budget_s: float = WARM_SPAWN_TIMEOUT_S,
) -> bool:
    """Ensure a live warm worker is serving ``socket_path`` via locked detached spawn."""
    if _socket_path_too_long(socket_path):
        return False
    _assert_no_dot_segments(socket_path, label="warm socket path")
    state_dir = harness_state_dir(state_root)
    lock_path = state_dir / WARM_START_LOCK_FILENAME
    python_exe = config.python or sys.executable

    same_parent = socket_path.parent == state_dir
    created_parent = False
    with contextlib.ExitStack() as stack:
        state_fd = stack.enter_context(
            _safe_dir_fd(
                state_dir,
                anchor=Path(state_root),
                create=False,
                allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
            )
        )
        if state_fd is None:
            state_created: list[bool] = []
            state_fd = stack.enter_context(
                _safe_dir_fd(
                    state_dir,
                    anchor=Path(state_root),
                    create=True,
                    created_leaf=state_created,
                )
            )
            assert state_fd is not None
            created_parent = same_parent and bool(state_created and state_created[0])
        else:
            pre_st = os.fstat(state_fd)
            if not stat.S_ISDIR(pre_st.st_mode):
                raise UnsafeStatePathError(
                    f"refusing non-directory warm socket parent: {state_dir}"
                )
            if hasattr(os, "getuid") and pre_st.st_uid != os.getuid():
                raise UnsafeStatePathError(
                    f"refusing warm socket parent owned by uid {pre_st.st_uid}: {state_dir}"
                )
            pre_mode = stat.S_IMODE(pre_st.st_mode)
            _assert_no_special_mode_bits(
                pre_mode, "warm socket parent directory", state_dir
            )
            if (pre_mode & 0o077) != 0:
                if not _is_tightenable_warm_parent(
                    state_dir,
                    same_parent=True,
                    created_parent=False,
                    parent_mode=pre_mode,
                ):
                    raise UnsafeStatePathError(
                        f"refusing overly permissive warm socket parent mode {oct(pre_mode)}: {state_dir}"
                    )
                if same_parent and not _is_missing_or_legacy_private_socket(
                    state_fd, socket_path.name
                ):
                    raise UnsafeStatePathError(
                        f"refusing overly permissive warm socket parent mode {oct(pre_mode)}: {state_dir}"
                    )
                os.fchmod(state_fd, 0o700)
                pre_st = os.fstat(state_fd)
                if stat.S_IMODE(pre_st.st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure warm socket parent directory to 0700: {state_dir}"
                    )

        stack.enter_context(_exclusive_file_lock(lock_path, dir_fd=state_fd))

        if same_parent:
            sock_parent_fd = state_fd
        else:
            sock_anchor = _warm_socket_parent_anchor(socket_path.parent, state_root)
            sock_parent_fd = stack.enter_context(
                _safe_dir_fd(
                    socket_path.parent,
                    anchor=sock_anchor,
                    create=False,
                    allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
                )
            )
            if sock_parent_fd is None:
                sock_created: list[bool] = []
                sock_parent_fd = stack.enter_context(
                    _safe_dir_fd(
                        socket_path.parent,
                        anchor=sock_anchor,
                        create=True,
                        created_leaf=sock_created,
                    )
                )
                assert sock_parent_fd is not None
                created_parent = bool(sock_created and sock_created[0])

        parent_st = os.fstat(sock_parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-directory warm socket parent: {socket_path.parent}"
            )
        if hasattr(os, "getuid") and parent_st.st_uid != os.getuid():
            raise UnsafeStatePathError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_path.parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        if not created_parent:
            _assert_no_special_mode_bits(
                parent_mode, "warm socket parent directory", socket_path.parent
            )
        elif parent_mode != 0o700:
            os.fchmod(sock_parent_fd, 0o700)
            parent_st = os.fstat(sock_parent_fd)
            parent_mode = stat.S_IMODE(parent_st.st_mode)
            if parent_mode != 0o700:
                raise UnsafeStatePathError(
                    f"unable to secure warm socket parent directory to 0700: {socket_path.parent}"
                )
        if (parent_mode & 0o077) != 0:
            if not _is_missing_or_legacy_private_socket(
                sock_parent_fd, socket_path.name
            ):
                raise UnsafeStatePathError(
                    f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
                )
            if not _is_tightenable_warm_parent(
                socket_path.parent,
                same_parent=same_parent,
                created_parent=created_parent,
                parent_mode=parent_mode,
            ):
                raise UnsafeStatePathError(
                    f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
                )
            os.fchmod(sock_parent_fd, 0o700)
            parent_st = os.fstat(sock_parent_fd)
            if stat.S_IMODE(parent_st.st_mode) != 0o700:
                raise UnsafeStatePathError(
                    f"unable to secure warm socket parent directory to 0700: {socket_path.parent}"
                )

        if _validate_warm_socket(socket_path, state_root=state_root):
            match = _socket_matches_plugin_root(
                socket_path, plugin_root, state_root=state_root
            )
            if match is False:
                return False
            try:
                cur_st = os.lstat(str(socket_path))
                cur_inode: tuple[int, int] | None = (cur_st.st_dev, cur_st.st_ino)
            except OSError:
                cur_inode = None
            ping_status, ping_reply = _ping_warm_socket_info(socket_path)
            if ping_status == "ok":
                if (
                    isinstance(ping_reply, dict)
                    and ping_reply.get("status") == "ok"
                    and _plugin_roots_match(
                        ping_reply.get("plugin_root"), plugin_root
                    )
                ):
                    return True
                if isinstance(ping_reply, dict) and ping_reply.get("status") == "stale-tree":
                    _wait_for_socket_release(
                        socket_path,
                        max_wait_s=min(WARM_STALE_WAIT_S, budget_s),
                        previous_inode=cur_inode,
                    )
                    if os.path.lexists(str(socket_path)):
                        if _validate_warm_socket(
                            socket_path, state_root=state_root
                        ) and _ping_warm_socket(
                            socket_path,
                            timeout_s=0.2,
                            expected_plugin_root=plugin_root,
                        ):
                            return True
                        return False
                else:
                    return False
            elif ping_status == "busy":
                # Live worker is busy handling a >250ms hook: NEVER unlink or
                # spawn a duplicate worker; let this single hook fall back cold.
                return False
            else:
                # ping_status == "dead": only unlink if no live PID owns the identity record.
                _rec_pid, pid_alive = _identity_pid_state(
                    socket_path, state_root=state_root
                )
                if pid_alive:
                    return False
                try:
                    os.unlink(socket_path.name, dir_fd=sock_parent_fd)
                except FileNotFoundError:
                    pass
                ident_name = identity_record_path(socket_path).name
                try:
                    ident_st = os.stat(
                        ident_name, dir_fd=sock_parent_fd, follow_symlinks=False
                    )
                except FileNotFoundError:
                    ident_st = None
                if ident_st is not None and stat.S_ISREG(ident_st.st_mode):
                    try:
                        os.unlink(ident_name, dir_fd=sock_parent_fd)
                    except FileNotFoundError:
                        pass

        try:
            proc = _spawn_warm_worker_detached(
                python_exe=python_exe,
                plugin_root=plugin_root,
                state_root=state_root,
                socket_path=socket_path,
            )
        except OSError:
            return False

        deadline = time.monotonic() + max(min(WARM_SPAWN_TIMEOUT_S, budget_s), 0.1)
        ready = False
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return False
                if _validate_warm_socket(
                    socket_path, state_root=state_root
                ) and _ping_warm_socket(
                    socket_path, timeout_s=0.2, expected_plugin_root=plugin_root
                ):
                    ready = True
                    return True
                time.sleep(0.025)
            return False
        finally:
            if not ready and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass


def _evaluate_event(
    event: EventV1,
    config: BridgeConfig,
    *,
    state_root: Path,
    adapter: AntigravityAdapter,
    timeout_s: float = DEFAULT_WARM_TIMEOUT_S,
    stderr: TextIO | None = None,
) -> tuple[Directive, ...]:
    """Evaluate one EventV1 via lazy warm worker (with stale-tree respawn), else cold engine."""
    resolved_plugin = config.plugin_root or resolve_plugin_root()
    auto_spawn = _auto_spawn_enabled(config)

    socket_path: Path | None
    if config.warm_socket is not None:
        socket_path = config.warm_socket
    elif auto_spawn:
        socket_path = default_antigravity_socket_path(state_root, resolved_plugin)
    else:
        socket_path = None

    env_overrides = {
        key: value
        for key, value in os.environ.items()
        if key in WARM_PER_REQUEST_ENV_KEYS and isinstance(value, str)
    }

    def _call_warm(sock: Path) -> dict[str, Any]:
        return WarmTransport(sock).evaluate(
            event.to_dict(),
            adapter="antigravity",
            state_root=str(state_root),
            timeout_s=timeout_s,
            env_overrides=env_overrides,
        )

    if socket_path is not None:
        if _socket_path_too_long(socket_path):
            _stderr_log(
                stderr,
                "pact-antigravity: warm socket path exceeds AF_UNIX limit; falling back to cold engine",
            )
            socket_path = None

    if socket_path is not None:
        sock_ready = _validate_warm_socket(
            socket_path,
            state_root=state_root,
            allow_missing_permissive_owned_parent=(
                auto_spawn and resolved_plugin is not None
            ),
        )
        if sock_ready:
            match = _socket_matches_plugin_root(
                socket_path, resolved_plugin, state_root=state_root
            )
            if match is False:
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker plugin_root mismatch; falling back to cold engine",
                )
                sock_ready = False
            elif match is None:
                # Unverified dead/stale socket (absent or dead-PID .identity.json):
                # never call _call_warm() directly before verifying plugin_root under lock.
                if auto_spawn and resolved_plugin is not None:
                    sock_ready = _ensure_warm_worker(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    )
                    if not sock_ready:
                        _stderr_log(
                            stderr,
                            "pact-antigravity: warm worker auto-spawn timed out; falling back to cold engine",
                        )
                else:
                    sock_ready = False
                    _stderr_log(
                        stderr,
                        "pact-antigravity: warm worker unreachable; falling back to cold engine",
                    )
        elif auto_spawn and resolved_plugin is not None:
            sock_ready = _ensure_warm_worker(
                socket_path,
                config=config,
                plugin_root=resolved_plugin,
                state_root=state_root,
                budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
            )
            if not sock_ready:
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker auto-spawn timed out; falling back to cold engine",
                )
        else:
            _stderr_log(
                stderr,
                "pact-antigravity: warm worker unreachable; falling back to cold engine",
            )

        if sock_ready:
            try:
                pre_st = os.lstat(str(socket_path))
                prev_inode: tuple[int, int] | None = (pre_st.st_dev, pre_st.st_ino)
            except OSError:
                prev_inode = None
            response = _call_warm(socket_path)
            if response.get("status") == "ok" and isinstance(
                response.get("envelope"), Mapping
            ):
                return EnvelopeV1.from_dict(response["envelope"]).directives

            error_msg = str(response.get("error") or "warm worker evaluation failed")
            if _is_socket_connect_failure(error_msg):
                if auto_spawn and resolved_plugin is not None:
                    if _ensure_warm_worker(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    ):
                        retry = _call_warm(socket_path)
                        if retry.get("status") == "ok" and isinstance(
                            retry.get("envelope"), Mapping
                        ):
                            return EnvelopeV1.from_dict(retry["envelope"]).directives
                        retry_err = str(retry.get("error") or "warm worker retry failed")
                        if not _is_socket_connect_failure(
                            retry_err
                        ) and not _is_pre_dispatch_worker_exit(retry, retry_err):
                            raise AntigravityBridgeError(retry_err)
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker unreachable; falling back to cold engine",
                )
            elif _is_pre_dispatch_worker_exit(response, error_msg):
                _wait_for_socket_release(
                    socket_path,
                    max_wait_s=WARM_STALE_WAIT_S,
                    previous_inode=prev_inode,
                )
                if auto_spawn and resolved_plugin is not None:
                    if _ensure_warm_worker(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    ):
                        retry = _call_warm(socket_path)
                        if retry.get("status") == "ok" and isinstance(
                            retry.get("envelope"), Mapping
                        ):
                            return EnvelopeV1.from_dict(retry["envelope"]).directives
                        retry_err = str(
                            retry.get("error") or "warm worker stale-tree retry failed"
                        )
                        if not _is_socket_connect_failure(
                            retry_err
                        ) and not _is_pre_dispatch_worker_exit(retry, retry_err):
                            raise AntigravityBridgeError(retry_err)
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker stale-tree respawn failed; falling back to cold engine",
                )
            else:
                raise AntigravityBridgeError(error_msg)

    engine_config = config_for(
        adapter_id="antigravity",
        plugin_root=resolved_plugin,
        state_root=state_root,
        python=config.python,
    )
    envelope = engine_evaluate(event, engine_config, adapter=adapter)
    return envelope.directives


def _log_shadow_safe(
    state_root: Path,
    *,
    hook_event: str,
    session_id: str,
    directive: Directive,
    tool_name: str | None = None,
    stderr: TextIO | None = None,
) -> None:
    entry: dict[str, Any] = {
        "at": _utc_now_iso(),
        "event": hook_event,
        "sessionId": session_id,
        "gate": directive_gate(directive) or "unknown",
        "kind": directive.kind,
        "reason": _redact_shadow_reason(directive.reason or ""),
    }
    if tool_name is not None:
        entry["tool"] = tool_name
    try:
        append_shadow_log(state_root, entry)
    except Exception as exc:  # noqa: BLE001 -- audit log side effect never breaks decisions
        _stderr_log(stderr, f"pact-antigravity: shadow log skipped: {exc}")


def _unambiguous_spawn_agent_type(events: Sequence[EventV1]) -> str | None:
    if not events:
        return None
    types: set[str] = set()
    for event in events:
        if event.kind == "agent.spawn.pre":
            raw = event.payload.get("subagent_type")
        elif event.tool is not None:
            raw = event.tool.input.get("subagent_type")
        else:
            raw = None
        cleaned = _sanitize_teammate_agent_type(raw)
        if cleaned is None:
            return None
        types.add(cleaned)
    return next(iter(types)) if len(types) == 1 else None


def _record_spawn_window_safe(
    state_root: Path,
    *,
    lead_session_id: str,
    project_dir: str | None,
    agent_type: str | None,
    stderr: TextIO | None = None,
) -> None:
    try:
        record_spawn_window(
            state_root,
            lead_session_id=lead_session_id,
            project_dir=project_dir,
            agent_type=agent_type,
        )
    except Exception as exc:  # noqa: BLE001 -- role tracking failure must not break hook execution
        _stderr_log(stderr, f"pact-antigravity: spawn window record skipped: {exc}")


def _record_spawned_children_safe(
    state_root: Path,
    *,
    root_session_id: str,
    child_specs: Sequence[Mapping[str, Any]],
    result_text: Any,
    project_dir: str | None,
    stderr: TextIO | None = None,
) -> list[str]:
    try:
        return record_spawned_children(
            state_root,
            root_session_id=root_session_id,
            child_specs=child_specs,
            result_text=result_text,
            project_dir=project_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- child role mapping must not break hook execution
        _stderr_log(stderr, f"pact-antigravity: child role mapping skipped: {exc}")
        return []


def _board_projects_dir_exists(state_root: Path) -> bool:
    """Fast-path check avoiding mcp.board import when no Antigravity board exists (§4.4.5)."""
    root = Path(state_root)
    if root.is_symlink():
        return False
    ag_dir = root / "antigravity"
    if ag_dir.is_symlink():
        return False
    board_dir = ag_dir / "board"
    if board_dir.is_symlink():
        return False
    projects_dir = board_dir / "projects"
    if projects_dir.is_symlink():
        return False
    return projects_dir.is_dir()


_QUIET_BOARD_DRAIN_CODES: frozenset[str] = frozenset(
    {"hook_binding_not_found", "state_not_found"}
)


def _drain_board_messages(
    state_root: Path,
    *,
    project_dir: str | None,
    fallback_project_dir: str | None = None,
    board_session_id: str | None,
    role: str,
    agent_type: str | None,
    agent_name: str | None,
    agent_name_source: str | None = None,
    resolved: bool = True,
    identity_source: str = "direct",
    stderr: TextIO | None = None,
) -> tuple[list[dict[str, Any]], Callable[[], None] | None]:
    """Drain unread Antigravity MCP board messages and return ``(steps, ack_callback)``.

    Lazily imports ``pact_harness.mcp.board`` only when
    ``<state_root>/antigravity/board/projects`` exists. Enforces the 5-gate
    fail-closed teammate identity isolation contract (R47-C-B1 / R47-C-B2 / R47-S1)
    so provisional spawn-window/placeholder/unresolved records, lead-impersonating
    names/types, untagged legacy nameless/reserved records, and explicit names can
    never fall back to ``member_name=None`` and steal or ack a sibling's inbox.
    """
    # Gate 0: quiet non-PACT / missing context short-circuit
    safe_fallback = _sanitize_project_dir(fallback_project_dir)
    if (
        role == "unknown"
        or (not project_dir and not safe_fallback)
        or not board_session_id
        or not _board_projects_dir_exists(state_root)
    ):
        return [], None

    from ..mcp.board import RESERVED_NAMES, BoardError, acknowledge_session, drain_session

    fallback_to_profile = False
    if role == "lead":
        actor_profile = LEAD_AGENT_TYPE
        member_name: str | None = "team-lead"
    else:
        # Gate 2.1: block unresolved or provisional teammate identities unconditionally
        if not resolved or identity_source in ("spawn_window", "placeholder", "unresolved"):
            return [], None
        # Gate 2.2: block explicit_blocked unconditionally (no fallthrough to None/role/secretary)
        normalized_source = _sanitize_agent_name_source(agent_name_source)
        if normalized_source == "explicit_blocked":
            return [], None
        # Gate 2.3: block lead-impersonating agent_type unconditionally (NFKC/namespace/slug SSOT)
        if isinstance(agent_type, str) and agent_type.strip() and is_lead_impersonating_value(agent_type):
            return [], None
        raw_profile = _sanitize_teammate_agent_type(agent_type) or TEAMMATE_FALLBACK_AGENT_TYPE
        stripped_profile = _strip_pact_namespace(raw_profile).strip().lower()
        actor_profile = (
            stripped_profile
            if stripped_profile != LEAD_AGENT_TYPE
            and not is_lead_impersonating_value(stripped_profile)
            and _BOARD_SLUG_RE.fullmatch(stripped_profile)
            and len(stripped_profile) <= 128
            else TEAMMATE_FALLBACK_AGENT_TYPE
        )
        # Gate 2.4 (Root Invariant): profile-only drain allowed IFF all 3 hold
        profile_only_allowed = (
            resolved
            and identity_source in _AUTHORITATIVE_PROFILE_DRAIN_SOURCES
            and actor_profile != TEAMMATE_FALLBACK_AGENT_TYPE
        )
        # Gate 2.5: inspect RAW agent_name BEFORE sanitization!
        raw_name_stripped = (
            agent_name.strip()
            if isinstance(agent_name, str) and agent_name.strip()
            else None
        )
        if raw_name_stripped is not None:
            # Gate 2.5A: lead-impersonating raw name fails closed unconditionally (BEFORE RESERVED_NAMES/role)
            if is_lead_impersonating_value(raw_name_stripped):
                return [], None
            slug_member = _normalize_member_name(raw_name_stripped)
            if slug_member in RESERVED_NAMES or is_lead_impersonating_value(slug_member):
                if normalized_source != "role" or not profile_only_allowed:
                    return [], None
                member_name = None
            else:
                member_name = slug_member
                fallback_to_profile = (
                    normalized_source in ("role", "default_secretary")
                    and profile_only_allowed
                )
        else:
            # Gate 2.5B: nameless drain requires authoritative profile-only permission
            if not profile_only_allowed:
                return [], None
            member_name = None

    candidate_dirs: list[str] = []
    seen_proj_keys: set[str] = set()
    for cand in (project_dir, safe_fallback):
        if not isinstance(cand, str) or not cand.strip():
            continue
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cand):
            continue
        strict_key: str | None = None
        if _sanitize_project_dir(cand) is not None:
            try:
                strict_key = str(Path(cand).resolve(strict=True))
            except (OSError, RuntimeError, ValueError):
                strict_key = None
        if strict_key is not None:
            if strict_key in seen_proj_keys:
                continue
            seen_proj_keys.add(strict_key)
        candidate_dirs.append(cand)

    drained: Any = None
    effective_project_dir: str | None = None
    effective_member_name: str | None = member_name
    for idx, cand_dir in enumerate(candidate_dirs):
        has_fallback = idx + 1 < len(candidate_dirs)
        attempt_member = member_name
        try:
            drained = drain_session(
                state_root,
                cand_dir,
                board_session_id,
                actor_profile,
                member_name=attempt_member,
                namespace="antigravity",
            )
            effective_project_dir = cand_dir
            effective_member_name = attempt_member
            break
        except BoardError as exc:
            exc_code = getattr(exc, "code", "")
            if (
                fallback_to_profile
                and attempt_member is not None
                and exc_code == "hook_binding_not_found"
            ):
                try:
                    drained = drain_session(
                        state_root,
                        cand_dir,
                        board_session_id,
                        actor_profile,
                        member_name=None,
                        namespace="antigravity",
                    )
                    effective_project_dir = cand_dir
                    effective_member_name = None
                    break
                except BoardError as retry_exc:
                    retry_code = getattr(retry_exc, "code", "")
                    if retry_code in _QUIET_BOARD_DRAIN_CODES or (
                        retry_code == "invalid_project" and has_fallback
                    ):
                        continue
                    _stderr_log(stderr, f"pact-antigravity: board drain skipped: {retry_exc}")
                    return [], None
                except (OSError, ValueError) as retry_exc:
                    _stderr_log(stderr, f"pact-antigravity: board drain skipped: {retry_exc}")
                    return [], None
            if exc_code in _QUIET_BOARD_DRAIN_CODES or (
                exc_code == "invalid_project" and has_fallback
            ):
                continue
            _stderr_log(stderr, f"pact-antigravity: board drain skipped: {exc}")
            return [], None
        except (OSError, ValueError) as exc:
            _stderr_log(stderr, f"pact-antigravity: board drain skipped: {exc}")
            return [], None

    if effective_project_dir is None:
        return [], None

    if isinstance(drained, Mapping):
        raw_messages = drained.get("messages") or []
    elif isinstance(drained, Sequence) and not isinstance(drained, (str, bytes)):
        raw_messages = list(drained)
    else:
        raw_messages = []

    steps: list[dict[str, Any]] = []
    ack_ids: list[str] = []
    for item in raw_messages:
        if len(steps) >= MAX_QUEUE_STEPS:
            break
        if not isinstance(item, Mapping):
            continue
        msg_id = str(item.get("id") or "").strip()
        sender = str(item.get("from") or "unknown").strip() or "unknown"
        task_id = str(item.get("task_id") or "").strip()
        timestamp = str(item.get("timestamp") or "").strip()
        summary = str(item.get("summary") or "").strip()

        body_raw = item.get("message")
        if not isinstance(body_raw, str) or not body_raw.strip():
            body_raw = item.get("text")
        if not isinstance(body_raw, str) or not body_raw.strip():
            body_raw = item.get("body")
        body_text = str(body_raw or "").strip()

        payload_obj = item.get("payload")
        payload_text = ""
        if payload_obj is not None and payload_obj != {} and payload_obj != []:
            try:
                payload_text = json.dumps(
                    payload_obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True
                )
            except (TypeError, ValueError):
                payload_text = str(payload_obj)

        content_parts: list[str] = []
        if summary and summary != body_text:
            content_parts.append(f"summary={summary}")
        if body_text:
            content_parts.append(body_text)
        if payload_text:
            content_parts.append(f"payload={payload_text}")
        if not content_parts:
            continue

        meta_parts: list[str] = []
        if msg_id:
            meta_parts.append(f"id={msg_id}")
        if task_id:
            meta_parts.append(f"task_id={task_id}")
        if timestamp:
            meta_parts.append(f"at={timestamp}")
        meta_suffix = (" " + " ".join(meta_parts)) if meta_parts else ""
        header = f"[PACT Board Message from {sender}{meta_suffix}]: "
        cleaned = sanitize_directive_text(
            header + " | ".join(content_parts), bound=CONTEXT_MAX_CHARS
        )
        if not cleaned:
            continue
        steps.append({"systemMessage": {"systemMessage": cleaned}})
        if msg_id:
            ack_ids.append(msg_id)

    if not ack_ids:
        return steps, None

    def _ack_after_stdout() -> None:
        try:
            acknowledge_session(
                state_root,
                effective_project_dir,
                board_session_id,
                actor_profile,
                ack_ids,
                member_name=effective_member_name,
                namespace="antigravity",
            )
        except (BoardError, OSError, ValueError) as exc:
            _stderr_log(stderr, f"pact-antigravity: board ack skipped: {exc}")

    return steps, _ack_after_stdout


def _handle_hook_with_ack(
    payload: Mapping[str, Any],
    config: BridgeConfig,
    *,
    evaluator: Evaluator | None = None,
    stderr: TextIO | None = None,
    event_hint: str = "",
) -> tuple[dict[str, Any], Callable[[], None] | None]:
    """Process one Antigravity hook stdin JSON payload; return ``(protojson, post_stdout_ack)``."""
    err_stream = stderr if stderr is not None else sys.stderr
    raw_hook_event = payload.get("hookEventName")
    if not isinstance(raw_hook_event, str) or not raw_hook_event.strip():
        _stderr_log(err_stream, "pact-antigravity: missing hookEventName in stdin payload")
        return _empty_response_for(event_hint), None
    hook_event = raw_hook_event.strip()

    adapter = AntigravityAdapter()
    raw_conv_val = payload.get("conversationId")
    raw_conv_for_role = (
        raw_conv_val if isinstance(raw_conv_val, str) and raw_conv_val.strip() else ""
    )
    raw_root_val = payload.get("rootConversationId")
    raw_root_for_role = (
        raw_root_val if isinstance(raw_root_val, str) and raw_root_val.strip() else None
    )
    session_id = sanitize_session_id(raw_conv_val)
    pending_session_id = raw_conv_for_role or session_id
    root_id = root_conversation_id(payload)
    is_deterministic_subagent = is_child_conversation(payload)
    project_dir = _project_dir_from_payload(payload)

    try:
        state_root = _resolve_state_root(config)
    except Exception as exc:  # noqa: BLE001 -- fail closed on PreToolUse when enforced
        _stderr_log(err_stream, f"pact-antigravity: state root error: {exc}")
        if hook_event == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return (
                    {
                        "decision": "deny",
                        "reason": _sanitize_reason(
                            f"PACT harness unavailable: {exc}",
                            fallback="PACT harness unavailable.",
                        ),
                    },
                    None,
                )
            return {"decision": "allow"}, None
        if hook_event == "Stop":
            return {"decision": "allow"}, None
        return {}, None

    warm_timeout = (
        PRE_TOOL_WARM_TIMEOUT_S if hook_event == "PreToolUse" else DEFAULT_WARM_TIMEOUT_S
    )

    def run_eval(event: EventV1, *, timeout_s: float = warm_timeout) -> Sequence[Directive]:
        if evaluator is not None:
            return evaluator(event)
        return _evaluate_event(
            event,
            config,
            state_root=state_root,
            adapter=adapter,
            timeout_s=timeout_s,
            stderr=err_stream,
        )

    def resolve_effective_payload() -> tuple[dict[str, Any], _ResolvedIdentity]:
        """Return ``(payload_for_normalize, resolved_identity)``."""
        if is_deterministic_subagent:
            try:
                ident = _resolve_conversation_identity(
                    state_root,
                    session_id=raw_conv_for_role,
                    project_dir=project_dir,
                    default_role=config.default_role,
                    root_session_id=raw_root_for_role,
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                ident = _ResolvedIdentity(
                    role="teammate",
                    agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                    root_session_id=root_id,
                    root_role_key=_role_session_key(raw_root_for_role)
                    if raw_root_for_role
                    else None,
                    resolved=False,
                    identity_source="unresolved",
                )
            raw_stdin_type = _first_nonblank(payload, ("agentType",))
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            stdin_type_lead = bool(
                raw_stdin_type and is_lead_impersonating_value(raw_stdin_type)
            )
            stdin_name_blocked = bool(
                raw_stdin_name and is_lead_impersonating_value(raw_stdin_name)
            )
            explicit_type = None if stdin_type_lead else _sanitize_teammate_agent_type(raw_stdin_type)
            explicit_name = (
                None
                if stdin_name_blocked
                else (raw_stdin_name.strip() if raw_stdin_name else None)
            )
            # R51-C-B1: lead-authoritative persisted ident.agent_type ALWAYS wins over
            # untrusted stdin agentType; only truly unpersisted/unresolved fallback
            # placeholders adopt explicit_type (and remain blocked by Gate 2.1).
            persisted_type = (
                ident.agent_type
                if (
                    ident.resolved
                    or (ident.agent_type and ident.agent_type != TEAMMATE_FALLBACK_AGENT_TYPE)
                )
                else None
            )
            if stdin_name_blocked or stdin_type_lead:
                eff_type = persisted_type or TEAMMATE_FALLBACK_AGENT_TYPE
                eff_name: str | None = None
                eff_name_source: str | None = "explicit_blocked"
                eff_resolved = False
                eff_identity_source = "unresolved"
            elif ident.agent_name_source == "explicit_blocked":
                # R49-C-S1: preserve persisted fail-closed explicit_blocked unconditionally;
                # stdin agentName MUST NEVER clear or override it.
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = None
                eff_name_source = "explicit_blocked"
                eff_resolved = False
                eff_identity_source = ident.identity_source
            elif explicit_name is not None and ident.agent_name is None:
                # R49-C-S1: align Branch 1 with Branch 3 — adopt explicit stdin name only
                # when persisted agent_name is absent, preserving ident.resolved and
                # ident.identity_source so unresolved/spawn_window/placeholder entries
                # remain blocked by Gate 2.1 while resolved nameless post_tool_use
                # records adopt the explicit name cleanly.
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = explicit_name
                eff_name_source = "explicit"
                eff_resolved = ident.resolved
                eff_identity_source = ident.identity_source
            else:
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = ident.agent_name
                eff_name_source = ident.agent_name_source
                eff_resolved = ident.resolved
                eff_identity_source = ident.identity_source
            root_for_team = ident.root_session_id or root_id or session_id
            root_role_key = ident.root_role_key or (
                _role_session_key(raw_root_for_role) if raw_root_for_role else None
            )
            root_team = resolve_session_team_name(
                state_root,
                root_for_team,
                project_dir,
                fallback_project_dir=ident.project_dir,
            )
            resolved_ident = _ResolvedIdentity(
                role="teammate",
                agent_type=eff_type,
                agent_name=eff_name,
                agent_name_source=eff_name_source,
                root_session_id=root_for_team,
                root_role_key=root_role_key,
                project_dir=ident.project_dir,
                bootstrapped=False,
                resolved=eff_resolved,
                identity_source=eff_identity_source,
            )
            return (
                _with_resolved_role(
                    payload,
                    "teammate",
                    eff_type,
                    agent_name=eff_name,
                    team_name=root_team,
                ),
                resolved_ident,
            )

        def _scrub_non_lead_payload(
            raw_frame: Mapping[str, Any], target_role: str
        ) -> dict[str, Any]:
            cleaned_frame = dict(raw_frame)
            if target_role != "lead":
                if is_lead_impersonating_value(cleaned_frame.get("agentType")):
                    cleaned_frame.pop("agentType", None)
                if is_lead_impersonating_value(cleaned_frame.get("agentName")):
                    cleaned_frame.pop("agentName", None)
            return cleaned_frame

        if _frame_has_explicit_identity(payload):
            # Preserve explicit stdin identity fields without overriding them,
            # while filling in default teamName for teammate frames when omitted (R33-N1).
            def _explicit_fallback_proj(role_key: str | None) -> str | None:
                if not role_key:
                    return None
                try:
                    return _lookup_session_project_dir(state_root, role_key)
                except (OSError, ValueError, PactHarnessError):
                    return None

            def _payload_with_default_team(
                team_root: str | None, fallback_proj: str | None = None
            ) -> dict[str, Any]:
                updated = dict(payload)
                type_lead_in_frame = is_lead_impersonating_value(
                    updated.get("agentType")
                )
                if type_lead_in_frame or is_lead_impersonating_value(
                    updated.get("agentName")
                ):
                    updated.pop("agentName", None)
                if type_lead_in_frame:
                    updated.pop("agentType", None)
                    if not (
                        isinstance(updated.get("role"), str)
                        and updated["role"].strip()
                    ):
                        updated["role"] = "teammate"
                if (
                    team_root
                    and not (
                        isinstance(updated.get("teamName"), str)
                        and updated["teamName"].strip()
                    )
                    and not (
                        isinstance(updated.get("team_name"), str)
                        and updated["team_name"].strip()
                    )
                ):
                    updated["teamName"] = resolve_session_team_name(
                        state_root,
                        team_root,
                        project_dir,
                        fallback_project_dir=fallback_proj,
                    )
                return updated

            parent_conv = payload.get("parentConversationId")
            agent_type = payload.get("agentType")
            explicit_role = payload.get("role")
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            if raw_stdin_name is not None and is_lead_impersonating_value(raw_stdin_name):
                explicit_name = None
                explicit_name_source: str | None = "explicit_blocked"
            elif raw_stdin_name is not None:
                explicit_name = raw_stdin_name.strip()
                explicit_name_source = "explicit"
            else:
                explicit_name = None
                explicit_name_source = None
            type_is_lead = bool(
                isinstance(agent_type, str)
                and agent_type.strip()
                and is_lead_impersonating_value(agent_type)
            )
            sanitized_explicit_type = (
                None if type_is_lead else _sanitize_teammate_agent_type(agent_type)
            )

            def _teammate_explicit_ident(
                *,
                t_root: str | None,
                t_role_key: str | None,
                t_proj: str | None,
            ) -> _ResolvedIdentity:
                if type_is_lead:
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=None,
                        agent_name=None,
                        agent_name_source="explicit_blocked",
                        root_session_id=t_root,
                        root_role_key=t_role_key,
                        project_dir=t_proj,
                        resolved=False,
                        identity_source="unresolved",
                    )
                return _ResolvedIdentity(
                    role="teammate",
                    agent_type=sanitized_explicit_type,
                    agent_name=explicit_name,
                    agent_name_source=explicit_name_source,
                    root_session_id=t_root,
                    root_role_key=t_role_key,
                    project_dir=t_proj,
                    resolved=(
                        False
                        if explicit_name_source == "explicit_blocked"
                        else bool(sanitized_explicit_type or explicit_name)
                    ),
                    identity_source="stdin_explicit",
                )

            explicit_root_role_key = (
                _role_session_key(raw_root_for_role) if raw_root_for_role else None
            )
            conv_role_key = _role_session_key(raw_conv_for_role or session_id)
            if isinstance(parent_conv, str) and parent_conv.strip():
                p_root = sanitize_session_id(parent_conv)
                p_role_key = _role_session_key(parent_conv)
                p_proj = _explicit_fallback_proj(p_role_key)
                return (
                    _payload_with_default_team(p_root, p_proj),
                    _teammate_explicit_ident(
                        t_root=p_root, t_role_key=p_role_key, t_proj=p_proj
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "teammate":
                t_proj = _explicit_fallback_proj(explicit_root_role_key)
                return (
                    _payload_with_default_team(root_id, t_proj),
                    _teammate_explicit_ident(
                        t_root=root_id,
                        t_role_key=explicit_root_role_key,
                        t_proj=t_proj,
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "unknown":
                return (
                    _scrub_non_lead_payload(payload, "unknown"),
                    _ResolvedIdentity(
                        role="unknown",
                        agent_type=None,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=False,
                        identity_source="unresolved",
                    ),
                )
            if is_lead_agent_type(agent_type):
                return (
                    dict(payload),
                    _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=True,
                        identity_source="stdin_explicit",
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "lead":
                return (
                    dict(payload),
                    _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=True,
                        identity_source="stdin_explicit",
                    ),
                )
            if isinstance(agent_type, str) and agent_type.strip():
                a_proj = _explicit_fallback_proj(explicit_root_role_key)
                return (
                    _payload_with_default_team(root_id, a_proj),
                    _teammate_explicit_ident(
                        t_root=root_id,
                        t_role_key=explicit_root_role_key,
                        t_proj=a_proj,
                    ),
                )
            return (
                _scrub_non_lead_payload(payload, config.default_role),
                _ResolvedIdentity(
                    role=config.default_role,
                    root_session_id=root_id,
                    root_role_key=explicit_root_role_key,
                    resolved=False,
                    identity_source="unresolved",
                ),
            )

        try:
            ident = _resolve_conversation_identity(
                state_root,
                session_id=raw_conv_for_role,
                project_dir=project_dir,
                default_role=config.default_role,
                root_session_id=raw_root_for_role,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
            return (
                _scrub_non_lead_payload(payload, config.default_role),
                _ResolvedIdentity(
                    role=config.default_role,
                    root_session_id=root_id,
                    root_role_key=_role_session_key(raw_root_for_role)
                    if raw_root_for_role
                    else None,
                    resolved=False,
                    identity_source="unresolved",
                ),
            )
        if ident.role == "teammate":
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            if raw_stdin_name is not None and is_lead_impersonating_value(raw_stdin_name):
                ident = replace(ident, agent_name=None, agent_name_source="explicit_blocked")
            elif (
                raw_stdin_name is not None
                and ident.agent_name is None
                and ident.agent_name_source != "explicit_blocked"
            ):
                ident = replace(
                    ident, agent_name=raw_stdin_name.strip(), agent_name_source="explicit"
                )
        session_role_key = _role_session_key(raw_conv_for_role or session_id)
        is_distinct_root = (
            ident.root_role_key != session_role_key
            if ident.root_role_key is not None
            else ident.root_session_id != session_id
        )
        team_hint = (
            resolve_session_team_name(
                state_root,
                ident.root_session_id,
                project_dir,
                fallback_project_dir=ident.project_dir,
            )
            if ident.role == "teammate"
            and ident.root_session_id is not None
            and is_distinct_root
            else None
        )
        return (
            _with_resolved_role(
                payload,
                ident.role,
                ident.agent_type,
                agent_name=ident.agent_name,
                team_name=team_hint,
            ),
            ident,
        )

    def _mark_session_init_complete() -> None:
        try:
            claim_lead_role(
                state_root,
                session_id=raw_conv_for_role,
                project_dir=project_dir,
                mark_session_init=True,
                root_session_id=raw_root_for_role,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: role pin skipped: {exc}")

    def run_late_session_start() -> tuple[list[dict[str, Any]], bool]:
        """Run late SessionStart once after Claim-on-Bootstrap promotes a conversation.

        Returns ``(inject_steps, succeeded)`` so callers only persist
        ``bootstrappedSessionInit=True`` after evaluation succeeds.
        """
        ss_payload = _synthesize_session_start_payload(payload)
        try:
            ss_events = adapter.normalize_events(ss_payload, default_role="lead")
            ss_directives: list[Directive] = []
            for ss_event in ss_events:
                ss_directives.extend(run_eval(ss_event, timeout_s=DEFAULT_WARM_TIMEOUT_S))
        except Exception as exc:  # noqa: BLE001 -- late SessionStart fails open
            _stderr_log(
                err_stream,
                f"pact-antigravity: late SessionStart evaluation error: {exc}",
            )
            return [], False
        for ss_event in ss_events:
            _mirror_session_team(state_root, ss_event, stderr=err_stream)
        ss_visible = visible_directives(ss_directives, config)
        return directives_to_inject_steps(ss_visible), True

    # ── SessionStart ─────────────────────────────────────────────────────────
    if hook_event == "SessionStart":
        try:
            write_activation_record(state_root, config)
        except (OSError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: activation record error: {exc}")

        if not _any_gate_active(config):
            return {}, None

        effective_payload, ident = resolve_effective_payload()
        effective_role = ident.role

        # Quiet non-PACT SessionStart: when resolved role is "unknown", do not
        # invoke session_init (avoids _UNKNOWN_ROLE_NOTICE spam and avoids
        # touching .claude/CLAUDE.md or mirroring a team).
        if effective_role == "unknown":
            return {}, None

        should_pin_lead_init = (
            effective_role == "lead"
            and not is_deterministic_subagent
        )
        if should_pin_lead_init:
            try:
                claim_lead_role(
                    state_root,
                    session_id=raw_conv_for_role,
                    project_dir=project_dir,
                    mark_session_init=False,
                    root_session_id=raw_root_for_role,
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role pin skipped: {exc}")

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives: list[Directive] = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- SessionStart fails open
            _stderr_log(err_stream, f"pact-antigravity: SessionStart evaluation error: {exc}")
            return {}, None

        if should_pin_lead_init:
            _mark_session_init_complete()

        # Mirror the session team after session_init has persisted
        # pact-session-context.json so the mirrored team name aligns with SSOT.
        for event in events:
            _mirror_session_team(state_root, event, stderr=err_stream)

        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        board_steps, ack_cb = _drain_board_messages(
            state_root,
            project_dir=project_dir,
            fallback_project_dir=ident.project_dir,
            board_session_id=ident.root_session_id or session_id,
            role=effective_role,
            agent_type=ident.agent_type,
            agent_name=ident.agent_name,
            agent_name_source=ident.agent_name_source,
            resolved=ident.resolved,
            identity_source=ident.identity_source,
            stderr=err_stream,
        )
        steps.extend(board_steps)
        return ({"injectSteps": steps} if steps else {}), ack_cb

    # ── PreInvocation ────────────────────────────────────────────────────────
    if hook_event == "PreInvocation":
        if not _any_gate_active(config):
            return {}, None

        # Claim-on-Bootstrap (prompt trigger): check /pact-bootstrap BEFORE
        # resolve_effective_payload() consults spawn windows so a direct
        # PreInvocation("/pact-bootstrap") without prior teammate pinning is not
        # misclassified by another session's active spawn window. Deterministic
        # subagents (conversationId != rootConversationId) and already-pinned
        # teammates are NEVER promoted to lead.
        late_steps: list[dict[str, Any]] = []
        bootstrap_prompt_claimed = False
        ident: _ResolvedIdentity
        if (
            not is_deterministic_subagent
            and not _frame_has_explicit_identity(payload)
            and _is_bootstrap_prompt_trigger(payload)
        ):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, raw_conv_for_role or session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=raw_conv_for_role,
                        project_dir=project_dir,
                        mark_session_init=False,
                        root_session_id=raw_root_for_role,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    _stderr_log(err_stream, f"pact-antigravity: bootstrap claim skipped: {exc}")
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_prompt_claimed = True
                    preserved_proj: str | None = _normalize_project_key(project_dir)
                    if preserved_proj is None:
                        try:
                            preserved_proj = _lookup_session_project_dir(
                                state_root,
                                _role_session_key(raw_conv_for_role or session_id),
                            )
                        except (OSError, ValueError, PactHarnessError):
                            preserved_proj = None
                    ident = _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=_role_session_key(
                            raw_root_for_role or raw_conv_for_role or session_id
                        ),
                        project_dir=preserved_proj,
                        resolved=True,
                        identity_source="lead_claim",
                    )
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        init_steps, late_ok = run_late_session_start()
                        late_steps.extend(init_steps)
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_prompt_claimed:
            effective_payload, ident = resolve_effective_payload()

        def _drain_turn_delivery_steps() -> tuple[
            list[dict[str, Any]], Callable[[], None] | None
        ]:
            # R47-C-S1 / R68-Cold-S3: defer both pending-queue drain and MCP board
            # drain until the turn is known NOT to terminate, and defer acknowledging
            # both until stdout flushes in run_cli_hook().
            pending_ack: Callable[[], None] | None = None
            try:
                pending_steps, pending_ack = _drain_pending_steps_with_ack(
                    state_root, pending_session_id, stderr=err_stream
                )
            except UnsafeStatePathError as exc:
                _stderr_log(err_stream, f"pact-antigravity: pending queue refused: {exc}")
                pending_steps = []
            except OSError as exc:
                _stderr_log(err_stream, f"pact-antigravity: pending queue error: {exc}")
                pending_steps = []
            board_steps, board_ack = _drain_board_messages(
                state_root,
                project_dir=project_dir,
                fallback_project_dir=ident.project_dir,
                board_session_id=ident.root_session_id or session_id,
                role=ident.role,
                agent_type=ident.agent_type,
                agent_name=ident.agent_name,
                agent_name_source=ident.agent_name_source,
                resolved=ident.resolved,
                identity_source=ident.identity_source,
                stderr=err_stream,
            )
            return (
                [*pending_steps, *late_steps, *board_steps],
                _combine_ack_callbacks(pending_ack, board_ack, stderr=err_stream),
            )

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            _stderr_log(err_stream, f"pact-antigravity: PreInvocation normalize error: {exc}")
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        if not events:
            # invocationNum > 0: drained PostToolUse/PreToolUse + board steps only
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        try:
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            _stderr_log(err_stream, f"pact-antigravity: PreInvocation evaluation error: {exc}")
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        visible = visible_directives(directives, config)
        directive_steps = directives_to_inject_steps(visible)

        refusals = [d for d in visible if d.kind in ("deny", "block")]
        enforced = next(
            (d for d in refusals if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced is not None:
            reason = _sanitize_reason(
                enforced.reason,
                bound=BLOCK_REASON_MAX_CHARS,
                fallback="Blocked by PACT policy.",
            )
            # When terminating the invocation, the model never executes this turn:
            # neither drain_pending_steps nor _drain_board_messages ran, leaving
            # antigravity-pending-<session>.jsonl and unread board messages intact
            # on disk; re-queue any late SessionStart steps for the next active turn.
            if late_steps:
                _enqueue_pending_safe(
                    state_root, pending_session_id, late_steps, stderr=err_stream
                )
            terminate_steps = [
                *directive_steps,
                {"errorMessage": {"userMessage": reason}},
            ]
            return (
                _build_invocation_response(
                    "PreInvocation", steps=terminate_steps, termination_behavior="terminate"
                ),
                None,
            )

        for shadowed in refusals:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )

        combined_steps, ack_cb = _drain_turn_delivery_steps()
        return (
            _build_invocation_response(
                "PreInvocation", steps=[*combined_steps, *directive_steps]
            ),
            ack_cb,
        )

    # ── PostInvocation (F-16) ────────────────────────────────────────────────
    if hook_event == "PostInvocation":
        if not _any_gate_active(config):
            return {}, None

        _effective_payload, ident = resolve_effective_payload()
        pending_ack: Callable[[], None] | None = None
        try:
            steps, pending_ack = _drain_pending_steps_with_ack(
                state_root, pending_session_id, stderr=err_stream
            )
        except UnsafeStatePathError as exc:
            _stderr_log(err_stream, f"pact-antigravity: pending queue refused: {exc}")
            steps = []
        except OSError as exc:
            _stderr_log(err_stream, f"pact-antigravity: pending queue error: {exc}")
            steps = []

        board_steps, board_ack = _drain_board_messages(
            state_root,
            project_dir=project_dir,
            fallback_project_dir=ident.project_dir,
            board_session_id=ident.root_session_id or session_id,
            role=ident.role,
            agent_type=ident.agent_type,
            agent_name=ident.agent_name,
            agent_name_source=ident.agent_name_source,
            resolved=ident.resolved,
            identity_source=ident.identity_source,
            stderr=err_stream,
        )
        steps.extend(board_steps)
        return (
            _build_invocation_response(
                "PostInvocation", steps=steps, termination_behavior=""
            ),
            _combine_ack_callbacks(pending_ack, board_ack, stderr=err_stream),
        )

    # ── PreToolUse ───────────────────────────────────────────────────────────
    if hook_event == "PreToolUse":
        if not _any_gate_active(config):
            return {"decision": "allow"}, None

        tool_call = payload.get("toolCall")
        native_tool = (
            tool_call.get("name")
            if isinstance(tool_call, Mapping) and isinstance(tool_call.get("name"), str)
            else None
        )
        raw_tool_args = (
            tool_call.get("args")
            if isinstance(tool_call, Mapping) and isinstance(tool_call.get("args"), Mapping)
            else {}
        )

        # Claim-on-Bootstrap (skills/pact-bootstrap/SKILL.md or lookup_skill
        # trigger): check BEFORE resolve_effective_payload() consults spawn
        # windows (symmetric with PreInvocation) so an unpinned lead tab is not
        # misclassified by another session's active 5s spawn window. Deterministic
        # subagents and already-persisted immutable teammates are never promoted.
        bootstrap_read_claimed = False
        if (
            not is_deterministic_subagent
            and not _frame_has_explicit_identity(payload)
            and _is_bootstrap_read_trigger(
                payload,
                plugin_root=config.plugin_root,
                project_dir=project_dir,
                config_dir=config.config_dir,
            )
        ):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, raw_conv_for_role or session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=raw_conv_for_role,
                        project_dir=project_dir,
                        mark_session_init=False,
                        root_session_id=raw_root_for_role,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    _stderr_log(err_stream, f"pact-antigravity: bootstrap claim skipped: {exc}")
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_read_claimed = True
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        late_steps, late_ok = run_late_session_start()
                        _enqueue_pending_safe(
                            state_root, pending_session_id, late_steps, stderr=err_stream
                        )
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_read_claimed:
            effective_payload, _ident = resolve_effective_payload()

        pin_enforced = should_enforce("pin_caps_gate", config) or should_enforce(
            "pin_staleness_gate", config
        )
        pin_shadowed = (
            mode_of("pin_caps_gate", config) == "shadow"
            or mode_of("pin_staleness_gate", config) == "shadow"
        )
        want_claude_sim = pin_enforced or pin_shadowed
        try:
            try:
                events = adapter.normalize_events(
                    effective_payload,
                    default_role=config.default_role,
                    simulate_claude_md=want_claude_sim,
                )
            except ClaudeMdSimulationError as exc:
                _stderr_log(
                    err_stream, f"pact-antigravity: PreToolUse evaluation error: {exc}"
                )
                if pin_enforced:
                    return (
                        {
                            "decision": "deny",
                            "reason": _sanitize_reason(
                                f"PACT harness unavailable: {exc}",
                                fallback="PACT harness unavailable.",
                            ),
                        },
                        None,
                    )
                if pin_shadowed:
                    shadow_rule = (
                        "pin_caps_gate"
                        if mode_of("pin_caps_gate", config) == "shadow"
                        else "pin_staleness_gate"
                    )
                    _log_shadow_safe(
                        state_root,
                        hook_event=hook_event,
                        session_id=session_id,
                        directive=Directive.deny(
                            f"PACT harness unavailable: {exc}", rule=shadow_rule
                        ),
                        tool_name=native_tool,
                        stderr=err_stream,
                    )
                events = adapter.normalize_events(
                    effective_payload,
                    default_role=config.default_role,
                    simulate_claude_md=False,
                )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- fail-closed if any gate is enforced
            _stderr_log(err_stream, f"pact-antigravity: PreToolUse evaluation error: {exc}")
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return (
                    {
                        "decision": "deny",
                        "reason": _sanitize_reason(
                            f"PACT harness unavailable: {exc}",
                            fallback="PACT harness unavailable.",
                        ),
                    },
                    None,
                )
            if mode_of(HARNESS_FAILURE_RULE, config) == "shadow":
                _log_shadow_safe(
                    state_root,
                    hook_event=hook_event,
                    session_id=session_id,
                    directive=Directive.deny(
                        f"PACT harness unavailable: {exc}", rule=HARNESS_FAILURE_RULE
                    ),
                    tool_name=native_tool,
                    stderr=err_stream,
                )
            return {"decision": "allow"}, None

        visible = visible_directives(directives, config)

        # Return enforced denials BEFORE optional side-effect writes so disk/queue
        # faults can never delay or disrupt a hard denial.
        denials = [d for d in visible if d.kind == "deny"]
        enforced_deny = next(
            (d for d in denials if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_deny is not None:
            return (
                {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        enforced_deny.reason,
                        bound=DENY_REASON_MAX_CHARS,
                        fallback="Blocked by PACT policy.",
                    ),
                },
                None,
            )

        is_lead_spawn = (
            native_tool in ("invoke_subagent", "swarm")
            and canonicalize_tool(native_tool, raw_tool_args) == "Agent"
            and any(event.actor.role == "lead" for event in events)
        )

        # Render any visible Directive(kind="ask") directly without gating on
        # should_enforce (Directive.ask carries no gate/rule, and per DSH G-16 /
        # W-APR-2 an ask is never downgraded to allow when PACT is active).
        # Do NOT open a spawn window on "ask": the user may reject the prompt.
        asks = [d for d in visible if d.kind == "ask"]
        if asks:
            pending_steps = directives_to_inject_steps(visible)
            _enqueue_pending_safe(
                state_root, pending_session_id, pending_steps, stderr=err_stream
            )
            for shadowed in denials:
                _log_shadow_safe(
                    state_root,
                    hook_event=hook_event,
                    session_id=session_id,
                    directive=shadowed,
                    tool_name=native_tool,
                    stderr=err_stream,
                )
            result: dict[str, Any] = {"decision": "ask"}
            if asks[0].reason:
                cleaned_reason = _sanitize_reason(
                    asks[0].reason, bound=DENY_REASON_MAX_CHARS
                )
                if cleaned_reason:
                    result["reason"] = cleaned_reason
            return result, None

        # Allowed call: record spawn window if lead is invoking invoke_subagent or swarm(add),
        # queue advisories, and log shadowed denials.
        if is_lead_spawn:
            _record_spawn_window_safe(
                state_root,
                lead_session_id=raw_conv_for_role or session_id,
                project_dir=project_dir,
                agent_type=_unambiguous_spawn_agent_type(events),
                stderr=err_stream,
            )

        pending_steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(
            state_root, pending_session_id, pending_steps, stderr=err_stream
        )

        for shadowed in denials:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                tool_name=native_tool,
                stderr=err_stream,
            )

        return {"decision": "allow"}, None

    # ── PostToolUse ──────────────────────────────────────────────────────────
    if hook_event == "PostToolUse":
        if not _any_gate_active(config):
            return {}, None

        effective_payload, ident = resolve_effective_payload()

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PostToolUse fails open
            _stderr_log(err_stream, f"pact-antigravity: PostToolUse normalize error: {exc}")
            return {}, None

        # Extract child conversation UUIDs from parent PostToolUse(invoke_subagent|swarm(add))
        # result and upgrade antigravity-roles.json for lazy child re-resolution (F-08 / Probe D2).
        post_tool_call = payload.get("toolCall")
        post_native = (
            post_tool_call.get("name")
            if isinstance(post_tool_call, Mapping) and isinstance(post_tool_call.get("name"), str)
            else None
        )
        post_raw_args = (
            post_tool_call.get("args")
            if isinstance(post_tool_call, Mapping) and isinstance(post_tool_call.get("args"), Mapping)
            else {}
        )
        if (
            post_native in ("invoke_subagent", "swarm")
            and canonicalize_tool(post_native, post_raw_args) == "Agent"
            and any(event.kind == "tool.post" and event.actor.role == "lead" for event in events)
        ):
            _record_spawned_children_safe(
                state_root,
                root_session_id=(
                    raw_root_for_role
                    or raw_conv_for_role
                    or ident.root_session_id
                    or session_id
                ),
                child_specs=_extract_subagent_specs(post_raw_args),
                result_text=payload.get("result"),
                project_dir=project_dir,
                stderr=err_stream,
            )

        # Mirror newly spawned specialists BEFORE running PostToolUse hooks so
        # unmodified bootstrap_marker_writer observes `secretary` in members[] /
        # inboxes/ and stamps bootstrap-complete. Do NOT refresh the spawn window
        # post-completion so a finished subagent call cannot hijack a subsequent
        # top-level conversation in the same workspace.
        for event in events:
            _mirror_spawned_member(state_root, event, stderr=err_stream)

        try:
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- PostToolUse fails open
            _stderr_log(err_stream, f"pact-antigravity: PostToolUse evaluation error: {exc}")
            return {}, None

        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, pending_session_id, steps, stderr=err_stream)
        return {}, None

    # ── Stop ─────────────────────────────────────────────────────────────────
    if hook_event == "Stop":
        if not _any_gate_active(config):
            return {"decision": "allow"}, None

        continuation_active = payload.get("continuationActive") is True
        raw_reason = payload.get("terminationReason")
        termination_reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
        effective_payload, _ident = resolve_effective_payload()
        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- Stop fails open
            _stderr_log(err_stream, f"pact-antigravity: Stop evaluation error: {exc}")
            return {"decision": "allow"}, None

        visible = visible_directives(directives, config)
        # Queue any inject/notify advisories emitted on Stop for the next invocation.
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, pending_session_id, steps, stderr=err_stream)

        # Gate {"decision": "continue"} strictly on not continuationActive AND
        # terminationReason in ("", "NO_TOOL_CALL") (F-03 / Probe B).
        if continuation_active or termination_reason not in _STOP_CONTINUE_REASONS:
            return {"decision": "allow"}, None

        blocks = [d for d in visible if d.kind == "block"]
        enforced_block = next(
            (d for d in blocks if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_block is not None:
            return (
                {
                    "decision": "continue",
                    "reason": _sanitize_reason(
                        enforced_block.reason,
                        bound=BLOCK_REASON_MAX_CHARS,
                        fallback="PACT requires continuation.",
                    ),
                },
                None,
            )

        for shadowed in blocks:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )
        return {"decision": "allow"}, None

    # Unknown / unsupported event -> safe empty protojson
    _stderr_log(
        err_stream, f"pact-antigravity: ignoring unsupported hookEventName {hook_event!r}"
    )
    return {}, None


def handle_hook_payload(
    payload: Mapping[str, Any],
    config: BridgeConfig,
    *,
    evaluator: Evaluator | None = None,
    stderr: TextIO | None = None,
) -> dict[str, Any]:
    """Process one Antigravity hook stdin JSON payload and return strict protojson."""
    result, ack_cb = _handle_hook_with_ack(
        payload, config, evaluator=evaluator, stderr=stderr
    )
    if ack_cb is not None:
        ack_cb()
    return result


# ─── CLI entrypoint ──────────────────────────────────────────────────────────


_CLI_EVENT_HINTS: frozenset[str] = frozenset(
    {
        "SessionStart",
        "PreInvocation",
        "PostInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }
)


class _BridgeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser routing usage/errors to injected streams without touching sys.stderr (R9-N1)."""

    def __init__(
        self,
        *args: Any,
        out_stream: TextIO,
        err_stream: TextIO,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._out_stream = out_stream
        self._err_stream = err_stream

    def _print_message(self, message: str, file: Any = None) -> None:
        if not message:
            return
        if file is sys.stdout or file is self._out_stream:
            self._out_stream.write(message)
            self._out_stream.flush()
            return
        for line in message.splitlines():
            cleaned = sanitize_directive_text(
                _redact_secrets(line), bound=DENY_REASON_MAX_CHARS
            )
            if cleaned:
                _stderr_log(self._err_stream, cleaned)


def _build_cli_parser(
    *,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
) -> argparse.ArgumentParser:
    parser = _BridgeArgumentParser(
        prog="pact-antigravity-hook",
        description="Run one Antigravity hooks.json event through the PACT harness.",
        allow_abbrev=False,
        out_stream=out_stream if out_stream is not None else sys.stdout,
        err_stream=err_stream if err_stream is not None else sys.stderr,
    )
    parser.add_argument("--config", metavar="PATH", help="path to pact-config.json")
    parser.add_argument("--plugin-root", metavar="DIR", help="override vendored PACT root")
    parser.add_argument("--state-root", metavar="DIR", help="override PACT state root")
    parser.add_argument("--python", metavar="PATH", help="override Python interpreter")
    parser.add_argument("--warm-socket", metavar="PATH", help="override warm worker socket path")
    parser.add_argument(
        "--event",
        metavar="NAME",
        help="optional Antigravity hookEventName hint for fail-closed stdin handling",
    )
    return parser


def _write_json_line(stream: TextIO, obj: Mapping[str, Any]) -> None:
    stream.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    stream.flush()


def _normalized_hook_event_name(payload: Mapping[str, Any]) -> str:
    raw = payload.get("hookEventName")
    return raw.strip() if isinstance(raw, str) else ""


def _prefix_indicates_pretooluse(prefix: str) -> bool:
    """Return True when the leading stdin prefix identifies a PreToolUse frame."""
    return bool(_PRETOOLUSE_HINT_RE.search(prefix))


def _prefix_indicates_stop(prefix: str) -> bool:
    """Return True when the leading stdin prefix identifies a Stop frame."""
    return bool(_STOP_HINT_RE.search(prefix))


def _empty_response_for(event_name: str) -> dict[str, Any]:
    """Return the safe empty protojson response for a non-PreToolUse hook event."""
    if event_name == "Stop":
        return {"decision": "allow"}
    return {}


_CLI_VALUE_OPTIONS: dict[str, str] = {
    "--config": "config",
    "--plugin-root": "plugin_root",
    "--state-root": "state_root",
    "--python": "python",
    "--warm-socket": "warm_socket",
    "--event": "event",
}


_CLI_OVERRIDE_SPECS: dict[str, tuple[str, bool, bool, bool, bool]] = {
    "--state-root": ("state_root", True, True, False, True),
    "--warm-socket": ("warm_socket", True, True, True, True),
    "--plugin-root": ("plugin_root", True, True, False, True),
    "--python": ("python", False, False, False, False),
}


def _validate_cli_override_value(flag: str, raw_val: str) -> str | None:
    """Validate one CLI path/python override value; return error string or None."""
    spec = _CLI_OVERRIDE_SPECS.get(flag)
    if spec is None:
        return None
    label, reject_dots, reject_sym, reject_parent_sym, require_abs = spec
    try:
        _assert_no_control_chars_in_path(raw_val, label)
        if raw_val.strip():
            if flag == "--python":
                _normalize_python_setting(raw_val)
            else:
                _optional_path(
                    raw_val,
                    label,
                    reject_dot_segments=reject_dots,
                    reject_symlink=reject_sym,
                    reject_parent_symlink=reject_parent_sym,
                    require_absolute=require_abs,
                )
    except (OSError, ValueError, RuntimeError) as exc:
        return str(exc)
    return None


def _validate_cli_config_value(raw_val: str) -> str | None:
    """Validate one CLI ``--config`` path identically to ``load_bridge_config`` (R22-B1 / R50-C-S2)."""
    if not raw_val.strip():
        return "missing or empty --config path"
    try:
        _assert_no_control_chars_in_path(raw_val, "config")
        expanded = _expand_path_strict(raw_val, label="config")
        _assert_no_control_chars_in_path(str(expanded), "config")
    except (OSError, ValueError, RuntimeError) as exc:
        return f"invalid --config path: {exc}"
    return None


@dataclass(frozen=True, slots=True)
class _CliArgvScan:
    """Single-pass strict scan result for Antigravity hook CLI argv (R11-B1 / R20-S3 / R22-B1 SSOT)."""

    found: dict[str, str | None]
    config_dangling: bool
    saw_help: bool
    has_error: bool
    override_error: str | None = None
    config_error: str | None = None


def _is_option_like_token(token: str, option_map: Mapping[str, str]) -> bool:
    if token in option_map or token.startswith("-"):
        return True
    return any(token.startswith(flag + "=") for flag in option_map)


def _scan_cli_argv(raw_argv: Sequence[str]) -> _CliArgvScan:
    """Single-pass strict scanner for Antigravity hook argv (F-25 / R9-B1 / R11-B1 / R20-S3 / R22-B1).

    Never consumes another option-like token starting with ``"-"`` as the value
    of a preceding option (e.g. ``--config --event PreToolUse``,
    ``--state-root --event PreToolUse``, ``--config --help``). Any dangling,
    empty/blank, unexpandable, or control-char-contaminated ``--config``
    anywhere in ``raw_argv`` (even if followed by ``--help`` or a later valid
    ``--config``) sets sticky ``config_dangling = True``, clears ``config``,
    records ``config_error``, and marks ``has_error = True``.
    Any dangling or invalid ``--state-root`` / ``--warm-socket`` / ``--plugin-root``
    / ``--python`` occurrence before ``"--"`` (even if shadowed by a later valid
    occurrence) sets sticky ``override_error`` and ``has_error = True`` so healthy
    ``run_cli_hook`` matches the pure-stdlib shim 1:1 even under ``mode="off"``.
    """
    found: dict[str, str | None] = {dest: None for dest in _CLI_VALUE_OPTIONS.values()}
    config_dangling = False
    config_error: str | None = None
    saw_help = False
    has_error = False
    override_error: str | None = None
    idx = 0
    total = len(raw_argv)
    while idx < total:
        token = raw_argv[idx]
        if token == "--":
            if idx + 1 < total:
                has_error = True
            break
        if token in ("-h", "--help"):
            saw_help = True
            idx += 1
            continue
        if token in _CLI_VALUE_OPTIONS:
            dest = _CLI_VALUE_OPTIONS[token]
            if idx + 1 < total and not _is_option_like_token(
                raw_argv[idx + 1], _CLI_VALUE_OPTIONS
            ):
                val = raw_argv[idx + 1]
                if dest == "config":
                    cfg_err = _validate_cli_config_value(val)
                    if cfg_err is not None:
                        config_dangling = True
                        found["config"] = None
                        has_error = True
                        if config_error is None:
                            config_error = cfg_err
                    elif not config_dangling:
                        found["config"] = val
                else:
                    found[dest] = val
                    err = _validate_cli_override_value(token, val)
                    if err is not None:
                        has_error = True
                        if override_error is None:
                            override_error = err
                idx += 2
                continue
            has_error = True
            if dest == "config":
                config_dangling = True
                found["config"] = None
                if config_error is None:
                    config_error = "missing or empty --config path"
            elif token in _CLI_OVERRIDE_SPECS and override_error is None:
                override_error = f"missing value for {token}"
            idx += 1
            continue
        matched_eq = False
        for flag, dest in _CLI_VALUE_OPTIONS.items():
            prefix = flag + "="
            if token.startswith(prefix):
                matched_eq = True
                val = token[len(prefix) :]
                if dest == "config":
                    cfg_err = _validate_cli_config_value(val)
                    if cfg_err is not None:
                        config_dangling = True
                        found["config"] = None
                        has_error = True
                        if config_error is None:
                            config_error = cfg_err
                    elif not config_dangling:
                        found["config"] = val
                else:
                    found[dest] = val
                    err = _validate_cli_override_value(flag, val)
                    if err is not None:
                        has_error = True
                        if override_error is None:
                            override_error = err
                break
        if not matched_eq:
            has_error = True
        idx += 1

    if config_dangling:
        found["config"] = None
    return _CliArgvScan(
        found=found,
        config_dangling=config_dangling,
        saw_help=saw_help,
        has_error=has_error,
        override_error=override_error,
        config_error=config_error,
    )


def is_clean_hook_help_request(raw_argv: Sequence[str]) -> bool:
    """Return True iff ``raw_argv`` requests ``-h``/``--help`` with zero CLI option errors (R11-B1)."""
    scan = _scan_cli_argv(raw_argv)
    return bool(scan.saw_help and not scan.has_error)


def _extract_pre_parse_hints(
    raw_argv: Sequence[str], *, event_hint: str | None = None
) -> tuple[str, argparse.Namespace]:
    """Scan ``raw_argv`` before argparse runs so errors and malformed help fail closed (F-25 / R9-B1 / R11-B1 / R20-S3 / R22-B1)."""
    scan = _scan_cli_argv(raw_argv)
    ns_dict: dict[str, Any] = dict(scan.found)
    ns_dict["config_dangling"] = scan.config_dangling
    ns_dict["config_error"] = scan.config_error
    ns_dict["saw_help"] = scan.saw_help
    ns_dict["has_error"] = scan.has_error
    ns_dict["override_error"] = scan.override_error

    raw_hint = event_hint if event_hint is not None else scan.found["event"]
    resolved_hint = (
        raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else ""
    )
    return resolved_hint, argparse.Namespace(**ns_dict)


def _peek_event_hint_from_stdin(
    in_stream: TextIO, *, stdin_explicit: bool
) -> str:
    """Safely peek bounded stdin on argparse failure to infer PreToolUse / Stop (R9-B1)."""
    if not stdin_explicit:
        try:
            if in_stream.isatty():
                return ""
        except Exception:  # noqa: BLE001 -- defensive against custom stream objects
            pass

    raw_buf = getattr(in_stream, "buffer", None)
    text_for_json: str | None = None
    head_prefix = ""
    if raw_buf is not None and callable(getattr(raw_buf, "read", None)):
        try:
            raw_bytes = raw_buf.read(MAX_STDIN_BYTES + 1)
        except OSError:
            return ""
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = str(raw_bytes).encode("utf-8", errors="replace")
        head_prefix = bytes(raw_bytes[:_STDIN_PREFIX_BYTES]).decode(
            "utf-8", errors="replace"
        )
        if len(raw_bytes) <= MAX_STDIN_BYTES:
            text_for_json = bytes(raw_bytes).decode("utf-8", errors="replace")
    else:
        try:
            raw_text = in_stream.read(MAX_STDIN_BYTES + 1)
        except (OSError, UnicodeError, ValueError):
            return ""
        if not isinstance(raw_text, str):
            raw_text = str(raw_text)
        head_prefix = raw_text[:_STDIN_PREFIX_BYTES]
        if len(raw_text) <= MAX_STDIN_BYTES:
            text_for_json = raw_text

    if text_for_json and text_for_json.strip():
        try:
            parsed = json.loads(text_for_json)
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, dict):
            ev_name = _normalized_hook_event_name(parsed)
            if ev_name:
                return ev_name

    if _prefix_indicates_pretooluse(head_prefix):
        return "PreToolUse"
    if _prefix_indicates_stop(head_prefix):
        return "Stop"
    return ""


def _resolve_cli_override(
    cli_value: Any, base_value: Any, *, label: str
) -> Any:
    """Resolve one CLI path/python override, preserving valid POSIX trailing spaces."""
    if cli_value is None:
        return base_value
    raw_text = str(cli_value)
    _assert_no_control_chars_in_path(raw_text, label)
    if not raw_text.strip():
        return base_value
    return raw_text


def _load_effective_config(args: argparse.Namespace) -> BridgeConfig:
    if getattr(args, "config_dangling", False):
        raise ValueError(
            str(getattr(args, "config_error", None) or "missing or empty --config path")
        )
    override_err = getattr(args, "override_error", None)
    if override_err:
        raise ValueError(str(override_err))
    if args.config is not None:
        if not isinstance(args.config, str) or not args.config.strip():
            raise ValueError("empty --config path")
        base = load_bridge_config(args.config)
    else:
        base = BridgeConfig()
    return BridgeConfig(
        mode=base.mode,
        enforce_gates=base.enforce_gates,
        gates=base.gates,
        default_role=base.default_role,
        plugin_root=_resolve_cli_override(
            args.plugin_root, base.plugin_root, label="plugin_root"
        ),
        state_root=_resolve_cli_override(
            args.state_root, base.state_root, label="state_root"
        ),
        python=_resolve_cli_override(args.python, base.python, label="python"),
        warm_socket=_resolve_cli_override(
            args.warm_socket, base.warm_socket, label="warm_socket"
        ),
        warm_worker=base.warm_worker,
        config_dir=base.config_dir,
    )


def _emit_pretooluse_stdin_failure(
    args: argparse.Namespace,
    reason_detail: str,
    *,
    out_stream: TextIO,
    err_stream: TextIO,
) -> int:
    """Emit fail-closed deny on PreToolUse stdin failures whenever any gate is enforced."""
    try:
        config = _load_effective_config(args)
    except Exception as exc:  # noqa: BLE001 -- fail closed on any config/recursion error
        _stderr_log(err_stream, f"pact-antigravity: configuration error: {exc}")
        exc_text = str(exc)
        reason_text = (
            f"PACT harness unavailable: {reason_detail}"
            if exc_text == reason_detail
            else f"PACT harness unavailable: {reason_detail} ({exc_text})"
        )
        _write_json_line(
            out_stream,
            {
                "decision": "deny",
                "reason": _sanitize_reason(
                    reason_text,
                    fallback="PACT harness unavailable.",
                ),
            },
        )
        return 0
    if any_gate_enforced(config) or should_enforce(HARNESS_FAILURE_RULE, config):
        _write_json_line(
            out_stream,
            {
                "decision": "deny",
                "reason": _sanitize_reason(
                    f"PACT harness unavailable: {reason_detail}",
                    fallback="PACT harness unavailable.",
                ),
            },
        )
        return 0
    _write_json_line(out_stream, {"decision": "allow"})
    return 0


def run_cli_hook(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    event_hint: str | None = None,
) -> int:
    """CLI entrypoint for Antigravity hooks.json command handlers.

    Reads one bounded JSON hook payload from ``stdin``, evaluates it through the
    bridge, writes strict single-line protojson to ``stdout``, and returns 0 so
    Antigravity applies explicit decisions rather than failing open on non-zero
    exit codes. When ``PreToolUse`` is identified via ``event_hint`` / ``--event``
    or the leading stdin prefix, oversized or malformed stdin fails closed with
    ``{"decision": "deny", ...}`` whenever any gate is enforced.
    """
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    pre_event_hint, pre_hint_ns = _extract_pre_parse_hints(
        raw_argv, event_hint=event_hint
    )

    if (
        pre_hint_ns.config_dangling
        or pre_hint_ns.override_error
        or (pre_hint_ns.saw_help and pre_hint_ns.has_error)
    ):
        detail = (
            str(
                getattr(pre_hint_ns, "config_error", None)
                or "missing or empty --config path"
            )
            if pre_hint_ns.config_dangling
            else (
                str(pre_hint_ns.override_error)
                if pre_hint_ns.override_error
                else "invalid hook arguments"
            )
        )
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        effective_pre_event = pre_event_hint
        if effective_pre_event not in _CLI_EVENT_HINTS:
            peeked_event = _peek_event_hint_from_stdin(
                in_stream, stdin_explicit=stdin is not None
            )
            if peeked_event:
                effective_pre_event = peeked_event
        if effective_pre_event == "PreToolUse":
            return _emit_pretooluse_stdin_failure(
                pre_hint_ns,
                detail,
                out_stream=out_stream,
                err_stream=err_stream,
            )
        _write_json_line(out_stream, _empty_response_for(effective_pre_event))
        return 0

    parser = _build_cli_parser(out_stream=out_stream, err_stream=err_stream)
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        if code == 0:
            return 0
        effective_pre_event = pre_event_hint
        if effective_pre_event not in _CLI_EVENT_HINTS:
            peeked_event = _peek_event_hint_from_stdin(
                in_stream, stdin_explicit=stdin is not None
            )
            if peeked_event:
                effective_pre_event = peeked_event
        if effective_pre_event == "PreToolUse":
            return _emit_pretooluse_stdin_failure(
                pre_hint_ns,
                "invalid hook arguments",
                out_stream=out_stream,
                err_stream=err_stream,
            )
        _write_json_line(out_stream, _empty_response_for(effective_pre_event))
        return 0

    setattr(args, "config_dangling", bool(getattr(pre_hint_ns, "config_dangling", False)))
    setattr(args, "config_error", getattr(pre_hint_ns, "config_error", None))
    setattr(args, "override_error", getattr(pre_hint_ns, "override_error", None))

    raw_hint = event_hint if event_hint is not None else getattr(args, "event", None)
    resolved_event_hint = (
        raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else ""
    )

    def _effective_non_pretool_event(prefix: str) -> str:
        if resolved_event_hint in _CLI_EVENT_HINTS:
            return resolved_event_hint
        if _prefix_indicates_stop(prefix):
            return "Stop"
        return resolved_event_hint

    raw_buf = getattr(in_stream, "buffer", None)
    if raw_buf is not None and callable(getattr(raw_buf, "read", None)):
        try:
            raw_bytes = raw_buf.read(MAX_STDIN_BYTES + 1)
        except OSError as exc:
            detail = f"stdin read error: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, _empty_response_for(resolved_event_hint))
            return 0
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = str(raw_bytes).encode("utf-8", errors="replace")
        head_prefix = bytes(raw_bytes[:_STDIN_PREFIX_BYTES]).decode(
            "utf-8", errors="replace"
        )
        is_pretooluse_hint = (
            resolved_event_hint == "PreToolUse"
            or _prefix_indicates_pretooluse(head_prefix)
        )
        if len(raw_bytes) > MAX_STDIN_BYTES:
            detail = f"stdin payload exceeds {MAX_STDIN_BYTES} bytes"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0
        try:
            raw_stdin = bytes(raw_bytes).decode("utf-8")
        except UnicodeError as exc:
            detail = f"invalid UTF-8 in stdin payload: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0
    else:
        try:
            raw_stdin = in_stream.read(MAX_STDIN_BYTES + 1)
        except (OSError, UnicodeError) as exc:
            detail = f"stdin read error: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, _empty_response_for(resolved_event_hint))
            return 0

        head_prefix = raw_stdin[:_STDIN_PREFIX_BYTES]
        is_pretooluse_hint = (
            resolved_event_hint == "PreToolUse"
            or _prefix_indicates_pretooluse(head_prefix)
        )

        try:
            encoded_len = len(raw_stdin.encode("utf-8"))
        except UnicodeError as exc:
            detail = f"invalid UTF-8 in stdin payload: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

        if len(raw_stdin) > MAX_STDIN_BYTES or encoded_len > MAX_STDIN_BYTES:
            detail = f"stdin payload exceeds {MAX_STDIN_BYTES} bytes"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

    if not raw_stdin.strip():
        if resolved_event_hint == "PreToolUse":
            detail = "empty PreToolUse stdin payload"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        if resolved_event_hint == "Stop":
            _write_json_line(out_stream, _empty_response_for("Stop"))
            return 0
        payload: Any = {}
    else:
        try:
            payload = json.loads(raw_stdin)
        except (json.JSONDecodeError, RecursionError) as exc:
            detail = f"malformed stdin JSON: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

    if not isinstance(payload, dict):
        detail = "stdin payload must be a JSON object"
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        if is_pretooluse_hint:
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        _write_json_line(
            out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
        )
        return 0

    payload_hook_event = _normalized_hook_event_name(payload)
    if resolved_event_hint == "PreToolUse" and payload_hook_event != "PreToolUse":
        detail = (
            "missing hookEventName in PreToolUse stdin payload"
            if not payload_hook_event
            else f"mismatched hookEventName {payload_hook_event!r} for PreToolUse hook"
        )
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        return _emit_pretooluse_stdin_failure(
            args, detail, out_stream=out_stream, err_stream=err_stream
        )
    hook_event = payload_hook_event or resolved_event_hint

    try:
        config = _load_effective_config(args)
    except Exception as exc:  # noqa: BLE001 -- fail closed on PreToolUse config/recursion error
        _stderr_log(err_stream, f"pact-antigravity: configuration error: {exc}")
        if hook_event == "PreToolUse":
            _write_json_line(
                out_stream,
                {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                },
            )
        else:
            _write_json_line(out_stream, _empty_response_for(hook_event))
        return 0

    ack_cb: Callable[[], None] | None = None
    try:
        result, ack_cb = _handle_hook_with_ack(
            payload, config, stderr=err_stream, event_hint=hook_event
        )
    except Exception as exc:  # noqa: BLE001 -- top-level fail-closed safety net
        _stderr_log(err_stream, f"pact-antigravity: unexpected bridge error: {exc}")
        if hook_event == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                result = {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                }
            else:
                result = {"decision": "allow"}
        else:
            result = _empty_response_for(hook_event)
    _write_json_line(out_stream, result)
    if ack_cb is not None:
        ack_cb()
    return 0


__all__ = [
    "ACTIVATION_FILENAME",
    "DEFAULT_ENFORCE_GATES",
    "DEFAULT_MODE",
    "DEFAULT_ROLE",
    "DEFAULT_ROLES",
    "DEFAULT_SPAWN_WINDOW_SECONDS",
    "DEFAULT_WARM_TIMEOUT_S",
    "GATE_MODES",
    "HARNESS_FAILURE_RULE",
    "INCOMPATIBLE_ENFORCE_GATES",
    "LEGACY_PROJECTION_LOCK_FILENAME",
    "MATRIX_GATE_IDS",
    "MAX_CONFIG_BYTES",
    "MAX_PENDING_QUEUE_FILE_BYTES",
    "MAX_QUEUE_BYTES",
    "MAX_QUEUE_STEPS",
    "MAX_ROLES_ENTRIES",
    "MAX_SHADOW_LOG_BYTES",
    "MAX_SHADOW_REASON_CHARS",
    "MAX_STDIN_BYTES",
    "MIRRORED_BY_TAG",
    "PENDING_LOCK_FILENAME",
    "PENDING_PREFIX",
    "POST_INVOCATION_TERMINATION_BEHAVIORS",
    "PRE_INVOCATION_TERMINATION_BEHAVIORS",
    "PRE_TOOL_WARM_TIMEOUT_S",
    "ROLES_FILENAME",
    "SHADOW_LOG_FILENAME",
    "WARM_ENV_VAR",
    "WARM_IDLE_TIMEOUT_S",
    "WARM_SOCKET_FILENAME",
    "WARM_SPAWN_TIMEOUT_S",
    "WARM_STALE_WAIT_S",
    "WARM_START_LOCK_FILENAME",
    "AntigravityBridgeError",
    "BridgeConfig",
    "UnsafeStatePathError",
    "any_gate_enforced",
    "append_shadow_log",
    "claim_lead_role",
    "default_antigravity_socket_path",
    "directive_gate",
    "directives_to_inject_steps",
    "drain_pending_steps",
    "enqueue_pending_steps",
    "ensure_team",
    "handle_hook_payload",
    "harness_state_dir",
    "is_clean_hook_help_request",
    "load_bridge_config",
    "mode_of",
    "parse_bridge_config",
    "pending_queue_path",
    "record_spawn_window",
    "record_spawned_children",
    "record_team_member",
    "resolve_conversation_role",
    "resolve_session_team_name",
    "roles_state_path",
    "run_cli_hook",
    "should_enforce",
    "team_name_for_session",
    "visible_directives",
    "write_activation_record",
]
