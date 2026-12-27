"""Where the harness keeps things, and which Python runs PACT.

Two rules are worth stating because they look like details and are not.

Memory is not resolved from the state root. Upstream pins the memory database
to the home directory (its config module records that the pin is deliberate and
must not be migrated), so the harness must not "fix" it. The state root governs
sessions, teams, tasks, journals and context files; memory is reached through
the backend seam and reported by the memory backend itself.

The interpreter is resolved, never assumed. Upstream requires 3.12 and
certifies only 3.12 in CI, so a newer interpreter is allowed with a warning and
an older one is refused. The order is PACT_PYTHON, then python3, then the
interpreter DeepSeek Harness ships, which is the one we measured at 3.12.14.
"""

from __future__ import annotations

import errno
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

#: The upstream floor. Mirrors requires-python in PACT's pyproject.
MIN_PYTHON: tuple[int, int, int] = (3, 12, 0)

#: The interpreter version upstream CI certifies.
CERTIFIED_PYTHON: tuple[int, int] = (3, 12)

#: The DSH application bundle's own interpreter, when installed.
DSH_BUNDLED_PYTHON = (
    Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime")
    / "primary-runtime/dependencies/python/bin/python3"
)

_PIN_RELATIVE = Path("harness/pact-pin.json")
_VENDOR_RELATIVE = Path("vendor/pact-plugin")

#: Upstream's repository wraps the plugin in a directory of the same name, so
#: the tree that contains hooks/, agents/ and skills/ is one level below the
#: submodule. Resolution accepts either shape: a caller may point
#: PACT_PLUGIN_ROOT at the repository or at the plugin directory.
_PLUGIN_MARKER = Path("hooks/hooks.json")


def _expanded(value: str, home: Path) -> Path:
    return expand_tilde_path_strict(value, home=home)


_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)


def _has_unsafe_control_char(text: str) -> bool:
    """Return True when ``text`` contains C0, DEL/C1, line-separator, bidi, or lone surrogate chars."""
    return bool(_UNSAFE_PATH_CONTROL_RE.search(text))


def _scrub_surrogates(text: str) -> str:
    """Replace lone UTF-16 surrogates (U+D800..U+DFFF) with U+FFFD."""
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        return text
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)


_MAX_SYMLINK_HOPS = 40


def is_symlink_strict(path: Path) -> bool:
    """Return True if ``path`` is a symlink, propagating ``ELOOP``/``EACCES`` across Python 3.12-3.14+."""
    if path.is_symlink():
        return True
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _realpath_allow_missing_fallback(candidate: Path) -> Path:
    """Pure-stdlib ``ALLOW_MISSING`` path resolver failing closed on loops, EACCES, and >40 symlink hops."""
    raw = os.fspath(candidate)
    if os.path.isabs(raw):
        base = os.sep
        rest = raw.lstrip(os.sep)
    else:
        base = os.path.realpath(os.getcwd(), strict=True)
        rest = raw
    seen: dict[str, str | None] = {}
    hops = 0

    def _walk(path: str, remaining: str) -> str:
        nonlocal hops
        while remaining:
            name, _, remaining = remaining.partition(os.sep)
            if not name or name == ".":
                continue
            if name == "..":
                try:
                    os.lstat(os.path.join(path, ".."))
                except FileNotFoundError:
                    pass
                path = os.path.dirname(path)
                continue
            newpath = os.path.join(path, name)
            try:
                st = os.lstat(newpath)
            except FileNotFoundError:
                path = newpath
                continue
            if stat.S_ISLNK(st.st_mode):
                hops += 1
                if hops > _MAX_SYMLINK_HOPS:
                    raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), newpath)
                if newpath in seen:
                    cached = seen[newpath]
                    if cached is None:
                        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), newpath)
                    path = cached
                    continue
                seen[newpath] = None
                target = os.readlink(newpath)
                if os.path.isabs(target):
                    resolved_target = _walk(os.sep, target.lstrip(os.sep))
                else:
                    resolved_target = _walk(path, target)
                seen[newpath] = resolved_target
                path = resolved_target
            else:
                path = newpath
        return path

    return Path(_walk(base, rest))


