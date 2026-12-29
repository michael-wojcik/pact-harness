"""Configuration, path/Python validation, mode resolution, and sanitization for the Antigravity bridge.

Location: python/src/pact_harness/adapters/_antigravity_config.py
Summary: Holds bridge constants, exception classes, shared path/Python/config
         validators, BridgeConfig parsing/loading, DSH-parity gate mode
         resolution, secret/reason redaction, pure identity/slug helpers, and
         the monkeypatch-preserving facade override lookup helper.
Used by: adapters/_antigravity_state.py, adapters/_antigravity_roles.py,
         adapters/_antigravity_team.py, adapters/_antigravity_warm.py,
         adapters/antigravity_bridge.py, install/antigravity.py, and cli.py.
"""

from __future__ import annotations

import datetime as _datetime
import errno
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TextIO, TypeVar

from ..contract import (
    Directive,
    EventV1,
)
from ..errors import PactHarnessError
from ..paths import (
    expand_tilde_path_strict,
    is_cwd_or_home,
    is_symlink_strict,
    resolve_reject_eloop,
)
from ..runtime.decode import (
    DENY_REASON_MAX_CHARS,
    sanitize_directive_text,
    scrub_surrogates,
)
from .antigravity import (
    _extract_conversation_leaf,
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


_PY_STRING_PREFIX_PATTERN = r"(?:[bB][rR]|[rR][bB]|[fF][rR]|[rR][fF]|[bBrRfFuU])"

# Kept aligned with the secret-only 2-group (\1=key, \2=sep) facade contract
# for antigravity_bridge compatibility with atomic/possessive groups for strict
# O(N) safety; _redact_assignment_secrets drives full O(N) scanning via
# _ASSIGNMENT_SCAN_RE and _scan_closed_quote.
_SECRET_KEY_WORD = (
    r"(?:password|passwd|secret|token|api[_-]?key|account[_-]?key|bearer|private[_-]?key)"
)

_ASSIGNMENT_REDACTION_PATTERN = (
    rf"(?im)(?<![\\=A-Za-z0-9_-])("
    rf"(?:{_PY_STRING_PREFIX_PATTERN})?(?:"
    rf"""(?>'''(?>[^'\r\n]*?{_SECRET_KEY_WORD}[^'\r\n]*+)''')"""
    rf'''|(?>"""(?>[^"\r\n]*?{_SECRET_KEY_WORD}[^"\r\n]*+)""")'''
    rf"""|(?>'(?>[^'\r\n]*?{_SECRET_KEY_WORD}[^'\r\n]*+)')"""
    rf'''|(?>"(?>[^"\r\n]*?{_SECRET_KEY_WORD}[^"\r\n]*+)")'''
    rf""")|(?>[A-Za-z0-9_-]*?{_SECRET_KEY_WORD}[A-Za-z0-9_-]*+))"""
    rf"""[ \t]*+(:|=(?!=))[ \t]*+(?:(?:{_PY_STRING_PREFIX_PATTERN})?"""
    r"""(?:'''[^'\r\n]*+(?:'''|$)|"""
    r'''"""[^"\r\n]*+(?:"""|$)|'''
    r"""'[^'\r\n]*+(?:'|$)|"[^"\r\n]*+(?:"|$))|[^\s,;\]})]++)"""
)

_ASSIGNMENT_REDACTION_RE = re.compile(_ASSIGNMENT_REDACTION_PATTERN)

_ASSIGNMENT_SCAN_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])(?P<ukey>[A-Za-z0-9_-]+)[ \t]*(?P<usep>:|=(?!=))|(?P<strq>['"])"""
)

_ASSIGNMENT_PREFIX_RE = re.compile(r"[ \t]*(?:\r?\n[ \t]+)?")

_QUOTED_VALUE_RE = re.compile(
    r"""(?P<tsq_open>''')(?:\\[^\r\n]|(?!''')[^\\\r\n])*(?:(?P<tsq_close>''')|\\?(?=\r|$))"""
    r'''|(?P<tdq_open>""")(?:\\[^\r\n]|(?!""")[^\\\r\n])*(?:(?P<tdq_close>""")|\\?(?=\r|$))'''
    r"""|'(?:\\[^\r\n]|[^'\\\r\n])*(?:(?P<sq_close>')|\\?(?=\r|$))"""
    r'''|"(?:\\[^\r\n]|[^"\\\r\n])*(?:(?P<dq_close>")|\\?(?=\r|$))''',
    re.MULTILINE,
)

_ASSIGNMENT_VALUE_RE = re.compile(
    rf"(?:(?:{_PY_STRING_PREFIX_PATTERN})?(?:"
    r"""'''(?:\\[^\r\n]|(?!''')[^\\\r\n])*(?:'''|\\?(?=\r|$))"""
    r'''|"""(?:\\[^\r\n]|(?!""")[^\\\r\n])*(?:"""|\\?(?=\r|$))'''
    r"""|'(?:\\[^\r\n]|[^'\\\r\n])*(?:'|\\?(?=\r|$))"""
    r'''|"(?:\\[^\r\n]|[^"\\\r\n])*(?:"|\\?(?=\r|$))'''
    r""")|(?:[^\s,;\]})(\['"]+|\[REDACTED\]|\[)+)""",
    re.MULTILINE,
)

_PY_STRING_PREFIXES = frozenset({"b", "r", "f", "u", "br", "rb", "fr", "rf"})

_CONCRETE_SECRET_KEY_KEYWORD_RE = re.compile(
    r"password|passwd|secret|token|api[_-]?key|account[_-]?key|bearer|private[_-]?key",
    re.IGNORECASE,
)

_AUTH_HEADER_KEY_RE = re.compile(r"authorization", re.IGNORECASE)
_COOKIE_HEADER_KEY_RE = re.compile(r"cookie", re.IGNORECASE)

_AUTH_HEADER_SCHEME_RE = re.compile(
    r"(?:Bearer|Basic|Token|Digest|ApiKey|OAuth|Negotiate|NTLM|AWS4-HMAC-SHA256)[ \t]+\S",
    re.IGNORECASE,
)

_COOKIE_NAME_CHARS = frozenset(
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&'*+-.^_`|~"
)


#: Type for a custom event evaluator hook (mainly for testing).
Evaluator = Callable[[EventV1], Sequence[Directive]]


class AntigravityBridgeError(PactHarnessError):
    """Raised when the Antigravity hook bridge cannot evaluate or persist state."""


class UnsafeStatePathError(AntigravityBridgeError):
    """Raised when a harness state directory, file, or socket is unsafe."""


class BridgeConfigFieldError(ValueError):
    """Config validation error tagged with the canonical snake_case field name."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


_T = TypeVar("_T")


def _call_field(
    field_name: str,
    fn: Callable[..., _T],
    *args: Any,
    **kwargs: Any,
) -> _T:
    """Invoke a field validator and tag any ``ValueError`` with ``BridgeConfigFieldError``."""
    try:
        return fn(*args, **kwargs)
    except BridgeConfigFieldError:
        raise
    except ValueError as exc:
        raise BridgeConfigFieldError(field_name, str(exc)) from exc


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


def _has_unsafe_path_chars(raw: str) -> bool:
    """Return True when ``raw`` contains NUL/C0/DEL/C1, line-separator/bidi controls, lone UTF-16 surrogates, or non-ASCII-space whitespace (COLD-R121-S1 / COLD-R121-N1)."""
    for ch in raw:
        code = ord(ch)
        if (
            code < 0x20
            or code == 0x7F
            or 0x80 <= code <= 0x9F
            or 0xD800 <= code <= 0xDFFF
            or ch in _FORBIDDEN_PATH_UNICODE_CONTROLS
            or (ch != " " and ch.isspace())
        ):
            return True
    return False


def _safe_path_text(value: Path | str) -> str:
    """Return string form of ``value`` with lone UTF-16 surrogates replaced by ``U+FFFD``."""
    return scrub_surrogates(str(value))


def _scrub_json_surrogates(value: Any) -> Any:
    """Recursively replace lone UTF-16 surrogates in JSON-like payloads with ``U+FFFD``."""
    if isinstance(value, str):
        return scrub_surrogates(value)
    if isinstance(value, Mapping):
        return {
            (scrub_surrogates(k) if isinstance(k, str) else k): _scrub_json_surrogates(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_json_surrogates(item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_json_surrogates(item) for item in value]
    return value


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
        exc_text = str(exc)
        if (
            "must not contain control characters" in exc_text
            or "must not contain non-ASCII-space whitespace" in exc_text
            or "surrogate" in exc_text.lower()
            or "must not contain NUL byte" in exc_text
        ):
            raise ValueError(f"invalid {label} path: {scrub_surrogates(exc_text)}") from exc
        raise ValueError(
            f"invalid {label} path: unexpandable home prefix {scrub_surrogates(raw_text)!r}"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"invalid {label} path: {scrub_surrogates(str(exc))}") from exc


_BARE_PYTHON_EXE_RE = re.compile(
    r"^python(?:3(?:\.\d+)*[a-z]?)?(?:\.exe)?$", re.IGNORECASE
)


def _normalize_python_setting(
    value: Any, *, env: Mapping[str, str] | None = None
) -> str | None:
    """Validate and expand ``BridgeConfig.python`` (R61-C-S1 / R62-B1 / COLD-R93-S1 / COLD-R94-S3).

    Accepts ``None``, an absolute or strictly tilde-expanded path without
    ``.``/``..`` segments whose basename (and resolved regular-file target,
    whenever the path exists on disk) matches ``_BARE_PYTHON_EXE_RE``, or a
    bare ``python*`` executable name. Rejects empty/blank strings, non-ASCII
    whitespace (pre- and post-tilde expansion), leading or trailing whitespace,
    control chars, dot segments, trailing path separators, relative paths with
    separators, directories/non-regular files, broken symlinks, symlinks to
    non-python targets, and non-python executable names.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("python must be a string or None")
    _assert_no_control_chars_in_path(value, "python")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        raise ValueError(
            f"python must not contain lone UTF-16 surrogates: {_safe_path_text(value)!r}"
        )
    if any(ch != " " and ch.isspace() for ch in value):
        raise ValueError(f"python must not contain non-ASCII-space whitespace: {value!r}")
    if not value.strip():
        raise ValueError("python must be a non-empty Python interpreter path or None")
    if value != value.strip():
        raise ValueError(f"python must not have leading or trailing whitespace: {value!r}")
    cleaned = value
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
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in expanded_str):
            raise ValueError(
                f"python must not contain lone UTF-16 surrogates: {_safe_path_text(expanded_str)!r}"
            )
        if any(ch != " " and ch.isspace() for ch in expanded_str):
            raise ValueError(f"python must not contain non-ASCII-space whitespace: {value!r}")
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
        os.lstat(candidate)
        exists_on_disk = True
    except FileNotFoundError:
        exists_on_disk = False
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"python executable path could not be inspected: {cleaned!r} ({scrub_surrogates(str(exc))})"
        ) from exc
    if exists_on_disk:
        try:
            resolved = resolve_reject_eloop(cand_path)
            resolved_st = os.lstat(resolved)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(
                f"python executable path could not be resolved: {cleaned!r} ({scrub_surrogates(str(exc))})"
            ) from exc
        if not stat.S_ISREG(resolved_st.st_mode):
            raise ValueError(
                f"python must resolve to a regular executable file, got non-regular target: {cleaned!r}"
            )
        if not os.access(resolved, os.X_OK) or (
            os.name != "nt" and (resolved_st.st_mode & 0o111) == 0
        ):
            raise ValueError(
                f"python must resolve to a regular executable file, target is not executable: {cleaned!r}"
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
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_text):
        raise ValueError(
            f"{name} must not contain lone UTF-16 surrogates: {_safe_path_text(raw_text)!r}"
        )
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise ValueError(f"{name} must not contain non-ASCII-space whitespace: {raw_text!r}")
    if not raw_text.strip():
        return None
    if raw_text != raw_text.lstrip():
        if require_absolute:
            raise ValueError(
                f"{name} must be an absolute path without leading whitespace: {raw_text!r}"
            )
        raise ValueError(f"{name} must not have leading whitespace: {raw_text!r}")
    if reject_dot_segments:
        _assert_no_dot_segments(raw_text, error_cls=ValueError, label=name)
    expanded = _expand_path_strict(raw_text, label=name, env=env)
    expanded_text = str(expanded)
    _assert_no_control_chars_in_path(expanded_text, name)
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in expanded_text):
        raise ValueError(
            f"{name} must not contain lone UTF-16 surrogates: {_safe_path_text(expanded_text)!r}"
        )
    if any(ch != " " and ch.isspace() for ch in expanded_text):
        raise ValueError(f"{name} must not contain non-ASCII-space whitespace: {raw_text!r}")
    if reject_dot_segments:
        _assert_no_dot_segments(expanded, error_cls=ValueError, label=name)
    if require_absolute and not expanded.is_absolute():
        raise ValueError(f"{name} must be an absolute path: {raw_text!r}")
    if reject_symlink:
        try:
            expanded_is_symlink = is_symlink_strict(expanded)
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid {name} path: {scrub_surrogates(str(exc))}") from exc
        if expanded_is_symlink:
            raise ValueError(
                f"{name} path {_safe_path_text(expanded)} is a symlink; refusing symlinked path"
            )
    if reject_parent_symlink:
        try:
            parent_is_symlink = is_symlink_strict(expanded.parent)
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"invalid {name} parent path: {scrub_surrogates(str(exc))}"
            ) from exc
        if parent_is_symlink:
            raise ValueError(
                f"{name} parent {_safe_path_text(expanded.parent)} is a symlink; refusing symlinked path"
            )
    return expanded


