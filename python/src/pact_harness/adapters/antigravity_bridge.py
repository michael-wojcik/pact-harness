"""Runtime hook bridge between Antigravity hooks.json and the PACT harness.

Location: python/src/pact_harness/adapters/antigravity_bridge.py
Summary: Translates Antigravity lifecycle hook stdin payloads into pact.event.v1
         events, evaluates them via explicit warm worker or cold engine, manages
         per-conversation role pinning and team/queue state safely across
         concurrent hook subprocesses, and emits strict Antigravity protojson.
Used by: scripts/pact-hook.py shim (installed by install/antigravity.py),
         `pact antigravity hook` CLI subcommand (cli.py), and unit/integration
         tests.

Antigravity executes command hooks synchronously on stdin/stdout using strict
protojson schemas:

  SessionStart  -> {} or {"injectSteps": [...]}
  PreInvocation -> {} or {"injectSteps": [...]} (plus "terminationBehavior": "terminate" on block)
  PreToolUse    -> {"decision": "allow" | "deny" | "ask", "reason": ...}
  PostToolUse   -> {} (never injectSteps; visible injections are queued for next PreInvocation)
  Stop          -> {} or {"decision": "continue", "reason": ...}

Antigravity fails open if a user/workspace hook exits non-zero or emits an
unrecognised top-level JSON key. Therefore the CLI entrypoint always emits
strict, single-line protojson to stdout and exits 0 for valid hook handling,
failing closed on PreToolUse via an explicit ``{"decision": "deny", ...}``
response whenever any gate is enforced and evaluation fails.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as _datetime
import errno
import json
import os
import re
import stat
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence, TextIO

try:
    import fcntl
except ImportError:  # pragma: no cover -- non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from ..contract import Directive, EnvelopeV1, EventV1
from ..engine import config_for, evaluate as engine_evaluate
from ..errors import PactHarnessError
from ..paths import resolve_plugin_root, resolve_state_root
from ..runtime.decode import (
    BLOCK_REASON_MAX_CHARS,
    CONTEXT_MAX_CHARS,
    DENY_REASON_MAX_CHARS,
    SYSTEM_MESSAGE_MAX_CHARS,
    sanitize_directive_text,
)
from ..runtime.warm import WarmTransport
from .antigravity import (
    LEAD_AGENT_TYPES,
    AntigravityAdapter,
    canonicalize_tool,
    normalize_tool_arguments,
    sanitize_id,
    sanitize_session_id,
)

#: Default enforcement mode on a fresh installation.
DEFAULT_MODE = "shadow"

#: Default gates promoted to enforce while global mode is shadow.
#: merge_guard_pre is deliberately omitted from the default list because
#: Antigravity PostToolUse does not supply tool output on stdin (so
#: merge_guard_post cannot read ask_question replies to mint a merge token).
DEFAULT_ENFORCE_GATES: tuple[str, ...] = ("git_commit_check",)

#: Default actor role when hook stdin omits agent identity and no pinned role exists.
#: Fail-safe "unknown" keeps non-PACT Antigravity conversations quiet until they
#: explicitly bootstrap (/pact-bootstrap) or opt into --role lead.
DEFAULT_ROLE = "unknown"

#: Gates incompatible with hard enforcement on Antigravity Tier T2:
#: - dispatch_gate: Antigravity has no native task board (TaskCreate/TaskUpdate).
#: - merge_guard_pre: Antigravity PostToolUse omits tool output so merge_guard_post
#:   cannot read ask_question replies to mint merge approval tokens.
INCOMPATIBLE_ENFORCE_GATES: tuple[str, ...] = ("dispatch_gate", "merge_guard_pre")

#: Activation record filename under <state_root>/pact-harness/.
ACTIVATION_FILENAME = "antigravity-activation.json"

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

#: Hook gate ids from the PACT conformance matrix (used for any_gate_enforced).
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

#: Maximum pending injection queue file size drained in one PreInvocation (256 KiB).
MAX_QUEUE_BYTES = 256 * 1024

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
_BOOTSTRAP_PROMPT_RE = re.compile(r"^/(?:pact-bootstrap|pact:bootstrap)(?:\s|$)", re.IGNORECASE)
_BOOTSTRAP_SKILL_NAMES: frozenset[str] = frozenset({"pact-bootstrap", "pact:bootstrap"})
_PRETOOLUSE_HINT_RE = re.compile(r'"hookEventName"\s*:\s*"\s*PreToolUse\s*"')
_CONNECT_ERRNO_RE = re.compile(
    rf"\berrno\s+(?:{errno.ECONNREFUSED}|{errno.ENOENT}|111|61|2)\b"
)
_SECRETARY_AGENT_TYPE = "pact-secretary"
_SECRETARY_MEMBER_NAME = "secretary"

_SECRET_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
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


def _optional_path(value: Any, name: str) -> Path | None:
    if value is None:
        return None
    if isinstance(value, Path):
        return value.expanduser()
    if isinstance(value, str):
        stripped = value.strip()
        return Path(stripped).expanduser() if stripped else None
    raise ValueError(f"{name} must be a path string or None, got {type(value).__name__}")


def _sanitize_reason(
    text: str | None,
    *,
    bound: int = DENY_REASON_MAX_CHARS,
    fallback: str = "",
) -> str:
    """Sanitize and head-bound model-visible reason text via G-63/G-66 decoder policy."""
    if not isinstance(text, str) or not text:
        return fallback
    cleaned = sanitize_directive_text(text, bound=bound)
    return cleaned if cleaned else fallback


def _redact_shadow_reason(text: str | None) -> str:
    """Redact common credential patterns and bound shadow-log reason text."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = sanitize_directive_text(text, bound=MAX_SHADOW_REASON_CHARS * 4)
    for pattern in _SECRET_REDACTION_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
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

    def __post_init__(self) -> None:
        if self.mode not in GATE_MODES:
            raise ValueError(
                f"mode must be one of {sorted(GATE_MODES)}, got {self.mode!r}"
            )
        if self.default_role not in DEFAULT_ROLES:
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
            if gate_mode not in GATE_MODES:
                raise ValueError(
                    f"gate {gate_name!r} mode must be one of {sorted(GATE_MODES)}, "
                    f"got {gate_mode!r}"
                )
            normalized_gates[gate_name.strip()] = gate_mode
        object.__setattr__(self, "gates", normalized_gates)

        object.__setattr__(
            self, "plugin_root", _optional_path(self.plugin_root, "plugin_root")
        )
        object.__setattr__(
            self, "state_root", _optional_path(self.state_root, "state_root")
        )
        object.__setattr__(
            self, "warm_socket", _optional_path(self.warm_socket, "warm_socket")
        )
        if self.python is not None:
            if not isinstance(self.python, str):
                raise ValueError("python must be a string or None")
            cleaned = self.python.strip()
            object.__setattr__(self, "python", cleaned or None)