def resolve_reject_eloop(candidate: Path) -> Path:
    """Resolve ``candidate`` while failing closed on symlink loops across Python 3.12-3.14+."""
    try:
        return candidate.resolve(strict=True)
    except FileNotFoundError:
        return _realpath_allow_missing_fallback(candidate)


_resolve_reject_eloop = resolve_reject_eloop


def resolve_safe_home(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | str | None = None,
) -> Path:
    """Resolve user home directory strictly, rejecting empty, whitespace, NUL, control/surrogate, or non-absolute values.

    Precedence:
      1. Explicit ``home`` parameter (validated as non-empty, NUL/control/surrogate-free, and absolute without stripping).
      2. Explicit ``env["HOME"]`` when ``env is not None and env is not os.environ and "HOME" in env``
         (never delegates to ``os.environ`` or ``Path.home()``).
      3. Ambient ``os.environ["HOME"]`` validation (including when ``env is None``, ``env is os.environ``,
         or ``env`` omits ``"HOME"``), followed by ``Path.home()`` so monkeypatched or OS home-lookup errors
         still surface cleanly while invalid ambient ``HOME`` values fail closed before ``Path.home()`` runs.

    ``Path(raw_home).is_absolute()`` is tested on the unstripped string so leading-whitespace
    values like ``HOME=" /tmp/evil"`` fail closed as non-absolute rather than resolving to ``/tmp/evil``.
    """
    def _validate_home_text(raw: str, *, nul_label: str = "HOME", check_blank: bool = True) -> Path:
        if any(ch != " " and ch.isspace() for ch in raw):
            raise ValueError(
                f"HOME must not contain non-ASCII-space whitespace: {_scrub_surrogates(raw)!r}"
            )
        if check_blank and not raw.strip():
            raise ValueError("HOME is empty or whitespace")
        if "\x00" in raw:
            raise ValueError(f"{nul_label} must not contain NUL byte")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw):
            raise ValueError(
                f"HOME must not contain lone UTF-16 surrogates: {_scrub_surrogates(raw)!r}"
            )
        if _has_unsafe_control_char(raw):
            raise ValueError(
                f"HOME must not contain control characters: {_scrub_surrogates(raw)!r}"
            )
        candidate = Path(raw)
        if not candidate.is_absolute():
            raise ValueError(f"home directory {_scrub_surrogates(raw)!r} is not absolute")
        return candidate

    if home is not None:
        raw_home = os.fspath(home)
        if not isinstance(raw_home, str):
            raise ValueError("HOME is empty or whitespace")
        return _validate_home_text(raw_home)

    if env is not None and env is not os.environ and "HOME" in env:
        env_home = env["HOME"]
        if not isinstance(env_home, str):
            raise ValueError("HOME is empty or whitespace")
        return _validate_home_text(env_home)

    os_home = os.environ.get("HOME")
    if os_home is not None:
        _validate_home_text(os_home)

    resolved = Path.home()
    resolved_str = str(resolved)
    _validate_home_text(resolved_str, nul_label="home directory", check_blank=False)
    return resolved