def _find_line_end(text: str, start: int) -> int:
    nl = text.find("\n", start)
    end = len(text) if nl == -1 else nl
    if end > start and text[end - 1] == "\r":
        end -= 1
    return end


def _has_cookie_pair(text: str, start: int, end: int) -> bool:
    search_from = start
    while search_from < end:
        eq_pos = text.find("=", search_from, end)
        if eq_pos == -1:
            return False
        if eq_pos > start and text[eq_pos - 1] in _COOKIE_NAME_CHARS:
            return True
        search_from = eq_pos + 1
    return False


def _py_prefix_start(text: str, q_start: int, min_start: int = 0) -> int:
    for width in (2, 1):
        prefix_start = q_start - width
        if prefix_start < min_start:
            continue
        if prefix_start > 0 and (text[prefix_start - 1].isalnum() or text[prefix_start - 1] == "_"):
            continue
        if text[prefix_start:q_start].lower() in _PY_STRING_PREFIXES:
            return prefix_start
    return q_start


def _is_py_string_prefix_before(text: str, q_start: int) -> bool:
    return _py_prefix_start(text, q_start) < q_start


def _prefixed_quote_pos(text: str, start: int) -> int:
    length = len(text)
    if start < length and text[start] in ("'", '"'):
        return start
    if start + 1 < length and text[start].lower() in _PY_STRING_PREFIXES and text[start + 1] in ("'", '"'):
        return start + 1
    if (
        start + 2 < length
        and text[start : start + 2].lower() in _PY_STRING_PREFIXES
        and text[start + 2] in ("'", '"')
    ):
        return start + 2
    return -1