def _open_read_regular_safe(path: Path, *, max_bytes: int = MAX_CONFIG_BYTES) -> bytes:
    """Read a regular file without following symlinks, blocking on FIFOs, or leaking fds."""
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked file: {path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(str(path), flags)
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


def load_bridge_config(path: Path | str) -> BridgeConfig:
    """Load and validate a BridgeConfig from a regular, bounded JSON config file."""
    config_path = Path(path).expanduser()
    raw_bytes = _open_read_regular_safe(config_path, max_bytes=MAX_CONFIG_BYTES)
    raw_text = raw_bytes.decode("utf-8")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"config in {config_path} must be a JSON object")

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

    return BridgeConfig(
        mode=mode,
        enforce_gates=tuple(raw_enforced) if isinstance(raw_enforced, list) else raw_enforced,
        gates=gates,
        default_role=default_role,
        plugin_root=plugin_root,
        state_root=state_root,
        python=python,
        warm_socket=warm_socket,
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
    candidates = set(MATRIX_GATE_IDS) | set(config.gates) | set(config.enforce_gates)
    candidates.discard(HARNESS_FAILURE_RULE)
    return any(mode_of(gate, config) == "enforce" for gate in candidates)


def _any_gate_active(config: BridgeConfig) -> bool:
    """Whether global mode or any per-gate override is not 'off'."""
    if config.mode != "off":
        return True
    return any(mode != "off" for mode in config.gates.values())


def mode_of(rule: str | None, config: BridgeConfig) -> str:
    """Resolve the effective mode ('off' | 'shadow' | 'enforce') for one gate.

    Precedence mirrors DSH decisions.js:
      1. ``pact-harness`` pseudo-rule enforces if ANY gate is enforced.
      2. Explicit per-gate entry in ``config.gates`` wins (so global
         ``mode="enforce"`` with ``gates={"dispatch_gate": "shadow",
         "merge_guard_pre": "shadow"}`` keeps incompatible gates shadowed).
      3. Global ``config.mode`` decides, with ``config.enforce_gates`` promoting
         matching gates only while global mode is ``shadow``.
    """
    if rule == HARNESS_FAILURE_RULE and any_gate_enforced(config):
        return "enforce"
    if rule is not None and rule in config.gates:
        return config.gates[rule]
    if config.mode == "off":
        return "off"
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
    a gate-less ``ask`` remains visible whenever any gate is active (preventing
    ``mode="off"`` + per-gate overrides from silently dropping approval prompts).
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


def _ensure_safe_dir(directory: Path) -> Path:
    """Create ``directory`` (0700) if missing, refusing symlinks and tightening mode."""
    if directory.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state directory: {directory}")
    if directory.exists() and not directory.is_dir():
        raise UnsafeStatePathError(f"state path is not a directory: {directory}")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state directory: {directory}")

    dir_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        fd = os.open(str(directory), dir_flags)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeStatePathError(f"refusing unsafe state directory: {directory}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise UnsafeStatePathError(f"state path is not a directory: {directory}")
        os.fchmod(fd, 0o700)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return directory


@contextlib.contextmanager
def _exclusive_file_lock(lock_path: Path) -> Iterator[None]:
    """Hold an advisory exclusive lock on a symlink-checked 0600 regular file."""
    if lock_path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked lock file: {lock_path}")
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(str(lock_path), flags, 0o600)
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


def _open_append_safe(path: Path) -> int:
    """Open ``path`` for 0600 append without following symlinks or blocking on FIFOs."""
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state file: {path}")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(str(path), flags, 0o600)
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


def _assert_target_regular_or_missing(target: Path) -> None:
    try:
        st = os.lstat(str(target))
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStatePathError(f"refusing symlinked state file: {target}")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-regular state file: {target}")


def _write_json_atomic_safe(target: Path, payload: Mapping[str, Any]) -> None:
    """Atomically write a JSON object to ``target`` (mode 0600), refusing symlinks/non-regulars."""
    _assert_target_regular_or_missing(target)
    body = json.dumps(dict(payload), indent=2, sort_keys=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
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
    path: Path, *, max_bytes: int = MAX_CONFIG_BYTES
) -> dict[str, Any] | None:
    """Read a regular bounded JSON object file without following symlinks, else None."""
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state file: {path}")
    if not path.exists():
        return None
    try:
        raw_bytes = _open_read_regular_safe(path, max_bytes=max_bytes)
    except FileNotFoundError:
        return None
    except UnsafeStatePathError:
        raise
    except (OSError, ValueError):
        return None
    try:
        parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _validate_and_sanitize_step(raw: Any) -> dict[str, Any] | None:
    """Accept ONLY ``{"systemMessage": {"systemMessage": <non-empty str>}}`` with no extra keys."""
    if not isinstance(raw, Mapping) or set(raw.keys()) != {"systemMessage"}:
        return None
    inner = raw.get("systemMessage")
    if not isinstance(inner, Mapping) or set(inner.keys()) != {"systemMessage"}:
        return None
    msg = inner.get("systemMessage")
    if not isinstance(msg, str) or not msg.strip():
        return None
    cleaned = sanitize_directive_text(msg, bound=CONTEXT_MAX_CHARS)
    if not cleaned:
        return None
    return {"systemMessage": {"systemMessage": cleaned}}


def pending_queue_path(state_root: Path, session_id: str) -> Path:
    """Per-session pending PostToolUse injection file path."""
    safe_id = sanitize_session_id(session_id)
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
    _ensure_safe_dir(harness_state_dir(state_root))
    path = pending_queue_path(state_root, session_id)
    lock_path = _pending_queue_lock_path(state_root)
    lines = "".join(
        json.dumps(step, ensure_ascii=False, separators=(",", ":")) + "\n"
        for step in validated
    )
    with _exclusive_file_lock(lock_path):
        fd = _open_append_safe(path)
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


def drain_pending_steps(state_root: Path, session_id: str) -> list[dict[str, Any]]:
    """Atomically drain, validate, and sanitize queued step objects for ``session_id``.

    Synchronized with ``enqueue_pending_steps`` via a single shared exclusive lock,
    short-circuits without creating any lock file when no queue exists, refuses
    symlinks/directories/FIFOs before renaming, enforces a 256 KiB byte cap and
    a 64-step count cap, and accepts only strict ``systemMessage`` entries.
    """
    state_dir = harness_state_dir(state_root)
    if state_dir.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state directory: {state_dir}")
    if not state_dir.exists():
        return []
    if not state_dir.is_dir():
        raise UnsafeStatePathError(f"state path is not a directory: {state_dir}")

    path = pending_queue_path(state_root, session_id)
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked pending queue file: {path}")
    if not path.exists():
        return []

    lock_path = _pending_queue_lock_path(state_root)
    drain_path: Path | None = None
    with _exclusive_file_lock(lock_path):
        if path.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked pending queue file: {path}")
        try:
            st = os.lstat(str(path))
        except FileNotFoundError:
            return []
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular pending queue file: {path}")
        candidate = state_dir / f".{path.name}.drain.{os.getpid()}.{uuid.uuid4().hex}"
        try:
            os.replace(path, candidate)
        except FileNotFoundError:
            return []
        drain_path = candidate

    steps: list[dict[str, Any]] = []
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            fd = os.open(str(drain_path), flags)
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
            if not stat.S_ISREG(st.st_mode):
                raise UnsafeStatePathError(f"refusing non-regular pending queue file: {path}")
            handle = os.fdopen(fd, "rb")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        with handle:
            raw_bytes = handle.read(MAX_QUEUE_BYTES)

        text_body = raw_bytes.decode("utf-8", errors="replace")
        for line in text_body.splitlines():
            if len(steps) >= MAX_QUEUE_STEPS:
                break
            text = line.strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            validated = _validate_and_sanitize_step(parsed)
            if validated is not None:
                steps.append(validated)
    finally:
        if drain_path is not None:
            try:
                os.unlink(drain_path)
            except OSError:
                pass
    return steps


def write_activation_record(state_root: Path, config: BridgeConfig) -> Path:
    """Atomically write the Antigravity activation record (mode 0600)."""
    state_dir = _ensure_safe_dir(harness_state_dir(state_root))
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
    _write_json_atomic_safe(target, record)
    return target


def append_shadow_log(state_root: Path, entry: Mapping[str, Any]) -> Path:
    """Append one redacted shadowed verdict record to antigravity-shadow.jsonl (0600).

    Rotates to ``antigravity-shadow.jsonl.1`` once the active log reaches 2 MiB.
    """
    state_dir = _ensure_safe_dir(harness_state_dir(state_root))
    path = state_dir / SHADOW_LOG_FILENAME
    rotated = state_dir / f"{SHADOW_LOG_FILENAME}.1"
    lock_path = state_dir / f".{SHADOW_LOG_FILENAME}.lock"

    sanitized_entry = dict(entry)
    if "reason" in sanitized_entry:
        sanitized_entry["reason"] = _redact_shadow_reason(
            str(sanitized_entry["reason"]) if sanitized_entry["reason"] is not None else ""
        )
    line = json.dumps(sanitized_entry, ensure_ascii=False, separators=(",", ":")) + "\n"

    with _exclusive_file_lock(lock_path):
        if path.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked shadow log: {path}")
        if rotated.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked rotated shadow log: {rotated}")
        try:
            st = os.lstat(str(path))
        except FileNotFoundError:
            st = None
        if st is not None:
            if not stat.S_ISREG(st.st_mode):
                raise UnsafeStatePathError(f"refusing non-regular shadow log: {path}")
            if st.st_size >= MAX_SHADOW_LOG_BYTES:
                os.replace(path, rotated)

        fd = _open_append_safe(path)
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


def _normalize_project_key(project_dir: str | None) -> str | None:
    if not isinstance(project_dir, str) or not project_dir.strip():
        return None
    raw = project_dir.strip()
    if raw == ".":
        return None
    try:
        return str(Path(raw).resolve())
    except (OSError, RuntimeError, ValueError):
        return os.path.normpath(raw)


def _projects_match(window_project: str | None, incoming_project: str | None) -> bool:
    """Match when projects agree or either side is unscoped."""
    if not window_project or not incoming_project:
        return True
    return window_project == incoming_project


def _empty_roles_state() -> dict[str, Any]:
    return {"schemaVersion": 1, "sessions": {}, "spawnWindows": []}


def _load_roles_state_locked(path: Path) -> dict[str, Any]:
    data = _read_json_safe(path, max_bytes=MAX_CONFIG_BYTES)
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
    if not cleaned or cleaned in LEAD_AGENT_TYPES:
        return None
    return cleaned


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
    state_dir = _ensure_safe_dir(harness_state_dir(state_root))
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    clean_sid = sanitize_session_id(lead_session_id)

    with _exclusive_file_lock(lock_path):
        state = _load_roles_state_locked(path)
        lead_entry = state["sessions"].get(clean_sid)
        if isinstance(lead_entry, dict):
            lead_entry["updatedAt"] = ts
        _prune_roles_state(state, ts)
        state["spawnWindows"].append(
            {
                "leadSessionId": clean_sid,
                "projectDir": proj_key,
                "agentType": _sanitize_teammate_agent_type(agent_type),
                "until": ts + max(float(window_seconds), 0.0),
            }
        )
        _prune_roles_state(state, ts)
        _write_json_atomic_safe(path, state)
    return path


def resolve_conversation_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    default_role: str = DEFAULT_ROLE,
    now: float | None = None,
) -> tuple[str, str | None, bool]:
    """Resolve ``(role, agent_type, bootstrapped_session_init)`` for an untyped conversation.

    Precedence:
      1. Existing pinned role in ``antigravity-roles.json`` (``teammate`` is immutable).
      2. Active spawn window from a different lead session (matching project or unscoped)
         -> immutably pins this conversation as ``teammate`` (even if ``default_role == "lead"``).
      3. ``default_role`` (``"unknown"`` by default, or explicit ``"lead"`` opt-in).
    """
    clean_sid = sanitize_session_id(session_id)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    state_dir = harness_state_dir(state_root)

    if state_dir.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state directory: {state_dir}")
    if not state_dir.exists():
        return default_role, None, False
    if not state_dir.is_dir():
        raise UnsafeStatePathError(f"state path is not a directory: {state_dir}")

    path = state_dir / ROLES_FILENAME
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked roles state file: {path}")
    if not path.exists():
        return default_role, None, False

    lock_path = _roles_lock_path(state_root)
    with _exclusive_file_lock(lock_path):
        state = _load_roles_state_locked(path)
        sessions = state["sessions"]
        existing = sessions.get(clean_sid)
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
            if role == "lead":
                prev_updated = existing.get("updatedAt")
                if not isinstance(prev_updated, (int, float)) or (ts - float(prev_updated)) > 60.0:
                    existing["updatedAt"] = ts
                    _prune_roles_state(state, ts)
                    _write_json_atomic_safe(path, state)
            return role, agent_type, bootstrapped

        matching_windows = [
            win
            for win in state["spawnWindows"]
            if isinstance(win, dict)
            and isinstance(win.get("until"), (int, float))
            and float(win["until"]) >= ts
            and isinstance(win.get("leadSessionId"), str)
            and win["leadSessionId"] != clean_sid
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
            sessions[clean_sid] = {
                "role": "teammate",
                "agentType": inferred_type,
                "leadSessionId": latest["leadSessionId"],
                "projectDir": proj_key,
                "pinnedAt": ts,
                "updatedAt": ts,
                "bootstrappedSessionInit": False,
            }
            _prune_roles_state(state, ts)
            _write_json_atomic_safe(path, state)
            return "teammate", inferred_type, False

    return default_role, None, False


def _lookup_pinned_role(
    state_root: Path, session_id: str
) -> tuple[str | None, str | None, bool]:
    """Read an already-persisted role without consulting or consuming spawn windows."""
    clean_sid = sanitize_session_id(session_id)
    state_dir = harness_state_dir(state_root)
    if state_dir.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked state directory: {state_dir}")
    if not state_dir.exists():
        return None, None, False
    if not state_dir.is_dir():
        raise UnsafeStatePathError(f"state path is not a directory: {state_dir}")

    path = state_dir / ROLES_FILENAME
    if path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked roles state file: {path}")
    if not path.exists():
        return None, None, False

    lock_path = _roles_lock_path(state_root)
    with _exclusive_file_lock(lock_path):
        state = _load_roles_state_locked(path)
        existing = state["sessions"].get(clean_sid)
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


def claim_lead_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    mark_session_init: bool = True,
    now: float | None = None,
) -> tuple[str, bool]:
    """Promote an unpinned conversation to ``lead``; NEVER promotes a pinned ``teammate``.

    Returns ``(effective_role, should_run_late_session_init)``. When
    ``mark_session_init=False``, promotes to ``lead`` while leaving
    ``bootstrappedSessionInit`` unchanged so the caller only marks it ``True``
    after late ``SessionStart`` succeeds.
    """
    state_dir = _ensure_safe_dir(harness_state_dir(state_root))
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    clean_sid = sanitize_session_id(session_id)
    proj_key = _normalize_project_key(project_dir)
    ts = time.time() if now is None else float(now)

    with _exclusive_file_lock(lock_path):
        state = _load_roles_state_locked(path)
        sessions = state["sessions"]
        existing = sessions.get(clean_sid)
        if isinstance(existing, dict) and existing.get("role") == "teammate":
            # Immutability invariant: a pinned teammate can NEVER become lead.
            return "teammate", False

        already_init = bool(
            isinstance(existing, dict) and existing.get("bootstrappedSessionInit", False)
        )
        should_run = not already_init
        sessions[clean_sid] = {
            "role": "lead",
            "agentType": "pact-orchestrator",
            "leadSessionId": None,
            "projectDir": proj_key,
            "pinnedAt": float(existing["pinnedAt"])
            if isinstance(existing, dict) and isinstance(existing.get("pinnedAt"), (int, float))
            else ts,
            "updatedAt": ts,
            "bootstrappedSessionInit": already_init or mark_session_init,
        }
        _prune_roles_state(state, ts)
        _write_json_atomic_safe(path, state)
        return "lead", should_run


def _frame_has_explicit_identity(payload: Mapping[str, Any]) -> bool:
    for key in ("parentConversationId", "agentType", "role"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def _project_dir_from_payload(payload: Mapping[str, Any]) -> str | None:
    paths_val = payload.get("workspacePaths")
    if isinstance(paths_val, (list, tuple)):
        for item in paths_val:
            if isinstance(item, str) and item.strip():
                return item.strip()
    cwd_val = payload.get("cwd")
    if isinstance(cwd_val, str) and cwd_val.strip():
        return cwd_val.strip()
    return None


def _is_bootstrap_prompt_trigger(payload: Mapping[str, Any]) -> bool:
    inv_num = payload.get("invocationNum")
    if inv_num is not None and (isinstance(inv_num, bool) or inv_num != 0):
        return False
    text = payload.get("lastUserInput")
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(_BOOTSTRAP_PROMPT_RE.match(text.strip()))


def _is_bootstrap_read_trigger(payload: Mapping[str, Any]) -> bool:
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
    normalized_path = os.path.normpath(file_path.strip().replace("\\", "/")).replace("\\", "/")
    return (
        normalized_path == "skills/pact-bootstrap/SKILL.md"
        or normalized_path.endswith("/skills/pact-bootstrap/SKILL.md")
    )


def _with_resolved_role(
    payload: Mapping[str, Any], role: str, agent_type: str | None = None
) -> dict[str, Any]:
    updated = dict(payload)
    updated["role"] = role
    if role == "teammate":
        safe_type = _sanitize_teammate_agent_type(agent_type)
        if safe_type:
            updated["agentType"] = safe_type
        else:
            existing_type = updated.get("agentType")
            if isinstance(existing_type, str) and existing_type.strip() in LEAD_AGENT_TYPES:
                updated.pop("agentType", None)
    elif agent_type:
        updated["agentType"] = agent_type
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


def team_name_for_session(session_id: str) -> str:
    """Derive the session team name matching vendored ``generate_team_name``."""
    cleaned = str(session_id or "")
    suffix = re.sub(r"[^a-f0-9-]", "", cleaned[:8])
    return f"session-{suffix or '00000000'}"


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
) -> str:
    """Return the session's persisted ``team_name`` when available, else derive it.

    Verifies every intermediate path component under ``<state_root>/pact-sessions``
    is not a symlink before reading ``pact-session-context.json``.
    """
    slug = _project_slug(project_dir)
    safe_sid = _UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id or ""))
    if slug and safe_sid:
        root = Path(state_root)
        if not _path_chain_has_symlink(
            root, "pact-sessions", slug, safe_sid, "pact-session-context.json"
        ):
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
                    return persisted
    return team_name_for_session(session_id)