def expand_tilde_path_strict(
    raw_value: Path | str,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | str | None = None,
) -> Path:
    """Expand ``~`` strictly against validated ``HOME`` without escaping ``$HOME`` on ``~//<abs>``.

    Raises:
      - ``ValueError``: NUL byte, C0/DEL/C1/bidi/line-separator control or lone UTF-16 surrogate character, non-ASCII-space whitespace, empty/whitespace/relative/leading-space ``HOME``, or unexpanded/non-absolute ``~`` result.
      - ``RuntimeError`` / ``OSError``: OS/pwd failure when expanding an explicit ``~user`` prefix (e.g. unknown user).
    """
    raw_text = os.fspath(raw_value)
    if not isinstance(raw_text, str):
        raise ValueError(f"path must be a string or Path, got {type(raw_value).__name__}")
    if "\x00" in raw_text:
        raise ValueError("path must not contain NUL byte")
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise ValueError(
            f"path must not contain non-ASCII-space whitespace: {_scrub_surrogates(raw_text)!r}"
        )
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_text):
        raise ValueError(
            f"path must not contain lone UTF-16 surrogates: {_scrub_surrogates(raw_text)!r}"
        )
    if _has_unsafe_control_char(raw_text):
        raise ValueError(
            f"path must not contain control characters: {_scrub_surrogates(raw_text)!r}"
        )
    if raw_text == "~":
        return resolve_safe_home(env=env, home=home)
    if raw_text.startswith(("~/", "~\\")):
        resolved_home = resolve_safe_home(env=env, home=home)
        tail = raw_text[2:].lstrip("/\\")
        return resolved_home / tail if tail else resolved_home
    if raw_text.startswith("~"):
        expanded = Path(raw_text).expanduser()
        expanded_text = str(expanded)
        if "\x00" in expanded_text or expanded_text.startswith("~") or not expanded.is_absolute():
            raise ValueError(f"unexpandable home prefix {_scrub_surrogates(raw_text)!r}")
        if any(ch != " " and ch.isspace() for ch in expanded_text):
            raise ValueError(
                "expanded path must not contain non-ASCII-space whitespace: "
                f"{_scrub_surrogates(expanded_text)!r}"
            )
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in expanded_text):
            raise ValueError(
                "expanded path must not contain lone UTF-16 surrogates: "
                f"{_scrub_surrogates(expanded_text)!r}"
            )
        if _has_unsafe_control_char(expanded_text):
            raise ValueError(
                "expanded path must not contain control characters: "
                f"{_scrub_surrogates(expanded_text)!r}"
            )
        return expanded
    return Path(raw_text)


def is_cwd_or_home(
    directory: Path,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> bool:
    """True when ``directory`` resolves to the filesystem root, process CWD, or user home directory (failing closed as ``True`` when resolution fails)."""
    try:
        resolved = resolve_reject_eloop(directory)
    except (OSError, ValueError, RuntimeError):
        return True
    if resolved == Path(resolved.anchor):
        return True
    try:
        if resolved == resolve_reject_eloop(Path.cwd()):
            return True
    except (OSError, ValueError, RuntimeError):
        return True
    try:
        resolved_home = resolve_reject_eloop(resolve_safe_home(env=env, home=home))
        if resolved == resolved_home:
            return True
    except (OSError, ValueError, RuntimeError):
        return True
    return False


def find_harness_root(start: Path | None = None) -> Path | None:
    """Walk upward for the directory that holds the pin and the vendored tree."""
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / _PIN_RELATIVE).is_file():
            return candidate
    return None


def plugin_dir(base: Path) -> Path:
    """Return the directory that actually contains hooks/.

    Upstream's repository root holds a pact-plugin/ directory with the same
    contents one level down. Accepting either shape means a caller can name the
    checkout they see in their editor, not the internal path convention.
    """
    if (base / _PLUGIN_MARKER).is_file():
        return base
    nested = base / "pact-plugin"
    if (nested / _PLUGIN_MARKER).is_file():
        return nested
    return base