def _has_unescaped_quote(inner: str, quote: str) -> bool:
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return True
        i += 1
    return False


def _find_closing_bracket(text: str, start: int, line_end: int) -> int:
    """Return index of the first enclosing ``]`` in ``text[start:line_end]``, skipping ``[REDACTED]`` spans."""
    k = start
    while k < line_end:
        if text.startswith("[REDACTED]", k, line_end):
            k += len("[REDACTED]")
            continue
        if text[k] == "]":
            return k
        k += 1
    return line_end


def _scan_delimited_unquoted_end(text: str, start: int, line_end: int) -> int:
    """Scan an unquoted value inside a quoted-key container up to ``,``/``}``/``]`` or ``line_end``."""
    k = start
    while k < line_end:
        if text.startswith("[REDACTED]", k, line_end):
            k += len("[REDACTED]")
            continue
        if text[k] in (",", "}", "]"):
            break
        k += 1
    while k > start and text[k - 1] in (" ", "\t"):
        k -= 1
    return k


def _unescape_quote_layer(inner: str, quote: str) -> str:
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\":
            j = i
            while j < n and inner[j] == "\\":
                j += 1
            bs = j - i
            if j < n and inner[j] == quote and bs % 2 == 1:
                out.append("\\" * (bs // 2))
                out.append(quote)
                i = j + 1
            else:
                out.append(inner[i:j])
                i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _reescape_quote_layer(text: str, quote: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            j = i
            while j < n and text[j] == "\\":
                j += 1
            bs = j - i
            if j < n and text[j] == quote:
                out.append("\\" * (2 * bs + 1))
                out.append(quote)
                i = j + 1
            else:
                out.append(text[i:j])
                i = j
            continue
        if ch == quote:
            out.append("\\")
            out.append(quote)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _redact_triple_quote_escaped_gaps(
    text: str, quote: str, *, _depth: int
) -> tuple[str, bool]:
    """Redact escaped-quote assignments in outside-of-quote gaps inside a mixed triple-quoted string."""
    escaped_q = f"\\{quote}"
    n = len(text)
    out: list[str] = []
    gap_start = 0
    i = 0
    no_close_until = -1
    cached_line_end = -1
    matched = False
    mutated = False

    def _emit_gap(start: int, end: int) -> None:
        nonlocal matched, mutated
        if start >= end:
            return
        gap = text[start:end]
        if escaped_q in gap and (":" in gap or "=" in gap):
            decoded = _unescape_quote_layer(gap, quote)
            redacted_decoded, gap_matched = _redact_assignment_secrets_with_flag(
                decoded, _depth=_depth
            )
            if gap_matched:
                matched = True
            if redacted_decoded != decoded:
                out.append(_reescape_quote_layer(redacted_decoded, quote))
                mutated = True
                return
        out.append(gap)

    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            q_close = -1
            if i >= no_close_until:
                if i > cached_line_end:
                    cached_line_end = _find_line_end(text, i)
                k = i + 1
                while k < cached_line_end:
                    c2 = text[k]
                    if c2 == "\\":
                        k += 2
                        continue
                    if c2 == quote:
                        q_close = k
                        break
                    k += 1
                if q_close == -1:
                    no_close_until = cached_line_end
            _emit_gap(gap_start, i)
            if q_close != -1:
                out.append(text[i : q_close + 1])
                i = q_close + 1
            else:
                out.append(ch)
                i += 1
            gap_start = i
            continue
        i += 1
    _emit_gap(gap_start, n)
    if not mutated:
        return text, matched
    return "".join(out), matched


def _redact_assignment_secrets_with_flag(text: str, *, _depth: int = 0) -> tuple[str, bool]:
    """Single-pass string-boundary-aware O(N) assignment/header redactor returning ``(redacted, matched_any)``."""
    out: list[str] = []
    cursor = 0
    pos = 0
    length = len(text)
    matched_any = False
    cached_line_end = -1
    cached_bracket_until = -1
    no_cookie_pair_until = -1
    no_close_dquote_until = -1
    no_close_squote_until = -1
    no_close_tdquote_until = -1
    no_close_tsquote_until = -1
    no_close_ml_tdquote_until = -1
    no_close_ml_tsquote_until = -1
    no_close_paren_until = -1

    def _line_end_for(idx: int) -> int:
        nonlocal cached_line_end
        if idx > cached_line_end:
            cached_line_end = _find_line_end(text, idx)
        return cached_line_end

    def _scan_closed_quote(q_start: int, quote: str) -> tuple[int, int]:
        nonlocal no_close_dquote_until, no_close_squote_until
        nonlocal no_close_tdquote_until, no_close_tsquote_until
        if q_start > 0 and text[q_start - 1] == "\\":
            bs = 0
            j = q_start - 1
            while j >= 0 and text[j] == "\\":
                bs += 1
                j -= 1
            if bs % 2 == 1:
                return -1, 1
        if (
            quote == "'"
            and q_start > 0
            and (text[q_start - 1].isalnum() or text[q_start - 1] == "_")
            and not _is_py_string_prefix_before(text, q_start)
        ):
            return -1, 1
        if text.startswith(quote * 3, q_start):
            if quote == '"':
                if q_start < no_close_tdquote_until:
                    return -1, 3
            elif q_start < no_close_tsquote_until:
                return -1, 3
            line_end = _line_end_for(q_start)
            k = q_start + 3
            while k < line_end:
                ch = text[k]
                if ch == "\\":
                    k += 2
                    continue
                if ch == quote and k + 2 < line_end and text[k + 1] == quote and text[k + 2] == quote:
                    return k, 3
                k += 1
            if quote == '"':
                no_close_tdquote_until = line_end
            else:
                no_close_tsquote_until = line_end
            return -1, 3
        if quote == '"':
            if q_start < no_close_dquote_until:
                return -1, 1
        elif q_start < no_close_squote_until:
            return -1, 1
        line_end = _line_end_for(q_start)
        k = q_start + 1
        while k < line_end:
            ch = text[k]
            if ch == "\\":
                k += 2
                continue
            if ch == quote:
                return k, 1
            k += 1
        if quote == '"':
            no_close_dquote_until = line_end
        else:
            no_close_squote_until = line_end
        return -1, 1

    def _redact_inner_span(inner_start: int, q_close: int, delim_len: int, quote: str) -> bool:
        """Redact secrets inside ``text[inner_start:q_close]``; return True iff any secret matched."""
        nonlocal cursor, matched_any
        if _depth >= 3 or (
            text.find(":", inner_start, q_close) == -1
            and text.find("=", inner_start, q_close) == -1
        ):
            return False
        inner = text[inner_start:q_close]
        delim = quote * delim_len
        escaped_q = f"\\{quote}"
        if escaped_q in inner and (delim_len == 1 or not _has_unescaped_quote(inner, quote)):
            decoded = _unescape_quote_layer(inner, quote)
            redacted_decoded, inner_matched = _redact_assignment_secrets_with_flag(
                decoded, _depth=_depth + 1
            )
            if inner_matched:
                matched_any = True
            if redacted_decoded != decoded:
                redacted_inner = _reescape_quote_layer(redacted_decoded, quote)
                out.append(text[cursor:inner_start])
                out.append(redacted_inner)
                out.append(delim)
                cursor = q_close + delim_len
                return True
            return inner_matched
        redacted_inner, inner_matched = _redact_assignment_secrets_with_flag(
            inner, _depth=_depth + 1
        )
        if delim_len == 3 and escaped_q in redacted_inner and _has_unescaped_quote(redacted_inner, quote):
            redacted_inner, gap_matched = _redact_triple_quote_escaped_gaps(
                redacted_inner, quote, _depth=_depth + 1
            )
            if gap_matched:
                inner_matched = True
        if inner_matched:
            matched_any = True
        if redacted_inner != inner:
            out.append(text[cursor:inner_start])
            out.append(redacted_inner)
            out.append(delim)
            cursor = q_close + delim_len
            return True
        return inner_matched

    def _match_closed_multiline_triple_quote(q_pos: int) -> tuple[int, int] | None:
        nonlocal no_close_ml_tdquote_until, no_close_ml_tsquote_until
        if text.startswith('"""', q_pos):
            quote = '"'
            if q_pos < no_close_ml_tdquote_until:
                return None
        elif text.startswith("'''", q_pos):
            quote = "'"
            if q_pos < no_close_ml_tsquote_until:
                return None
        else:
            return None
        k = q_pos + 3
        while k < length:
            ch = text[k]
            if ch == "\\":
                k += 2
                continue
            if ch == quote and k + 2 < length and text[k + 1] == quote and text[k + 2] == quote:
                return q_pos + 3, k
            k += 1
        if quote == '"':
            no_close_ml_tdquote_until = length
        else:
            no_close_ml_tsquote_until = length
        return None

    def _match_quoted_value(q_pos: int) -> tuple[int, int, int, bool] | None:
        ml_match = _match_closed_multiline_triple_quote(q_pos)
        if ml_match is not None:
            inner_start, q_close = ml_match
            return inner_start, q_close, q_close + 3, True
        quote_match = _QUOTED_VALUE_RE.match(text, q_pos)
        if quote_match is None:
            return None
        q_end = quote_match.end()
        d_len = (
            3
            if (
                quote_match.group("tsq_open") is not None
                or quote_match.group("tdq_open") is not None
            )
            else 1
        )
        is_closed = (
            quote_match.group("tsq_close") is not None
            or quote_match.group("tdq_close") is not None
            or quote_match.group("sq_close") is not None
            or quote_match.group("dq_close") is not None
        )
        inner_start = q_pos + d_len
        inner_end = q_end - d_len if is_closed else q_end
        return inner_start, inner_end, q_end, is_closed

    def _consume_adjacent_value_tail(end_pos: int) -> int:
        nonlocal no_close_paren_until
        line_end = _line_end_for(end_pos)
        while end_pos < line_end and text[end_pos] not in (
            " ",
            "\t",
            "\r",
            "\n",
            ",",
            ";",
            "]",
            "}",
            ")",
        ):
            if text[end_pos] == "(":
                if end_pos < no_close_paren_until:
                    break
                depth = 1
                k = end_pos + 1
                while k < line_end and depth > 0:
                    ch = text[k]
                    if ch in ("'", '"'):
                        q_c, d_len = _scan_closed_quote(k, ch)
                        if q_c != -1:
                            k = q_c + d_len
                            continue
                        k += d_len
                        continue
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                    k += 1
                if depth == 0:
                    end_pos = k
                    continue
                no_close_paren_until = line_end
                break
            q_pos = _prefixed_quote_pos(text, end_pos)
            if q_pos != -1:
                ml_match = _match_closed_multiline_triple_quote(q_pos)
                if ml_match is not None:
                    end_pos = ml_match[1] + 3
                    line_end = _line_end_for(end_pos)
                    continue
                q_c, d_len = _scan_closed_quote(q_pos, text[q_pos])
                if q_c != -1:
                    end_pos = q_c + d_len
                    continue
            if text.startswith("[REDACTED]", end_pos, line_end):
                end_pos += len("[REDACTED]")
                continue
            end_pos += 1
        return end_pos

    def _match_value_end(start: int) -> int | None:
        q_pos = _prefixed_quote_pos(text, start)
        if q_pos != -1:
            q_val = _match_quoted_value(q_pos)
            if q_val is not None:
                return _consume_adjacent_value_tail(q_val[2])
        val_match = _ASSIGNMENT_VALUE_RE.match(text, start)
        if val_match is None:
            return None
        return _consume_adjacent_value_tail(val_match.end())

    def _consume_auth_scheme_eq(key_span_start: int, val_start: int) -> int | None:
        val_match = _ASSIGNMENT_VALUE_RE.match(text, val_start)
        if val_match is None:
            return None
        scheme_lower = text[val_start : val_match.end()].lower()
        if scheme_lower in ("digest", "aws4-hmac-sha256"):
            return _header_line_end(key_span_start, val_start)
        after_scheme = val_match.end()
        while after_scheme < length and text[after_scheme] in (" ", "\t"):
            after_scheme += 1
        cred_end = _match_value_end(after_scheme)
        tok_end = cred_end if cred_end is not None else val_match.end()
        after_v = tok_end
        while after_v < length and text[after_v] in (" ", "\t"):
            after_v += 1
        if after_v < length and text[after_v] == ";":
            return _header_line_end(key_span_start, val_start)
        return tok_end

    def _redact_closed_string_body(q_start: int, q_close: int, delim_len: int, quote: str) -> int:
        _redact_inner_span(q_start + delim_len, q_close, delim_len, quote)
        return q_close + delim_len

    def _consume_closed_string(q_start: int, quote: str) -> int:
        q_close, delim_len = _scan_closed_quote(q_start, quote)
        if q_close == -1:
            return q_start + delim_len
        return _redact_closed_string_body(q_start, q_close, delim_len, quote)

    def _header_line_end(key_span_start: int, val_start: int) -> int:
        nonlocal cached_bracket_until
        line_end = _line_end_for(val_start)
        if key_span_start > 0 and text[key_span_start - 1] == "[":
            if val_start < cached_bracket_until:
                return cached_bracket_until
            cached_bracket_until = _find_closing_bracket(text, val_start, line_end)
            return cached_bracket_until
        return line_end

    while pos < length:
        key_match = _ASSIGNMENT_SCAN_RE.search(text, pos)
        if key_match is None:
            break
        strq = key_match.group("strq")
        if strq is not None:
            q_start = key_match.start()
            q_close, delim_len = _scan_closed_quote(q_start, strq)
            if q_close == -1:
                pos = q_start + delim_len
                continue
            q_end = q_close + delim_len
            key_start = _py_prefix_start(text, q_start, cursor)
            sep_pos = q_end
            while sep_pos < length and text[sep_pos] in (" ", "\t"):
                sep_pos += 1
            is_quoted_key_candidate = (
                (
                    key_start == 0
                    or not (
                        text[key_start - 1].isalnum()
                        or text[key_start - 1] in ("_", "-", "=")
                    )
                )
                and sep_pos < length
                and (
                    text[sep_pos] == ":"
                    or (
                        text[sep_pos] == "="
                        and not (sep_pos + 1 < length and text[sep_pos + 1] == "=")
                    )
                )
            )
            if not is_quoted_key_candidate:
                pos = _redact_closed_string_body(q_start, q_close, delim_len, strq)
                continue
            if _redact_inner_span(q_start + delim_len, q_close, delim_len, strq):
                pos = q_end
                continue
            key = text[q_start + delim_len : q_close]
            sep = text[sep_pos]
            rendered_prefix = f"{text[key_start:q_end]}{sep}"
            key_span_start = key_start
            key_span_end = sep_pos + 1
            is_quoted_key = True
        else:
            key = key_match.group("ukey")
            sep = key_match.group("usep")
            rendered_prefix = f"{key}{sep}"
            key_span_start = key_match.start()
            key_span_end = key_match.end()
            is_quoted_key = False

        is_concrete_secret = _CONCRETE_SECRET_KEY_KEYWORD_RE.search(key) is not None
        is_auth_header = not is_concrete_secret and _AUTH_HEADER_KEY_RE.search(key) is not None
        is_cookie_header = (
            not is_concrete_secret
            and not is_auth_header
            and _COOKIE_HEADER_KEY_RE.search(key) is not None
        )
        if not (is_concrete_secret or is_auth_header or is_cookie_header):
            if sep == "=":
                v = key_span_end
                while v < length and text[v] in (" ", "\t"):
                    v += 1
                q_pos = _prefixed_quote_pos(text, v)
                if q_pos != -1:
                    pos = _consume_closed_string(q_pos, text[q_pos])
                    continue
            pos = key_span_end
            continue

        prefix_match = _ASSIGNMENT_PREFIX_RE.match(text, key_span_end)
        val_start = prefix_match.end() if prefix_match is not None else key_span_end
        if val_start >= length:
            pos = key_span_end
            continue

        val_end: int | None = None
        if is_concrete_secret:
            if (
                _prefixed_quote_pos(text, val_start) == -1
                and _AUTH_HEADER_SCHEME_RE.match(text, val_start) is not None
            ):
                if is_quoted_key:
                    val_end = _scan_delimited_unquoted_end(text, val_start, _line_end_for(val_start))
                elif sep == ":":
                    val_end = _header_line_end(key_span_start, val_start)
                else:
                    val_end = _consume_auth_scheme_eq(key_span_start, val_start)
            else:
                val_end = _match_value_end(val_start)
        elif is_auth_header:
            q_pos = _prefixed_quote_pos(text, val_start)
            q_val = _match_quoted_value(q_pos) if q_pos != -1 else None
            if q_val is not None:
                inner_start, inner_end, q_end, is_closed = q_val
                tail_end = _consume_adjacent_value_tail(q_end)
                scheme_start = inner_start
                while scheme_start < inner_end and text[scheme_start] in (" ", "\t", "\r", "\n"):
                    scheme_start += 1
                if (
                    is_quoted_key
                    or sep == "="
                    or _AUTH_HEADER_SCHEME_RE.match(text, scheme_start, inner_end) is not None
                    or text.startswith("[REDACTED]", scheme_start, inner_end)
                    or (
                        is_closed
                        and tail_end > q_end
                        and _AUTH_HEADER_SCHEME_RE.match(
                            text[scheme_start:inner_end] + text[q_end:tail_end]
                        )
                        is not None
                    )
                ):
                    val_end = tail_end
            elif not is_quoted_key and _AUTH_HEADER_SCHEME_RE.match(text, val_start) is not None:
                val_end = (
                    _header_line_end(key_span_start, val_start)
                    if sep == ":"
                    else _consume_auth_scheme_eq(key_span_start, val_start)
                )
            elif is_quoted_key and _AUTH_HEADER_SCHEME_RE.match(text, val_start) is not None:
                val_end = _scan_delimited_unquoted_end(text, val_start, _line_end_for(val_start))
            elif text.startswith("[REDACTED]", val_start):
                val_end = _match_value_end(val_start) or (val_start + len("[REDACTED]"))
            elif is_quoted_key or sep == "=":
                val_end = _match_value_end(val_start)
        else:
            q_pos = _prefixed_quote_pos(text, val_start)
            q_val = _match_quoted_value(q_pos) if q_pos != -1 else None
            if q_val is not None:
                inner_start, inner_end, q_end, _ = q_val
                tail_end = _consume_adjacent_value_tail(q_end)
                after_q = tail_end
                while after_q < length and text[after_q] in (" ", "\t"):
                    after_q += 1
                if (after_q < length and text[after_q] in ("=", ";")) or (
                    tail_end > q_end and text[q_end] == "="
                ):
                    val_end = (
                        _scan_delimited_unquoted_end(text, val_start, _line_end_for(tail_end))
                        if is_quoted_key
                        else _header_line_end(key_span_start, val_start)
                    )
                elif (
                    is_quoted_key
                    or sep == "="
                    or text.startswith("[REDACTED]", inner_start, inner_end)
                    or _has_cookie_pair(text, inner_start, inner_end)
                ):
                    val_end = tail_end
            elif not is_quoted_key and text.startswith("[REDACTED]", val_start):
                red_end = _match_value_end(val_start) or (val_start + len("[REDACTED]"))
                after_r = red_end
                while after_r < length and text[after_r] in (" ", "\t"):
                    after_r += 1
                if after_r < length and text[after_r] in ("=", ";"):
                    val_end = _header_line_end(key_span_start, val_start)
                else:
                    val_end = red_end
            elif is_quoted_key or sep == "=":
                tok_end = _match_value_end(val_start)
                if tok_end is not None:
                    if _AUTH_HEADER_SCHEME_RE.match(text, val_start) is not None:
                        after_scheme = tok_end
                        while after_scheme < length and text[after_scheme] in (" ", "\t"):
                            after_scheme += 1
                        cred_end = _match_value_end(after_scheme)
                        if cred_end is not None:
                            tok_end = cred_end
                    after_v = tok_end
                    while after_v < length and text[after_v] in (" ", "\t"):
                        after_v += 1
                    if after_v < length and text[after_v] in ("=", ";"):
                        val_end = (
                            _scan_delimited_unquoted_end(text, val_start, _line_end_for(tok_end))
                            if is_quoted_key
                            else _header_line_end(key_span_start, val_start)
                        )
                    else:
                        val_end = tok_end
            else:
                scope_end = _header_line_end(key_span_start, val_start)
                if scope_end > no_cookie_pair_until:
                    if _has_cookie_pair(text, val_start, scope_end):
                        val_end = scope_end
                    else:
                        no_cookie_pair_until = max(no_cookie_pair_until, scope_end)

        if val_end is None:
            pos = key_span_end
            continue

        matched_any = True
        out.append(text[cursor:key_span_start])
        out.append(f"{rendered_prefix}[REDACTED]")
        cursor = val_end
        pos = cursor
    if cursor == 0:
        return text, matched_any
    out.append(text[cursor:])
    return "".join(out), matched_any


def _redact_assignment_secrets(text: str, *, _depth: int = 0) -> str:
    """Single-pass string-boundary-aware O(N) assignment and header redactor."""
    return _redact_assignment_secrets_with_flag(text, _depth=_depth)[0]


def _redact_secrets(text: str) -> str:
    """Replace common secret/credential patterns in ``text`` with ``[REDACTED]``."""
    redacted = _SECRET_REDACTION_PATTERNS[0].sub("[REDACTED]", text)
    redacted = _redact_assignment_secrets(redacted)
    after_patterns = redacted
    for pattern in _SECRET_REDACTION_PATTERNS[1:]:
        after_patterns = pattern.sub("[REDACTED]", after_patterns)
    if after_patterns != redacted:
        after_patterns = _redact_assignment_secrets(after_patterns)
    return after_patterns


def _neutralize_broken_stderr(stream: TextIO) -> None:
    """Redirect a broken real ``sys.stderr`` fd to ``os.devnull`` so CPython exits 0 instead of 120 (R105-COD-B1 / R106-SEC-M1 / R107-SEC-L1)."""
    if stream is not sys.stderr or stream is sys.stdout or stream is sys.stdin:
        return

    def _safe_fileno(candidate: object) -> int | None:
        fileno_fn = getattr(candidate, "fileno", None)
        if not callable(fileno_fn):
            return None
        try:
            raw_fd = fileno_fn()
        except (AttributeError, OSError, TypeError, ValueError):
            return None
        if isinstance(raw_fd, int) and not isinstance(raw_fd, bool):
            return raw_fd
        return None

    fd = _safe_fileno(stream)
    if fd is None or fd < 2:
        return
    if fd in {_safe_fileno(sys.stdout), _safe_fileno(sys.stdin)}:
        return
    try:
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        if devnull_fd != fd:
            os.dup2(devnull_fd, fd)
    except OSError:
        pass
    finally:
        if devnull_fd >= 0 and devnull_fd != fd:
            try:
                os.close(devnull_fd)
            except OSError:
                pass


def _stderr_log(stream: TextIO | None, message: str) -> None:
    """Emit a secret-redacted, sanitized, single-line diagnostic to ``stream`` when non-None."""
    if stream is not None:
        sanitized = sanitize_directive_text(
            _redact_secrets(scrub_surrogates(str(message)[:4096])), bound=1024
        )
        single_line = " ".join(sanitized.splitlines()).strip()
        if len(single_line) > 1024:
            single_line = single_line[:1024].rstrip()
        if single_line:
            try:
                print(single_line, file=stream)
            except UnicodeEncodeError:
                ascii_line = single_line.encode("ascii", errors="replace").decode("ascii")
                try:
                    print(ascii_line, file=stream)
                except (OSError, UnicodeEncodeError, ValueError):
                    _neutralize_broken_stderr(stream)
            except (OSError, ValueError):
                _neutralize_broken_stderr(stream)


def _sanitize_reason(
    text: str | None,
    *,
    bound: int = DENY_REASON_MAX_CHARS,
    fallback: str = "",
) -> str:
    """Redact credentials (before newline collapse) and head-bound reason text via G-63/G-66."""
    safe_fallback = scrub_surrogates(fallback) if isinstance(fallback, str) else ""
    if not isinstance(text, str) or not text:
        return safe_fallback
    capped = scrub_surrogates(text[: max(bound * 8, 8192)])
    redacted = _redact_secrets(capped)
    cleaned = sanitize_directive_text(redacted, bound=bound)
    return cleaned if cleaned else safe_fallback


def _redact_shadow_reason(text: str | None) -> str:
    """Redact common credential patterns (before newline collapse) and bound shadow-log text."""
    if not isinstance(text, str) or not text:
        return ""
    capped = scrub_surrogates(text[: max(MAX_SHADOW_REASON_CHARS * 8, 8192)])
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
            raise BridgeConfigFieldError(
                "mode",
                f"mode must be one of {sorted(GATE_MODES)}, got {self.mode!r}",
            )
        if not isinstance(self.default_role, str) or self.default_role not in DEFAULT_ROLES:
            raise BridgeConfigFieldError(
                "default_role",
                f"default_role must be one of {sorted(DEFAULT_ROLES)}, "
                f"got {self.default_role!r}",
            )
        if isinstance(self.enforce_gates, (str, bytes)) or not isinstance(
            self.enforce_gates, (tuple, list)
        ):
            raise BridgeConfigFieldError(
                "enforce_gates",
                "enforce_gates must be a sequence of gate name strings",
            )
        normalized_enforced: list[str] = []
        for item in self.enforce_gates:
            if not isinstance(item, str) or not item.strip():
                raise BridgeConfigFieldError(
                    "enforce_gates",
                    f"invalid gate name in enforce_gates: {item!r}",
                )
            normalized_enforced.append(item.strip())
        object.__setattr__(self, "enforce_gates", tuple(normalized_enforced))

        if not isinstance(self.gates, Mapping):
            raise BridgeConfigFieldError(
                "gates",
                "gates must be a mapping of gate name -> mode",
            )
        normalized_gates: dict[str, str] = {}
        for gate_name, gate_mode in self.gates.items():
            if not isinstance(gate_name, str) or not gate_name.strip():
                raise BridgeConfigFieldError("gates", f"invalid gate key: {gate_name!r}")
            if not isinstance(gate_mode, str) or gate_mode not in GATE_MODES:
                raise BridgeConfigFieldError(
                    "gates",
                    f"gate {gate_name!r} mode must be one of {sorted(GATE_MODES)}, "
                    f"got {gate_mode!r}",
                )
            normalized_gates[gate_name.strip()] = gate_mode
        object.__setattr__(self, "gates", normalized_gates)

        object.__setattr__(
            self,
            "plugin_root",
            _call_field(
                "plugin_root",
                _optional_path,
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
            _call_field(
                "state_root",
                _optional_path,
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
            _call_field(
                "warm_socket",
                _optional_path,
                self.warm_socket,
                "warm_socket",
                reject_dot_segments=True,
                reject_symlink=True,
                reject_parent_symlink=True,
                require_absolute=True,
            ),
        )
        object.__setattr__(
            self,
            "python",
            _call_field("python", _normalize_python_setting, self.python),
        )
        if not isinstance(self.warm_worker, bool):
            raise BridgeConfigFieldError(
                "warm_worker",
                f"warm_worker must be a bool, got {type(self.warm_worker).__name__}",
            )
        object.__setattr__(
            self,
            "config_dir",
            _call_field("config_dir", _optional_path, self.config_dir, "config_dir"),
        )


def _open_read_regular_safe(
    path: Path,
    *,
    max_bytes: int = MAX_CONFIG_BYTES,
    dir_fd: int | None = None,
) -> bytes:
    """Read a regular file without following symlinks, blocking on FIFOs, or leaking fds."""
    safe_path = _safe_path_text(path)
    if dir_fd is None:
        try:
            is_sym = is_symlink_strict(path)
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"invalid file path {safe_path}: {scrub_surrogates(str(exc))}"
            ) from exc
        if is_sym:
            raise UnsafeStatePathError(f"refusing symlinked file: {safe_path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    open_target = path.name if dir_fd is not None else str(path)
    try:
        fd = os.open(open_target, flags, dir_fd=dir_fd)
    except ValueError as exc:
        raise ValueError(
            f"invalid file path {safe_path}: {scrub_surrogates(str(exc))}"
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafeStatePathError(f"refusing symlinked file: {safe_path}") from exc
        if exc.errno == errno.ENXIO:
            raise UnsafeStatePathError(
                f"refusing non-regular file (FIFO/device): {safe_path}"
            ) from exc
        if exc.errno == errno.EISDIR:
            raise UnsafeStatePathError(f"path is a directory: {safe_path}") from exc
        raise

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular file: {safe_path}")
        if st.st_size > max_bytes:
            raise ValueError(
                f"file {safe_path} exceeds maximum allowed size ({max_bytes} bytes)"
            )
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
        raise ValueError(
            f"file {safe_path} exceeds maximum allowed size ({max_bytes} bytes)"
        )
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
    ``dir_fd``-pinned config documents validate with identical semantics
    (treating empty/whitespace ``pluginRoot``/``stateRoot``/``warmSocket``
    strings as unset ``None``, while requiring ``python`` to be a non-empty,
    unpadded interpreter string or ``None``) without re-opening the path.
    """
    if not isinstance(data, Mapping):
        raise ValueError(f"config in {scrub_surrogates(source)} must be a JSON object")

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
        plugin_root = _call_field(
            "plugin_root",
            _optional_path,
            plugin_root,
            "plugin_root",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=env,
        )
        state_root = _call_field(
            "state_root",
            _optional_path,
            state_root,
            "state_root",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=env,
        )
        warm_socket = _call_field(
            "warm_socket",
            _optional_path,
            warm_socket,
            "warm_socket",
            reject_dot_segments=True,
            reject_symlink=True,
            reject_parent_symlink=True,
            require_absolute=True,
            env=env,
        )
        python = _call_field("python", _normalize_python_setting, python, env=env)
        config_dir = _call_field(
            "config_dir", _optional_path, config_dir, "config_dir", env=env
        )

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
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_text_path):
        raise ValueError(
            f"config must not contain lone UTF-16 surrogates: {_safe_path_text(raw_text_path)!r}"
        )
    config_path = _expand_path_strict(raw_text_path, label="config", env=env)
    config_path_text = str(config_path)
    _assert_no_control_chars_in_path(config_path_text, "config")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in config_path_text):
        raise ValueError(
            f"config must not contain lone UTF-16 surrogates: {_safe_path_text(config_path_text)!r}"
        )
    parent_text = str(config_path.parent)
    _assert_no_control_chars_in_path(parent_text, "config")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in parent_text):
        raise ValueError(
            f"config parent must not contain lone UTF-16 surrogates: {_safe_path_text(parent_text)!r}"
        )
    raw_bytes = _open_read_regular_safe(config_path, max_bytes=MAX_CONFIG_BYTES)
    raw_text = raw_bytes.decode("utf-8")
    try:
        data = json.loads(raw_text)
    except (ValueError, RecursionError) as exc:
        raise ValueError(
            f"invalid JSON in {_safe_path_text(config_path)}: {scrub_surrogates(str(exc))}"
        ) from exc

    resolved_config_dir: Path | None
    try:
        parent_is_symlink = is_symlink_strict(config_path.parent)
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"invalid config parent path {_safe_path_text(config_path.parent)}: {scrub_surrogates(str(exc))}"
        ) from exc
    if parent_is_symlink:
        resolved_config_dir = None
    else:
        try:
            resolved_config_dir = config_path.resolve().parent
        except (OSError, ValueError, RuntimeError):
            resolved_config_dir = config_path.parent
        resolved_dir_text = str(resolved_config_dir)
        _assert_no_control_chars_in_path(resolved_dir_text, "config")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_dir_text):
            raise ValueError(
                f"config parent must not contain lone UTF-16 surrogates: {_safe_path_text(resolved_dir_text)!r}"
            )
        if any(ch != " " and ch.isspace() for ch in resolved_dir_text):
            raise ValueError(
                f"config parent must not contain non-ASCII-space whitespace: {_safe_path_text(resolved_dir_text)!r}"
            )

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
        digest = hashlib.sha256(scrub_surrogates(leaf).encode("utf-8")).hexdigest()[:8]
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


def _sanitize_project_dir(value: Any) -> str | None:
    """Return a validated absolute project directory string without unsafe controls, lone surrogates, non-ASCII whitespace, or ``..``, or None (R36-S2 / R60-C-S1 / R105-COD-S1 / COLD-R121-S1)."""
    if not isinstance(value, str) or not value.strip():
        return None
    if value == "." or _has_unsafe_path_chars(value):
        return None
    try:
        path = Path(value)
    except (ValueError, OSError):
        return None
    if not path.is_absolute() or ".." in path.parts:
        return None
    return value


def _normalize_member_name(raw_name: str, *, fallback_prefix: str = "agent") -> str:
    """Normalize a specialist name to a strict ``board_legacy.py`` SAFE_COMPONENT slug (R14-B1).

    NFKC-normalizes, strips, lowercases, replaces runs of non-``[a-z0-9-]`` with
    ``-``, collapses repeated hyphens, and trims leading/trailing hyphens. Empty
    results or slugs >64 chars fall back to a deterministic SHA-256 suffixed slug
    guaranteed to satisfy ``^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$`` and ``<= 64`` chars.
    """
    normalized = unicodedata.normalize("NFKC", str(raw_name or "")).strip()
    safe_normalized = scrub_surrogates(normalized)
    slug = re.sub(r"[^a-z0-9-]+", "-", normalized.lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug:
        digest = hashlib.sha256(safe_normalized.encode("utf-8")).hexdigest()[:8]
        return f"{fallback_prefix}-{digest}"
    if len(slug) > 64:
        digest = hashlib.sha256(safe_normalized.encode("utf-8")).hexdigest()[:8]
        prefix = slug[:55].rstrip("-") or fallback_prefix
        return f"{prefix}-{digest}"
    if _BOARD_SLUG_RE.fullmatch(slug):
        return slug
    digest = hashlib.sha256(safe_normalized.encode("utf-8")).hexdigest()[:8]
    return f"{fallback_prefix}-{digest}"


def _strip_pact_namespace(value: str) -> str:
    return value[5:] if len(value) >= 5 and value[:5].lower() == "pact:" else value


_is_cwd_or_home = is_cwd_or_home


def _resolve_override(name: str, local_value: Any, original_value: Any) -> Any:
    """Resolve monkeypatched overrides on either a submodule or the bridge facade."""
    if local_value is not original_value:
        return local_value
    facade = sys.modules.get("pact_harness.adapters.antigravity_bridge")
    if facade is not None:
        candidate = getattr(facade, name, original_value)
        if candidate is not original_value:
            return candidate
    return local_value