def _strip_pact_namespace(value: str) -> str:
    return value[5:] if value.startswith("PACT:") else value


def _ensure_team_dirs(state_root: Path, team_name: str) -> tuple[Path, Path]:
    """Ensure ``<state_root>/teams/<team_name>/inboxes`` safely without symlinks."""
    if not team_name or not _SAFE_PATH_COMPONENT_RE.fullmatch(team_name):
        raise ValueError(f"unsafe team name: {team_name!r}")
    teams_root = _ensure_safe_dir(Path(state_root) / "teams")
    team_dir = _ensure_safe_dir(teams_root / team_name)
    inboxes_dir = _ensure_safe_dir(team_dir / "inboxes")
    return team_dir, inboxes_dir


def _ensure_team_locked(
    team_dir: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
) -> dict[str, Any]:
    """Create or read ``config.json`` under an already-held team lock.

    Refuses to overwrite an existing non-empty ``config.json`` on read/parse error
    so transient failures or manual edits cannot wipe an active roster.
    """
    config_path = team_dir / "config.json"
    if config_path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked team config: {config_path}")

    existing_size: int | None = None
    try:
        st = os.lstat(str(config_path))
    except FileNotFoundError:
        st = None
    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular team config: {config_path}")
        existing_size = st.st_size

    existing = _read_json_safe(config_path)
    if existing is not None and isinstance(existing.get("members"), list):
        return existing
    if existing_size is not None and existing_size > 0:
        raise AntigravityBridgeError(
            f"refusing to overwrite unreadable existing team config: {config_path}"
        )

    now_ms = int(time.time() * 1000)
    config: dict[str, Any] = {
        "name": team_name,
        "createdAt": now_ms,
        "leadAgentId": f"team-lead@{team_name}",
        "leadSessionId": str(session_id or ""),
        "leadProcess": {"pid": os.getpid(), "claimedAt": now_ms},
        "members": [
            {
                "agentId": f"team-lead@{team_name}",
                "name": "team-lead",
                "agentType": "team-lead",
                "joinedAt": now_ms,
                "tmuxPaneId": "leader",
                "cwd": str(cwd or "."),
                "subscriptions": [],
                "backendType": "in-process",
                "leadSessionId": str(session_id or ""),
            }
        ],
    }
    _write_json_atomic_safe(config_path, config)
    return config