def resolve_raw_env_override(raw: str, var_name: str) -> str | None:
    """Validate an env path override without stripping trailing POSIX ASCII spaces (COLD-R93-B2).

    NUL bytes, non-ASCII whitespace (including pure NBSP ``\\u00a0``), lone UTF-16 surrogates,
    and C0/DEL/C1 or bidi/line-separator control characters are rejected BEFORE checking
    blankness so only empty or pure ASCII-space strings fall back as unset.
    """
    if "\x00" in raw:
        raise ValueError(f"{var_name} must not contain NUL byte")
    if any(ch != " " and ch.isspace() for ch in raw):
        raise ValueError(
            f"{var_name} must not contain non-ASCII-space whitespace: {_scrub_surrogates(raw)!r}"
        )
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw):
        raise ValueError(
            f"{var_name} must not contain lone UTF-16 surrogates: {_scrub_surrogates(raw)!r}"
        )
    if _has_unsafe_control_char(raw):
        raise ValueError(
            f"{var_name} must not contain control characters: {_scrub_surrogates(raw)!r}"
        )
    if not raw.strip():
        return None
    if raw != raw.lstrip():
        raise ValueError(
            f"{var_name} must not have leading whitespace: {_scrub_surrogates(raw)!r}"
        )
    return raw


#: Backward-compatible alias for callers/tests importing the legacy private name.
_resolve_raw_env_override = resolve_raw_env_override


