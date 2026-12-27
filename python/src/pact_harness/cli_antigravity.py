"""Antigravity CLI subcommands, doctor audits, and strict path validators.

Location: python/src/pact_harness/cli_antigravity.py
Summary: Holds the Antigravity-specific doctor/plugin/MCP/hooks/symlink/parity
         auditors, install/uninstall/hook command handlers, and shared strict
         path/tilde/display sanitization helpers extracted from ``cli.py``.
Used by: pact_harness.cli (re-exported for backwards-compatible imports and
         monkeypatch seams across tests and CLI dispatch).
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .adapters.registry import get_adapter
from .errors import PactHarnessError, VendorError
from .paths import (
    StateRoot,
    expand_tilde_path_strict,
    find_harness_root,
    is_symlink_strict,
    plugin_dir,
    resolve_plugin_root,
    resolve_reject_eloop as _resolve_reject_eloop,
    resolve_safe_home,
    resolve_state_root,
)
from .runtime.decode import sanitize_directive_text, scrub_surrogates
from .runtime.registry import HookRegistry
from .vendor import load_pin

EXIT_OK = 0
EXIT_PROBLEM = 1
#: A command-line usage refusal (design §5 names exit 2 for a bad --gate value
#: and for a profile with no managed block), distinct from a failed check.
EXIT_USAGE = 2


def _cli_symbol(name: str, default: Any) -> Any:
    """Resolve ``name`` through ``pact_harness.cli`` when loaded so test monkeypatches stay effective."""
    cli_mod = sys.modules.get("pact_harness.cli")
    if cli_mod is not None:
        return getattr(cli_mod, name, default)
    return default


def _safe_print(line: str, *, file: Any = None) -> None:
    """Print ``line`` without crashing on strict-ASCII streams (R105-COD-B2/R105-SEC-L2)."""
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


def _validate_explicit_cli_path(value: str) -> tuple[Path | None, str | None]:
    """Validate and strictly expand an explicit CLI path flag value (COLD-R93-N1/R94-WARM-S4/COLD-R99-S2/R100-COD-N1)."""
    if _has_unsafe_path_controls(value):
        return (
            None,
            "must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(value, bound=240)}",
        )
    if _has_lone_surrogate(value):
        return (
            None,
            "must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(value, bound=240)}",
        )
    if any(ch != " " and ch.isspace() for ch in value):
        return (
            None,
            "must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(value, bound=240)}",
        )
    if not value.strip():
        return None, "must not be empty"
    if value != value.lstrip():
        return (
            None,
            f"must not have leading whitespace: {_format_whitespace_display(value, bound=240)}",
        )
    try:
        expanded = _cli_symbol("expand_tilde_path_strict", expand_tilde_path_strict)(value)
    except (ValueError, RuntimeError, OSError) as exc:
        return None, _sanitize_diagnostic_text(str(exc), bound=240)
    expanded_str = str(expanded)
    if _has_unsafe_path_controls(expanded_str):
        return (
            None,
            "expanded path must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(expanded_str, bound=240)}",
        )
    if _has_lone_surrogate(expanded_str):
        return (
            None,
            "expanded path must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(expanded_str, bound=240)}",
        )
    if any(ch != " " and ch.isspace() for ch in expanded_str):
        return (
            None,
            "expanded path must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(expanded_str, bound=240)}",
        )
    return expanded, None


def _default_plugin_root_from(value: str | None) -> Path | None:
    """Standalone fallback for ``cli._plugin_root_from`` when ``cli`` is not imported."""
    if value is not None:
        expanded, err = _validate_explicit_cli_path(value)
        if err is not None or expanded is None:
            raise ValueError(err or "invalid --plugin-root")
        return plugin_dir(expanded)
    return _cli_symbol("resolve_plugin_root", resolve_plugin_root)()


_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_DIAGNOSTIC_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff]"
)
_WEAK_BIDI_AND_ZW_RE = re.compile(r"[\u061c\u200b\u200e\u200f\u2060\ufeff]")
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


def _has_lone_surrogate(value: str) -> bool:
    """Return True when ``value`` contains a lone UTF-16 surrogate (U+D800..U+DFFF)."""
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)


# Reuse runtime.decode.scrub_surrogates directly (R102-ARCH-N1); keep the
# _forge_scrub_surrogates module-level export intact for cli.py:95.
_forge_scrub_surrogates = scrub_surrogates


def _sanitize_path_display(raw: object, *, bound: int = 512) -> str:
    """Sanitize a path for JSON/text output without collapsing consecutive spaces (R7-B3)."""
    if not isinstance(raw, str):
        return ""
    cleaned = _forge_scrub_surrogates(raw)
    cleaned = _PATH_ANSI_ESCAPE_RE.sub("", cleaned)
    cleaned = _DIAGNOSTIC_CONTROL_RE.sub("", cleaned)
    if len(cleaned) <= bound:
        return cleaned
    suffix = " [truncated]"
    if bound <= len(suffix):
        return cleaned[:bound]
    return cleaned[: bound - len(suffix)] + suffix


def _format_whitespace_display(raw: object, *, bound: int = 240) -> str:
    """Render a rejected whitespace string safely via repr() without stripping spaces (COLD-R94-N1)."""
    return repr(_sanitize_path_display(raw, bound=bound))


def _sanitize_diagnostic_text(raw: object, *, bound: int = 240) -> str:
    """Sanitize exception/diagnostic text while preserving consecutive ASCII spaces (COLD-R95-N2)."""
    if not isinstance(raw, str):
        return ""
    cleaned = _forge_scrub_surrogates(raw)
    cleaned = _PATH_ANSI_ESCAPE_RE.sub("", cleaned)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = _DIAGNOSTIC_CONTROL_RE.sub("", cleaned)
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
    # Scrub lone UTF-16 surrogates (U+D800..U+DFFF) and strip weak bidi
    # (\u061c/\u200e/\u200f) and zero-width chars (\u200b/\u2060/\ufeff) BEFORE
    # sanitize_directive_text(..., bound=bound) so leading invisible runs cannot
    # exhaust the truncation budget and crowd out real diagnostic text, and
    # printing can never raise UnicodeEncodeError (R100-SEC-S1/R101-SEC-N1).
    # Normalize \r, \u2028, and \u2029 to spaces before sanitize_directive_text
    # (which keeps \n/\t but drops bare \r) so \r/\n/\t all stay word separators
    # (R101-COD-N1).
    pre = _forge_scrub_surrogates(raw)
    pre = _WEAK_BIDI_AND_ZW_RE.sub("", pre)
    pre = re.sub(r"[\r\u2028\u2029]+", " ", pre)
    cleaned = sanitize_directive_text(pre, bound=bound)
    collapsed = _DIAGNOSTIC_CONTROL_RE.sub("", " ".join(cleaned.split()))
    collapsed = " ".join(collapsed.split())
    # The bound is the TOTAL: sanitize_directive_text may add a marker line,
    # which must not push the display field past its nominal bound.
    if len(collapsed) <= bound:
        return collapsed
    suffix = " [truncated]"
    if bound <= len(suffix):
        return collapsed[:bound]
    return collapsed[: bound - len(suffix)] + suffix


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
            f"{_sanitize_path_display(str(state_path), bound=240)}"
        )
        errors.append(msg)
        return None, msg, errors
    try:
        state_is_sym = is_symlink_strict(state_path)
    except (OSError, ValueError) as exc:
        msg = (
            f"antigravity_activation_unreadable: cannot inspect "
            f"{_sanitize_path_display(str(state_path), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors
    if state_is_sym:
        msg = (
            "antigravity_activation_symlink_state_root: state root is a symlink: "
            f"{_sanitize_path_display(str(state_path), bound=240)}"
        )
        errors.append(msg)
        return None, msg, errors

    harness_dir = state_path / "pact-harness"
    activation_path = harness_dir / "antigravity-activation.json"

    try:
        harness_is_sym = is_symlink_strict(harness_dir)
    except (OSError, ValueError) as exc:
        msg = (
            f"antigravity_activation_unreadable: cannot inspect "
            f"{_sanitize_path_display(str(harness_dir), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors
    if harness_is_sym:
        msg = (
            "antigravity activation directory is a symlink, not a directory: "
            f"{_sanitize_path_display(str(harness_dir), bound=240)}"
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
                f"{_sanitize_path_display(str(harness_dir), bound=240)}"
            )
            errors.append(msg)
            return None, msg, errors
        if isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
            try:
                is_sym_now = is_symlink_strict(harness_dir)
            except (OSError, ValueError):
                is_sym_now = False
            if is_sym_now:
                msg = (
                    "antigravity activation directory is a symlink, not a directory: "
                    f"{_sanitize_path_display(str(harness_dir), bound=240)}"
                )
            else:
                msg = (
                    "antigravity activation directory is not a directory: "
                    f"{_sanitize_path_display(str(harness_dir), bound=240)}"
                )
            errors.append(msg)
            return None, msg, errors
        msg = (
            f"antigravity_activation_unreadable: cannot read "
            f"{_sanitize_path_display(str(harness_dir), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors

    try:
        try:
            dir_st = os.fstat(dir_fd)
        except OSError as exc:
            msg = (
                f"antigravity_activation_unreadable: cannot stat "
                f"{_sanitize_path_display(str(harness_dir), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
            )
            errors.append(msg)
            return None, msg, errors
        if not stat.S_ISDIR(dir_st.st_mode):
            msg = (
                "antigravity activation directory is not a directory: "
                f"{_sanitize_path_display(str(harness_dir), bound=240)}"
            )
            errors.append(msg)
            return None, msg, errors
        if hasattr(os, "geteuid") and dir_st.st_uid != os.geteuid():
            msg = (
                "antigravity_activation_unsafe_dir: activation directory is owned by "
                f"uid {dir_st.st_uid}: {_sanitize_path_display(str(harness_dir), bound=240)}"
            )
            errors.append(msg)
            return None, msg, errors
        dir_mode = stat.S_IMODE(dir_st.st_mode)
        if (dir_mode & 0o7000) != 0:
            msg = (
                "antigravity_activation_unsafe_dir: activation directory has unsafe "
                f"special mode bits {oct(dir_mode)}: "
                f"{_sanitize_path_display(str(harness_dir), bound=240)}"
            )
            errors.append(msg)
            return None, msg, errors
        if (dir_mode & 0o022) != 0:
            msg = (
                "antigravity_activation_unsafe_dir: activation directory is group/world-writable "
                f"({oct(dir_mode)}): {_sanitize_path_display(str(harness_dir), bound=240)}"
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
                    f"{_sanitize_path_display(str(activation_path), bound=240)}"
                )
                errors.append(msg)
                return None, msg, errors
            msg = (
                f"antigravity_activation_unreadable: cannot read "
                f"{_sanitize_path_display(str(activation_path), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
            )
            errors.append(msg)
            return None, msg, errors

        fd_owned = True
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                msg = (
                    "antigravity activation file is not a regular file: "
                    f"{_sanitize_path_display(str(activation_path), bound=240)}"
                )
                errors.append(msg)
                return None, msg, errors
            from .adapters.antigravity_bridge import (
                UnsafeStatePathError,
                assert_safe_regular_state_file,
            )

            try:
                assert_safe_regular_state_file(
                    st,
                    "antigravity activation file",
                    activation_path,
                    strict_mode=False,
                )
            except UnsafeStatePathError as exc:
                msg = (
                    "antigravity_activation_unsafe_file: "
                    f"{_sanitize_diagnostic_text(str(exc), bound=240)}"
                )
                errors.append(msg)
                return None, msg, errors
            fd_owned = False
            with os.fdopen(fd, "rb") as handle:
                raw_bytes = handle.read(_MAX_ACTIVATION_BYTES + 1)
        except OSError as exc:
            msg = (
                f"antigravity_activation_unreadable: cannot read "
                f"{_sanitize_path_display(str(activation_path), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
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
            f"{_sanitize_path_display(str(activation_path), bound=240)}: "
            f"exceeds {_MAX_ACTIVATION_BYTES} bytes"
        )
        errors.append(msg)
        return None, msg, errors
    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        msg = (
            f"antigravity_activation_corrupt: cannot read "
            f"{_sanitize_path_display(str(activation_path), bound=240)}: {_sanitize_diagnostic_text(str(exc))}"
        )
        errors.append(msg)
        return None, msg, errors
    if not isinstance(loaded, dict):
        msg = (
            "antigravity_activation_invalid_shape: "
            f"{_sanitize_path_display(str(activation_path), bound=240)} is not a JSON object"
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
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
            return [_sanitize_path_display(subdir, bound=240)], []
        if isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
            try:
                st = os.lstat(subdir, dir_fd=parent_fd)
                if stat.S_ISLNK(st.st_mode):
                    return [_sanitize_path_display(subdir, bound=240)], []
            except (OSError, ValueError):
                pass
            return [], [
                f"{error_prefix}_invalid: {_sanitize_path_display(subdir, bound=240)} is not a directory"
            ]
        return [], [
            f"{error_prefix}_unreadable: {_sanitize_path_display(subdir, bound=240)}: "
            f"{_sanitize_diagnostic_text(str(exc))}"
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
                        f"{error_prefix}_unreadable: {_sanitize_path_display(rel_prefix, bound=240)}: "
                        f"{_sanitize_diagnostic_text(str(exc))}"
                    )
                    continue
                for name in names:
                    rel_path = f"{rel_prefix}/{name}"
                    try:
                        entry_st = os.lstat(name, dir_fd=cur_fd)
                    except (OSError, ValueError) as exc:
                        scan_errors.append(
                            f"{error_prefix}_unreadable: {_sanitize_path_display(rel_path, bound=240)}: "
                            f"{_sanitize_diagnostic_text(str(exc))}"
                        )
                        continue
                    if stat.S_ISLNK(entry_st.st_mode):
                        symlinks.append(_sanitize_path_display(rel_path, bound=512))
                    elif stat.S_ISDIR(entry_st.st_mode):
                        try:
                            child_fd = os.open(name, dir_flags, dir_fd=cur_fd)
                        except (OSError, ValueError) as exc:
                            if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
                                symlinks.append(_sanitize_path_display(rel_path, bound=512))
                            else:
                                scan_errors.append(
                                    f"{error_prefix}_unreadable: "
                                    f"{_sanitize_path_display(rel_path, bound=240)}: "
                                    f"{_sanitize_diagnostic_text(str(exc))}"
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
        except (OSError, ValueError):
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
            except (OSError, ValueError):
                return False
            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid != 0 or not _cli_symbol(
                    "_ancestors_root_owned_and_unwritable",
                    _ancestors_root_owned_and_unwritable,
                )(comp):
                    return False
                try:
                    target_st = os.stat(comp)
                except (OSError, ValueError):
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
        try:
            c_st: os.stat_result | None = os.lstat(cand_cfg)
        except (FileNotFoundError, NotADirectoryError):
            c_st = None
        except (OSError, ValueError):
            return False
        try:
            s_st: os.stat_result | None = os.lstat(sys_cfg)
        except (FileNotFoundError, NotADirectoryError):
            s_st = None
        except (OSError, ValueError):
            return False
        if (c_st is None) != (s_st is None):
            return False
        if c_st is not None and s_st is not None:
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
    if not isinstance(command, str):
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
            f"{_sanitize_diagnostic_text(command, bound=240)}",
        )
    if _has_lone_surrogate(command):
        prefix = "mcp_config.json pact server command" if is_mcp else command_label
        return (
            None,
            f"{prefix} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(command, bound=240)}",
        )
    if any(ch != " " and ch.isspace() for ch in command):
        prefix = "mcp_config.json pact server command" if is_mcp else command_label
        return (
            None,
            f"{prefix} must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(command)}",
        )
    if not command.strip():
        return None, (
            "mcp_config.json pact server missing command"
            if is_mcp
            else f"missing {command_label}"
        )
    if command != command.strip():
        prefix = "mcp_config.json pact server command" if is_mcp else command_label
        return (
            None,
            f"{prefix} must not have leading or trailing "
            f"whitespace: {_format_whitespace_display(command)}",
        )
    cleaned = command
    raw_segments = re.split(r"[/\\]", cleaned)
    if "." in raw_segments or ".." in raw_segments or any(
        part in {".", ".."} for part in Path(cleaned).parts
    ):
        return (
            None,
            f"{_sanitize_path_display(cleaned, bound=240)} must not contain '.' or '..' segments",
        )
    cmd_path = Path(cleaned)
    if not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(cmd_path.name):
        return (
            None,
            f"{_sanitize_path_display(cleaned, bound=240)} is not an allowed Python interpreter",
        )
    if cmd_path.is_absolute():
        try:
            cmd_ok = os.path.isfile(cleaned) and os.access(cleaned, os.X_OK)
        except (OSError, ValueError):
            cmd_ok = False
        if not cmd_ok:
            return (
                None,
                f"{_sanitize_path_display(cleaned, bound=240)} is missing or not executable",
            )
        candidate_exec = cleaned
    else:
        if "/" in cleaned or "\\" in cleaned:
            return (
                None,
                f"relative path command {_sanitize_path_display(cleaned, bound=240)} is not allowed",
            )
        located = shutil.which(cleaned, path=host_path)
        if located is None:
            return None, f"{_sanitize_path_display(cleaned, bound=240)} not found on PATH"
        if _has_unsafe_path_controls(located):
            return (
                None,
                f"PATH-resolved {command_label} contains unsafe control characters: "
                f"{_sanitize_diagnostic_text(located, bound=240)}",
            )
        if _has_lone_surrogate(located):
            return (
                None,
                f"PATH-resolved {command_label} must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(located, bound=240)}",
            )
        if any(ch != " " and ch.isspace() for ch in located):
            return (
                None,
                f"PATH-resolved {command_label} must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(located)}",
            )
        located_segments = re.split(r"[/\\]", located)
        if "." in located_segments or ".." in located_segments:
            return (
                None,
                f"{_sanitize_path_display(located, bound=240)} must not contain '.' or '..' segments",
            )
        if not Path(located).is_absolute():
            return (
                None,
                f"PATH-resolved {command_label} {_sanitize_path_display(located, bound=240)} must be an absolute path",
            )
        try:
            located_ok = os.path.isfile(located) and os.access(located, os.X_OK)
        except (OSError, ValueError):
            located_ok = False
        if not located_ok:
            return (
                None,
                f"{_sanitize_path_display(located, bound=240)} is not an executable regular file",
            )
        candidate_exec = located

    candidate_abs = Path(os.path.abspath(candidate_exec))
    sys_abs = Path(os.path.abspath(sys.executable))
    try:
        resolved = _resolve_reject_eloop(Path(candidate_exec))
        cand_lstat = os.lstat(candidate_abs)
        resolved_st = os.lstat(resolved)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve {_sanitize_path_display(candidate_exec, bound=240)}: {_sanitize_diagnostic_text(str(exc))}",
        )
    if not stat.S_ISREG(
        resolved_st.st_mode
    ) or not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(resolved.name):
        return (
            None,
            f"{_sanitize_path_display(cleaned, bound=240)} does not resolve to a Python interpreter",
        )
    if not os.access(resolved, os.X_OK) or (
        os.name != "nt" and (resolved_st.st_mode & 0o111) == 0
    ):
        return (
            None,
            f"{_sanitize_path_display(cleaned, bound=240)} is missing or not executable",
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
        has_pyvenv = False
        for cfg in pyvenv_cfgs:
            try:
                os.lstat(cfg)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError):
                has_pyvenv = True
                break
            has_pyvenv = True
            break
        if (
            cand_lstat.st_uid == 0
            and cand_mode_ok
            and stat.S_ISREG(resolved_st.st_mode)
            and resolved_st.st_uid == 0
            and (resolved_st.st_mode & 0o022) == 0
            and _cli_symbol("_ancestors_root_owned_and_unwritable", _ancestors_root_owned_and_unwritable)(candidate_abs)
            and _cli_symbol("_ancestors_root_owned_and_unwritable", _ancestors_root_owned_and_unwritable)(resolved)
            and not has_pyvenv
        ):
            return str(resolved), None

    if is_mcp:
        untrusted_msg = (
            f"untrusted {command_label}; refusing to execute {_sanitize_path_display(cleaned, bound=240)} "
            "(run `pact doctor` with the configured Python interpreter or configure a root-owned system Python)"
        )
    else:
        untrusted_msg = (
            f"untrusted {command_label}: {_sanitize_path_display(cleaned, bound=240)} "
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
        if not value.strip() or _has_unsafe_path_controls(value) or _has_lone_surrogate(value):
            return f"mcp_config.json pact server option {flag} requires a safe non-empty value"
        if flag == "--adapter":
            if value != "antigravity":
                return (
                    "mcp_config.json pact server --adapter must be 'antigravity', "
                    f"got {_forge_display_text(value, bound=40)}"
                )
            adapter_value = value
        elif flag in ("--plugin-root", "--state-root"):
            if _has_dot_segments(value):
                return (
                    f"mcp_config.json pact server {flag} must not contain '.' or '..' segments"
                )
    if adapter_value != "antigravity":
        return "mcp_config.json pact server args must include --adapter antigravity"
    return None


def _validate_antigravity_mcp_env_state_path(
    env_key: str,
    raw_val: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[Path | None, str | None]:
    """Validate one explicit ``PACT_HOME`` or ``CLAUDE_CONFIG_DIR`` MCP env value (R91-SEC-B1/B2)."""
    if _has_unsafe_path_controls(raw_val):
        return (
            None,
            f"mcp_config.json pact server {env_key} contains unsafe control characters",
        )
    if _has_lone_surrogate(raw_val):
        return (
            None,
            f"mcp_config.json pact server {env_key} must not contain lone UTF-16 surrogate characters",
        )
    if any(ch != " " and ch.isspace() for ch in raw_val):
        return (
            None,
            f"mcp_config.json pact server {env_key} must not contain non-ASCII-space "
            f"whitespace: {_format_whitespace_display(raw_val)}",
        )
    if not raw_val.strip():
        return None, f"mcp_config.json pact server {env_key} must be non-empty"
    if raw_val != raw_val.lstrip():
        return (
            None,
            f"mcp_config.json pact server {env_key} must not have leading whitespace: "
            f"{_format_whitespace_display(raw_val)}",
        )

    from .adapters.antigravity_bridge import optional_path as _opt_env_path
    from .install.antigravity import (
        AntigravityInstallError as _AgEnvInstallErr,
        normalize_config_path as _norm_env_path,
    )

    try:
        _opt_env_path(
            raw_val,
            f"mcp_config.json {env_key}",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=env,
        )
        expanded_raw = _norm_env_path(
            raw_val,
            f"mcp_config.json {env_key}",
            env=env,
        )
    except (_AgEnvInstallErr, ValueError, OSError) as exc:
        return None, _sanitize_diagnostic_text(str(exc), bound=1024)
    if any(ch != " " and ch.isspace() for ch in str(expanded_raw)):
        return (
            None,
            f"mcp_config.json pact server {env_key} expanded path must not contain "
            f"non-ASCII-space whitespace: {_format_whitespace_display(str(expanded_raw))}",
        )
    try:
        st = os.lstat(expanded_raw)
    except FileNotFoundError:
        return expanded_raw, None
    except (OSError, ValueError) as exc:
        return (
            None,
            f"mcp_config.json pact server {env_key} cannot be inspected: "
            f"{_sanitize_diagnostic_text(str(exc), bound=1024)}",
        )
    if stat.S_ISLNK(st.st_mode):
        return (
            None,
            f"mcp_config.json pact server {env_key} must not be a symlink: "
            f"{_sanitize_path_display(raw_val, bound=240)}",
        )
    if not stat.S_ISDIR(st.st_mode):
        return (
            None,
            f"mcp_config.json pact server {env_key} exists and is not a directory: "
            f"{_sanitize_path_display(raw_val, bound=240)}",
        )
    return expanded_raw, None


def _validate_antigravity_mcp_env(
    expanded_env: Mapping[str, str],
    *,
    plugin_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    validated_state_paths: dict[str, Path] | None = None,
) -> str | None:
    """Validate MCP env allowlist, PYTHONPATH, ANTIGRAVITY_PLUGIN_ROOT, and PACT_HOME/CLAUDE_CONFIG_DIR (R3-B1/R7-B2/COLD-R90-S1/R91-SEC-B1/B2/COLD-R100-S2)."""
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
        if _has_lone_surrogate(expanded_env[key]):
            return (
                f"mcp_config.json pact server {key} must not contain lone UTF-16 surrogate characters"
            )
    if "PYTHONPATH" in expanded_env:
        raw_pp = expanded_env["PYTHONPATH"]
        if not raw_pp.strip() or _has_unsafe_path_controls(raw_pp):
            return "mcp_config.json pact server PYTHONPATH must be non-empty"
        if _has_lone_surrogate(raw_pp):
            return (
                "mcp_config.json pact server PYTHONPATH must not contain "
                "lone UTF-16 surrogate characters"
            )
        trusted_src = _trusted_pact_harness_src()
        for entry in raw_pp.split(os.pathsep):
            if not entry.strip() or _has_unsafe_path_controls(entry):
                return "mcp_config.json pact server PYTHONPATH contains an empty entry"
            if _has_lone_surrogate(entry):
                return (
                    "mcp_config.json pact server PYTHONPATH entry must not contain "
                    "lone UTF-16 surrogate characters"
                )
            if _has_dot_segments(entry):
                return (
                    "mcp_config.json pact server PYTHONPATH entry must not contain "
                    f"'.' or '..' segments: {_sanitize_path_display(entry, bound=240)}"
                )
            entry_path = Path(entry)
            if not entry_path.is_absolute():
                return (
                    "mcp_config.json pact server PYTHONPATH entry must be absolute: "
                    f"{_sanitize_path_display(entry, bound=240)}"
                )
            try:
                entry_is_dir = entry_path.is_dir()
            except (OSError, ValueError) as exc:
                return (
                    "mcp_config.json pact server PYTHONPATH entry cannot be inspected: "
                    f"{_sanitize_diagnostic_text(str(exc))}"
                )
            if not entry_is_dir:
                return (
                    "mcp_config.json pact server PYTHONPATH entry is not an existing "
                    f"directory: {_sanitize_path_display(entry, bound=240)}"
                )
            try:
                resolved_entry = _resolve_reject_eloop(entry_path)
            except (OSError, RuntimeError, ValueError) as exc:
                return (
                    "mcp_config.json pact server PYTHONPATH entry cannot be resolved: "
                    f"{_sanitize_diagnostic_text(str(exc))}"
                )
            if resolved_entry != trusted_src:
                return (
                    "mcp_config.json pact server PYTHONPATH entry must resolve to "
                    f"trusted harness source root: {_sanitize_path_display(entry, bound=240)}"
                )
    if "ANTIGRAVITY_PLUGIN_ROOT" in expanded_env:
        raw_pr = expanded_env["ANTIGRAVITY_PLUGIN_ROOT"]
        if not raw_pr.strip():
            return "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must be non-empty"
        if raw_pr != raw_pr.strip():
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not have "
                f"leading or trailing whitespace: {_format_whitespace_display(raw_pr)}"
            )
        if _has_unsafe_path_controls(raw_pr):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT contains unsafe "
                "control characters"
            )
        if _has_lone_surrogate(raw_pr):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not contain "
                "lone UTF-16 surrogate characters"
            )
        if _has_dot_segments(raw_pr):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not contain "
                f"'.' or '..' segments: {_sanitize_path_display(raw_pr, bound=240)}"
            )
        pr_path = Path(raw_pr)
        if not pr_path.is_absolute():
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must be absolute: "
                f"{_sanitize_path_display(raw_pr, bound=240)}"
            )
        try:
            pr_st = os.lstat(pr_path)
        except (OSError, ValueError) as exc:
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT cannot be inspected: "
                f"{_sanitize_diagnostic_text(str(exc))}"
            )
        if stat.S_ISLNK(pr_st.st_mode):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not be a symlink: "
                f"{_sanitize_path_display(raw_pr, bound=240)}"
            )
        if not stat.S_ISDIR(pr_st.st_mode):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT is not a directory: "
                f"{_sanitize_path_display(raw_pr, bound=240)}"
            )
        if plugin_dir is not None:
            try:
                resolved_pr = _resolve_reject_eloop(pr_path)
                resolved_plugin = _resolve_reject_eloop(plugin_dir)
            except (OSError, RuntimeError, ValueError) as exc:
                return (
                    "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT cannot be resolved: "
                    f"{_sanitize_diagnostic_text(str(exc))}"
                )
            if resolved_pr != resolved_plugin:
                return (
                    "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must resolve to "
                    f"plugin directory: {_sanitize_path_display(raw_pr, bound=240)}"
                )
            norm_pr = Path(os.path.normpath(str(pr_path)))
            norm_plugin = Path(os.path.normpath(str(plugin_dir)))
            if (
                norm_pr != norm_plugin
                and pr_path != resolved_plugin
                and not _has_only_trusted_mount_symlinks(pr_path)
            ):
                return (
                    "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not traverse "
                    f"untrusted symlinked ancestors: {_sanitize_path_display(raw_pr, bound=240)}"
                )
        elif not _has_only_trusted_mount_symlinks(pr_path):
            return (
                "mcp_config.json pact server ANTIGRAVITY_PLUGIN_ROOT must not traverse "
                f"untrusted symlinked ancestors: {_sanitize_path_display(raw_pr, bound=240)}"
            )
    resolved_state_paths: dict[str, Path] = {}
    for state_env_key in ("PACT_HOME", "CLAUDE_CONFIG_DIR"):
        if state_env_key in expanded_env:
            expanded_path, state_env_err = _validate_antigravity_mcp_env_state_path(
                state_env_key, expanded_env[state_env_key], env=env
            )
            if state_env_err is not None:
                return state_env_err
            if expanded_path is not None:
                resolved_state_paths[state_env_key] = expanded_path
    if validated_state_paths is not None:
        validated_state_paths.update(resolved_state_paths)
    return None


def _validate_antigravity_mcp_cwd(
    raw_cwd: Any, plugin_dir: Path
) -> tuple[str | None, str | None]:
    """Validate that optional MCP cwd resolves strictly to ``plugin_dir`` (SEC-NEW-B1)."""
    if raw_cwd is None:
        return str(plugin_dir), None
    if (
        not isinstance(raw_cwd, str)
        or not raw_cwd.strip()
        or _has_unsafe_path_controls(raw_cwd)
        or _has_lone_surrogate(raw_cwd)
    ):
        return None, "mcp_config.json pact server cwd must be a safe non-empty string"
    expanded = _expand_antigravity_tokens(raw_cwd.strip(), plugin_dir)
    try:
        resolved_cwd = _resolve_reject_eloop(Path(expanded))
        resolved_plugin = _resolve_reject_eloop(plugin_dir)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"mcp_config.json pact server cwd cannot be resolved: {_sanitize_diagnostic_text(str(exc))}",
        )
    if resolved_cwd != resolved_plugin:
        return (
            None,
            "mcp_config.json pact server cwd "
            f"{_sanitize_path_display(expanded, bound=240)} must resolve to plugin_dir",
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
    env_err = _validate_antigravity_mcp_env(
        expanded_env, plugin_dir=plugin_dir, env=base_env
    )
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
            "error": f"MCP process failed: {_sanitize_diagnostic_text(str(exc))}",
        }

    responses: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines()[:100]:
        try:
            value = json.loads(line)
        except (ValueError, RecursionError):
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
    except (OSError, ValueError):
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
        return None, f"cannot open {filename}: {_sanitize_diagnostic_text(str(exc))}", True

    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"{filename} is not a regular file", True
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            raw_bytes = handle.read(max_bytes + 1)
    except OSError as exc:
        return None, f"cannot read {filename}: {_sanitize_diagnostic_text(str(exc))}", True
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
            f"{filename} is not valid JSON: {_sanitize_diagnostic_text(str(exc))}",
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
        except (OSError, ValueError):
            return False
        if stat.S_ISLNK(lst.st_mode):
            if lst.st_uid != 0 or not _cli_symbol(
                "_ancestors_root_owned_and_unwritable",
                _ancestors_root_owned_and_unwritable,
            )(comp):
                return False
            try:
                target_st = os.stat(comp)
            except (OSError, ValueError):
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
    if not tok or _has_unsafe_path_controls(tok) or _has_lone_surrogate(tok):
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
    try:
        if (
            is_symlink_strict(tok_path)
            or is_symlink_strict(tok_path.parent)
            or is_symlink_strict(tok_path.parent.parent)
        ):
            return False
    except (OSError, ValueError):
        return False
    expected_raw = Path(os.path.normpath(str(plugin_dir / "scripts" / "pact-hook.py")))
    norm_path = Path(os.path.normpath(str(tok_path)))
    if norm_path == expected_raw:
        return True
    try:
        resolved_plugin_dir = _resolve_reject_eloop(plugin_dir)
        candidate_plugin_dir = norm_path.parent.parent
        if candidate_plugin_dir == resolved_plugin_dir:
            return True
        if (
            _resolve_reject_eloop(candidate_plugin_dir) == resolved_plugin_dir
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
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
                return "direct hook shim plugin directory is a symlink"
            return (
                "direct hook shim scripts/pact-hook.py is not executable: "
                f"{_sanitize_diagnostic_text(str(exc))}"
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
                f"{_sanitize_diagnostic_text(str(exc))}"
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
                    f"{_sanitize_diagnostic_text(str(exc))}"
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
        f"{_sanitize_diagnostic_text(command, bound=120)}"
    )
    if not command.strip() or _has_unsafe_path_controls(command) or _has_lone_surrogate(command):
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
            if (
                not val.strip()
                or _has_unsafe_path_controls(val)
                or _has_lone_surrogate(val)
                or val.startswith("-")
            ):
                return shim_err_msg
            if tok == "--event":
                seen_events.append(val)
            arg_idx += 2
            continue
        if "=" in tok:
            flag_name, flag_val = tok.split("=", 1)
            if flag_name in _ANTIGRAVITY_HOOK_SHIM_FLAGS:
                if (
                    not flag_val.strip()
                    or _has_unsafe_path_controls(flag_val)
                    or _has_lone_surrogate(flag_val)
                ):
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
    if _has_unsafe_path_controls(py_tok) or _has_lone_surrogate(py_tok):
        return shim_err_msg
    sep_suffixes = ("/", os.altsep) if os.altsep else ("/",)
    if py_tok.endswith(sep_suffixes):
        return f"hook command {_sanitize_path_display(py_tok, bound=240)} must not have a trailing separator"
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
    if _has_lone_surrogate(command):
        return "handler command must not contain lone UTF-16 surrogate characters"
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
        or _has_lone_surrogate(matcher)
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
    shim_display = _sanitize_path_display(str(plugin_dir / "scripts" / "pact-hook.py"), bound=240)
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
            f"{_sanitize_diagnostic_text(str(exc))}"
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
                f"{_sanitize_diagnostic_text(str(exc))}"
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


def _parse_cfg_err_for_path_field(parse_cfg_err: str | None, field_name: str) -> bool:
    """True when ``parse_bridge_config()`` failed specifically on ``field_name`` (COLD-R115-S1).

    Matches only the exact snake_case prefixes emitted by ``_optional_path()``,
    ``_assert_no_dot_segments()``, and ``_expand_path_strict()`` in
    ``adapters/_antigravity_config.py`` so unrelated ``errors`` entries (such as
    manifest paths or sibling config values) never suppress field diagnostics.
    """
    if parse_cfg_err is None:
        return False
    return parse_cfg_err.startswith(
        (
            f"{field_name} ",
            f"invalid {field_name}:",
            f"invalid {field_name} path:",
            f"invalid {field_name} parent path:",
            f"refusing relative dot segment in {field_name}:",
        )
    )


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
    if _has_lone_surrogate(raw_env_agy):
        payload["plugin_dir"] = _sanitize_path_display(raw_env_agy, bound=512)
        errors.append(
            "antigravity_home_invalid: ANTIGRAVITY_CONFIG_DIR must not contain "
            f"lone UTF-16 surrogate characters: {_sanitize_diagnostic_text(raw_env_agy, bound=240)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if any(ch != " " and ch.isspace() for ch in raw_env_agy):
        payload["plugin_dir"] = _sanitize_path_display(raw_env_agy, bound=512)
        errors.append(
            "antigravity_home_invalid: ANTIGRAVITY_CONFIG_DIR must not contain "
            f"non-ASCII-space whitespace: {_format_whitespace_display(raw_env_agy)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if raw_env_agy.strip() and raw_env_agy != raw_env_agy.lstrip():
        payload["plugin_dir"] = _sanitize_path_display(raw_env_agy, bound=512)
        errors.append(
            "antigravity_home_invalid: ANTIGRAVITY_CONFIG_DIR must not have leading "
            f"whitespace: {_format_whitespace_display(raw_env_agy)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    try:
        agy_home = resolve_antigravity_home(env=environ)
    except AntigravityInstallError as exc:
        payload["plugin_dir"] = _sanitize_path_display(raw_env_agy, bound=512)
        errors.append(
            f"antigravity_home_invalid: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    plugins_dir = agy_home / "plugins"
    plugin_dir = plugins_dir / PLUGIN_NAME
    payload["plugin_dir"] = _sanitize_path_display(str(plugin_dir), bound=512)

    if "\x00" in str(agy_home) or "\x00" in str(plugin_dir) or "\x00" in str(plugins_dir):
        errors.append(
            f"antigravity_home_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)} contains NUL byte"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)

    try:
        agy_home_is_sym = is_symlink_strict(agy_home)
    except (OSError, ValueError) as exc:
        errors.append(
            f"antigravity_home_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
            f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if agy_home_is_sym:
        errors.append(
            f"antigravity_home_symlink: {_sanitize_path_display(str(agy_home), bound=240)} is a symlink"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    try:
        agy_home_st = os.lstat(agy_home)
    except (FileNotFoundError, NotADirectoryError):
        agy_home_exists = False
        agy_home_is_dir = False
    except (OSError, ValueError) as exc:
        errors.append(
            f"antigravity_home_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
            f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    else:
        if stat.S_ISLNK(agy_home_st.st_mode):
            errors.append(
                f"antigravity_home_symlink: {_sanitize_path_display(str(agy_home), bound=240)} is a symlink"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=state_root)
        agy_home_exists = True
        agy_home_is_dir = stat.S_ISDIR(agy_home_st.st_mode)
    if agy_home_exists and not agy_home_is_dir:
        errors.append(
            f"antigravity_home_not_dir: {_sanitize_path_display(str(agy_home), bound=240)} is not a directory"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    try:
        plugins_dir_is_sym = is_symlink_strict(plugins_dir)
    except (OSError, ValueError) as exc:
        errors.append(
            f"antigravity_home_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
            f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if plugins_dir_is_sym:
        errors.append(
            f"antigravity_plugin_symlink: {_sanitize_path_display(str(plugins_dir), bound=240)} is a symlink"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    try:
        plugin_dir_is_sym = is_symlink_strict(plugin_dir)
    except (OSError, ValueError) as exc:
        errors.append(
            f"antigravity_home_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
            f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
        return payload, _AntigravityPluginPaths(effective_state_root=state_root)
    if plugin_dir_is_sym:
        errors.append(
            f"antigravity_plugin_symlink: {_sanitize_path_display(str(plugin_dir), bound=240)} is a symlink"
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
                f"antigravity_home_symlink: {_sanitize_path_display(str(agy_home), bound=240)} is a symlink"
            )
        elif isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
            errors.append(
                f"antigravity_home_not_dir: {_sanitize_path_display(str(agy_home), bound=240)} is not a directory"
            )
        else:
            errors.append(
                f"antigravity_home_unreadable: {_sanitize_path_display(str(agy_home), bound=240)}: "
                f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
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
                    f"antigravity_plugin_symlink: {_sanitize_path_display(str(plugins_dir), bound=240)} is a symlink"
                )
            elif isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
                errors.append(
                    f"antigravity_plugin_invalid: {_sanitize_path_display(str(plugins_dir), bound=240)} is not a directory"
                )
            else:
                errors.append(
                    f"antigravity_plugin_unreadable: {_sanitize_path_display(str(plugins_dir), bound=240)}: "
                    f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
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
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
                errors.append(
                    f"antigravity_plugin_symlink: {_sanitize_path_display(str(plugin_dir), bound=240)} is a symlink"
                )
            elif isinstance(exc, OSError) and exc.errno == errno.ENOTDIR:
                errors.append(
                    f"antigravity_plugin_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)} is not a directory"
                )
            else:
                errors.append(
                    f"antigravity_plugin_unreadable: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
                    f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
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
                f"antigravity_plugin_unreadable: {_sanitize_path_display(str(plugin_dir), bound=240)}: "
                f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
            )
            return payload, _AntigravityPluginPaths(effective_state_root=effective_state_root)
        if not stat.S_ISDIR(dir_st.st_mode):
            errors.append(
                f"antigravity_plugin_invalid: {_sanitize_path_display(str(plugin_dir), bound=240)} is not a directory"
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
                f"antigravity_plugin_manifest_missing: {_sanitize_path_display(str(plugin_dir / 'plugin.json'), bound=240)}"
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
                f"antigravity_config_missing: {_sanitize_path_display(str(plugin_dir / 'pact-config.json'), bound=240)}"
            )
        elif cfg_err is not None or cfg_doc is None:
            errors.append(f"antigravity_config_invalid: {cfg_err}")
            config_state_root_invalid = True
        else:
            from .adapters.antigravity_bridge import optional_path, parse_bridge_config
            from .install.antigravity import (
                AntigravityInstallError,
                normalize_config_path,
            )

            config_valid = True
            raw_cfg_mode = cfg_doc.get("mode")
            missing_or_non_str_mode = "mode" not in cfg_doc or not isinstance(
                raw_cfg_mode, str
            )
            if missing_or_non_str_mode:
                errors.append(
                    "antigravity_config_invalid: pact-config.json missing string mode"
                )
                config_valid = False

            bridge_cfg = None
            parse_cfg_err: str | None = None
            try:
                bridge_cfg = parse_bridge_config(
                    cfg_doc,
                    config_dir=plugin_dir,
                    source=str(plugin_dir / "pact-config.json"),
                    env=environ,
                )
            except (ValueError, OSError, PactHarnessError) as exc:
                parse_cfg_err = str(exc)
                errors.append(
                    f"antigravity_config_invalid: {_sanitize_diagnostic_text(parse_cfg_err, bound=1024)}"
                )
                config_valid = False

            # COLD-R90-N1 / R91-SEC-N1 / COLD-R91-N4: surface invalid (or padded) mode even
            # when parse_bridge_config() aborted earlier on an invalid path (e.g. warmSocket
            # whose path contains "mode"), without duplicating when BridgeConfig already
            # raised "mode must be one of ...".
            if (
                not missing_or_non_str_mode
                and isinstance(raw_cfg_mode, str)
                and raw_cfg_mode not in _ANTIGRAVITY_VALID_MODES
            ):
                if parse_cfg_err is None or not parse_cfg_err.startswith("mode "):
                    errors.append(
                        "antigravity_config_invalid: pact-config.json invalid mode "
                        f"{_forge_display_text(raw_cfg_mode)}"
                    )
                config_valid = False

            parse_state_root_failed = _parse_cfg_err_for_path_field(
                parse_cfg_err, "state_root"
            )
            parse_warm_socket_failed = _parse_cfg_err_for_path_field(
                parse_cfg_err, "warm_socket"
            )
            parse_plugin_root_failed = _parse_cfg_err_for_path_field(
                parse_cfg_err, "plugin_root"
            )

            raw_cfg_state = (
                cfg_doc["stateRoot"]
                if "stateRoot" in cfg_doc
                else cfg_doc.get("state_root")
            )
            normalized_cfg_state: Path | None = None
            if raw_cfg_state is not None:
                if not isinstance(raw_cfg_state, str):
                    if not parse_state_root_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json stateRoot must be a string"
                        )
                    config_valid = False
                    config_state_root_invalid = True
                elif raw_cfg_state:
                    try:
                        opt_state = optional_path(
                            raw_cfg_state,
                            "stateRoot",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_state is not None:
                            normalized_cfg_state = normalize_config_path(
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
                                    f"stateRoot path {_sanitize_path_display(raw_cfg_state, bound=240)} exists and is not a directory"
                                )
                    except (AntigravityInstallError, ValueError, OSError) as exc:
                        if not parse_state_root_failed:
                            errors.append(
                                f"antigravity_config_invalid: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
                            )
                        config_valid = False
                        config_state_root_invalid = True

            # R10-S2 / R108-SEC-M3: settle effective_state_root from normalized_cfg_state
            # BEFORE validating warmSocket, python, hooks.json, and mcp_config.json so all
            # runtime-parity checks anchor against the true configured state root even when
            # an unrelated key (e.g. bogus mode/role/gate) invalidates pact-config.json.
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

            # COLD-R110-N3: anchor warmSocket validation at pact-config.json's pinned
            # stateRoot whenever present (matching runtime _resolve_state_root(config)),
            # even when `--state-root <other>` overrode effective_state_root on the CLI.
            warm_socket_state_root = (
                raw_config_state_root
                if raw_config_state_root is not None
                else effective_state_root
            )

            if bridge_cfg is not None:
                effective_warm_worker = bool(bridge_cfg.warm_worker)
            else:
                raw_cfg_warm_worker = (
                    cfg_doc["warmWorker"]
                    if "warmWorker" in cfg_doc
                    else cfg_doc.get("warm_worker", True)
                )
                if raw_cfg_warm_worker is None:
                    effective_warm_worker = True
                elif isinstance(raw_cfg_warm_worker, bool):
                    effective_warm_worker = raw_cfg_warm_worker
                else:
                    effective_warm_worker = False

            raw_cfg_warm_socket = (
                cfg_doc["warmSocket"]
                if "warmSocket" in cfg_doc
                else cfg_doc.get("warm_socket")
            )
            normalized_cfg_warm_socket: Path | None = None
            if raw_cfg_warm_socket is not None:
                if not isinstance(raw_cfg_warm_socket, str):
                    if not parse_warm_socket_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json warmSocket must be a string"
                        )
                    config_valid = False
                elif raw_cfg_warm_socket:
                    from .adapters.antigravity_bridge import (
                        UnsafeStatePathError,
                        validate_warm_socket,
                    )

                    try:
                        opt_ws = optional_path(
                            raw_cfg_warm_socket,
                            "warmSocket",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            reject_parent_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_ws is not None:
                            candidate_ws = normalize_config_path(
                                raw_cfg_warm_socket, "warmSocket", env=environ
                            )
                            validate_warm_socket(
                                candidate_ws,
                                state_root=warm_socket_state_root,
                                allow_missing_permissive_owned_parent=bool(
                                    effective_warm_worker
                                ),
                                env=environ,
                            )
                            normalized_cfg_warm_socket = candidate_ws
                    except (
                        AntigravityInstallError,
                        UnsafeStatePathError,
                        ValueError,
                        OSError,
                    ) as exc:
                        if not parse_warm_socket_failed:
                            detail = _sanitize_diagnostic_text(str(exc), bound=1024)
                            if "warmSocket" in detail or "warm_socket" in detail:
                                errors.append(f"antigravity_config_invalid: {detail}")
                            else:
                                errors.append(
                                    f"antigravity_config_invalid: warmSocket {detail}"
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
                    if not parse_plugin_root_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json pluginRoot must be a string"
                        )
                    config_valid = False
                elif raw_cfg_plugin:
                    try:
                        opt_plugin = optional_path(
                            raw_cfg_plugin,
                            "pluginRoot",
                            reject_dot_segments=True,
                            reject_symlink=True,
                            require_absolute=True,
                            env=environ,
                        )
                        if opt_plugin is not None:
                            normalized_cfg_plugin = normalize_config_path(
                                raw_cfg_plugin, "pluginRoot", env=environ
                            )
                    except (AntigravityInstallError, ValueError, OSError) as exc:
                        if not parse_plugin_root_failed:
                            errors.append(
                                f"antigravity_config_invalid: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
                            )
                        config_valid = False
                    else:
                        if normalized_cfg_plugin is not None:
                            try:
                                has_cfg_hooks = (
                                    normalized_cfg_plugin / "hooks" / "hooks.json"
                                ).is_file()
                            except (OSError, ValueError) as exc:
                                errors.append(
                                    "antigravity_plugin_root_missing: pact-config.json pluginRoot "
                                    f"cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
                                )
                            else:
                                if not has_cfg_hooks:
                                    errors.append(
                                        "antigravity_plugin_root_missing: pact-config.json pluginRoot "
                                        "is missing hooks/hooks.json: "
                                        f"{_sanitize_path_display(str(normalized_cfg_plugin), bound=240)}"
                                    )

            # COLD-R88-B1: validate pact-config.json["python"] with the exact same
            # trusted-interpreter contract as hooks.json and mcp_config.json (after
            # effective_state_root is settled, inspecting raw value before .strip()).
            raw_cfg_python = cfg_doc.get("python")
            if raw_cfg_python is not None:
                parse_python_failed = parse_cfg_err is not None and (
                    parse_cfg_err.startswith("python ")
                    or parse_cfg_err.startswith("invalid python path:")
                )
                if not isinstance(raw_cfg_python, str):
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python must be a string"
                        )
                    config_valid = False
                elif _has_unsafe_path_controls(raw_cfg_python):
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python contains unsafe "
                            f"control characters: {_sanitize_diagnostic_text(raw_cfg_python, bound=240)}"
                        )
                    config_valid = False
                elif _has_lone_surrogate(raw_cfg_python):
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python must not contain "
                            f"lone UTF-16 surrogate characters: {_sanitize_diagnostic_text(raw_cfg_python, bound=240)}"
                        )
                    config_valid = False
                elif any(ch != " " and ch.isspace() for ch in raw_cfg_python):
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python must not contain "
                            f"non-ASCII-space whitespace: {_format_whitespace_display(raw_cfg_python)}"
                        )
                    config_valid = False
                elif not raw_cfg_python.strip():
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python must be a non-empty "
                            "Python interpreter path or null"
                        )
                    config_valid = False
                elif raw_cfg_python != raw_cfg_python.strip():
                    if not parse_python_failed:
                        errors.append(
                            "antigravity_config_invalid: pact-config.json python must not have leading "
                            f"or trailing whitespace: {_format_whitespace_display(raw_cfg_python)}"
                        )
                    config_valid = False
                else:
                    py_candidate: str | None = raw_cfg_python
                    py_pre_err: str | None = None
                    sep_suffixes = ("/", os.altsep) if os.altsep else ("/",)
                    if raw_cfg_python.endswith(sep_suffixes):
                        py_candidate = None
                        py_pre_err = (
                            f"pact-config.json python {_sanitize_path_display(raw_cfg_python, bound=240)} "
                            "must not have a trailing separator"
                        )
                    elif _has_dot_segments(raw_cfg_python):
                        py_candidate = None
                        py_pre_err = (
                            f"pact-config.json python {_sanitize_path_display(raw_cfg_python, bound=240)} "
                            "must not contain '.' or '..' segments"
                        )
                    elif raw_cfg_python.startswith("~"):
                        expanded_py, expand_err = _expand_cli_tilde_path(
                            raw_cfg_python, env=environ
                        )
                        if expand_err is not None or expanded_py is None:
                            py_candidate = None
                            py_pre_err = (
                                "pact-config.json python "
                                f"{expand_err or 'cannot expand home directory'}"
                            )
                        else:
                            expanded_py_str = str(expanded_py)
                            if _has_unsafe_path_controls(expanded_py_str):
                                py_candidate = None
                                py_pre_err = (
                                    "pact-config.json python expanded path contains unsafe "
                                    f"control characters: {_sanitize_diagnostic_text(expanded_py_str, bound=240)}"
                                )
                            elif _has_lone_surrogate(expanded_py_str):
                                py_candidate = None
                                py_pre_err = (
                                    "pact-config.json python expanded path must not contain "
                                    f"lone UTF-16 surrogate characters: {_sanitize_diagnostic_text(expanded_py_str, bound=240)}"
                                )
                            elif any(ch != " " and ch.isspace() for ch in expanded_py_str):
                                py_candidate = None
                                py_pre_err = (
                                    "pact-config.json python expanded path must not contain "
                                    f"non-ASCII-space whitespace: {_format_whitespace_display(expanded_py_str)}"
                                )
                            elif expanded_py_str.endswith(sep_suffixes):
                                py_candidate = None
                                py_pre_err = (
                                    f"pact-config.json python {_sanitize_path_display(expanded_py_str, bound=240)} "
                                    "must not have a trailing separator"
                                )
                            elif (
                                _has_dot_segments(expanded_py_str)
                                or not expanded_py.is_absolute()
                            ):
                                py_candidate = None
                                py_pre_err = (
                                    "pact-config.json python expanded to invalid path: "
                                    f"{_sanitize_path_display(raw_cfg_python, bound=240)}"
                                )
                            else:
                                py_candidate = expanded_py_str
                    if py_pre_err is not None:
                        if not parse_python_failed:
                            errors.append(f"antigravity_config_invalid: {py_pre_err}")
                        config_valid = False
                    elif py_candidate is not None:
                        resolved_cfg_py, cfg_py_err = _validate_antigravity_mcp_command(
                            py_candidate,
                            host_path=environ.get("PATH"),
                            plugin_dir=plugin_dir,
                            state_root=effective_state_root,
                            command_label="pact-config.json python",
                        )
                        if cfg_py_err is not None or resolved_cfg_py is None:
                            if not parse_python_failed:
                                errors.append(
                                    "antigravity_config_invalid: "
                                    f"{cfg_py_err or 'pact-config.json python is invalid'}"
                                )
                            config_valid = False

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

        # 3) hooks.json (all 6 Antigravity lifecycle events + handler structure validation, R29-S3/R34-S1/R34-N1)
        hooks_doc, hooks_err, hooks_exists = _read_plugin_json_nofollow(dir_fd, "hooks.json")
        if not hooks_exists:
            errors.append(
                f"antigravity_hooks_missing: {_sanitize_path_display(str(plugin_dir / 'hooks.json'), bound=240)}"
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
                    entry_err = _cli_symbol(
                        "_validate_antigravity_event_handlers",
                        _validate_antigravity_event_handlers,
                    )(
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
                                        optional_path as _opt_bridge_path,
                                    )
                                    from .install.antigravity import (
                                        AntigravityInstallError as _AgInstallErr,
                                        normalize_config_path as _norm_cfg_path,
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
                                                f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
                                            )
                                            mcp_shape_ok = False
                                        else:
                                            if not mcp_plugin_ok:
                                                errors.append(
                                                    "antigravity_mcp_plugin_root_missing: "
                                                    "mcp_config.json --plugin-root is missing "
                                                    "hooks/hooks.json: "
                                                    f"{_sanitize_path_display(str(mcp_plugin_root), bound=240)}"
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
                                                f"{_sanitize_diagnostic_text(str(exc), bound=1024)}"
                                            )
                                            mcp_shape_ok = False

                        raw_env = pact_server.get("env")
                        expanded_env: dict[str, str] = {}
                        expanded_env_paths: dict[str, Path] = {}
                        mcp_env_unsafe = False
                        if raw_env is not None:
                            if not isinstance(raw_env, dict) or not all(
                                isinstance(k, str) and isinstance(v, str)
                                for k, v in raw_env.items()
                            ):
                                errors.append(
                                    "antigravity_mcp_config_invalid: mcp_config.json pact server env must be a string map"
                                )
                                mcp_shape_ok = False
                                mcp_env_unsafe = True
                            else:
                                expanded_env = {
                                    k: _expand_antigravity_tokens(v, plugin_dir)
                                    for k, v in raw_env.items()
                                }
                                env_err = _validate_antigravity_mcp_env(
                                    expanded_env,
                                    plugin_dir=plugin_dir,
                                    env=environ,
                                    validated_state_paths=expanded_env_paths,
                                )
                                if env_err is not None:
                                    errors.append(f"antigravity_mcp_env_unsafe: {env_err}")
                                    mcp_shape_ok = False
                                    mcp_env_unsafe = True

                        # SEC-R8-N1 / R91-SEC-B1/B2 / R91-ARC-S1 / COLD-R100-S2: reuse
                        # single-pass _validate_antigravity_mcp_env() state-path validation
                        # so unsafe MCP env paths never trigger duplicate errors or
                        # redundant _validate_antigravity_mcp_env_state_path() passes.
                        mcp_env_paths_unsafe = mcp_env_unsafe
                        mcp_pact_home = expanded_env.get("PACT_HOME", "").strip()
                        mcp_claude_cfg = expanded_env.get("CLAUDE_CONFIG_DIR", "").strip()
                        resolved_pact: Path | None = None
                        resolved_claude: Path | None = None
                        try:
                            resolved_eff = _resolve_reject_eloop(
                                expand_tilde_path_strict(
                                    effective_state_root, env=environ
                                )
                            )
                        except (OSError, RuntimeError, ValueError):
                            resolved_eff = effective_state_root

                        emitted_eff_mismatch_warn = False
                        if not mcp_env_paths_unsafe:
                            if (
                                "PACT_HOME" in expanded_env_paths
                                and "CLAUDE_CONFIG_DIR" in expanded_env_paths
                            ):
                                expanded_pact = expanded_env_paths["PACT_HOME"]
                                expanded_claude = expanded_env_paths["CLAUDE_CONFIG_DIR"]
                                try:
                                    resolved_pact = _resolve_reject_eloop(expanded_pact)
                                    resolved_claude = _resolve_reject_eloop(expanded_claude)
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
                                        f"{_sanitize_path_display(str(effective_state_root), bound=240)}"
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
                                resolved_arg_state = _resolve_reject_eloop(
                                    expand_tilde_path_strict(
                                        mcp_arg_state_root, env=environ
                                    )
                                )
                            except (OSError, RuntimeError, ValueError):
                                resolved_arg_state = mcp_arg_state_root
                            if raw_config_state_root is None:
                                if not config_state_root_invalid:
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root is set while pact-config.json stateRoot is unpinned: "
                                        f"{_sanitize_path_display(str(mcp_arg_state_root), bound=240)}"
                                    )
                                    mcp_shape_ok = False
                            else:
                                try:
                                    resolved_cfg_state = _resolve_reject_eloop(
                                        expand_tilde_path_strict(
                                            raw_config_state_root, env=environ
                                        )
                                    )
                                except (OSError, RuntimeError, ValueError):
                                    resolved_cfg_state = raw_config_state_root
                                if resolved_arg_state != resolved_cfg_state:
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root disagrees with pact-config.json stateRoot "
                                        f"{_sanitize_path_display(str(raw_config_state_root), bound=240)}"
                                    )
                                    mcp_shape_ok = False
                                elif (
                                    not explicit_state_root
                                    and resolved_arg_state != resolved_eff
                                ):
                                    errors.append(
                                        "antigravity_mcp_state_root_mismatch: mcp_config.json "
                                        "--state-root disagrees with effective state root "
                                        f"{_sanitize_path_display(str(effective_state_root), bound=240)}"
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
                                        f"{_sanitize_path_display(str(effective_state_root), bound=240)}"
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
                            probe = _cli_symbol(
                                "_probe_antigravity_mcp_server",
                                _probe_antigravity_mcp_server,
                            )(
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
    parity_display = _sanitize_path_display(str(parity_path), bound=240)
    try:
        parity_is_file = parity_path.is_file()
    except (OSError, ValueError) as exc:
        return None, [
            f"parity_matrix_load_failed: cannot inspect {parity_display}: "
            f"{_sanitize_diagnostic_text(str(exc))}"
        ]
    if not parity_is_file:
        return None, [f"parity_matrix_load_failed: missing {parity_display}"]
    try:
        loaded = json.loads(parity_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        return None, [
            f"parity_matrix_load_failed: cannot parse {parity_display}: "
            f"{_sanitize_diagnostic_text(str(exc))}"
        ]
    if not isinstance(loaded, dict):
        return None, [f"parity_matrix_invalid: {parity_display} must be a JSON object"]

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
        try:
            pin_is_file = pin_file.is_file()
        except (OSError, ValueError):
            pin_is_file = False
        if pin_is_file:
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
            policy_label = _forge_display_text(policy_key, bound=40)
            if not isinstance(policy_entry, dict):
                problems.append(
                    f"parity_matrix_invalid: policies.{policy_label} must be an object"
                )
                continue
            for str_field in ("disposition", "mitigation"):
                if not _is_nonempty_str(policy_entry.get(str_field)):
                    problems.append(
                        f"parity_matrix_invalid: policies.{policy_label}.{str_field} "
                        "must be a non-empty string"
                    )
            witnesses = policy_entry.get("witnesses")
            if (
                not isinstance(witnesses, list)
                or not witnesses
                or not all(_is_nonempty_str(item) for item in witnesses)
            ):
                problems.append(
                    f"parity_matrix_invalid: policies.{policy_label}.witnesses "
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
                def _reg_sort_key(
                    item: tuple[str, str, str | None, bool],
                ) -> tuple[str, str, bool, str, bool]:
                    return (
                        item[0],
                        item[1],
                        item[2] is not None,
                        item[2] or "",
                        item[3],
                    )

                missing_regs = sorted(
                    (actual_regs - parity_regs).elements(), key=_reg_sort_key
                )
                extra_regs = sorted(
                    (parity_regs - actual_regs).elements(), key=_reg_sort_key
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
                try:
                    if (reg_candidate / "hooks" / "hooks.json").is_file():
                        resolved_plugin_root = reg_candidate
                except (OSError, ValueError):
                    pass
            if resolved_plugin_root is None and allow_resolve_plugin_root:
                resolved_plugin_root, _, _ = _resolve_validated_env_plugin_root(
                    harness_root=root
                )
            try:
                has_plugin_hooks_file = (
                    resolved_plugin_root is not None
                    and (resolved_plugin_root / "hooks" / "hooks.json").is_file()
                )
            except (OSError, ValueError):
                has_plugin_hooks_file = False
            if resolved_plugin_root is not None and has_plugin_hooks_file:
                live_cov_inventory = read_antigravity_inventory()
                try:
                    cov_report = evaluate_coverage(
                        resolved_plugin_root, "antigravity", live_cov_inventory
                    )
                except (CoverageError, PactHarnessError, OSError) as exc:
                    problems.append(
                        "parity_matrix_invalid: cannot compute live registration coverage: "
                        f"{_sanitize_diagnostic_text(str(exc), bound=120)}"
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
                    f"{_sanitize_diagnostic_text(str(exc), bound=120)}"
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
            "tier": _forge_display_text(str(loaded["tier"]), bound=40),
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
    return [_sanitize_diagnostic_text(finding, bound=512) for finding in raw_findings]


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
            f"has unexpandable home prefix: {_sanitize_path_display(raw, bound=240)}",
        )
    except (OSError, RuntimeError) as exc:
        return (
            None,
            f"cannot expand home directory: {_sanitize_diagnostic_text(str(exc))}",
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
            f"{_sanitize_diagnostic_text(raw_plugin_raw, bound=240)}",
            True,
        )
    if raw_plugin_raw and _has_lone_surrogate(raw_plugin_raw):
        return (
            None,
            "plugin root invalid: PACT_PLUGIN_ROOT must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(raw_plugin_raw, bound=240)}",
            True,
        )
    if any(ch != " " and ch.isspace() for ch in raw_plugin_raw):
        return (
            None,
            "plugin root invalid: PACT_PLUGIN_ROOT must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(raw_plugin_raw)}",
            True,
        )
    if raw_plugin_raw.strip() and raw_plugin_raw != raw_plugin_raw.lstrip():
        return (
            None,
            "plugin root invalid: PACT_PLUGIN_ROOT must not have leading whitespace: "
            f"{_format_whitespace_display(raw_plugin_raw)}",
            True,
        )
    def _validate_canonical_plugin_root(
        candidate: Path | None,
    ) -> tuple[Path | None, str | None, bool]:
        if candidate is None:
            return None, None, False
        label = "PACT_PLUGIN_ROOT" if raw_plugin_raw.strip() else "plugin root"
        try:
            canonical = _resolve_reject_eloop(candidate)
        except (OSError, RuntimeError, ValueError) as exc:
            return (
                None,
                f"plugin root invalid: {label} cannot be resolved: "
                f"{_sanitize_diagnostic_text(str(exc), bound=240)}",
                True,
            )
        canonical_str = str(canonical)
        if _has_unsafe_path_controls(canonical_str):
            return (
                None,
                f"plugin root invalid: {label} resolves to unsafe control/bidi characters: "
                f"{_sanitize_diagnostic_text(canonical_str, bound=240)}",
                True,
            )
        if _has_lone_surrogate(canonical_str):
            return (
                None,
                f"plugin root invalid: {label} resolves to lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(canonical_str, bound=240)}",
                True,
            )
        if any(ch != " " and ch.isspace() for ch in canonical_str):
            return (
                None,
                f"plugin root invalid: {label} resolves to non-ASCII-space whitespace: "
                f"{_format_whitespace_display(canonical_str)}",
                True,
            )
        return candidate, None, False

    if raw_plugin_raw.startswith("~"):
        expanded_plugin, plugin_tilde_err = _expand_cli_tilde_path(
            raw_plugin_raw, env=environ
        )
        if plugin_tilde_err is not None or expanded_plugin is None:
            return (
                None,
                "plugin root invalid: PACT_PLUGIN_ROOT "
                f"{plugin_tilde_err or 'cannot expand home directory'}",
                True,
            )
        expanded_plugin_str = str(expanded_plugin)
        if _has_unsafe_path_controls(expanded_plugin_str):
            return (
                None,
                "plugin root invalid: PACT_PLUGIN_ROOT expands to unsafe control characters: "
                f"{_sanitize_diagnostic_text(expanded_plugin_str, bound=240)}",
                True,
            )
        if _has_lone_surrogate(expanded_plugin_str):
            return (
                None,
                "plugin root invalid: PACT_PLUGIN_ROOT expands to lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(expanded_plugin_str, bound=240)}",
                True,
            )
        if any(ch != " " and ch.isspace() for ch in expanded_plugin_str):
            return (
                None,
                "plugin root invalid: expanded PACT_PLUGIN_ROOT must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(expanded_plugin_str)}",
                True,
            )
        try:
            return _validate_canonical_plugin_root(plugin_dir(expanded_plugin))
        except (OSError, RuntimeError, ValueError) as exc:
            return (
                None,
                f"plugin root invalid: PACT_PLUGIN_ROOT {_sanitize_diagnostic_text(str(exc))}",
                True,
            )

    try:
        resolved = _cli_symbol("resolve_plugin_root", resolve_plugin_root)(
            env=None if env is None else environ,
            harness_root=harness_root,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        if raw_plugin_raw.strip():
            expanded_plugin_env, plugin_tilde_err = _expand_cli_tilde_path(
                raw_plugin_raw, env=environ
            )
            if plugin_tilde_err is not None or expanded_plugin_env is None:
                return (
                    None,
                    "plugin root invalid: PACT_PLUGIN_ROOT "
                    f"{plugin_tilde_err or _sanitize_diagnostic_text(str(exc))}",
                    True,
                )
            expanded_plugin_env_str = str(expanded_plugin_env)
            if _has_unsafe_path_controls(expanded_plugin_env_str):
                return (
                    None,
                    "plugin root invalid: PACT_PLUGIN_ROOT expands to unsafe control characters: "
                    f"{_sanitize_diagnostic_text(expanded_plugin_env_str, bound=240)}",
                    True,
                )
            if _has_lone_surrogate(expanded_plugin_env_str):
                return (
                    None,
                    "plugin root invalid: PACT_PLUGIN_ROOT expands to lone UTF-16 surrogate characters: "
                    f"{_sanitize_diagnostic_text(expanded_plugin_env_str, bound=240)}",
                    True,
                )
            if any(ch != " " and ch.isspace() for ch in expanded_plugin_env_str):
                return (
                    None,
                    "plugin root invalid: expanded PACT_PLUGIN_ROOT must not contain non-ASCII-space whitespace: "
                    f"{_format_whitespace_display(expanded_plugin_env_str)}",
                    True,
                )
            try:
                return _validate_canonical_plugin_root(plugin_dir(expanded_plugin_env))
            except (OSError, RuntimeError, ValueError) as dir_exc:
                return (
                    None,
                    f"plugin root invalid: PACT_PLUGIN_ROOT {_sanitize_diagnostic_text(str(dir_exc))}",
                    True,
                )
        if harness_root is not None:
            try:
                vendor_dir = harness_root / "vendor" / "pact-plugin"
                if vendor_dir.is_dir():
                    return _validate_canonical_plugin_root(plugin_dir(vendor_dir))
            except (OSError, RuntimeError, ValueError):
                return None, None, False
        return None, None, False
    return _validate_canonical_plugin_root(resolved)


def _lstat_non_symlink_dir(
    path: Path,
    *,
    label: str,
    display_text: str,
) -> str | None:
    """Verify ``path`` is either absent (ENOENT) or an existing non-symlink directory."""
    st_result: os.stat_result | None = None
    try:
        st_result = os.lstat(path)
    except FileNotFoundError:
        st_result = None
    except (OSError, ValueError) as exc:
        return f"{label} cannot be inspected: {_sanitize_diagnostic_text(str(exc))}"
    if st_result is not None:
        if stat.S_ISLNK(st_result.st_mode):
            return f"{label} must not be a symlink: {_sanitize_path_display(display_text, bound=240)}"
        if not stat.S_ISDIR(st_result.st_mode):
            return f"{label} exists and is not a directory: {_sanitize_path_display(display_text, bound=240)}"
    return None


def _validate_strict_dir_path(
    raw_text: str,
    *,
    label: str,
    env: Mapping[str, str] | None = None,
    allow_empty: bool = False,
) -> tuple[Path | None, str | None, str]:
    """Validate an explicit directory path without stripping trailing POSIX ASCII spaces (COLD-R93-B2/R94-WARM-S4/COLD-R94-N1)."""
    if not raw_text and allow_empty:
        return None, None, ""
    if _has_unsafe_path_controls(raw_text):
        return (
            None,
            f"{label} must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(raw_text, bound=240)}",
            raw_text,
        )
    if _has_lone_surrogate(raw_text):
        return (
            None,
            f"{label} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(raw_text, bound=240)}",
            raw_text,
        )
    if any(ch != " " and ch.isspace() for ch in raw_text):
        return (
            None,
            f"{label} must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(raw_text)}",
            raw_text,
        )
    if not raw_text.strip():
        if allow_empty:
            return None, None, ""
        return None, f"{label} must be a non-empty path", raw_text
    if raw_text != raw_text.lstrip():
        return (
            None,
            f"{label} must not have leading whitespace: {_format_whitespace_display(raw_text)}",
            raw_text,
        )
    if _has_dot_segments(raw_text):
        return (
            None,
            f"{label} must not contain '.' or '..' segments: {_sanitize_path_display(raw_text, bound=240)}",
            raw_text,
        )
    expanded, expand_err = _expand_cli_tilde_path(raw_text, env=env)
    if expand_err is not None or expanded is None:
        return (
            None,
            f"{label} {expand_err or 'cannot expand home directory'}",
            raw_text,
        )
    expanded_text = str(expanded)
    if _has_unsafe_path_controls(expanded_text):
        return (
            None,
            f"expanded {label} must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(expanded_text, bound=240)}",
            expanded_text,
        )
    if _has_lone_surrogate(expanded_text):
        return (
            None,
            f"expanded {label} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(expanded_text, bound=240)}",
            expanded_text,
        )
    if any(ch != " " and ch.isspace() for ch in expanded_text):
        return (
            None,
            f"expanded {label} must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(expanded_text)}",
            expanded_text,
        )
    if _has_dot_segments(expanded_text):
        return (
            None,
            f"expanded {label} must not contain '.' or '..' segments: "
            f"{_sanitize_path_display(expanded_text, bound=240)}",
            expanded_text,
        )
    if not expanded.is_absolute():
        return (
            None,
            f"{label} must be an absolute path: {_sanitize_path_display(raw_text, bound=240)}",
            raw_text,
        )
    lstat_err = _lstat_non_symlink_dir(expanded, label=label, display_text=expanded_text)
    if lstat_err is not None:
        return None, lstat_err, expanded_text
    return expanded, None, expanded_text


def _validate_cli_state_root_flag(
    raw_cli_state_root: object,
) -> tuple[Path | None, str | None, str]:
    """Validate ``pact doctor --state-root`` via ``_validate_strict_dir_path()`` (R45-C-N1/R75-Cold-B1)."""
    if raw_cli_state_root is None:
        return None, None, ""
    raw_sr_text = str(raw_cli_state_root)
    validated, err, _ = _validate_strict_dir_path(
        raw_sr_text,
        label="--state-root",
        allow_empty=False,
    )
    if err is not None:
        return None, f"invalid_state_root: {err}", raw_sr_text
    return validated, None, raw_sr_text


def _validate_pact_home_env(
    env: Mapping[str, str] | None = None,
) -> tuple[StateRoot | None, str | None, str]:
    """Validate raw ``PACT_HOME`` env (controls, ``.``/``..``, ``~user``, absolute, leaf symlink) (R22-S2/R41-C-S2).

    Returns ``(StateRoot_or_None, error_detail_or_None, raw_or_expanded_display)``.
    Returns ``(None, None, "")`` when ``PACT_HOME`` is unset or whitespace-only.
    """
    environ = os.environ if env is None else env
    raw_pact_home = environ.get("PACT_HOME") or ""
    validated, err, display = _validate_strict_dir_path(
        raw_pact_home,
        label="PACT_HOME",
        env=environ,
        allow_empty=True,
    )
    if err is not None:
        return None, err, display
    if validated is None:
        return None, None, ""
    return StateRoot(path=validated, source="PACT_HOME"), None, display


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
    from .adapters.antigravity_bridge import optional_path
    from .install.antigravity import (
        PLUGIN_NAME,
        AntigravityInstallError,
        normalize_config_path,
        resolve_antigravity_home,
    )

    environ = os.environ if env is None else env
    if antigravity_home is not None:
        agy_home = Path(antigravity_home)
    else:
        raw_env_agy = environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
        if (
            _has_unsafe_path_controls(raw_env_agy)
            or _has_lone_surrogate(raw_env_agy)
            or any(ch != " " and ch.isspace() for ch in raw_env_agy)
        ):
            return None
        if raw_env_agy.strip() and raw_env_agy != raw_env_agy.lstrip():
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
        if (
            is_symlink_strict(agy_home)
            or is_symlink_strict(plugins_dir)
            or is_symlink_strict(plugin_dir)
        ):
            return None
    except (OSError, ValueError):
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
        opt_state = optional_path(
            raw_cfg_state,
            "stateRoot",
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
            env=environ,
        )
        if opt_state is None:
            return None
        normalized = normalize_config_path(raw_cfg_state, "stateRoot", env=environ)
    except (AntigravityInstallError, OSError, RuntimeError, ValueError):
        return None
    try:
        st = os.lstat(normalized)
    except FileNotFoundError:
        return normalized
    except (OSError, ValueError):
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
                f"{_sanitize_diagnostic_text(raw_home, bound=240)}",
                raw_home,
                "default",
            )
        if _has_lone_surrogate(raw_home):
            return (
                None,
                "HOME must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(raw_home, bound=240)}",
                raw_home,
                "default",
            )
        if any(ch != " " and ch.isspace() for ch in raw_home):
            return (
                None,
                "HOME must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(raw_home)}",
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
                f"{_sanitize_path_display(raw_home, bound=240)}",
                raw_home,
                "default",
            )
        if not Path(raw_home).is_absolute():
            return (
                None,
                "HOME must be an absolute path: "
                f"{_format_whitespace_display(raw_home) if raw_home != raw_home.lstrip() else _sanitize_path_display(raw_home, bound=240)}",
                raw_home,
                "default",
            )

    try:
        validated_home = resolve_safe_home(env=environ)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve state root: {_sanitize_diagnostic_text(str(exc))}",
            raw_home or "",
            "default",
        )
    validated_home_text = str(validated_home)
    if _has_unsafe_path_controls(validated_home_text):
        return (
            None,
            "HOME must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(validated_home_text, bound=240)}",
            validated_home_text,
            "default",
        )
    if _has_lone_surrogate(validated_home_text):
        return (
            None,
            "HOME must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(validated_home_text, bound=240)}",
            validated_home_text,
            "default",
        )
    if any(ch != " " and ch.isspace() for ch in validated_home_text):
        return (
            None,
            "HOME must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(validated_home_text)}",
            validated_home_text,
            "default",
        )
    if _has_dot_segments(validated_home_text):
        return (
            None,
            "HOME must not contain '.' or '..' segments: "
            f"{_sanitize_path_display(validated_home_text, bound=240)}",
            validated_home_text,
            "default",
        )

    try:
        resolved = _cli_symbol("resolve_state_root", resolve_state_root)(
            adapter=adapter, env=environ, home=validated_home
        )
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"cannot resolve state root: {_sanitize_diagnostic_text(str(exc))}",
            "",
            "default",
        )
    resolved_text = str(resolved.path)
    if _has_unsafe_path_controls(resolved_text):
        return (
            None,
            "resolved state root must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(resolved_text, bound=240)}",
            resolved_text,
            resolved.source,
        )
    if _has_lone_surrogate(resolved_text):
        return (
            None,
            "resolved state root must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(resolved_text, bound=240)}",
            resolved_text,
            resolved.source,
        )
    if any(ch != " " and ch.isspace() for ch in resolved_text):
        return (
            None,
            "resolved state root must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(resolved_text)}",
            resolved_text,
            resolved.source,
        )
    if _has_dot_segments(resolved_text):
        return (
            None,
            "resolved state root must not contain '.' or '..' segments: "
            f"{_sanitize_path_display(resolved_text, bound=240)}",
            resolved_text,
            resolved.source,
        )
    if not resolved.path.is_absolute():
        return (
            None,
            "resolved state root must be an absolute path: "
            f"{_sanitize_path_display(resolved_text, bound=240)}",
            resolved_text,
            resolved.source,
        )
    lstat_err = _lstat_non_symlink_dir(
        resolved.path, label="resolved state root", display_text=resolved_text
    )
    if lstat_err is not None:
        return None, lstat_err, resolved_text, resolved.source
    return resolved, None, resolved_text, resolved.source


def _validate_antigravity_scope_args(args: argparse.Namespace, *, verb: str) -> int | None:
    """Reject conflicting --scope / --target / --antigravity-home combinations (BLK-14)."""
    scope = getattr(args, "scope", "global")
    raw_target = getattr(args, "target", None)
    raw_agy_home = getattr(args, "antigravity_home", None)
    if scope == "global" and raw_target is not None:
        _safe_print(
            f"pact: --target cannot be combined with --scope global for `{verb} antigravity`; "
            f"pass `--scope workspace --target {_sanitize_path_display(str(raw_target), bound=240)}` for a workspace plugin, "
            "or omit --target (and use --antigravity-home DIR if needed) for a global plugin",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if scope == "workspace" and raw_agy_home is not None:
        _safe_print(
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
            f"{_sanitize_diagnostic_text(raw_text, bound=240)}",
        )
    if _has_lone_surrogate(raw_text):
        return (
            None,
            f"{field_name} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(raw_text, bound=240)}",
        )
    if any(ch != " " and ch.isspace() for ch in raw_text):
        return (
            None,
            f"{field_name} must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(raw_text)}",
        )
    if not raw_text.strip():
        return None, f"{field_name} must be a non-empty path"
    if raw_text != raw_text.lstrip():
        return (
            None,
            f"{field_name} must not have leading whitespace: "
            f"{_format_whitespace_display(raw_text)}",
        )
    raw_parts = re.split(r"[/\\]", raw_text)
    if ".." in raw_parts:
        return (
            None,
            f"{field_name} must not contain '..' segments: {_sanitize_path_display(raw_text, bound=240)}",
        )
    expanded, expand_err = _expand_cli_tilde_path(raw_text)
    if expand_err is not None or expanded is None:
        return None, f"{field_name} {expand_err or 'cannot expand home directory'}"
    expanded_text = str(expanded)
    if _has_unsafe_path_controls(expanded_text):
        return (
            None,
            f"{field_name} must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(expanded_text, bound=240)}",
        )
    if _has_lone_surrogate(expanded_text):
        return (
            None,
            f"{field_name} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(expanded_text, bound=240)}",
        )
    if any(ch != " " and ch.isspace() for ch in expanded_text):
        return (
            None,
            f"{field_name} expanded path must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(expanded_text)}",
        )
    if ".." in re.split(r"[/\\]", expanded_text):
        return (
            None,
            f"{field_name} must not contain '..' segments: {_sanitize_path_display(expanded_text, bound=240)}",
        )
    try:
        expanded_is_symlink = is_symlink_strict(expanded)
    except (OSError, ValueError) as exc:
        return (
            None,
            f"{field_name} cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
        )
    if expanded_is_symlink:
        return (
            None,
            f"{field_name} must not be a symlink: {_sanitize_path_display(str(expanded), bound=240)}",
        )
    norm_path = Path(os.path.normpath(str(expanded)))
    try:
        if not norm_path.is_absolute():
            norm_path = Path(os.path.normpath(str(Path.cwd() / norm_path)))
            norm_text = str(norm_path)
            if _has_unsafe_path_controls(norm_text):
                return (
                    None,
                    f"{field_name} resolved path must not contain NUL or control/bidi characters: "
                    f"{_sanitize_diagnostic_text(norm_text, bound=240)}",
                )
            if _has_lone_surrogate(norm_text):
                return (
                    None,
                    f"{field_name} resolved path must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_diagnostic_text(norm_text, bound=240)}",
                )
            if any(ch != " " and ch.isspace() for ch in norm_text):
                return (
                    None,
                    f"{field_name} resolved path must not contain non-ASCII-space whitespace: "
                    f"{_format_whitespace_display(norm_text, bound=240)}",
                )
        if is_symlink_strict(norm_path):
            return (
                None,
                f"{field_name} must not be a symlink: {_sanitize_path_display(str(norm_path), bound=240)}",
            )
        _resolve_reject_eloop(norm_path)
        current = norm_path
        for part in leaf_parts:
            current = current / part
            if is_symlink_strict(current):
                return (
                    None,
                    f"{field_name} install path must not be a symlink: "
                    f"{_sanitize_path_display(str(current), bound=240)}",
                )
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            None,
            f"{field_name} cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
        )
    return norm_path, None


def _validate_default_antigravity_home(*, plugin_name: str) -> str | None:
    """Validate default global ``$HOME`` and ``$HOME/.gemini/config`` for install/uninstall (R109-SEC-L3)."""
    raw_home_env = os.environ.get("HOME")
    if raw_home_env is not None:
        if _has_unsafe_path_controls(raw_home_env):
            return (
                "HOME must not contain NUL or control/bidi characters: "
                f"{_sanitize_diagnostic_text(raw_home_env, bound=240)}"
            )
        if _has_lone_surrogate(raw_home_env):
            return (
                "HOME must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(raw_home_env, bound=240)}"
            )
        if any(ch != " " and ch.isspace() for ch in raw_home_env):
            return (
                "HOME must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(raw_home_env)}"
            )
        if not raw_home_env.strip():
            return "HOME must be a non-empty absolute path"
        if ".." in re.split(r"[/\\]", raw_home_env):
            return (
                f"HOME must not contain '..' segments: {_sanitize_path_display(raw_home_env, bound=240)}"
            )
        if not Path(raw_home_env).is_absolute():
            return (
                "HOME must be an absolute path: "
                f"{_format_whitespace_display(raw_home_env) if raw_home_env != raw_home_env.lstrip() else _sanitize_path_display(raw_home_env, bound=240)}"
            )
    try:
        resolved_home = resolve_safe_home(env=os.environ)
    except (OSError, RuntimeError, ValueError) as exc:
        return (
            f"cannot resolve home directory: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
        )
    resolved_home_text = str(resolved_home)
    if _has_unsafe_path_controls(resolved_home_text):
        return (
            "HOME must not contain NUL or control/bidi characters: "
            f"{_sanitize_diagnostic_text(resolved_home_text, bound=240)}"
        )
    if _has_lone_surrogate(resolved_home_text):
        return (
            "HOME must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_diagnostic_text(resolved_home_text, bound=240)}"
        )
    if any(ch != " " and ch.isspace() for ch in resolved_home_text):
        return (
            "HOME must not contain non-ASCII-space whitespace: "
            f"{_format_whitespace_display(resolved_home_text)}"
        )
    if ".." in re.split(r"[/\\]", resolved_home_text):
        return (
            f"HOME must not contain '..' segments: {_sanitize_path_display(resolved_home_text, bound=240)}"
        )
    _, default_home_err = _validate_antigravity_cli_path(
        resolved_home / ".gemini" / "config",
        "HOME",
        leaf_parts=("plugins", plugin_name),
    )
    return default_home_err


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
        MODES,
        PLUGIN_NAME,
        VALID_ROLES,
        AntigravityInstallError,
        normalize_antigravity_python,
        normalize_config_path,
        normalize_enforce_gates,
        validate_known_enforce_gates,
    )

    mode = getattr(args, "mode", None)
    if mode is not None and mode not in MODES:
        return (
            None,
            f"mode must be one of {sorted(MODES)}, got {_format_whitespace_display(str(mode), bound=60)}",
        )

    role = getattr(args, "role", None)
    if role is not None and role not in VALID_ROLES:
        return (
            None,
            f"default_role must be one of {sorted(VALID_ROLES)}, got {_format_whitespace_display(str(role), bound=60)}",
        )

    enforce_gates = getattr(args, "enforce_gate", None)
    if enforce_gates is not None:
        try:
            normalized_gates = normalize_enforce_gates(enforce_gates)
            validate_known_enforce_gates(normalized_gates)
        except AntigravityInstallError as exc:
            return None, _sanitize_diagnostic_text(str(exc), bound=1024)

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
                    f"{_sanitize_diagnostic_text(raw_env_agy_home, bound=240)}",
                )
            if _has_lone_surrogate(raw_env_agy_home):
                return (
                    None,
                    "ANTIGRAVITY_CONFIG_DIR must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_diagnostic_text(raw_env_agy_home, bound=240)}",
                )
            if any(ch != " " and ch.isspace() for ch in raw_env_agy_home):
                return (
                    None,
                    "ANTIGRAVITY_CONFIG_DIR must not contain non-ASCII-space whitespace: "
                    f"{_format_whitespace_display(raw_env_agy_home)}",
                )
            if raw_env_agy_home.strip():
                normalized_agy_home, env_err = _validate_antigravity_cli_path(
                    raw_env_agy_home,
                    "ANTIGRAVITY_CONFIG_DIR",
                    leaf_parts=("plugins", PLUGIN_NAME),
                )
                if env_err is not None:
                    return None, env_err
        if normalized_agy_home is None:
            default_home_err = _validate_default_antigravity_home(
                plugin_name=PLUGIN_NAME
            )
            if default_home_err is not None:
                return None, default_home_err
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
            return None, _sanitize_diagnostic_text(str(exc), bound=1024)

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
        except (OSError, ValueError) as exc:
            return None, f"--plugin-root cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
        if not plugin_is_dir:
            return (
                None,
                f"--plugin-root {_sanitize_path_display(str(norm_plugin), bound=240)} is not an existing directory",
            )
        try:
            resolved_plugin = _cli_symbol("_plugin_root_from", _default_plugin_root_from)(str(norm_plugin))
            has_hooks_json = (
                resolved_plugin is not None
                and (resolved_plugin / "hooks" / "hooks.json").is_file()
            )
        except (OSError, RuntimeError, ValueError) as exc:
            return None, f"--plugin-root cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}"
        if not has_hooks_json:
            return (
                None,
                f"--plugin-root {_sanitize_path_display(str(norm_plugin), bound=240)} is not a valid PACT plugin directory (missing hooks/hooks.json)",
            )
        normalized_plugin_root = resolved_plugin
    else:
        raw_env_plugin_root = os.environ.get("PACT_PLUGIN_ROOT") or ""
        if _has_unsafe_path_controls(raw_env_plugin_root):
            return (
                None,
                "PACT_PLUGIN_ROOT must not contain NUL or control/bidi characters: "
                f"{_sanitize_diagnostic_text(raw_env_plugin_root, bound=240)}",
            )
        if _has_lone_surrogate(raw_env_plugin_root):
            return (
                None,
                "PACT_PLUGIN_ROOT must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(raw_env_plugin_root, bound=240)}",
            )
        if any(ch != " " and ch.isspace() for ch in raw_env_plugin_root):
            return (
                None,
                "PACT_PLUGIN_ROOT must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(raw_env_plugin_root)}",
            )
        if raw_env_plugin_root.strip():
            norm_plugin, plugin_err = _validate_antigravity_cli_path(
                raw_env_plugin_root, "PACT_PLUGIN_ROOT"
            )
            if plugin_err is not None or norm_plugin is None:
                return None, plugin_err or "PACT_PLUGIN_ROOT is invalid"
            try:
                plugin_is_dir = norm_plugin.is_dir()
            except (OSError, ValueError) as exc:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
                )
            if not plugin_is_dir:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT {_sanitize_path_display(str(norm_plugin), bound=240)} is not an existing directory",
                )
            try:
                resolved_plugin = _cli_symbol("_plugin_root_from", _default_plugin_root_from)(str(norm_plugin))
                has_hooks_json = (
                    resolved_plugin is not None
                    and (resolved_plugin / "hooks" / "hooks.json").is_file()
                )
            except (OSError, RuntimeError, ValueError) as exc:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
                )
            if not has_hooks_json:
                return (
                    None,
                    f"PACT_PLUGIN_ROOT {_sanitize_path_display(str(norm_plugin), bound=240)} is not a valid PACT plugin directory (missing hooks/hooks.json)",
                )
            normalized_plugin_root = resolved_plugin

    normalized_state_root: Path | None = None
    raw_state_root = getattr(args, "state_root", None)
    if raw_state_root is not None:
        from .adapters.antigravity_bridge import optional_path

        raw_sr_str = str(raw_state_root)
        if _has_unsafe_path_controls(raw_sr_str):
            return (
                None,
                "stateRoot must not contain NUL or control/bidi characters: "
                f"{_sanitize_diagnostic_text(raw_sr_str, bound=240)}",
            )
        if _has_lone_surrogate(raw_sr_str):
            return (
                None,
                "stateRoot must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_diagnostic_text(raw_sr_str, bound=240)}",
            )
        if any(ch != " " and ch.isspace() for ch in raw_sr_str):
            return (
                None,
                "stateRoot must not contain non-ASCII-space whitespace: "
                f"{_format_whitespace_display(raw_sr_str)}",
            )
        if not raw_sr_str.strip():
            return None, "stateRoot must be a non-empty path"
        if raw_sr_str != raw_sr_str.lstrip():
            return (
                None,
                f"stateRoot must not have leading whitespace: {_format_whitespace_display(raw_sr_str)}",
            )
        if raw_sr_str.startswith("~"):
            expanded_sr, sr_tilde_err = _expand_cli_tilde_path(raw_sr_str)
            if sr_tilde_err is not None or expanded_sr is None:
                return None, f"stateRoot {sr_tilde_err or 'cannot expand home directory'}"
            if any(ch != " " and ch.isspace() for ch in str(expanded_sr)):
                return (
                    None,
                    "stateRoot expanded path must not contain non-ASCII-space whitespace: "
                    f"{_format_whitespace_display(str(expanded_sr))}",
                )
        try:
            optional_path(
                raw_sr_str,
                "stateRoot",
                reject_dot_segments=True,
                reject_symlink=True,
                require_absolute=True,
            )
            normalized_state_root = normalize_config_path(raw_state_root, "stateRoot")
            try:
                state_st: os.stat_result | None = os.lstat(normalized_state_root)
            except FileNotFoundError:
                state_st = None
        except (AntigravityInstallError, ValueError, OSError) as exc:
            return None, _sanitize_diagnostic_text(str(exc), bound=1024)
        if state_st is not None and not stat.S_ISDIR(state_st.st_mode):
            return (
                None,
                f"stateRoot {_sanitize_path_display(str(normalized_state_root), bound=240)} exists and is not a directory",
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
                # COLD-R88-S1: validate default $HOME/.pact on disk (symlink, regular file,
                # ENOTDIR when HOME is a file) pre-flight before writing destination files.
                resolved_default, default_err, _, _ = _resolve_validated_state_root(
                    "antigravity"
                )
                if default_err is not None or resolved_default is None:
                    return None, default_err or "cannot resolve state root"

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
        resolved = _cli_symbol("_plugin_root_from", _default_plugin_root_from)(None)
    except (OSError, RuntimeError, ValueError) as exc:
        root = _cli_symbol("find_harness_root", find_harness_root)()
        if root is not None and (root / "vendor" / "pact-plugin").is_dir():
            return plugin_dir(root / "vendor" / "pact-plugin"), None
        return None, f"cannot resolve plugin root: {_sanitize_diagnostic_text(str(exc))}"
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
        assert_non_symlink_config_path,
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
            mode=getattr(args, "mode", None),
            enforce_gates=getattr(args, "enforce_gate", None),
            default_role=getattr(args, "role", None),
            explicit_state_root=normalized.state_root,
            explicit_python=normalized.python,
            include_mcp=not getattr(args, "no_mcp", False),
            include_skills=not getattr(args, "no_skills", False),
        )
    except (AntigravityInstallError, OSError, ValueError) as exc:
        return None, _sanitize_diagnostic_text(str(exc), bound=1024)

    if normalized.state_root is not None:
        return normalized.state_root, None
    if preserved_state_root is not None:
        return preserved_state_root, None

    resolved_default, default_err, _, _ = _resolve_validated_state_root("antigravity")
    if default_err is not None or resolved_default is None:
        return None, default_err or "cannot resolve state root"
    default_state = resolved_default.path
    try:
        assert_non_symlink_config_path(default_state, "stateRoot")
    except AntigravityInstallError as exc:
        return None, _sanitize_diagnostic_text(str(exc), bound=1024)
    try:
        default_exists = default_state.exists()
        default_is_dir = default_state.is_dir() if default_exists else False
    except (OSError, ValueError) as exc:
        return (
            None,
            f"stateRoot cannot be inspected: {_sanitize_diagnostic_text(str(exc), bound=1024)}",
        )
    if default_exists and not default_is_dir:
        return (
            None,
            f"stateRoot {_sanitize_path_display(str(default_state), bound=240)} exists and is not a directory",
        )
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
            _safe_print(f"pact: {preflight_err or 'invalid install arguments'}", file=sys.stderr)
            return EXIT_PROBLEM

    if normalized.plugin_root is not None:
        plugin_root: Path | None = normalized.plugin_root
    else:
        plugin_root, plugin_err = _resolve_default_antigravity_plugin_root()
        if plugin_err is not None or plugin_root is None:
            _safe_print(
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
    except (AntigravityInstallError, PactHarnessError, OSError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    _safe_print(f"installed antigravity plugin ({_sanitize_diagnostic_text(str(result.scope), bound=60)})")
    _safe_print(f"plugin dir  : {_sanitize_path_display(str(result.plugin_dir), bound=512)}")
    _safe_print(f"config      : {_sanitize_path_display(str(result.config_path), bound=512)}")
    _safe_print(f"hooks       : {_sanitize_path_display(str(result.hooks_path), bound=512)}")
    _safe_print(f"rules       : {_sanitize_path_display(str(result.rules_path), bound=512)}")
    mcp_display = (
        _sanitize_path_display(str(result.mcp_config_path), bound=512)
        if result.mcp_config_path
        else "disabled (--no-mcp)"
    )
    _safe_print(f"mcp         : {mcp_display}")
    _safe_print(f"mode        : {result.mode}")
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
    _safe_print(f"enforcing   : {enforcing_text}")
    if result.mode == "off":
        _safe_print("gates       : (none)")
    elif result.gates:
        gates_text = ", ".join(
            f"{gate}={gate_mode}" for gate, gate_mode in sorted(result.gates.items())
        )
        _safe_print(f"gates       : {gates_text}")
    else:
        _safe_print("gates       : (none)")
    _safe_print(f"role        : {result.default_role}")
    if result.state_root is not None:
        _safe_print(f"state root  : {_sanitize_path_display(str(result.state_root), bound=512)}")
    if result.warm_socket is not None:
        _safe_print(f"warm socket : {_sanitize_path_display(str(result.warm_socket), bound=512)}")
    _safe_print(
        "contents    : "
        f"{len(result.agents)} agents, "
        f"{len(result.command_skills)} command skills, "
        f"{len(result.vendored_skills)} vendored skills"
    )
    for name in result.skipped_skills:
        _safe_print(f"skipped     : {_sanitize_diagnostic_text(str(name), bound=240)}")
    for note in result.notes:
        safe_note = _sanitize_diagnostic_text(str(note), bound=1024)
        if safe_note.startswith("warning:"):
            _safe_print(f"warning     : {safe_note[len('warning:'):].strip()}")
        else:
            _safe_print(f"note        : {safe_note}")
    _safe_print("next        : agy --agent pact-orchestrator")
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
                _safe_print(f"pact: {home_err}", file=sys.stderr)
                return EXIT_PROBLEM
        else:
            raw_env_agy_home = os.environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
            if _has_unsafe_path_controls(raw_env_agy_home):
                _safe_print(
                    "pact: ANTIGRAVITY_CONFIG_DIR must not contain NUL or control/bidi characters: "
                    f"{_sanitize_diagnostic_text(raw_env_agy_home, bound=240)}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
            if _has_lone_surrogate(raw_env_agy_home):
                _safe_print(
                    "pact: ANTIGRAVITY_CONFIG_DIR must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_diagnostic_text(raw_env_agy_home, bound=240)}",
                    file=sys.stderr,
                )
                return EXIT_PROBLEM
            if any(ch != " " and ch.isspace() for ch in raw_env_agy_home):
                _safe_print(
                    "pact: ANTIGRAVITY_CONFIG_DIR must not contain non-ASCII-space whitespace: "
                    f"{_format_whitespace_display(raw_env_agy_home)}",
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
                    _safe_print(f"pact: {env_err}", file=sys.stderr)
                    return EXIT_PROBLEM
        if antigravity_home is None:
            default_home_err = _validate_default_antigravity_home(
                plugin_name=PLUGIN_NAME
            )
            if default_home_err is not None:
                _safe_print(f"pact: {default_home_err}", file=sys.stderr)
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
            _safe_print(f"pact: {target_err}", file=sys.stderr)
            return EXIT_PROBLEM

    try:
        result = uninstall_antigravity(
            scope=scope,
            target=effective_target,
            antigravity_home=antigravity_home,
        )
    except (AntigravityInstallError, PactHarnessError, OSError, ValueError) as exc:
        _safe_print(f"pact: {_sanitize_diagnostic_text(str(exc), bound=1024)}", file=sys.stderr)
        return EXIT_PROBLEM
    if getattr(args, "json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return EXIT_OK
    _safe_print(f"uninstalled antigravity plugin ({_sanitize_diagnostic_text(str(result.scope), bound=60)})")
    _safe_print(f"plugin dir  : {_sanitize_path_display(str(result.plugin_dir), bound=512)}")
    _safe_print(f"removed     : {'yes' if result.removed else 'no'}")
    for note in result.notes:
        _safe_print(f"note        : {_sanitize_diagnostic_text(str(note), bound=1024)}")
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


def _is_antigravity_hook_help_request(hook_args: Sequence[str]) -> bool:
    """Return True iff ``hook_args`` requests ``-h``/``--help`` with zero CLI option errors (R11-B1)."""
    from .adapters.antigravity_bridge import is_clean_hook_help_request

    return is_clean_hook_help_request(hook_args)