def ensure_team(
    state_root: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
) -> dict[str, Any] | None:
    """Create the Claude-shaped session team mirror if absent (locked & idempotent)."""
    if not team_name:
        return None
    team_dir, _inboxes_dir = _ensure_team_dirs(state_root, team_name)
    lock_path = team_dir / ".config.lock"
    with _exclusive_file_lock(lock_path):
        return _ensure_team_locked(
            team_dir,
            team_name=team_name,
            session_id=session_id,
            cwd=cwd,
        )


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

    Holds an exclusive file lock across read-modify-write so concurrent
    ``PostToolUse`` subprocesses never drop sibling members from ``config.json``.
    """
    raw_name = str(name or "").strip()
    if not team_name or not raw_name:
        return None
    member_name = (
        raw_name
        if _SAFE_PATH_COMPONENT_RE.fullmatch(raw_name)
        else sanitize_id(raw_name, fallback="agent")
    )
    team_dir, inboxes_dir = _ensure_team_dirs(state_root, team_name)
    config_path = team_dir / "config.json"
    lock_path = team_dir / ".config.lock"

    with _exclusive_file_lock(lock_path):
        config = _ensure_team_locked(
            team_dir,
            team_name=team_name,
            session_id=session_id,
            cwd=cwd,
        )
        members = config.get("members")
        if not isinstance(members, list):
            members = []
            config["members"] = members
        known = any(
            isinstance(member, dict) and member.get("name") == member_name
            for member in members
        )
        if not known:
            members.append(
                {
                    "agentId": f"{member_name}@{team_name}",
                    "name": member_name,
                    "agentType": str(agent_type or member_name),
                    "joinedAt": int(time.time() * 1000),
                    "cwd": str(cwd or "."),
                    "subscriptions": [],
                    "backendType": "in-process",
                }
            )
            stopped = config.get("stopped")
            if isinstance(stopped, list):
                remaining = [
                    entry
                    for entry in stopped
                    if not (isinstance(entry, dict) and entry.get("name") == member_name)
                ]
                if remaining:
                    config["stopped"] = remaining
                else:
                    config.pop("stopped", None)
            _write_json_atomic_safe(config_path, config)

        inbox_path = inboxes_dir / f"{member_name}.json"
        if inbox_path.is_symlink():
            raise UnsafeStatePathError(f"refusing symlinked inbox file: {inbox_path}")
        if not inbox_path.exists():
            _write_json_atomic_safe(
                inbox_path,
                {"name": member_name, "team": team_name, "messages": []},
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
        return event.team.name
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
    except (OSError, ValueError, PactHarnessError) as exc:
        if stderr is not None:
            print(f"pact-antigravity: team mirror skipped: {exc}", file=stderr)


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

    stripped_type = _strip_pact_namespace(subagent_type) if subagent_type else ""
    # Do not mirror anonymous/cold-reviewer general-purpose subagents into the PACT roster.
    if stripped_type.lower() == "general-purpose" or (
        not stripped_type and member_name.lower() == "general-purpose"
    ):
        return

    if stripped_type == _SECRETARY_AGENT_TYPE:
        member_name = _SECRETARY_MEMBER_NAME
    elif not member_name:
        member_name = stripped_type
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
    except (OSError, ValueError, PactHarnessError) as exc:
        if stderr is not None:
            print(f"pact-antigravity: specialist mirror skipped: {exc}", file=stderr)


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
        if stderr is not None:
            print(f"pact-antigravity: pending queue skipped: {exc}", file=stderr)


# ─── Strict Antigravity protojson step/decision helpers ──────────────────────


def directives_to_inject_steps(directives: Sequence[Directive]) -> list[dict[str, Any]]:
    """Convert visible inject/notify directives into sanitized Antigravity injectSteps.

    Both ``inject`` and ``notify`` emit plain ``{"systemMessage": {"systemMessage": ...}}``
    steps (emitting ``metadata: {"user_markdown": ...}`` causes a protojson
    type-mismatch error in Antigravity that drops the entire array).
    ``inject`` directives keep the full ``CONTEXT_MAX_CHARS`` (8,000) budget
    from ``runtime.decode``; ``notify`` directives use ``SYSTEM_MESSAGE_MAX_CHARS`` (2,000).
    """
    steps: list[dict[str, Any]] = []
    for directive in directives:
        if directive.kind in ("inject", "notify") and directive.text:
            bound = (
                CONTEXT_MAX_CHARS
                if directive.kind == "inject"
                else SYSTEM_MESSAGE_MAX_CHARS
            )
            cleaned = sanitize_directive_text(directive.text, bound=bound)
            if cleaned:
                steps.append({"systemMessage": {"systemMessage": cleaned}})
    return steps


def _is_socket_connect_failure(error_msg: str) -> bool:
    """True when WarmTransport failed to connect (portable across Linux and macOS/BSD)."""
    lowered = error_msg.lower()
    if "warm worker unreachable:" not in lowered:
        return False
    if "connection refused" in lowered or "no such file or directory" in lowered:
        return True
    return bool(_CONNECT_ERRNO_RE.search(lowered))


def _resolve_state_root(config: BridgeConfig) -> Path:
    if config.state_root is not None:
        return config.state_root
    return resolve_state_root(adapter="antigravity").path


def _validate_warm_socket(socket_path: Path) -> bool:
    """Verify an explicitly configured warm socket is a same-UID non-symlink socket.

    Returns ``True`` when the socket exists and is safe to connect, ``False``
    when the socket path does not exist (caller falls back to cold engine), and
    raises ``UnsafeStatePathError`` when the path is a symlink, non-socket, or
    owned by another user.
    """
    if socket_path.is_symlink():
        raise UnsafeStatePathError(f"refusing symlinked warm socket: {socket_path}")
    try:
        st = os.lstat(str(socket_path))
    except FileNotFoundError:
        return False
    if not stat.S_ISSOCK(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-socket warm_socket path: {socket_path}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise UnsafeStatePathError(
            f"refusing warm socket owned by uid {st.st_uid}: {socket_path}"
        )
    return True


def _evaluate_event(
    event: EventV1,
    config: BridgeConfig,
    *,
    state_root: Path,
    adapter: AntigravityAdapter,
    timeout_s: float = DEFAULT_WARM_TIMEOUT_S,
) -> tuple[Directive, ...]:
    """Evaluate one EventV1 via explicitly configured warm worker, else cold engine."""
    if config.warm_socket is not None and _validate_warm_socket(config.warm_socket):
        response = WarmTransport(config.warm_socket).evaluate(
            event.to_dict(),
            adapter="antigravity",
            state_root=str(state_root),
            timeout_s=timeout_s,
        )
        if response.get("status") == "ok" and isinstance(
            response.get("envelope"), Mapping
        ):
            envelope = EnvelopeV1.from_dict(response["envelope"])
            return envelope.directives
        error_msg = str(response.get("error") or "warm worker evaluation failed")
        if not _is_socket_connect_failure(error_msg):
            raise AntigravityBridgeError(error_msg)

    resolved_plugin = config.plugin_root or resolve_plugin_root()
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
        if stderr is not None:
            print(f"pact-antigravity: shadow log skipped: {exc}", file=stderr)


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
        if stderr is not None:
            print(f"pact-antigravity: spawn window record skipped: {exc}", file=stderr)


def handle_hook_payload(
    payload: Mapping[str, Any],
    config: BridgeConfig,
    *,
    evaluator: Evaluator | None = None,
    stderr: TextIO | None = None,
) -> dict[str, Any]:
    """Process one Antigravity hook stdin JSON payload and return strict protojson."""
    err_stream = stderr if stderr is not None else sys.stderr
    raw_hook_event = payload.get("hookEventName")
    if not isinstance(raw_hook_event, str) or not raw_hook_event.strip():
        print("pact-antigravity: missing hookEventName in stdin payload", file=err_stream)
        return {}
    hook_event = raw_hook_event.strip()

    adapter = AntigravityAdapter()
    session_id = sanitize_session_id(payload.get("conversationId"))
    project_dir = _project_dir_from_payload(payload)

    try:
        state_root = _resolve_state_root(config)
    except Exception as exc:  # noqa: BLE001 -- fail closed on PreToolUse when enforced
        if hook_event == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                }
            print(f"pact-antigravity: state root error: {exc}", file=err_stream)
            return {"decision": "allow"}
        print(f"pact-antigravity: state root error: {exc}", file=err_stream)
        return {}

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
        )

    def resolve_effective_payload() -> tuple[dict[str, Any], str, bool]:
        """Return ``(payload_for_normalize, effective_role, bootstrapped_init)``."""
        if _frame_has_explicit_identity(payload):
            # Preserve explicit stdin identity fields without overriding them.
            parent_conv = payload.get("parentConversationId")
            agent_type = payload.get("agentType")
            explicit_role = payload.get("role")
            if isinstance(parent_conv, str) and parent_conv.strip():
                return dict(payload), "teammate", False
            if isinstance(explicit_role, str) and explicit_role.strip() == "teammate":
                return dict(payload), "teammate", False
            if isinstance(agent_type, str) and agent_type.strip() in LEAD_AGENT_TYPES:
                return dict(payload), "lead", False
            if isinstance(explicit_role, str) and explicit_role.strip() in (
                "lead",
                "unknown",
            ):
                return dict(payload), explicit_role.strip(), False
            if isinstance(agent_type, str) and agent_type.strip():
                return dict(payload), "teammate", False
            return dict(payload), config.default_role, False

        try:
            role, stored_type, bootstrapped = resolve_conversation_role(
                state_root,
                session_id=session_id,
                project_dir=project_dir,
                default_role=config.default_role,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            print(f"pact-antigravity: role lookup skipped: {exc}", file=err_stream)
            return dict(payload), config.default_role, False
        return _with_resolved_role(payload, role, stored_type), role, bootstrapped

    def _mark_session_init_complete() -> None:
        try:
            claim_lead_role(
                state_root,
                session_id=session_id,
                project_dir=project_dir,
                mark_session_init=True,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            print(f"pact-antigravity: role pin skipped: {exc}", file=err_stream)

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
            print(
                f"pact-antigravity: late SessionStart evaluation error: {exc}",
                file=err_stream,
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
            print(f"pact-antigravity: activation record error: {exc}", file=err_stream)

        if not _any_gate_active(config):
            return {}

        effective_payload, effective_role, _bootstrapped = resolve_effective_payload()

        # Quiet non-PACT SessionStart: when resolved role is "unknown", do not
        # invoke session_init (avoids _UNKNOWN_ROLE_NOTICE spam and avoids
        # touching .claude/CLAUDE.md or mirroring a team).
        if effective_role == "unknown":
            return {}

        should_pin_lead_init = (
            effective_role == "lead" and not _frame_has_explicit_identity(payload)
        )
        if should_pin_lead_init:
            try:
                claim_lead_role(
                    state_root,
                    session_id=session_id,
                    project_dir=project_dir,
                    mark_session_init=False,
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                print(f"pact-antigravity: role pin skipped: {exc}", file=err_stream)

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives: list[Directive] = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- SessionStart fails open
            print(f"pact-antigravity: SessionStart evaluation error: {exc}", file=err_stream)
            return {}

        if should_pin_lead_init:
            _mark_session_init_complete()

        # Mirror the session team after session_init has persisted
        # pact-session-context.json so the mirrored team name aligns with SSOT.
        for event in events:
            _mirror_session_team(state_root, event, stderr=err_stream)

        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        return {"injectSteps": steps} if steps else {}

    # ── PreInvocation ────────────────────────────────────────────────────────
    if hook_event == "PreInvocation":
        if not _any_gate_active(config):
            return {}

        try:
            steps = drain_pending_steps(state_root, session_id)
        except UnsafeStatePathError as exc:
            print(f"pact-antigravity: pending queue refused: {exc}", file=err_stream)
            steps = []
        except OSError as exc:
            print(f"pact-antigravity: pending queue error: {exc}", file=err_stream)
            steps = []

        # Claim-on-Bootstrap (prompt trigger): check /pact-bootstrap BEFORE
        # resolve_effective_payload() consults spawn windows so a direct
        # PreInvocation("/pact-bootstrap") without prior teammate pinning is not
        # misclassified by another session's active spawn window. Note: if a
        # concurrent tab already ran SessionStart during the 5s window and was
        # pinned as "teammate", that immutable pin still takes precedence here.
        bootstrap_prompt_claimed = False
        if not _frame_has_explicit_identity(payload) and _is_bootstrap_prompt_trigger(payload):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                print(f"pact-antigravity: role lookup skipped: {exc}", file=err_stream)
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=session_id,
                        project_dir=project_dir,
                        mark_session_init=False,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    print(f"pact-antigravity: bootstrap claim skipped: {exc}", file=err_stream)
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_prompt_claimed = True
                    effective_role = "lead"
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        late_steps, late_ok = run_late_session_start()
                        steps.extend(late_steps)
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_prompt_claimed:
            effective_payload, effective_role, _bootstrapped = resolve_effective_payload()

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            print(f"pact-antigravity: PreInvocation normalize error: {exc}", file=err_stream)
            return {"injectSteps": steps} if steps else {}

        if not events:
            # invocationNum > 0: drained PostToolUse/PreToolUse injections only
            return {"injectSteps": steps} if steps else {}

        try:
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            print(f"pact-antigravity: PreInvocation evaluation error: {exc}", file=err_stream)
            return {"injectSteps": steps} if steps else {}

        visible = visible_directives(directives, config)
        steps.extend(directives_to_inject_steps(visible))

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
            steps.append({"errorMessage": {"userMessage": reason}})
            return {"injectSteps": steps, "terminationBehavior": "terminate"}

        for shadowed in refusals:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )

        return {"injectSteps": steps} if steps else {}

    # ── PreToolUse ───────────────────────────────────────────────────────────
    if hook_event == "PreToolUse":
        if not _any_gate_active(config):
            return {"decision": "allow"}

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
        # misclassified by another session's active 5s spawn window. Any
        # already-persisted immutable "teammate" pin still takes precedence.
        bootstrap_read_claimed = False
        if not _frame_has_explicit_identity(payload) and _is_bootstrap_read_trigger(payload):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                print(f"pact-antigravity: role lookup skipped: {exc}", file=err_stream)
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=session_id,
                        project_dir=project_dir,
                        mark_session_init=False,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    print(f"pact-antigravity: bootstrap claim skipped: {exc}", file=err_stream)
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_read_claimed = True
                    effective_role = "lead"
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        late_steps, late_ok = run_late_session_start()
                        _enqueue_pending_safe(state_root, session_id, late_steps, stderr=err_stream)
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_read_claimed:
            effective_payload, effective_role, _bootstrapped = resolve_effective_payload()

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- fail-closed if any gate is enforced
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                }
            print(f"pact-antigravity: PreToolUse evaluation error: {exc}", file=err_stream)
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
            return {"decision": "allow"}

        visible = visible_directives(directives, config)

        # Return enforced denials BEFORE optional side-effect writes so disk/queue
        # faults can never delay or disrupt a hard denial.
        denials = [d for d in visible if d.kind == "deny"]
        enforced_deny = next(
            (d for d in denials if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_deny is not None:
            return {
                "decision": "deny",
                "reason": _sanitize_reason(
                    enforced_deny.reason,
                    bound=DENY_REASON_MAX_CHARS,
                    fallback="Blocked by PACT policy.",
                ),
            }

        is_lead_invoke_subagent = (
            native_tool == "invoke_subagent"
            and canonicalize_tool(native_tool, raw_tool_args) == "Agent"
            and any(event.actor.role == "lead" for event in events)
        )

        # Render any visible Directive(kind="ask") directly without gating on
        # should_enforce (Directive.ask carries no gate/rule, and per DSH G-16 /
        # W-APR-2 an ask is never downgraded to allow when PACT is active).
        asks = [d for d in visible if d.kind == "ask"]
        if asks:
            if is_lead_invoke_subagent:
                _record_spawn_window_safe(
                    state_root,
                    lead_session_id=session_id,
                    project_dir=project_dir,
                    agent_type=_unambiguous_spawn_agent_type(events),
                    stderr=err_stream,
                )
            pending_steps = directives_to_inject_steps(visible)
            _enqueue_pending_safe(state_root, session_id, pending_steps, stderr=err_stream)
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
            return result

        # Allowed call: record spawn window if lead is invoking a subagent,
        # queue advisories, and log shadowed denials.
        if is_lead_invoke_subagent:
            _record_spawn_window_safe(
                state_root,
                lead_session_id=session_id,
                project_dir=project_dir,
                agent_type=_unambiguous_spawn_agent_type(events),
                stderr=err_stream,
            )

        pending_steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, session_id, pending_steps, stderr=err_stream)

        for shadowed in denials:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                tool_name=native_tool,
                stderr=err_stream,
            )

        return {"decision": "allow"}

    # ── PostToolUse ──────────────────────────────────────────────────────────
    if hook_event == "PostToolUse":
        if not _any_gate_active(config):
            return {}

        effective_payload, _effective_role, _bootstrapped = resolve_effective_payload()

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PostToolUse fails open
            print(f"pact-antigravity: PostToolUse normalize error: {exc}", file=err_stream)
            return {}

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
            print(f"pact-antigravity: PostToolUse evaluation error: {exc}", file=err_stream)
            return {}

        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, session_id, steps, stderr=err_stream)
        return {}

    # ── Stop ─────────────────────────────────────────────────────────────────
    if hook_event == "Stop":
        if not _any_gate_active(config):
            return {}

        continuation_active = bool(payload.get("continuationActive", False))
        effective_payload, _effective_role, _bootstrapped = resolve_effective_payload()
        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- Stop fails open
            print(f"pact-antigravity: Stop evaluation error: {exc}", file=err_stream)
            return {}

        visible = visible_directives(directives, config)
        # Queue any inject/notify advisories emitted on Stop for the next PreInvocation.
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, session_id, steps, stderr=err_stream)

        if continuation_active:
            return {}

        blocks = [d for d in visible if d.kind == "block"]
        enforced_block = next(
            (d for d in blocks if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_block is not None:
            return {
                "decision": "continue",
                "reason": _sanitize_reason(
                    enforced_block.reason,
                    bound=BLOCK_REASON_MAX_CHARS,
                    fallback="PACT requires continuation.",
                ),
            }

        for shadowed in blocks:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )
        return {}

    # Unknown / unsupported event (e.g. PostInvocation) -> safe empty protojson
    print(f"pact-antigravity: ignoring unsupported hookEventName {hook_event!r}", file=err_stream)
    return {}


# ─── CLI entrypoint ──────────────────────────────────────────────────────────


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pact-antigravity-hook",
        description="Run one Antigravity hooks.json event through the PACT harness.",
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


def _load_effective_config(args: argparse.Namespace) -> BridgeConfig:
    if args.config:
        base = load_bridge_config(args.config)
    else:
        base = BridgeConfig()
    return BridgeConfig(
        mode=base.mode,
        enforce_gates=base.enforce_gates,
        gates=base.gates,
        default_role=base.default_role,
        plugin_root=Path(args.plugin_root).expanduser()
        if args.plugin_root
        else base.plugin_root,
        state_root=Path(args.state_root).expanduser()
        if args.state_root
        else base.state_root,
        python=args.python if args.python else base.python,
        warm_socket=Path(args.warm_socket).expanduser()
        if args.warm_socket
        else base.warm_socket,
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
    except (OSError, ValueError, PactHarnessError) as exc:
        print(f"pact-antigravity: configuration error: {exc}", file=err_stream)
        _write_json_line(
            out_stream,
            {
                "decision": "deny",
                "reason": _sanitize_reason(
                    f"PACT harness unavailable: {reason_detail} ({exc})",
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

    parser = _build_cli_parser()
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    raw_hint = event_hint if event_hint is not None else getattr(args, "event", None)
    resolved_event_hint = (
        raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else ""
    )

    raw_buf = getattr(in_stream, "buffer", None)
    if raw_buf is not None and callable(getattr(raw_buf, "read", None)):
        try:
            raw_bytes = raw_buf.read(MAX_STDIN_BYTES + 1)
        except OSError as exc:
            detail = f"stdin read error: {exc}"
            print(f"pact-antigravity: {detail}", file=err_stream)
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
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
            print(f"pact-antigravity: {detail}", file=err_stream)
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
            return 0
        try:
            raw_stdin = bytes(raw_bytes).decode("utf-8")
        except UnicodeError as exc:
            detail = f"invalid UTF-8 in stdin payload: {exc}"
            print(f"pact-antigravity: {detail}", file=err_stream)
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
            return 0
    else:
        try:
            raw_stdin = in_stream.read(MAX_STDIN_BYTES + 1)
        except (OSError, UnicodeError) as exc:
            detail = f"stdin read error: {exc}"
            print(f"pact-antigravity: {detail}", file=err_stream)
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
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
            print(f"pact-antigravity: {detail}", file=err_stream)
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
            return 0

        if len(raw_stdin) > MAX_STDIN_BYTES or encoded_len > MAX_STDIN_BYTES:
            detail = f"stdin payload exceeds {MAX_STDIN_BYTES} bytes"
            print(f"pact-antigravity: {detail}", file=err_stream)
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
            return 0

    if not raw_stdin.strip():
        if resolved_event_hint == "PreToolUse":
            detail = "empty PreToolUse stdin payload"
            print(f"pact-antigravity: {detail}", file=err_stream)
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        payload: Any = {}
    else:
        try:
            payload = json.loads(raw_stdin)
        except json.JSONDecodeError as exc:
            detail = f"malformed stdin JSON: {exc}"
            print(f"pact-antigravity: {detail}", file=err_stream)
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, {})
            return 0

    if not isinstance(payload, dict):
        detail = "stdin payload must be a JSON object"
        print(f"pact-antigravity: {detail}", file=err_stream)
        if is_pretooluse_hint:
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        _write_json_line(out_stream, {})
        return 0

    payload_hook_event = _normalized_hook_event_name(payload)
    if resolved_event_hint == "PreToolUse" and payload_hook_event != "PreToolUse":
        detail = (
            "missing hookEventName in PreToolUse stdin payload"
            if not payload_hook_event
            else f"mismatched hookEventName {payload_hook_event!r} for PreToolUse hook"
        )
        print(f"pact-antigravity: {detail}", file=err_stream)
        return _emit_pretooluse_stdin_failure(
            args, detail, out_stream=out_stream, err_stream=err_stream
        )
    hook_event = payload_hook_event or resolved_event_hint

    try:
        config = _load_effective_config(args)
    except (OSError, ValueError, PactHarnessError) as exc:
        print(f"pact-antigravity: configuration error: {exc}", file=err_stream)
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
            _write_json_line(out_stream, {})
        return 0

    try:
        result = handle_hook_payload(payload, config, stderr=err_stream)
    except Exception as exc:  # noqa: BLE001 -- top-level fail-closed safety net
        print(f"pact-antigravity: unexpected bridge error: {exc}", file=err_stream)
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
            result = {}
    _write_json_line(out_stream, result)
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
    "MATRIX_GATE_IDS",
    "MAX_CONFIG_BYTES",
    "MAX_QUEUE_BYTES",
    "MAX_QUEUE_STEPS",
    "MAX_ROLES_ENTRIES",
    "MAX_SHADOW_LOG_BYTES",
    "MAX_SHADOW_REASON_CHARS",
    "MAX_STDIN_BYTES",
    "PENDING_LOCK_FILENAME",
    "PENDING_PREFIX",
    "PRE_TOOL_WARM_TIMEOUT_S",
    "ROLES_FILENAME",
    "SHADOW_LOG_FILENAME",
    "AntigravityBridgeError",
    "BridgeConfig",
    "UnsafeStatePathError",
    "any_gate_enforced",
    "append_shadow_log",
    "claim_lead_role",
    "directive_gate",
    "directives_to_inject_steps",
    "drain_pending_steps",
    "enqueue_pending_steps",
    "ensure_team",
    "handle_hook_payload",
    "harness_state_dir",
    "load_bridge_config",
    "mode_of",
    "pending_queue_path",
    "record_spawn_window",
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