def dev_link_file(
    *,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Where the development link lives.

    The link is harness-wide rather than per-adapter, because it redirects which
    tree every adapter reads. PACT_DEV_LINK exists so tests and CI can point it
    somewhere disposable.
    """
    environ = os.environ if env is None else env
    override = resolve_raw_env_override(
        environ.get("PACT_DEV_LINK") or "", "PACT_DEV_LINK"
    )
    if override is not None:
        return expand_tilde_path_strict(override, env=environ)
    home_env = resolve_raw_env_override(environ.get("PACT_HOME") or "", "PACT_HOME")
    home = (
        expand_tilde_path_strict(home_env, env=environ)
        if home_env is not None
        else resolve_safe_home(env=environ)
    )
    return home / ".pact" / "pact-harness" / "dev-link.json"


def read_dev_link(*, env: Mapping[str, str] | None = None) -> Path | None:
    """Read the linked checkout, ignoring a link whose tree has gone."""
    import json

    try:
        path = dev_link_file(env=env)
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError, RecursionError):
        return None
    recorded = data.get("pluginRoot") if isinstance(data, dict) else None
    if (
        not isinstance(recorded, str)
        or not recorded.strip()
        or "\x00" in recorded
        or _has_unsafe_control_char(recorded)
    ):
        return None
    try:
        candidate = plugin_dir(Path(recorded))
        if not candidate.is_dir():
            return None
    except (OSError, ValueError):
        return None
    return candidate


def plugin_source(*, env: Mapping[str, str] | None = None) -> str | None:
    """Which tree wins: the environment, a development link, or the pin."""
    environ = os.environ if env is None else env
    if (
        resolve_raw_env_override(
            environ.get("PACT_PLUGIN_ROOT") or "", "PACT_PLUGIN_ROOT"
        )
        is not None
    ):
        return "env"
    if read_dev_link(env=environ) is not None:
        return "dev-link"
    return "vendored"


def resolve_plugin_root(
    *,
    env: Mapping[str, str] | None = None,
    harness_root: Path | None = None,
) -> Path | None:
    """Resolve the PACT tree the hooks are read from.

    Precedence: PACT_PLUGIN_ROOT, then a tree recorded by pact dev link, then
    the vendored submodule. A working checkout is what upstream work is tested
    against, so it beats the pin; the environment beats both so a single command
    can exercise a different tree without changing the persisted answer.
    """
    environ = os.environ if env is None else env
    override = resolve_raw_env_override(
        environ.get("PACT_PLUGIN_ROOT") or "", "PACT_PLUGIN_ROOT"
    )
    if override is not None:
        return plugin_dir(expand_tilde_path_strict(override, env=environ))
    linked = read_dev_link(env=environ)
    if linked is not None:
        return linked
    root = harness_root if harness_root is not None else find_harness_root()
    if root is None:
        return None
    candidate = root / _VENDOR_RELATIVE
    if not candidate.is_dir():
        return None
    return plugin_dir(candidate)


@dataclass(frozen=True, slots=True)
class StateRoot:
    """The resolved root for sessions, teams, tasks and journals."""

    path: Path
    source: str

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view for the CLI."""
        return {"path": str(self.path), "source": self.source}


def resolve_kimi_code_home(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve Kimi's per-user data root independently of PACT state."""
    environ = os.environ if env is None else env
    override = resolve_raw_env_override(
        environ.get("KIMI_CODE_HOME") or "", "KIMI_CODE_HOME"
    )
    if override is not None:
        return expand_tilde_path_strict(override, env=environ, home=home)
    resolved_home = resolve_safe_home(env=environ, home=home)
    return resolved_home / ".kimi-code"


def resolve_state_root(
    *,
    adapter: str | None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> StateRoot:
    """Resolve the state root for one adapter.

    Precedence: PACT_HOME, then (Claude Code only) CLAUDE_CONFIG_DIR, then the
    adapter default. Claude Code keeps ~/.claude for Agent Teams. Kimi ignores
    Claude's override and uses a .pact sibling of a custom KIMI_CODE_HOME, so
    relocating a sandbox cannot silently split or inherit host state.
    """
    environ = os.environ if env is None else env
    override = resolve_raw_env_override(environ.get("PACT_HOME") or "", "PACT_HOME")
    if override is not None:
        return StateRoot(
            path=expand_tilde_path_strict(override, env=environ, home=home),
            source="PACT_HOME",
        )
    if adapter == "kimi-code":
        kimi_home = resolve_kimi_code_home(env=environ, home=home)
        return StateRoot(path=kimi_home.parent / ".pact", source="KIMI_CODE_HOME sibling")
    if adapter == "claude-code":
        config_override = resolve_raw_env_override(
            environ.get("CLAUDE_CONFIG_DIR") or "", "CLAUDE_CONFIG_DIR"
        )
        if config_override is not None:
            return StateRoot(
                path=expand_tilde_path_strict(config_override, env=environ, home=home),
                source="CLAUDE_CONFIG_DIR",
            )
        resolved_home = resolve_safe_home(env=environ, home=home)
        return StateRoot(path=resolved_home / ".claude", source="claude-code default")
    resolved_home = resolve_safe_home(env=environ, home=home)
    return StateRoot(path=resolved_home / ".pact", source="adapter default")


def resolve_memory_dir(*, home: Path | None = None) -> Path:
    """The memory database's directory, which upstream pins to the home.

    Deliberately independent of the state root and of the adapter; see this
    module's docstring.
    """
    resolved_home = resolve_safe_home(home=home)
    return resolved_home / ".claude" / "pact-memory"


def resolve_backlog_dir(*, home: Path | None = None) -> Path:
    """The backlog's directory, also pinned upstream to the home."""
    resolved_home = resolve_safe_home(home=home)
    return resolved_home / ".claude" / "pact-backlog"


def resolve_compat_root(state_root: Path) -> Path:
    """The sandbox root inside PACT_HOME for the declared Claude-compat paths.

    The compat root is where a test lane points HOME, so every home-pinned
    write the unmodified vendored plugin still performs lands inside PACT_HOME.
    It is not used in production: production keeps the user's HOME and redirects
    only CLAUDE_CONFIG_DIR (P3 design D-G).
    """
    return Path(state_root) / "claude-compat"


#: Extra temp roots accepted besides tempfile.gettempdir(). The G-06 memory
#: lane deliberately workdirs under /tmp because of the AF_UNIX path limit, and
#: macOS realpaths /tmp to /private/tmp; a single-root predicate would refuse
#: that lane (P3 design section 4.3), so both roots are accepted after realpath.
TEMP_ROOT_CANDIDATES: tuple[str, ...] = ("/tmp",)


def is_temp_root(state_root: Path) -> bool:
    """Whether a state root is a throwaway root under a system temp directory.

    Used by the D2 guard: PACT_TEST_MEMORY_DIR is a test-only override and is
    honoured only when the resolved state root is under a temp root. The
    comparison is on realpaths because macOS maps /tmp to /private/tmp while
    tempfile.gettempdir() names /var/folders/...; accepting only one of the
    two would break the G-06 lane.
    """
    try:
        target = resolve_reject_eloop(Path(state_root))
    except (OSError, RuntimeError, ValueError):
        return False
    bases = [tempfile.gettempdir(), *TEMP_ROOT_CANDIDATES]
    for base in bases:
        try:
            resolved = resolve_reject_eloop(Path(base))
        except (OSError, RuntimeError, ValueError):
            continue
        if target == resolved or resolved in target.parents:
            return True
    return False


@dataclass(frozen=True, slots=True)
class PythonRuntime:
    """One interpreter, resolved and versioned."""

    executable: str
    version: tuple[int, int, int]
    source: str

    @property
    def version_text(self) -> str:
        """The dotted version string."""
        return ".".join(str(part) for part in self.version)

    @property
    def meets_floor(self) -> bool:
        """Whether this interpreter satisfies upstream's declared floor."""
        return self.version >= MIN_PYTHON

    @property
    def certified(self) -> bool:
        """Whether upstream CI certifies this major.minor pair."""
        return self.version[:2] == CERTIFIED_PYTHON

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "executable": self.executable,
            "version": self.version_text,
            "source": self.source,
            "meets_floor": self.meets_floor,
            "certified": self.certified,
        }


def _probe(executable: str) -> tuple[int, int, int] | None:
    """Ask one interpreter for its version, returning None when it cannot answer."""
    allowed = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")
    probe_env = {name: os.environ[name] for name in allowed if os.environ.get(name)}
    probe_env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"})
    try:
        completed = subprocess.run(
            [executable, "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=probe_env,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    parts = completed.stdout.strip().split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    return (int(parts[0]), int(parts[1]), int(parts[2]))


@dataclass(frozen=True, slots=True)
class PythonResolution:
    """The interpreter the harness would use, plus why it chose it."""

    runtime: PythonRuntime | None
    considered: tuple[tuple[str, str, str], ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "chosen": self.runtime.to_dict() if self.runtime is not None else None,
            "considered": [
                {"source": source, "executable": executable, "result": result}
                for source, executable, result in self.considered
            ],
        }


def resolve_python(
    *,
    env: Mapping[str, str] | None = None,
    probe: Callable[[str], tuple[int, int, int] | None] | None = None,
) -> PythonResolution:
    """Resolve the interpreter, in the documented order."""
    environ = os.environ if env is None else env
    probe_fn = _probe if probe is None else probe
    candidates: list[tuple[str, str]] = []

    configured = (environ.get("PACT_PYTHON") or "").strip()
    if configured:
        candidates.append(("PACT_PYTHON", configured))
    candidates.append(("python3", "python3"))
    if DSH_BUNDLED_PYTHON.exists():
        candidates.append(("dsh-bundled", str(DSH_BUNDLED_PYTHON)))

    considered: list[tuple[str, str, str]] = []
    for source, executable in candidates:
        version = probe_fn(executable)
        if version is None:
            considered.append((source, executable, "unavailable"))
            continue
        considered.append((source, executable, ".".join(str(part) for part in version)))
        runtime = PythonRuntime(executable=executable, version=version, source=source)
        if runtime.meets_floor:
            return PythonResolution(runtime=runtime, considered=tuple(considered))
    return PythonResolution(runtime=None, considered=tuple(considered))


def current_python() -> PythonRuntime:
    """The interpreter running this process, for diagnostics."""
    version = tuple(sys.version_info[:3])
    return PythonRuntime(
        executable=sys.executable,
        version=(int(version[0]), int(version[1]), int(version[2])),
        source="running-process",
    )
