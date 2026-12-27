"""Safe filesystem, path containment, config/manifest, and tree-copy helpers for Antigravity install.

Location: python/src/pact_harness/install/_antigravity_fs.py
Summary: Provides O_NOFOLLOW file IO, ancestor symlink containment, manifest and
         preserved-config parsing, Python interpreter validation, source-tree
         auditing, skill-tree copying, and owned-asset pruning helpers shared by
         the Antigravity renderer and installer orchestration facade.
Used by: pact_harness.install._antigravity_render, pact_harness.install.antigravity.
"""

from __future__ import annotations

import datetime as _datetime
import errno
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..adapters.antigravity_bridge import (
    DEFAULT_MODE,
    DEFAULT_ROLE,
    DEFAULT_ROLES,
    assert_no_control_chars_in_path as _bridge_assert_no_control_chars_in_path,
    assert_no_dot_segments as _bridge_assert_no_dot_segments,
)
from ..errors import PactHarnessError
from ..paths import (
    expand_tilde_path_strict,
    is_symlink_strict,
    resolve_reject_eloop as _resolve_reject_eloop,
    resolve_safe_home,
)
from ..runtime.decode import scrub_surrogates, strip_format_controls
from .modes import MODES


MANIFEST_NAME = ".pact-antigravity.json"


PLUGIN_NAME = "pact"


CONFIG_NAME = "pact-config.json"


LOGO_REL_PATH = "assets/logo.svg"


MAX_MANIFEST_BYTES = 262144


MAX_CONFIG_BYTES = 262144


SCHEMA_VERSION = 1


_VALID_SCOPES: frozenset[str] = frozenset({"global", "workspace"})


_VALID_ROLES: frozenset[str] = DEFAULT_ROLES


_MODES = MODES


_SAFE_ENTRY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _has_lone_surrogate(text: str) -> bool:
    """Return True if ``text`` contains any lone UTF-16 surrogate (U+D800..U+DFFF)."""
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


_NOTE_C1_CSI_RE = re.compile(r"\x9b[0-?]*[ -/]*[@-~]")
_NOTE_C1_OSC_RE = re.compile(r"\x9d[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?")
_NOTE_EXTRA_BIDI_LINE_RE = re.compile(r"[\u061c\u200e\u200f\u2028\u2029]")


def _sanitize_note_text(value: Path | str) -> str:
    """Sanitize untrusted path/entry/note text for ``result.notes`` (R101-SEC-S1).

    Scrubs lone UTF-16 surrogates (``U+D800..U+DFFF`` -> ``U+FFFD``),
    strips 7-bit/8-bit ANSI CSI/OSC/DCS/ESC sequences, C0/C1 controls,
    line separators, and bidi/zero-width format controls, and flattens
    newlines/tabs so crafted filenames cannot inject terminal escapes,
    spoof note lines, or trigger ``UnicodeEncodeError``.
    """
    raw = scrub_surrogates(str(value))
    cleaned = _NOTE_C1_CSI_RE.sub("", raw)
    cleaned = _NOTE_C1_OSC_RE.sub("", cleaned)
    cleaned = strip_format_controls(cleaned)
    cleaned = _NOTE_EXTRA_BIDI_LINE_RE.sub("", cleaned)
    return cleaned.replace("\n", " ").replace("\t", " ")


_IGNORED_VENDORED_METADATA_FILES: frozenset[str] = frozenset({".DS_Store", "__pycache__"})


_IGNORED_VENDORED_SUFFIXES: frozenset[str] = frozenset({".pyc", ".pyo"})


_WORKSPACE_DEFAULT_PYTHON = "python3"


class AntigravityInstallError(PactHarnessError):
    """The Antigravity plugin could not be installed or uninstalled."""


def _safe_home(
    field_name: str = "home",
    *,
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve user home directory strictly via ``paths.resolve_safe_home`` (R51-C-B2/R52-C-S1/R54-C-S1)."""
    try:
        return resolve_safe_home(env=env, home=home)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: {_sanitize_note_text(exc)}{hint}"
        ) from exc


def _safe_expanduser(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Expand ``~`` strictly via ``paths.expand_tilde_path_strict`` without escaping ``$HOME`` (R51-B-S1/R52-C-S1/R54-C-S1)."""
    raw_text = os.fspath(raw_value)
    if isinstance(raw_text, str) and _has_lone_surrogate(raw_text):
        raise AntigravityInstallError(
            f"{field_name} must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_note_text(raw_text)}{hint}"
        )
    try:
        return expand_tilde_path_strict(raw_value, env=env, home=home)
    except ValueError as exc:
        detail = _sanitize_note_text(exc)
        lowered = detail.lower()
        if "unexpandable home prefix" in lowered or any(
            token in lowered
            for token in (
                "surrogate",
                "control character",
                "nul byte",
                "non-ascii-space whitespace",
            )
        ):
            raise AntigravityInstallError(
                f"cannot expand home directory in {field_name}: {detail}{hint}"
            ) from exc
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: "
            f"unexpandable home prefix {_sanitize_note_text(raw_text)!r} ({detail}){hint}"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: {_sanitize_note_text(exc)}{hint}"
        ) from exc


def resolve_antigravity_home(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the global Antigravity plugin destination root.

    Honours ``ANTIGRAVITY_CONFIG_DIR`` (expanding ``~``) as a **PACT installer
    destination override** (note: ``agy`` itself does not natively read
    ``ANTIGRAVITY_CONFIG_DIR``; by default ``agy`` loads global plugins from
    ``~/.gemini/config/plugins/`` unless registered in
    ``~/.gemini/config/plugins.json``). Defaults to ``<home>/.gemini/config``.
    """
    environ = os.environ if env is None else env
    raw_override = environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
    override = ""
    if raw_override:
        _assert_no_unsafe_path_control(raw_override, "ANTIGRAVITY_CONFIG_DIR")
        if _has_lone_surrogate(raw_override):
            raise AntigravityInstallError(
                "ANTIGRAVITY_CONFIG_DIR must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(raw_override)}"
            )
        if any(ch != " " and ch.isspace() for ch in raw_override):
            raise AntigravityInstallError(
                f"ANTIGRAVITY_CONFIG_DIR must not contain non-ASCII-space whitespace: {raw_override!r}"
            )
        if raw_override.strip():
            if raw_override != raw_override.lstrip():
                raise AntigravityInstallError(
                    f"ANTIGRAVITY_CONFIG_DIR must not have leading whitespace: {raw_override!r}"
                )
            override = raw_override
            _assert_no_parent_traversal(override, "ANTIGRAVITY_CONFIG_DIR")

    def _validated_home() -> Path:
        try:
            candidate = resolve_safe_home(env=env, home=home)
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot expand home directory in home: {_sanitize_note_text(exc)}"
            ) from exc
        _assert_no_unsafe_path_control(candidate, "home")
        if _has_lone_surrogate(str(candidate)):
            raise AntigravityInstallError(
                "home must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(candidate)}"
            )
        if any(ch != " " and ch.isspace() for ch in str(candidate)):
            raise AntigravityInstallError(
                f"home must not contain non-ASCII-space whitespace: {str(candidate)!r}"
            )
        _assert_no_parent_traversal(candidate, "home")
        return candidate

    if override == "~":
        return _validated_home()
    if override.startswith(("~/", "~\\")):
        tail = override[2:].lstrip("/\\")
        return _validated_home() / tail if tail else _validated_home()
    if override:
        expanded_override = _safe_expanduser(
            override, "ANTIGRAVITY_CONFIG_DIR", env=env, home=home
        )
        _assert_no_unsafe_path_control(str(expanded_override), "ANTIGRAVITY_CONFIG_DIR")
        if _has_lone_surrogate(str(expanded_override)):
            raise AntigravityInstallError(
                "ANTIGRAVITY_CONFIG_DIR must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(expanded_override)}"
            )
        if any(ch != " " and ch.isspace() for ch in str(expanded_override)):
            raise AntigravityInstallError(
                f"ANTIGRAVITY_CONFIG_DIR must not contain non-ASCII-space whitespace: {override!r}"
            )
        _assert_no_parent_traversal(str(expanded_override), "ANTIGRAVITY_CONFIG_DIR")
        return expanded_override
    return _validated_home() / ".gemini" / "config"


def _resolve_base_and_destination(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> tuple[Path, Path, tuple[str, ...]]:
    """Resolve ``(base, destination, relative_components)`` for one scope."""
    if scope not in _VALID_SCOPES:
        raise AntigravityInstallError(
            f"scope must be one of {sorted(_VALID_SCOPES)}, got {scope!r}"
        )
    if scope == "global":
        if antigravity_home is not None:
            raw_home = _assert_no_unsafe_path_control(antigravity_home, "antigravity_home")
            if _has_lone_surrogate(raw_home):
                raise AntigravityInstallError(
                    "antigravity_home must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_note_text(raw_home)}"
                )
            if any(ch != " " and ch.isspace() for ch in raw_home):
                raise AntigravityInstallError(
                    f"antigravity_home must not contain non-ASCII-space whitespace: {raw_home!r}"
                )
            if not raw_home.strip():
                raise AntigravityInstallError("antigravity_home must be a non-empty path")
            if raw_home != raw_home.lstrip():
                raise AntigravityInstallError(
                    f"antigravity_home must not have leading whitespace: {raw_home!r}"
                )
            _assert_no_parent_traversal(raw_home, "antigravity_home")
            base = _safe_expanduser(raw_home, "antigravity_home", env=env, home=home)
            _assert_no_unsafe_path_control(str(base), "antigravity_home")
            if _has_lone_surrogate(str(base)):
                raise AntigravityInstallError(
                    "antigravity_home must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_note_text(base)}"
                )
            if any(ch != " " and ch.isspace() for ch in str(base)):
                raise AntigravityInstallError(
                    f"antigravity_home must not contain non-ASCII-space whitespace: {raw_home!r}"
                )
            _assert_no_parent_traversal(str(base), "antigravity_home")
        else:
            base = resolve_antigravity_home(env=env, home=home)
        rel_parts: tuple[str, ...] = ("plugins", PLUGIN_NAME)
        destination = base / "plugins" / PLUGIN_NAME
    else:
        if target is not None:
            raw_target = _assert_no_unsafe_path_control(target, "target")
            if _has_lone_surrogate(raw_target):
                raise AntigravityInstallError(
                    "target must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_note_text(raw_target)}"
                )
            if any(ch != " " and ch.isspace() for ch in raw_target):
                raise AntigravityInstallError(
                    f"target must not contain non-ASCII-space whitespace: {raw_target!r}"
                )
            if not raw_target.strip():
                raise AntigravityInstallError("target must be a non-empty path")
            if raw_target != raw_target.lstrip():
                raise AntigravityInstallError(
                    f"target must not have leading whitespace: {raw_target!r}"
                )
            _assert_no_parent_traversal(raw_target, "target")
            workspace = _safe_expanduser(raw_target, "target", env=env, home=home)
            _assert_no_unsafe_path_control(str(workspace), "target")
            if _has_lone_surrogate(str(workspace)):
                raise AntigravityInstallError(
                    "target must not contain lone UTF-16 surrogate characters: "
                    f"{_sanitize_note_text(workspace)}"
                )
            if any(ch != " " and ch.isspace() for ch in str(workspace)):
                raise AntigravityInstallError(
                    f"target must not contain non-ASCII-space whitespace: {raw_target!r}"
                )
            _assert_no_parent_traversal(str(workspace), "target")
        else:
            workspace = Path(".")
        base = workspace
        rel_parts = (".agents", "plugins", PLUGIN_NAME)
        destination = workspace / ".agents" / "plugins" / PLUGIN_NAME

    if not base.is_absolute():
        try:
            cwd_text = str(Path.cwd())
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve current working directory: {_sanitize_note_text(exc)}"
            ) from exc
        _assert_no_unsafe_path_control(cwd_text, "current working directory")
        if _has_lone_surrogate(cwd_text):
            raise AntigravityInstallError(
                "current working directory must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(cwd_text)}"
            )
        if any(ch != " " and ch.isspace() for ch in cwd_text):
            raise AntigravityInstallError(
                "current working directory must not contain non-ASCII-space whitespace: "
                f"{_sanitize_note_text(cwd_text)!r}"
            )
    return base, destination, rel_parts


def resolve_plugin_target(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the destination directory for the Antigravity plugin."""
    _, destination, _ = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    return destination


def _normalize_enforce_gates(gates: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in gates:
        if not isinstance(raw, str) or not raw.strip():
            raise AntigravityInstallError(
                f"enforce gate must be a non-empty string, got {raw!r}"
            )
        gate = raw.strip()
        if gate not in seen:
            seen.add(gate)
            normalized.append(gate)
    return tuple(normalized)


def _validate_safe_entry_name(name: str, label: str) -> str:
    """Validate one top-level skill/agent/command name against a strict allowlist."""
    if not isinstance(name, str) or not _SAFE_ENTRY_NAME_RE.fullmatch(name):
        raise AntigravityInstallError(f"unsafe {label} name: {name!r}")
    return name


def _validate_safe_asset_name(name: str, label: str) -> str:
    """Validate an internal vendored skill asset name (permits safe dotfiles/underscores)."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    ):
        raise AntigravityInstallError(f"unsafe {label} name: {name!r}")
    return name


def _resolve_contained_asset(asset: Path, source_skill_dir: Path) -> Path:
    """Resolve one vendored skill asset and reject symlinks escaping ``source_skill_dir``."""
    try:
        resolved_root = _resolve_reject_eloop(source_skill_dir)
        resolved_asset = asset.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"vendored skill asset {asset} cannot be resolved: {exc}"
        ) from exc
    if not resolved_asset.is_relative_to(resolved_root):
        raise AntigravityInstallError(
            f"vendored skill asset {asset} resolves outside {source_skill_dir} "
            f"({resolved_asset}); refusing escaping symlink"
        )
    return resolved_asset


def _lstat_mode(path: Path) -> int | None:
    """Return ``os.lstat(path).st_mode`` or ``None`` if absent/unreadable (non-following cleanup)."""
    try:
        return os.lstat(path).st_mode
    except (OSError, ValueError):
        return None


def _lstat_or_none(
    path: Path,
    label: str = "path",
    *,
    action: str = "inspect",
    allow_not_a_dir: bool = False,
) -> os.stat_result | None:
    """Return ``os.lstat(path)`` or ``None`` if absent, failing closed on ``EACCES``/``ELOOP``/other errors."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None
    except NotADirectoryError as exc:
        if allow_not_a_dir:
            return None
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to {action} {label}"
        ) from exc
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to {action} {label}"
        ) from exc


def _stat_or_none(
    path: Path,
    label: str = "path",
    *,
    action: str = "inspect",
    allow_not_a_dir: bool = False,
) -> os.stat_result | None:
    """Return ``os.stat(path)`` (following symlinks) or ``None`` if absent, failing closed on errors."""
    try:
        return os.stat(path)
    except FileNotFoundError:
        return None
    except NotADirectoryError as exc:
        if allow_not_a_dir:
            return None
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to {action} {label}"
        ) from exc
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to {action} {label}"
        ) from exc


def _assert_dir_searchable(
    path: Path,
    label: str = "directory",
    *,
    action: str = "inspect",
) -> None:
    """Verify an existing directory is searchable (catches ``chmod 0000`` even when empty)."""
    probe = os.path.join(os.fspath(path), ".")
    try:
        os.lstat(probe)
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to {action} {label}"
        ) from exc


def _is_real_dir_strict(path: Path, label: str = "directory") -> bool:
    """Return True iff ``path`` exists as a real non-symlink directory; fail closed on ``EACCES``/``ELOOP``."""
    st = _lstat_or_none(path, label)
    return st is not None and stat.S_ISDIR(st.st_mode)


def _is_real_file_strict(path: Path, label: str = "file") -> bool:
    """Return True iff ``path`` exists as a real non-symlink regular file; fail closed on ``EACCES``/``ELOOP``."""
    st = _lstat_or_none(path, label)
    return st is not None and stat.S_ISREG(st.st_mode)


def _stat_is_dir_strict(path: Path, label: str = "directory") -> bool:
    """Return True iff ``path`` resolves to a directory via ``os.stat``; fail closed on ``EACCES``/``ELOOP``."""
    st = _stat_or_none(path, label)
    return st is not None and stat.S_ISDIR(st.st_mode)


def _stat_is_file_strict(path: Path, label: str = "file") -> bool:
    """Return True iff ``path`` resolves to a regular file via ``os.stat``; fail closed on ``EACCES``/``ELOOP``."""
    st = _stat_or_none(path, label)
    return st is not None and stat.S_ISREG(st.st_mode)


def _iterdir_strict(path: Path, label: str = "directory") -> list[Path]:
    """Return sorted directory entries of ``path``, raising ``AntigravityInstallError`` on OS errors."""
    try:
        return sorted(path.iterdir(), key=lambda entry: entry.name)
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot inspect {label} {_sanitize_note_text(path)}: {_sanitize_note_text(exc)}"
        ) from exc


def _is_owned_skill_link(link: Path, roots: Sequence[Path]) -> bool:
    """Whether ``link`` is a symlink pointing inside one of our vendored skills trees."""
    link_mode = _lstat_mode(link)
    if link_mode is None or not stat.S_ISLNK(link_mode):
        return False
    try:
        resolved = _resolve_reject_eloop(link)
    except (OSError, RuntimeError):
        return False
    for root in roots:
        try:
            resolved.relative_to(_resolve_reject_eloop(root / "skills"))
            return True
        except (OSError, ValueError, RuntimeError):
            continue
    return False


def _is_owned_wrapped_vendored_dir(
    skill_path: Path,
    skill_name: str,
    previous_wrapped: set[str],
    roots: Sequence[Path],
) -> bool:
    """Whether ``skill_path`` is a wrapped vendored skill directory created by this installer."""
    if skill_name not in previous_wrapped:
        return False
    skill_st = _lstat_or_none(skill_path, "vendored skill directory")
    if skill_st is None or not stat.S_ISDIR(skill_st.st_mode):
        return False
    refs_dir = skill_path / "references"
    refs_st = _lstat_or_none(refs_dir, "vendored skill references directory")
    if refs_st is None or not stat.S_ISDIR(refs_st.st_mode):
        return False
    for candidate_name in ("full.md", "full-skill.md"):
        candidate = refs_dir / candidate_name
        cand_st = _lstat_or_none(candidate, "vendored skill full reference")
        if (
            cand_st is not None
            and stat.S_ISLNK(cand_st.st_mode)
            and _is_owned_skill_link(candidate, roots)
        ):
            return True
    return False


def _assert_not_symlink(path: Path, label: str = "path") -> None:
    """Refuse any symlink (including dangling symlinks) at ``path``."""
    try:
        is_sym = is_symlink_strict(path)
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
            f"refusing to modify {label}"
        ) from exc
    if is_sym:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is a symlink; refusing to modify a symlinked {label}"
        )


def _assert_no_dot_segments(
    raw_value: str,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse ``.`` and ``..`` segments in ``raw_value`` before expansion/resolution."""
    try:
        _bridge_assert_no_dot_segments(raw_value, error_cls=ValueError, label=field_name)
    except ValueError as exc:
        raise AntigravityInstallError(
            f"{field_name} path {raw_value!r} must not contain relative dot segments "
            f"('.' or '..'){hint}"
        ) from exc


def _assert_no_parent_traversal(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse ``..`` parent-traversal segments while preserving single ``.`` (R11-B2)."""
    raw_text = os.fspath(raw_value)
    if not isinstance(raw_text, str):
        raise AntigravityInstallError(f"{field_name} must be a path string{hint}")
    normalized = raw_text.replace("\\", "/")
    segments = [seg for seg in normalized.split("/") if seg]
    if any(seg == ".." for seg in segments) or any(
        part == ".." for part in Path(raw_text).parts
    ):
        raise AntigravityInstallError(
            f"{field_name} path {raw_text!r} must not contain parent-traversal "
            f"segments ('..'){hint}"
        )


def _assert_non_symlink_config_path(
    path: Path,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse direct symlinks at ``path`` (and immediate parent for ``warmSocket``).

    Symlinked parent mount directories (for example ``/home -> /var/home`` or
    ``sym-home/alice/.pact``) are permitted, matching
    ``_assert_contained_destination`` and ``cli._validate_antigravity_cli_path``.
    ``warmSocket`` additionally refuses a symlinked immediate parent directory
    to match ``warm.serve()`` and ``_validate_warm_socket()``.
    """
    path_text = os.fspath(path)
    if not isinstance(path_text, str) or _has_lone_surrogate(path_text):
        raise AntigravityInstallError(
            f"{field_name} path {_sanitize_note_text(path)} must not contain "
            f"lone UTF-16 surrogate characters{hint}"
        )
    try:
        is_leaf_symlink = is_symlink_strict(path)
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{field_name} path {_sanitize_note_text(path)} is invalid "
            f"({_sanitize_note_text(exc)}){hint}"
        ) from exc
    if is_leaf_symlink:
        raise AntigravityInstallError(
            f"{field_name} path {_sanitize_note_text(path)} is a symlink; "
            f"refusing symlinked path{hint}"
        )
    if field_name in ("warmSocket", "warm_socket", "--warm-socket"):
        parent = path.parent
        parent_text = os.fspath(parent)
        if not isinstance(parent_text, str) or _has_lone_surrogate(parent_text):
            raise AntigravityInstallError(
                f"{field_name} parent {_sanitize_note_text(parent)} must not contain "
                f"lone UTF-16 surrogate characters{hint}"
            )
        try:
            is_parent_symlink = is_symlink_strict(parent)
        except (OSError, ValueError) as exc:
            raise AntigravityInstallError(
                f"{field_name} parent {_sanitize_note_text(parent)} is invalid "
                f"({_sanitize_note_text(exc)}){hint}"
            ) from exc
        if is_parent_symlink:
            raise AntigravityInstallError(
                f"{field_name} parent {_sanitize_note_text(parent)} is a symlink; "
                f"refusing symlinked path{hint}"
            )


def _has_unsafe_path_control(value: str) -> bool:
    """Return True if ``value`` contains NUL, C0/DEL/C1, line-separator, or bidi controls."""
    try:
        _bridge_assert_no_control_chars_in_path(value, "path")
    except ValueError:
        return True
    return False


def _assert_no_unsafe_path_control(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
) -> str:
    """Refuse NUL or control/bidi characters in a path/executable string (R7-B2/R7-B3)."""
    raw_text = os.fspath(raw_value)
    if not isinstance(raw_text, str):
        raise AntigravityInstallError(f"{field_name} must be a path string{hint}")
    try:
        _bridge_assert_no_control_chars_in_path(raw_text, field_name)
    except ValueError as exc:
        raise AntigravityInstallError(
            f"{field_name} must not contain NUL or control/bidi characters{hint}"
        ) from exc
    return raw_text


def _normalize_config_path(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
    require_absolute: bool = True,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Validate and normalize a configured path (reject controls, dot segments, symlinks; R62-S2)."""
    raw_text = _assert_no_unsafe_path_control(raw_value, field_name, hint=hint)
    if _has_lone_surrogate(raw_text):
        raise AntigravityInstallError(
            f"{field_name} must not contain lone UTF-16 surrogate characters{hint}"
        )
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise AntigravityInstallError(
            f"{field_name} must not contain non-ASCII-space whitespace: {raw_text!r}{hint}"
        )
    if not raw_text.strip():
        raise AntigravityInstallError(f"{field_name} must not be empty{hint}")
    if raw_text != raw_text.lstrip():
        if require_absolute:
            raise AntigravityInstallError(
                f"{field_name} must be an absolute path without leading whitespace: {raw_text!r}{hint}"
            )
        raise AntigravityInstallError(
            f"{field_name} must not have leading whitespace: {raw_text!r}{hint}"
        )
    _assert_no_dot_segments(raw_text, field_name, hint=hint)
    expanded = _safe_expanduser(raw_text, field_name, hint=hint, env=env, home=home)
    _assert_no_unsafe_path_control(str(expanded), field_name, hint=hint)
    if _has_lone_surrogate(str(expanded)):
        raise AntigravityInstallError(
            f"{field_name} must not contain lone UTF-16 surrogate characters{hint}"
        )
    if any(ch != " " and ch.isspace() for ch in str(expanded)):
        raise AntigravityInstallError(
            f"{field_name} must not contain non-ASCII-space whitespace: {raw_text!r}{hint}"
        )
    _assert_no_dot_segments(str(expanded), field_name, hint=hint)
    if not expanded.is_absolute():
        if require_absolute:
            raise AntigravityInstallError(
                f"{field_name} must be an absolute path: {raw_text!r}{hint}"
            )
        cwd = Path.cwd()
        _assert_no_unsafe_path_control(str(cwd), field_name, hint=hint)
        if _has_lone_surrogate(str(cwd)):
            raise AntigravityInstallError(
                f"{field_name} current working directory must not contain lone UTF-16 surrogate characters{hint}"
            )
        if any(ch != " " and ch.isspace() for ch in str(cwd)):
            raise AntigravityInstallError(
                f"{field_name} current working directory must not contain "
                f"non-ASCII-space whitespace: {str(cwd)!r}{hint}"
            )
        _assert_no_dot_segments(str(cwd), field_name, hint=hint)
        expanded = cwd / expanded
    _assert_non_symlink_config_path(expanded, field_name, hint=hint)
    return expanded


ANTIGRAVITY_PYTHON_BASENAME_RE = re.compile(
    r"^python(?:3(?:\.\d+)*[a-z]?)?(?:\.exe)?$", re.IGNORECASE
)


def normalize_antigravity_python(
    raw_python: str,
    *,
    scope: str = "global",
    label: str = "--python",
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> str:
    """Validate and normalize an Antigravity ``--python`` / preserved ``python`` interpreter value (R61-C-S1 / COLD-R94-S3).

    Rejects control/bidi characters, non-ASCII whitespace (pre- and post-tilde
    expansion), empty/blank values, leading or trailing whitespace, trailing
    path separators, ``.``/``..`` segments, relative paths containing path
    separators, non-Python basenames, and (for explicit absolute/tilde paths
    across both scopes, plus bare ``PATH`` names on ``scope="global"``)
    missing, non-executable, non-regular, or non-Python resolved targets (such
    as a symlink named ``python3`` pointing to ``/bin/sh``). Expands leading
    ``~`` strictly via ``_safe_expanduser()`` so generated ``hooks.json``,
    ``mcp_config.json``, and ``pact-config.json`` carry a real absolute path.
    """
    raw_text = _assert_no_unsafe_path_control(raw_python, label, hint=hint)
    if _has_lone_surrogate(raw_text):
        raise AntigravityInstallError(
            f"{label} must not contain lone UTF-16 surrogate characters{hint}"
        )
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise AntigravityInstallError(
            f"{label} must not contain non-ASCII-space whitespace: {raw_text!r}{hint}"
        )
    if not raw_text.strip():
        raise AntigravityInstallError(f"{label} must not be empty{hint}")
    if raw_text != raw_text.strip():
        raise AntigravityInstallError(
            f"{label} must not have leading or trailing whitespace: {raw_text!r}{hint}"
        )
    cleaned = raw_text
    if cleaned.endswith(("/", "\\")):
        raise AntigravityInstallError(
            f"{label} {cleaned!r} must name a Python executable, not a directory{hint}"
        )
    _assert_no_dot_segments(cleaned, label, hint=hint)

    is_explicit_path = False
    if cleaned.startswith("~"):
        expanded = _safe_expanduser(cleaned, label, hint=hint, env=env, home=home)
        expanded_str = _assert_no_unsafe_path_control(str(expanded), label, hint=hint)
        if _has_lone_surrogate(expanded_str):
            raise AntigravityInstallError(
                f"{label} must not contain lone UTF-16 surrogate characters{hint}"
            )
        if any(ch != " " and ch.isspace() for ch in expanded_str):
            raise AntigravityInstallError(
                f"{label} must not contain non-ASCII-space whitespace: {raw_text!r}{hint}"
            )
        if expanded_str.endswith(("/", "\\")):
            raise AntigravityInstallError(
                f"{label} {cleaned!r} must name a Python executable, not a directory{hint}"
            )
        _assert_no_dot_segments(expanded_str, label, hint=hint)
        if not expanded.is_absolute():
            raise AntigravityInstallError(
                f"{label} {cleaned!r} must resolve to an absolute path{hint}"
            )
        normalized = expanded_str
        is_explicit_path = True
    elif Path(cleaned).is_absolute():
        normalized = cleaned
        is_explicit_path = True
    else:
        if "/" in cleaned or "\\" in cleaned:
            raise AntigravityInstallError(
                f"relative path {label} {cleaned!r} is not allowed; "
                f"pass a bare Python executable name or an absolute path{hint}"
            )
        normalized = cleaned

    if not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(Path(normalized).name):
        raise AntigravityInstallError(
            f"{label} {cleaned!r} is not an allowed Python interpreter{hint}"
        )

    def _verify_executable_python(candidate_path: str) -> None:
        try:
            is_exec_file = os.path.isfile(candidate_path) and os.access(candidate_path, os.X_OK)
        except (OSError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot inspect {label} {_sanitize_note_text(candidate_path)!r}: "
                f"{_sanitize_note_text(exc)}{hint}"
            ) from exc
        if not is_exec_file:
            raise AntigravityInstallError(
                f"{label} {_sanitize_note_text(candidate_path)!r} is missing or not executable{hint}"
            )
        try:
            resolved = _resolve_reject_eloop(Path(candidate_path))
            resolved_st = os.lstat(resolved)
        except (OSError, ValueError, RuntimeError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve {label} {_sanitize_note_text(candidate_path)!r}: "
                f"{_sanitize_note_text(exc)}{hint}"
            ) from exc
        if not stat.S_ISREG(
            resolved_st.st_mode
        ) or not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(resolved.name):
            raise AntigravityInstallError(
                f"{label} {_sanitize_note_text(candidate_path)!r} does not resolve to a Python interpreter{hint}"
            )
        if not os.access(resolved, os.X_OK) or (
            os.name != "nt" and (resolved_st.st_mode & 0o111) == 0
        ):
            raise AntigravityInstallError(
                f"{label} {_sanitize_note_text(candidate_path)!r} is missing or not executable{hint}"
            )

    if is_explicit_path:
        _verify_executable_python(normalized)
    elif scope == "global":
        effective_path = (
            env.get("PATH")
            if env is not None and "PATH" in env
            else os.environ.get("PATH")
        )
        located = shutil.which(normalized, path=effective_path)
        if located is None:
            raise AntigravityInstallError(
                f"{label} {normalized!r} not found on PATH{hint}"
            )
        _assert_no_unsafe_path_control(located, label, hint=hint)
        if _has_lone_surrogate(located):
            raise AntigravityInstallError(
                f"PATH-resolved {label} must not contain lone UTF-16 surrogate characters{hint}"
            )
        if any(ch != " " and ch.isspace() for ch in located):
            raise AntigravityInstallError(
                f"PATH-resolved {label} must not contain non-ASCII-space whitespace: {located!r}{hint}"
            )
        _assert_no_dot_segments(located, label, hint=hint)
        if not Path(located).is_absolute():
            raise AntigravityInstallError(
                f"PATH-resolved {label} {located!r} must be an absolute path{hint}"
            )
        _verify_executable_python(located)

    return normalized


def _assert_state_root_dir_or_missing(
    path: Path,
    field_name: str = "stateRoot",
    *,
    hint: str = "",
) -> None:
    """Verify ``path`` is either missing or a real directory via ``os.lstat()`` (R46-N1)."""
    if _has_lone_surrogate(str(path)):
        raise AntigravityInstallError(
            f"{field_name} {_sanitize_note_text(path)} must not contain "
            f"lone UTF-16 surrogate characters{hint}"
        )
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"{field_name} {_sanitize_note_text(path)} is not a valid directory path "
            f"({_sanitize_note_text(exc)}){hint}"
        ) from exc
    if not stat.S_ISDIR(st.st_mode):
        raise AntigravityInstallError(
            f"{field_name} {_sanitize_note_text(path)} exists and is not a directory{hint}"
        )


def _assert_contained_destination(
    base: Path,
    rel_parts: tuple[str, ...],
    *,
    action: str,
) -> Path:
    """Refuse symlinked/non-directory ``base`` and symlinked ancestors down to ``destination``."""

    def _inspect_component(path: Path) -> tuple[bool, bool, bool]:
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return False, False, False
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise AntigravityInstallError(
                    f"cannot resolve destination {_sanitize_note_text(path)}: "
                    f"{_sanitize_note_text(exc)}; refusing to {action}"
                ) from exc
            raise AntigravityInstallError(
                f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
                f"refusing to {action}"
            ) from exc
        except ValueError as exc:
            raise AntigravityInstallError(
                f"{_sanitize_note_text(path)} is invalid ({_sanitize_note_text(exc)}); "
                f"refusing to {action}"
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            return True, True, False
        return False, True, stat.S_ISDIR(st.st_mode)

    base_is_sym, base_exists, base_is_dir = _inspect_component(base)
    if base_is_sym:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(base)} is a symlink; refusing to {action} through a symlinked path"
        )
    if base_exists and not base_is_dir:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(base)} exists and is not a directory; refusing to {action}"
        )
    current = base
    for part in rel_parts:
        current = current / part
        cur_is_sym, cur_exists, cur_is_dir = _inspect_component(current)
        if cur_is_sym:
            raise AntigravityInstallError(
                f"{_sanitize_note_text(current)} is a symlink; refusing to {action} through a symlinked path"
            )
        if cur_exists and not cur_is_dir:
            raise AntigravityInstallError(
                f"{_sanitize_note_text(current)} exists and is not a directory; refusing to {action}"
            )
    try:
        resolved_base = _resolve_reject_eloop(base)
        resolved_dest = _resolve_reject_eloop(current)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve destination {_sanitize_note_text(current)}: {_sanitize_note_text(exc)}"
        ) from exc
    if not resolved_dest.is_relative_to(resolved_base) or resolved_dest == resolved_base:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(current)} resolves outside {_sanitize_note_text(base)} "
            f"({_sanitize_note_text(resolved_dest)}); refusing to {action}"
        )
    for resolved_label, resolved_path in (
        ("destination base", resolved_base),
        ("destination", resolved_dest),
    ):
        resolved_text = str(resolved_path)
        _assert_no_unsafe_path_control(resolved_text, resolved_label)
        if _has_lone_surrogate(resolved_text):
            raise AntigravityInstallError(
                f"{resolved_label} must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(resolved_text)}"
            )
        if any(ch != " " and ch.isspace() for ch in resolved_text):
            raise AntigravityInstallError(
                f"{resolved_label} must not contain non-ASCII-space whitespace: "
                f"{_sanitize_note_text(resolved_text)!r}"
            )
    return current


def _ensure_contained_dirs(base: Path, rel_parts: tuple[str, ...]) -> Path:
    """Create ``base`` and each relative component cleanly, refusing any symlinks."""
    base_st = _lstat_or_none(base, "destination base", action="modify")
    if base_st is None:
        base.mkdir(parents=True, exist_ok=True)
    elif stat.S_ISLNK(base_st.st_mode):
        raise AntigravityInstallError(
            f"{_sanitize_note_text(base)} is a symlink; refusing to install through a symlinked path"
        )
    elif not stat.S_ISDIR(base_st.st_mode):
        raise AntigravityInstallError(f"{base} exists and is not a directory")
    current = base
    for part in rel_parts:
        current = current / part
        _ensure_real_dir(current)
    return _assert_contained_destination(base, rel_parts, action="install")


def _assert_absent_or_real_dir(
    path: Path,
    label: str,
    *,
    allow_owned_skill_roots: Sequence[Path] | None = None,
) -> bool:
    """Ensure ``path`` is either absent or a real non-symlink directory (R06-N4, R111-SEC-M1, R112-SEC-M2)."""
    st = _lstat_or_none(path, label, action="modify")
    if st is None:
        return False
    if stat.S_ISLNK(st.st_mode):
        if allow_owned_skill_roots is not None:
            if _is_owned_skill_link(path, allow_owned_skill_roots):
                return False
            raise AntigravityInstallError(
                f"{_sanitize_note_text(path)} is a foreign symlink; refusing to overwrite"
            )
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is a symlink; refusing to modify a symlinked {label}"
        )
    if not stat.S_ISDIR(st.st_mode):
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} exists and is not a directory; refusing to overwrite {label}"
        )
    _assert_dir_searchable(path, label, action="modify")
    return True


def _assert_absent_or_non_dir_file(path: Path, label: str) -> None:
    """Ensure ``path`` is not a symlink and not a directory (R111-SEC-M1, R112-SEC-M2)."""
    st = _lstat_or_none(path, label, action="modify")
    if st is None:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is a symlink; refusing to modify a symlinked {label}"
        )
    if stat.S_ISDIR(st.st_mode):
        raise AntigravityInstallError(
            f"{_sanitize_note_text(path)} is a directory; refusing to overwrite {label}"
        )


def _preflight_destination_entries(
    destination: Path,
    *,
    include_mcp: bool = True,
    include_skills: bool = True,
) -> None:
    """Audit generated plugin root files and subdirs for symlinks or type collisions (R11-S2)."""
    del include_mcp, include_skills
    manifest_path = destination / MANIFEST_NAME
    config_path = destination / CONFIG_NAME
    plugin_json_path = destination / "plugin.json"
    hooks_path = destination / "hooks.json"
    mcp_target_path = destination / "mcp_config.json"
    assets_dir = destination / "assets"
    logo_path = assets_dir / "logo.svg"
    scripts_dir = destination / "scripts"
    hook_shim_path = scripts_dir / "pact-hook.py"
    rules_dir = destination / "rules"
    rules_path = rules_dir / "AGENTS.md"
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    for path, label in (
        (manifest_path, "manifest"),
        (config_path, "config"),
        (plugin_json_path, "plugin manifest"),
        (hooks_path, "hooks file"),
        (mcp_target_path, "MCP config"),
    ):
        _assert_absent_or_non_dir_file(path, label)
    dir_exists: dict[Path, bool] = {}
    for path, label in (
        (assets_dir, "assets directory"),
        (scripts_dir, "scripts directory"),
        (rules_dir, "rules directory"),
        (protocols_dir, "protocols directory"),
        (reference_dir, "reference directory"),
        (hooks_dir, "hooks directory"),
        (agents_dir, "agents directory"),
        (skills_dir, "skills directory"),
    ):
        dir_exists[path] = _assert_absent_or_real_dir(path, label)
    if dir_exists[assets_dir]:
        _assert_absent_or_non_dir_file(logo_path, "plugin logo")
    if dir_exists[scripts_dir]:
        _assert_absent_or_non_dir_file(hook_shim_path, "hook shim")
    if dir_exists[rules_dir]:
        _assert_absent_or_non_dir_file(rules_path, "rules file")


def _is_python_rel_path(rel_posix: str) -> bool:
    """Return True for POSIX relative paths targeting a Python source module (``.py``)."""
    return rel_posix.endswith(".py")


def _audit_source_tree_against_destination(
    src_dir: Path,
    dst_dir: Path,
    *,
    containment_root: Path | None = None,
    previous_source_roots: Sequence[Path] = (),
    label: str = "vendored entry",
    file_filter: Callable[[str], bool] | None = None,
    reject_source_symlinks: bool = False,
) -> None:
    """Pure read-only preflight walk mirroring ``_copy_skill_tree()`` (R25-C-S1, R64-C-B1).

    Refuses destination foreign symlinks and dir/file type collisions across all
    incoming source subpaths before ``ensure_venv()`` or any destination write,
    while allowing owned legacy symlinks (``_is_owned_skill_link``) to be
    replaced cleanly during upgrade. When ``file_filter`` is provided, only
    destination ancestors and leaves for matching relative file paths are
    audited. When ``reject_source_symlinks`` is True, any symlink at or inside
    ``src_dir`` (ignoring OS/bytecode metadata) is refused.
    """
    raw_bound = containment_root if containment_root is not None else src_dir
    try:
        bound_root = _resolve_reject_eloop(raw_bound)
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve containment root {raw_bound}: {exc}"
        ) from exc
    resolved_src = _resolve_contained_asset(src_dir, bound_root)
    if reject_source_symlinks:
        src_lstat = _lstat_or_none(src_dir, "vendored source directory")
        if src_lstat is not None and stat.S_ISLNK(src_lstat.st_mode):
            raise AntigravityInstallError(
                f"vendored source directory {src_dir} is a symlink; refusing to copy"
            )
    try:
        root_stat = os.stat(resolved_src)
    except OSError as exc:
        raise AntigravityInstallError(f"cannot stat source directory {src_dir}: {exc}") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise AntigravityInstallError(f"source path {src_dir} is not a directory")

    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}
    dst_root_st = _lstat_or_none(dst_dir, label)
    if dst_root_st is not None and stat.S_ISDIR(dst_root_st.st_mode):
        _assert_dir_searchable(dst_dir, label)
        initial_dst: Path | None = dst_dir
    else:
        initial_dst = None

    def _audit_filtered_dst_path(rel_parts: tuple[str, ...]) -> None:
        if initial_dst is None or not rel_parts:
            return
        current = initial_dst
        last_idx = len(rel_parts) - 1
        for idx, part in enumerate(rel_parts):
            current = current / part
            cur_st = _lstat_or_none(current, label)
            if cur_st is None:
                return
            if stat.S_ISLNK(cur_st.st_mode):
                if not _is_owned_skill_link(current, previous_source_roots):
                    raise AntigravityInstallError(
                        f"{current} is a foreign symlink; refusing to overwrite"
                    )
                return
            if idx < last_idx:
                if not stat.S_ISDIR(cur_st.st_mode):
                    raise AntigravityInstallError(
                        f"{current} exists and is not a directory"
                    )
                _assert_dir_searchable(current, label)
            else:
                if stat.S_ISDIR(cur_st.st_mode):
                    raise AntigravityInstallError(
                        f"{current} is a directory; refusing to overwrite {label}"
                    )

    def _walk(cur_src: Path, cur_dst: Path | None, rel_parts: tuple[str, ...]) -> None:
        for child in _iterdir_strict(cur_src, "source directory"):
            if _is_ignored_vendored_entry(child.name):
                continue
            child_name = _validate_safe_asset_name(child.name, label)
            child_parts = (*rel_parts, child_name)
            child_rel = "/".join(child_parts)
            dst_child = cur_dst / child_name if cur_dst is not None else None

            try:
                child_lstat = os.lstat(child)
            except OSError as exc:
                raise AntigravityInstallError(
                    f"cannot inspect vendored entry {child}: {exc}"
                ) from exc

            if stat.S_ISLNK(child_lstat.st_mode):
                resolved_child = _resolve_contained_asset(child, bound_root)
                if reject_source_symlinks:
                    raise AntigravityInstallError(
                        f"vendored source entry {child} is a symlink; refusing to copy"
                    )
                try:
                    target_stat = os.stat(resolved_child)
                except OSError as exc:
                    raise AntigravityInstallError(
                        f"cannot stat resolved symlink {child} -> {resolved_child}: {exc}"
                    ) from exc
                source_target = resolved_child
            else:
                target_stat = child_lstat
                source_target = child

            if stat.S_ISDIR(target_stat.st_mode):
                dir_key = (target_stat.st_dev, target_stat.st_ino)
                if dir_key in visited_dirs:
                    raise AntigravityInstallError(
                        f"cyclic directory symlink detected in vendored tree: {child}"
                    )
                next_dst: Path | None = None
                if file_filter is None and dst_child is not None:
                    dst_st = _lstat_or_none(dst_child, label)
                    if dst_st is not None:
                        if stat.S_ISLNK(dst_st.st_mode):
                            if not _is_owned_skill_link(dst_child, previous_source_roots):
                                raise AntigravityInstallError(
                                    f"{dst_child} is a foreign symlink; refusing to overwrite"
                                )
                        elif not stat.S_ISDIR(dst_st.st_mode):
                            raise AntigravityInstallError(
                                f"{dst_child} exists and is not a directory"
                            )
                        else:
                            _assert_dir_searchable(dst_child, label)
                            next_dst = dst_child
                visited_dirs.add(dir_key)
                try:
                    _walk(source_target, next_dst, child_parts)
                finally:
                    visited_dirs.discard(dir_key)
            elif stat.S_ISREG(target_stat.st_mode):
                if file_filter is not None:
                    if not file_filter(child_rel):
                        continue
                    _audit_filtered_dst_path(child_parts)
                elif dst_child is not None:
                    dst_st = _lstat_or_none(dst_child, label)
                    if dst_st is not None:
                        if stat.S_ISLNK(dst_st.st_mode):
                            if not _is_owned_skill_link(dst_child, previous_source_roots):
                                raise AntigravityInstallError(
                                    f"{dst_child} is a foreign symlink; refusing to overwrite"
                                )
                        elif stat.S_ISDIR(dst_st.st_mode):
                            raise AntigravityInstallError(
                                f"{dst_child} is a directory; refusing to overwrite {label}"
                            )
            else:
                raise AntigravityInstallError(
                    f"vendored entry {child} is not a regular file or directory; refusing to copy"
                )

    _walk(resolved_src, initial_dst, ())


def _validated_source_vendored_skills(
    resolved_plugin_root: Path,
) -> list[tuple[str, Path]]:
    """Validate and return ``(skill_name, resolved_skill_dir)`` contained inside ``resolved_plugin_root``.

    Rejects escaping or dangling ``skills/`` symlinks, non-directory ``skills``
    entries, escaping or unreadable ``skills/<name>`` entries, and escaping
    ``skills/<name>/SKILL.md`` symlinks BEFORE ``compile_playbook()`` or any
    install write can read through them (R40-B1/R40-S1/R112-SEC-M2).
    """
    source_skills_dir = resolved_plugin_root / "skills"
    if _lstat_or_none(source_skills_dir, "vendored skills directory") is None:
        return []
    resolved_skills_dir = _resolve_contained_asset(source_skills_dir, resolved_plugin_root)
    if not _stat_is_dir_strict(resolved_skills_dir, "vendored skills directory"):
        raise AntigravityInstallError(
            f"vendored skills path {source_skills_dir} is not a directory"
        )
    validated: list[tuple[str, Path]] = []
    for src_skill_dir in _iterdir_strict(resolved_skills_dir, "vendored skills directory"):
        if _is_ignored_vendored_entry(src_skill_dir.name):
            continue
        entry_st = _lstat_or_none(src_skill_dir, "vendored skill")
        if entry_st is None:
            continue
        if stat.S_ISLNK(entry_st.st_mode):
            resolved_skill_dir = _resolve_contained_asset(src_skill_dir, resolved_plugin_root)
            if not _stat_is_dir_strict(resolved_skill_dir, "vendored skill"):
                continue
        elif stat.S_ISDIR(entry_st.st_mode):
            resolved_skill_dir = src_skill_dir
        else:
            continue
        skill_md = resolved_skill_dir / "SKILL.md"
        md_st = _lstat_or_none(skill_md, "vendored skill SKILL.md")
        if md_st is None:
            continue
        resolved_md = _resolve_contained_asset(skill_md, resolved_skill_dir)
        if not _stat_is_file_strict(resolved_md, "vendored skill SKILL.md"):
            continue
        skill_name = _validate_safe_entry_name(src_skill_dir.name, "vendored skill")
        validated.append((skill_name, resolved_skill_dir))
    return validated


def _validate_source_plugin_tree(
    resolved_plugin_root: Path,
    *,
    display_source: Path | None = None,
) -> list[tuple[str, Path]]:
    """Enforce complete symlink containment across every source path under ``resolved_plugin_root`` (R43-C-B2).

    Validates ``hooks/``, ``hooks/hooks.json``, optional ``.claude-plugin/`` &
    ``.claude-plugin/plugin.json``, ``agents/`` & ``agents/*.md``, ``commands/``
    & ``commands/*.md``, ``protocols/``, ``reference/``, and ``skills/`` BEFORE
    ``compile_playbook()``, ``_compute_coverage_counts()``, ``ensure_venv()``,
    or any destination write.
    """
    source_label = display_source if display_source is not None else resolved_plugin_root

    hooks_dir = resolved_plugin_root / "hooks"
    if _lstat_or_none(hooks_dir, "plugin hooks directory") is None:
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    resolved_hooks_dir = _resolve_contained_asset(hooks_dir, resolved_plugin_root)
    if not _stat_is_dir_strict(resolved_hooks_dir, "plugin hooks directory"):
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (hooks is not a directory)"
        )
    hooks_json = resolved_hooks_dir / "hooks.json"
    if _lstat_or_none(hooks_json, "hooks/hooks.json") is None:
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    resolved_hooks_json = _resolve_contained_asset(hooks_json, resolved_plugin_root)
    if not _stat_is_file_strict(resolved_hooks_json, "hooks/hooks.json"):
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (hooks/hooks.json is not a regular file)"
        )

    claude_plugin_dir = resolved_plugin_root / ".claude-plugin"
    if _lstat_or_none(claude_plugin_dir, "plugin metadata directory") is not None:
        resolved_cp_dir = _resolve_contained_asset(claude_plugin_dir, resolved_plugin_root)
        if not _stat_is_dir_strict(resolved_cp_dir, "plugin metadata directory"):
            raise AntigravityInstallError(
                f"plugin metadata path {claude_plugin_dir} is not a directory"
            )
        cp_json = resolved_cp_dir / "plugin.json"
        if _lstat_or_none(cp_json, "plugin metadata file") is not None:
            resolved_cp_json = _resolve_contained_asset(cp_json, resolved_plugin_root)
            if not _stat_is_file_strict(resolved_cp_json, "plugin metadata file"):
                raise AntigravityInstallError(
                    f"plugin metadata file {cp_json} is not a regular file"
                )

    for md_dir_name, entry_label in (("agents", "agent"), ("commands", "command")):
        src_md_dir = resolved_plugin_root / md_dir_name
        if _lstat_or_none(src_md_dir, f"plugin {entry_label}s directory") is not None:
            resolved_md_dir = _resolve_contained_asset(src_md_dir, resolved_plugin_root)
            if not _stat_is_dir_strict(resolved_md_dir, f"plugin {entry_label}s directory"):
                raise AntigravityInstallError(
                    f"plugin {entry_label}s path {src_md_dir} is not a directory"
                )
            for entry in _iterdir_strict(resolved_md_dir, f"plugin {entry_label}s directory"):
                if entry.name.endswith(".md"):
                    resolved_entry = _resolve_contained_asset(entry, resolved_plugin_root)
                    if not _stat_is_file_strict(resolved_entry, f"plugin {entry_label} file"):
                        raise AntigravityInstallError(
                            f"plugin {entry_label} file {entry} is not a regular file"
                        )

    for doc_dir_name in ("protocols", "reference"):
        src_doc_dir = resolved_plugin_root / doc_dir_name
        if _lstat_or_none(src_doc_dir, f"plugin {doc_dir_name} directory") is not None:
            resolved_doc_dir = _resolve_contained_asset(src_doc_dir, resolved_plugin_root)
            if not _stat_is_dir_strict(resolved_doc_dir, f"plugin {doc_dir_name} directory"):
                raise AntigravityInstallError(
                    f"plugin {doc_dir_name} path {src_doc_dir} is not a directory"
                )
            _assert_dir_searchable(resolved_doc_dir, f"plugin {doc_dir_name} directory")

    return _validated_source_vendored_skills(resolved_plugin_root)


def _build_command_stem_map(playbook: Any | None) -> dict[str, str]:
    """Map compiled command source stems and names to their canonical command skill names."""
    command_stem_map: dict[str, str] = {}
    if playbook is None:
        return command_stem_map
    for cmd in playbook.commands:
        safe_cmd_name = _validate_safe_entry_name(cmd.name, "command skill")
        command_stem_map[Path(cmd.source).stem.lower()] = safe_cmd_name
        command_stem_map[safe_cmd_name.lower()] = safe_cmd_name
    return command_stem_map


def _vendored_skill_full_ref_name(source_skill_dir: Path) -> str:
    """Return ``'full-skill.md'`` iff contained ``source_skill_dir/references`` ships a ``full.md`` entry."""
    source_refs_dir = source_skill_dir / "references"
    refs_st = _lstat_or_none(source_refs_dir, "vendored skill references directory")
    resolved_refs: Path | None = None
    if refs_st is not None:
        if stat.S_ISLNK(refs_st.st_mode):
            candidate = _resolve_contained_asset(source_refs_dir, source_skill_dir)
            if _stat_is_dir_strict(candidate, "vendored skill references directory"):
                resolved_refs = candidate
        elif stat.S_ISDIR(refs_st.st_mode):
            resolved_refs = source_refs_dir
    if resolved_refs is not None:
        ref_full = resolved_refs / "full.md"
        if _lstat_or_none(ref_full, "vendored skill full reference") is not None:
            return "full-skill.md"
    return "full.md"


def _resolve_owned_previous_wrapped_commands(
    existing_manifest: Mapping[str, Any] | None,
    *,
    previous_command_skills: Sequence[str],
    previous_wrapped_vendored: set[str],
) -> set[str]:
    """Return previously installed command skills whose ``references/full.md`` is installer-owned."""
    if existing_manifest is None:
        return set()
    prev_cmd_set = {
        _validate_safe_entry_name(cmd_name, "command skill")
        for cmd_name in previous_command_skills
    }
    if "wrappedSkillNames" not in existing_manifest:
        # Legacy manifest omitting wrappedSkillNames: preserve backward-compatible ownership.
        return prev_cmd_set
    prev_wrapped_all = set(_extract_manifest_str_list(existing_manifest, "wrappedSkillNames"))
    return (prev_wrapped_all - previous_wrapped_vendored) & prev_cmd_set


def _audit_wrapped_skill_target(
    skill_dir: Path,
    *,
    full_ref_name: str,
    is_command: bool,
    previous_source_roots: Sequence[Path],
    allow_existing_regular_file: bool,
) -> None:
    """Fail closed before writing a wrapped skill's ``references/{full_ref_name}`` (R78-Cold-S1, R112-SEC-M2).

    Skips missing or top-level symlinked skill directories (owned legacy
    symlinks are unlinked before fresh directory creation; foreign symlinks
    are skipped by R8-B1). For existing real skill directories:
    - Refuses foreign symlinks or non-directory entries at ``references/``
      (while returning without traversing owned vendored ``references/``
      symlinks that Step 8 unlinks before creating a real directory).
    - Refuses foreign symlinks (or any symlink on command skills), directories,
      non-regular files (FIFO/socket/device), AND untracked pre-existing
      regular user files (when ``allow_existing_regular_file`` is False) at
      ``references/{full_ref_name}``.
    """
    skill_st = _lstat_or_none(skill_dir, "skill directory")
    if skill_st is None or stat.S_ISLNK(skill_st.st_mode) or not stat.S_ISDIR(skill_st.st_mode):
        return

    refs_dir = skill_dir / "references"
    refs_label = (
        "command skill references directory"
        if is_command
        else "vendored skill references directory"
    )
    refs_is_dir = _assert_absent_or_real_dir(
        refs_dir,
        refs_label,
        allow_owned_skill_roots=None if is_command else previous_source_roots,
    )
    if not refs_is_dir:
        return

    label = "command skill full reference" if is_command else "vendored skill full reference"
    full_dest = refs_dir / full_ref_name
    st_full = _lstat_or_none(full_dest, label, action="overwrite")
    if st_full is None:
        return

    if stat.S_ISLNK(st_full.st_mode):
        if is_command or not _is_owned_skill_link(full_dest, previous_source_roots):
            raise AntigravityInstallError(
                f"{full_dest} is a foreign symlink; refusing to overwrite {label}"
            )
        return
    if stat.S_ISDIR(st_full.st_mode):
        raise AntigravityInstallError(
            f"{full_dest} is a directory; refusing to overwrite {label}"
        )
    if not stat.S_ISREG(st_full.st_mode):
        raise AntigravityInstallError(
            f"{full_dest} is not a regular file; refusing to overwrite {label}"
        )
    if not allow_existing_regular_file:
        raise AntigravityInstallError(
            f"{full_dest} already exists and is not owned by this installer; "
            f"refusing to overwrite {label}"
        )


def _ensure_real_dir(path: Path) -> None:
    """Create ``path`` if missing, refusing symlinks or non-directory entries."""
    _assert_absent_or_real_dir(path, "directory")
    path.mkdir(parents=True, exist_ok=True)
    post_st = _lstat_or_none(path, "directory", action="modify")
    if post_st is None or stat.S_ISLNK(post_st.st_mode) or not stat.S_ISDIR(post_st.st_mode):
        raise AntigravityInstallError(f"{path} is not a real directory")


def _write_bytes_nofollow(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    """Atomically write raw bytes to ``path`` without following symlinks."""
    _assert_absent_or_non_dir_file(path, "file")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, mode)
        fd_owned = False
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        _assert_absent_or_non_dir_file(path, "file")
        os.replace(tmp_path, path)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _write_text_nofollow(path: Path, text: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text to ``path`` without following symlinks."""
    _write_bytes_nofollow(
        path,
        text.encode("utf-8"),
        mode=mode if mode is not None else 0o644,
    )


def _is_ignored_vendored_entry(name: str) -> bool:
    """Whether a vendored tree entry is OS/bytecode metadata that must not be packaged."""
    return name in _IGNORED_VENDORED_METADATA_FILES or any(
        name.endswith(suffix) for suffix in _IGNORED_VENDORED_SUFFIXES
    )


def _read_regular_file_bytes(
    path: Path,
    *,
    allow_verified_symlink: bool = False,
) -> tuple[bytes, int]:
    """Read a regular source file safely and return ``(bytes, target_mode)``."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if not allow_verified_symlink:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise AntigravityInstallError(
            f"vendored asset {path} is unreadable: {exc}"
        ) from exc
    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AntigravityInstallError(
                f"vendored asset {path} is not a regular file; refusing to copy"
            )
        file_mode = 0o755 if bool(st.st_mode & 0o111) else 0o644
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            data = handle.read()
        return data, file_mode
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise


def _copy_skill_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    containment_root: Path | None = None,
    skip_top_names: frozenset[str] = frozenset(),
    previous_source_roots: Sequence[Path] = (),
    md_transform: Callable[[str, int], str] | None = None,
    base_depth: int = 0,
    file_filter: Callable[[str], bool] | None = None,
    reject_source_symlinks: bool = False,
) -> list[str]:
    """Recursively copy ``src_dir`` into ``dst_dir`` as real files and directories (zero symlinks).

    Uses ``os.lstat`` on every source entry, rejects symlinks escaping
    ``containment_root`` (defaulting to ``src_dir``), detects directory cycles,
    and refuses foreign symlinks at the destination while replacing owned legacy
    symlinks cleanly. When ``file_filter`` is provided, destination directories
    are created lazily only when a matching file is written. When
    ``reject_source_symlinks`` is True, any symlink at or inside ``src_dir``
    (ignoring OS/bytecode metadata) is refused. Returns sorted POSIX relative
    file paths written under ``dst_dir``.
    """
    raw_bound = containment_root if containment_root is not None else src_dir
    try:
        bound_root = _resolve_reject_eloop(raw_bound)
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve containment root {raw_bound}: {exc}"
        ) from exc
    resolved_src = _resolve_contained_asset(src_dir, bound_root)
    if reject_source_symlinks:
        src_lstat = _lstat_or_none(src_dir, "vendored source directory")
        if src_lstat is not None and stat.S_ISLNK(src_lstat.st_mode):
            raise AntigravityInstallError(
                f"vendored source directory {src_dir} is a symlink; refusing to copy"
            )
    try:
        root_stat = os.stat(resolved_src)
    except OSError as exc:
        raise AntigravityInstallError(f"cannot stat source directory {src_dir}: {exc}") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise AntigravityInstallError(f"source path {src_dir} is not a directory")

    ensured_dirs: set[Path] = set()
    if file_filter is None:
        _ensure_real_dir(dst_dir)
        os.chmod(dst_dir, 0o755)
        ensured_dirs.add(dst_dir)
    written_rel_files: list[str] = []
    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}

    def _ensure_dir_chain(rel_prefix: str) -> None:
        if dst_dir not in ensured_dirs:
            _ensure_real_dir(dst_dir)
            os.chmod(dst_dir, 0o755)
            ensured_dirs.add(dst_dir)
        if not rel_prefix:
            return
        anc = dst_dir
        for part in rel_prefix.split("/"):
            anc = anc / part
            if anc in ensured_dirs:
                continue
            anc_st = _lstat_or_none(anc, "directory", action="modify")
            if anc_st is not None and stat.S_ISLNK(anc_st.st_mode):
                if _is_owned_skill_link(anc, previous_source_roots):
                    anc.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{anc} is a foreign symlink; refusing to overwrite"
                    )
            _ensure_real_dir(anc)
            os.chmod(anc, 0o755)
            ensured_dirs.add(anc)

    def _walk(cur_src: Path, cur_dst: Path, rel_prefix: str, is_top: bool) -> None:
        for child in _iterdir_strict(cur_src, "source directory"):
            if _is_ignored_vendored_entry(child.name):
                continue
            if is_top and child.name in skip_top_names:
                continue
            child_name = _validate_safe_asset_name(child.name, "vendored skill entry")
            child_rel = f"{rel_prefix}/{child_name}" if rel_prefix else child_name
            dst_child = cur_dst / child_name

            try:
                child_lstat = os.lstat(child)
            except OSError as exc:
                raise AntigravityInstallError(
                    f"cannot inspect vendored entry {child}: {exc}"
                ) from exc

            if stat.S_ISLNK(child_lstat.st_mode):
                resolved_child = _resolve_contained_asset(child, bound_root)
                if reject_source_symlinks:
                    raise AntigravityInstallError(
                        f"vendored source entry {child} is a symlink; refusing to copy"
                    )
                try:
                    target_stat = os.stat(resolved_child)
                except OSError as exc:
                    raise AntigravityInstallError(
                        f"cannot stat resolved symlink {child} -> {resolved_child}: {exc}"
                    ) from exc
                source_target = resolved_child
            else:
                target_stat = child_lstat
                source_target = child

            if stat.S_ISDIR(target_stat.st_mode):
                dir_key = (target_stat.st_dev, target_stat.st_ino)
                if dir_key in visited_dirs:
                    raise AntigravityInstallError(
                        f"cyclic directory symlink detected in vendored tree: {child}"
                    )
                if file_filter is None:
                    dst_st = _lstat_or_none(dst_child, "vendored skill directory", action="modify")
                    if dst_st is not None and stat.S_ISLNK(dst_st.st_mode):
                        if _is_owned_skill_link(dst_child, previous_source_roots):
                            dst_child.unlink()
                        else:
                            raise AntigravityInstallError(
                                f"{dst_child} is a foreign symlink; refusing to overwrite"
                            )
                    _ensure_real_dir(dst_child)
                    os.chmod(dst_child, 0o755)
                    ensured_dirs.add(dst_child)
                visited_dirs.add(dir_key)
                try:
                    _walk(source_target, dst_child, child_rel, False)
                finally:
                    visited_dirs.discard(dir_key)
            elif stat.S_ISREG(target_stat.st_mode):
                if file_filter is not None and not file_filter(child_rel):
                    continue
                if file_filter is not None:
                    _ensure_dir_chain(rel_prefix)
                dst_st = _lstat_or_none(dst_child, "vendored skill file", action="modify")
                if dst_st is not None and stat.S_ISLNK(dst_st.st_mode):
                    if _is_owned_skill_link(dst_child, previous_source_roots):
                        dst_child.unlink()
                    else:
                        raise AntigravityInstallError(
                            f"{dst_child} is a foreign symlink; refusing to overwrite"
                        )
                data, file_mode = _read_regular_file_bytes(
                    source_target,
                    allow_verified_symlink=False,
                )
                if md_transform is not None and child_name.lower().endswith(".md"):
                    try:
                        decoded = data.decode("utf-8")
                    except UnicodeDecodeError as exc:
                        raise AntigravityInstallError(
                            f"vendored skill file {source_target} is not valid UTF-8: {exc}"
                        ) from exc
                    transformed = md_transform(decoded, base_depth + child_rel.count("/"))
                    if transformed != decoded:
                        data = transformed.encode("utf-8")
                _write_bytes_nofollow(dst_child, data, mode=file_mode)
                written_rel_files.append(child_rel)
            else:
                raise AntigravityInstallError(
                    f"vendored entry {child} is not a regular file or directory; refusing to copy"
                )

    _walk(resolved_src, dst_dir, "", True)
    return sorted(written_rel_files)


def _prune_empty_subdirs(root_dir: Path) -> None:
    """Remove empty real subdirectories under ``root_dir`` bottom-up without following symlinks."""
    root_mode = _lstat_mode(root_dir)
    if root_mode is None or not stat.S_ISDIR(root_mode):
        return
    for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
        entry_mode = _lstat_mode(entry)
        if entry_mode is None or not stat.S_ISDIR(entry_mode):
            continue
        _prune_empty_subdirs(entry)
        try:
            if not any(entry.iterdir()):
                entry.rmdir()
        except OSError:
            pass


def _unlink_bytecode_for_py(py_path: Path) -> None:
    """Safely unlink Python bytecode caches for an installer-owned ``.py`` file (R65-C-B1).

    Removes only regular (``S_ISREG`` via ``os.lstat``, never following symlinks)
    sibling ``<stem>.pyc``/``.pyo`` files and ``__pycache__/<stem>.*.pyc``/``.pyo``
    entries under a real (non-symlink ``S_ISDIR``) ``__pycache__`` directory,
    then ``rmdir()``s ``__pycache__`` if empty. User files and symlinks inside
    ``__pycache__`` are left completely untouched.
    """
    if py_path.suffix != ".py":
        return
    stem = py_path.stem
    if not stem or stem in (".", ".."):
        return
    parent = py_path.parent
    for ext in (".pyc", ".pyo"):
        sibling = parent / f"{stem}{ext}"
        try:
            sib_st = os.lstat(sibling)
        except OSError:
            continue
        if stat.S_ISREG(sib_st.st_mode):
            try:
                sibling.unlink()
            except OSError:
                pass

    pycache_dir = parent / "__pycache__"
    try:
        cache_st = os.lstat(pycache_dir)
    except OSError:
        return
    if not stat.S_ISDIR(cache_st.st_mode):
        return
    prefix = f"{stem}."
    try:
        entries = sorted(pycache_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if not (name.startswith(prefix) and name.endswith((".pyc", ".pyo"))):
            continue
        try:
            entry_st = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISREG(entry_st.st_mode):
            try:
                entry.unlink()
            except OSError:
                pass
    try:
        if not any(pycache_dir.iterdir()):
            pycache_dir.rmdir()
    except OSError:
        pass


def _unlink_tracked_rel_file(base_dir: Path, rel_posix: str) -> None:
    """Safely unlink one manifest-tracked relative file under ``base_dir`` without following symlinks."""
    parts = [part for part in rel_posix.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return
    current = base_dir
    for part in parts[:-1]:
        current = current / part
        cur_mode = _lstat_mode(current)
        if cur_mode is None or not stat.S_ISDIR(cur_mode):
            return
    target = current / parts[-1]
    target_mode = _lstat_mode(target)
    if target_mode is not None and stat.S_ISLNK(target_mode):
        return
    if target_mode is not None and stat.S_ISREG(target_mode):
        target.unlink()
    if target.suffix == ".py":
        _unlink_bytecode_for_py(target)


def _prune_stale_tracked_files(
    base_dir: Path,
    previous_files: Sequence[str],
    current_files: Sequence[str],
) -> None:
    """Remove manifest-tracked files from a previous install that are no longer emitted."""
    current_set = set(current_files)
    for rel_path in sorted(set(previous_files) - current_set):
        _unlink_tracked_rel_file(base_dir, rel_path)
    _prune_empty_subdirs(base_dir)


def _remove_owned_copied_tree(
    target_dir: Path,
    tracked_rel_files: Sequence[str],
    *,
    source_roots: Sequence[Path] = (),
    notes: list[str] | None = None,
    allow_untracked_fallback: bool = False,
) -> bool:
    """Remove installer-owned copied files inside ``target_dir``, preserving user files."""
    target_mode = _lstat_mode(target_dir)
    if target_mode is None or not stat.S_ISDIR(target_mode):
        return False
    if tracked_rel_files:
        for rel_path in tracked_rel_files:
            _unlink_tracked_rel_file(target_dir, rel_path)
    elif allow_untracked_fallback:
        # Fallback when a legacy manifest omits ownedSkillFiles completely:
        # remove real non-symlink files inside target_dir without following symlinks.
        def _clear_real(cur: Path) -> None:
            for item in sorted(cur.iterdir(), key=lambda p: p.name):
                item_mode = _lstat_mode(item)
                if item_mode is None:
                    continue
                if stat.S_ISLNK(item_mode):
                    if _is_owned_skill_link(item, source_roots):
                        item.unlink()
                elif stat.S_ISDIR(item_mode):
                    _clear_real(item)
                elif stat.S_ISREG(item_mode):
                    item.unlink()

        _clear_real(target_dir)

    # Also clean any legacy owned symlinks inside target_dir and target_dir/references.
    for entry in sorted(target_dir.iterdir(), key=lambda p: p.name):
        if _is_owned_skill_link(entry, source_roots):
            entry.unlink()
    refs_dir = target_dir / "references"
    refs_mode = _lstat_mode(refs_dir)
    if refs_mode is not None and stat.S_ISDIR(refs_mode):
        for ref_entry in sorted(refs_dir.iterdir(), key=lambda p: p.name):
            if _is_owned_skill_link(ref_entry, source_roots):
                ref_entry.unlink()

    _prune_empty_subdirs(target_dir)
    if not any(target_dir.iterdir()):
        target_dir.rmdir()
        return True
    if notes is not None:
        notes.append(
            f"{_sanitize_note_text(target_dir)} contains extra non-installer files; left directory intact"
        )
    return False


def _has_symlink_ancestor_within(path: Path, root: Path) -> bool:
    """Return True if ``path`` or any intermediate component below ``root`` is a symlink."""
    cur = path
    while cur != root:
        try:
            if is_symlink_strict(cur):
                return True
        except (OSError, ValueError):
            return True
        parent = cur.parent
        if parent == cur:
            return True
        cur = parent
    return False


def _safe_resolve_within(path: Path, resolved_root: Path, root: Path) -> Path | None:
    """Resolve ``path`` safely within ``root`` with zero symlink ancestors, or return None."""
    if _has_symlink_ancestor_within(path, root):
        return None
    try:
        resolved = _resolve_reject_eloop(path)
    except (OSError, ValueError, RuntimeError):
        return None
    if not resolved.is_relative_to(resolved_root):
        return None
    return resolved


def _file_mode_or_default(path: Path, default: int = 0o644) -> int:
    """Return existing permission bits of ``path`` without following symlinks."""
    try:
        return stat.S_IMODE(path.lstat().st_mode)
    except OSError:
        return default


def _read_regular_json_nofollow(
    path: Path,
    *,
    label: str,
    max_bytes: int,
    hint: str = "",
) -> dict[str, Any]:
    """Read a bounded regular JSON object file without following symlinks."""
    _assert_not_symlink(path, label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.ELOOP:
            raise AntigravityInstallError(
                f"{_sanitize_note_text(path)} is a symlink; refusing to read symlinked {label}"
            ) from exc
        raise AntigravityInstallError(
            f"{label} {_sanitize_note_text(path)} is unreadable ({_sanitize_note_text(exc)}){hint}"
        ) from exc

    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AntigravityInstallError(
                f"{label} {path} is not a regular file; refusing to read{hint}"
            )
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            raw_bytes = handle.read(max_bytes + 1)
    except AntigravityInstallError:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise
    except OSError as exc:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise AntigravityInstallError(f"{label} {path} is unreadable ({exc}){hint}") from exc

    if len(raw_bytes) > max_bytes:
        raise AntigravityInstallError(
            f"{label} {path} exceeds {max_bytes} bytes; refusing to read{hint}"
        )
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise AntigravityInstallError(f"{label} {path} is unreadable ({exc}){hint}") from exc
    if not isinstance(parsed, dict):
        raise AntigravityInstallError(
            f"{label} {path} is not a JSON object{hint}"
        )
    return parsed


def _read_and_validate_manifest(
    manifest_path: Path,
    *,
    expected_scope: str,
) -> dict[str, Any]:
    """Read and strictly validate ``.pact-antigravity.json``."""
    data = _read_regular_json_nofollow(
        manifest_path,
        label="manifest",
        max_bytes=MAX_MANIFEST_BYTES,
        hint="; refusing to modify unverified directory",
    )
    schema_version = data.get("schemaVersion")
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise AntigravityInstallError(
            f"{manifest_path} has invalid schemaVersion {schema_version!r} "
            f"(expected {SCHEMA_VERSION}); refusing unverified directory"
        )
    manifest_scope = data.get("scope")
    if not isinstance(manifest_scope, str) or manifest_scope != expected_scope:
        raise AntigravityInstallError(
            f"{manifest_path} has scope {manifest_scope!r} (expected {expected_scope!r}); "
            "refusing cross-scope operation"
        )
    return data


def _read_existing_config(config_path: Path) -> dict[str, Any]:
    return _read_regular_json_nofollow(
        config_path,
        label="config",
        max_bytes=MAX_CONFIG_BYTES,
        hint="; run `pact install antigravity --reset` to restore the defaults",
    )


def _parse_optional_path_field(
    raw: Mapping[str, Any],
    keys: tuple[str, ...],
    config_path: Path,
    *,
    reject_symlink: bool = False,
    require_absolute: bool = False,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path | None:
    reset_hint = "; run `pact install antigravity --reset` to restore the defaults"
    for key in keys:
        if key in raw:
            value = raw[key]
            if value is None:
                return None
            if not isinstance(value, str):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must be a path string or null"
                    f"{reset_hint}"
                )
            _assert_no_unsafe_path_control(value, key, hint=reset_hint)
            if _has_lone_surrogate(value):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must not contain "
                    f"lone UTF-16 surrogate characters{reset_hint}"
                )
            if any(ch != " " and ch.isspace() for ch in value):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must not contain "
                    f"non-ASCII-space whitespace: {value!r}{reset_hint}"
                )
            if not value.strip():
                return None
            if value != value.lstrip():
                if require_absolute:
                    raise AntigravityInstallError(
                        f"preserved {key} in {config_path.name} must be an absolute path "
                        f"without leading whitespace: {value!r}{reset_hint}"
                    )
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must not have "
                    f"leading whitespace: {value!r}{reset_hint}"
                )
            _assert_no_dot_segments(value, key, hint=reset_hint)
            expanded_preserved = _safe_expanduser(
                value, key, hint=reset_hint, env=env, home=home
            )
            _assert_no_unsafe_path_control(
                str(expanded_preserved), key, hint=reset_hint
            )
            if _has_lone_surrogate(str(expanded_preserved)):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must not contain "
                    f"lone UTF-16 surrogate characters{reset_hint}"
                )
            if any(ch != " " and ch.isspace() for ch in str(expanded_preserved)):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must not contain "
                    f"non-ASCII-space whitespace: {value!r}{reset_hint}"
                )
            _assert_no_dot_segments(str(expanded_preserved), key, hint=reset_hint)
            if require_absolute and not expanded_preserved.is_absolute():
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must be an absolute path: "
                    f"{value!r}{reset_hint}"
                )
            if reject_symlink:
                _assert_non_symlink_config_path(
                    expanded_preserved, key, hint=reset_hint
                )
            return expanded_preserved
    return None


def _parse_preserved_config(
    raw: Mapping[str, Any],
    config_path: Path,
    *,
    default_enforce_gates: tuple[str, ...],
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    validate_python: bool = True,
    validate_state_root: bool = True,
) -> tuple[str, tuple[str, ...], dict[str, str], str, Path | None, Path | None, str | None, bool]:
    """Parse an existing ``pact-config.json``, aligned with ``load_bridge_config``."""
    raw_mode = raw.get("mode", DEFAULT_MODE)
    if not isinstance(raw_mode, str) or raw_mode not in _MODES:
        raise AntigravityInstallError(
            f"preserved mode {raw_mode!r} in {config_path.name} is not one of "
            f"{sorted(_MODES)}; run `pact install antigravity --reset` to restore the defaults"
        )

    if "enforceGates" in raw:
        raw_enforce = raw["enforceGates"]
    elif "enforce_gates" in raw:
        raw_enforce = raw["enforce_gates"]
    else:
        raw_enforce = list(default_enforce_gates)

    if raw_enforce is None:
        preserved_enforce: tuple[str, ...] = ()
    elif isinstance(raw_enforce, list) and all(
        isinstance(item, str) and item.strip() for item in raw_enforce
    ):
        preserved_enforce = _normalize_enforce_gates(raw_enforce)
    else:
        raise AntigravityInstallError(
            f"preserved enforceGates in {config_path.name} must be a list of non-empty "
            "strings or null; run `pact install antigravity --reset` to restore the defaults"
        )

    raw_gates = raw.get("gates", {})
    if raw_gates is None:
        raw_gates = {}
    if not isinstance(raw_gates, Mapping):
        raise AntigravityInstallError(
            f"preserved gates in {config_path.name} must be a JSON object or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )
    preserved_gates: dict[str, str] = {}
    for gate_id, gate_mode in raw_gates.items():
        if (
            not isinstance(gate_id, str)
            or not gate_id.strip()
            or not isinstance(gate_mode, str)
            or gate_mode not in _MODES
        ):
            raise AntigravityInstallError(
                f"preserved gate entry {gate_id!r}: {gate_mode!r} in {config_path.name} "
                f"is invalid (modes: {sorted(_MODES)}); run `pact install antigravity --reset` "
                "to restore the defaults"
            )
        preserved_gates[gate_id.strip()] = gate_mode

    if "defaultRole" in raw:
        raw_role = raw["defaultRole"]
    elif "default_role" in raw:
        raw_role = raw["default_role"]
    else:
        raw_role = DEFAULT_ROLE
    if not isinstance(raw_role, str) or raw_role not in _VALID_ROLES:
        raise AntigravityInstallError(
            f"preserved defaultRole {raw_role!r} in {config_path.name} is not one of "
            f"{sorted(_VALID_ROLES)}; run `pact install antigravity --reset` to restore the defaults"
        )

    preserved_state_root = (
        _parse_optional_path_field(
            raw,
            ("stateRoot", "state_root"),
            config_path,
            reject_symlink=True,
            require_absolute=True,
            env=env,
            home=home,
        )
        if validate_state_root
        else None
    )
    preserved_warm_socket = _parse_optional_path_field(
        raw,
        ("warmSocket", "warm_socket"),
        config_path,
        reject_symlink=True,
        require_absolute=True,
        env=env,
        home=home,
    )

    raw_python = raw.get("python")
    if not validate_python:
        preserved_python = (
            raw_python.strip() or None if isinstance(raw_python, str) else None
        )
    elif raw_python is None:
        preserved_python = None
    elif isinstance(raw_python, str):
        reset_hint = "; run `pact install antigravity --reset` to restore the defaults"
        _assert_no_unsafe_path_control(
            raw_python,
            "python",
            hint=reset_hint,
        )
        if _has_lone_surrogate(raw_python):
            raise AntigravityInstallError(
                f"preserved python in {config_path.name} must not contain "
                f"lone UTF-16 surrogate characters{reset_hint}"
            )
        if not raw_python.strip():
            raise AntigravityInstallError(
                f"preserved python in {config_path.name} must be a non-empty Python "
                f"interpreter path or null{reset_hint}"
            )
        if raw_python != raw_python.strip():
            raise AntigravityInstallError(
                f"preserved python in {config_path.name} must not have leading or "
                f"trailing whitespace: {raw_python!r}{reset_hint}"
            )
        preserved_python = normalize_antigravity_python(
            raw_python,
            scope="global",
            label="preserved python",
            hint=reset_hint,
            env=env,
            home=home,
        )
    else:
        raise AntigravityInstallError(
            f"preserved python in {config_path.name} must be a string or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )

    if "warmWorker" in raw:
        raw_warm_worker = raw["warmWorker"]
    elif "warm_worker" in raw:
        raw_warm_worker = raw["warm_worker"]
    else:
        raw_warm_worker = True

    if raw_warm_worker is None:
        preserved_warm_worker = True
    elif isinstance(raw_warm_worker, bool):
        preserved_warm_worker = raw_warm_worker
    else:
        raise AntigravityInstallError(
            f"preserved warmWorker in {config_path.name} must be a boolean or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )

    return (
        raw_mode,
        preserved_enforce,
        preserved_gates,
        raw_role,
        preserved_state_root,
        preserved_warm_socket,
        preserved_python,
        preserved_warm_worker,
    )


def _remove_owned_command_skill(
    cmd_dir: Path,
    notes: list[str],
    *,
    remove_full_ref: bool = True,
) -> bool:
    """Remove installer-owned files in a command skill dir; return True if dir removed."""
    cmd_mode = _lstat_mode(cmd_dir)
    if cmd_mode is None or not stat.S_ISDIR(cmd_mode):
        return False
    skill_md = cmd_dir / "SKILL.md"
    skill_md_mode = _lstat_mode(skill_md)
    if skill_md_mode is not None and stat.S_ISREG(skill_md_mode):
        skill_md.unlink()
    refs_dir = cmd_dir / "references"
    refs_mode = _lstat_mode(refs_dir) if remove_full_ref else None
    if remove_full_ref and refs_mode is not None and stat.S_ISDIR(refs_mode):
        full_md = refs_dir / "full.md"
        full_md_mode = _lstat_mode(full_md)
        if full_md_mode is not None and stat.S_ISREG(full_md_mode):
            full_md.unlink()
        if not any(refs_dir.iterdir()):
            refs_dir.rmdir()
    if not any(cmd_dir.iterdir()):
        cmd_dir.rmdir()
        return True
    notes.append(
        f"{_sanitize_note_text(cmd_dir)} contains extra non-installer files; left directory intact"
    )
    return False


def _remove_owned_wrapped_vendored_skill(
    skill_dir: Path,
    source_roots: Sequence[Path],
    notes: list[str],
) -> bool:
    """Remove installer-owned wrapper files/symlinks in a wrapped vendored skill dir."""
    skill_mode = _lstat_mode(skill_dir)
    if skill_mode is None or not stat.S_ISDIR(skill_mode):
        return False
    skill_md = skill_dir / "SKILL.md"
    skill_md_mode = _lstat_mode(skill_md)
    if skill_md_mode is not None and stat.S_ISREG(skill_md_mode):
        skill_md.unlink()
    refs_dir = skill_dir / "references"
    refs_mode = _lstat_mode(refs_dir)
    if refs_mode is not None and stat.S_ISDIR(refs_mode):
        for ref_entry in sorted(refs_dir.iterdir()):
            if _is_owned_skill_link(ref_entry, source_roots):
                ref_entry.unlink()
        if not any(refs_dir.iterdir()):
            refs_dir.rmdir()
    for entry in sorted(skill_dir.iterdir()):
        if _is_owned_skill_link(entry, source_roots):
            entry.unlink()
    if not any(skill_dir.iterdir()):
        skill_dir.rmdir()
        return True
    notes.append(
        f"{_sanitize_note_text(skill_dir)} contains extra non-installer files; left directory intact"
    )
    return False


def _extract_manifest_str_list(manifest: Mapping[str, Any] | None, key: str) -> list[str]:
    if not isinstance(manifest, Mapping):
        return []
    raw = manifest.get(key)
    if not isinstance(raw, list):
        return []
    items: list[str] = []
    for entry in raw:
        if isinstance(entry, str) and entry.strip():
            items.append(entry.strip())
    return items


def _extract_manifest_file_map(
    manifest: Mapping[str, Any] | None, key: str
) -> dict[str, list[str]]:
    if not isinstance(manifest, Mapping):
        return {}
    raw = manifest.get(key)
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, list[str]] = {}
    for entry_key, entry_val in raw.items():
        if not isinstance(entry_key, str) or not entry_key.strip() or not isinstance(entry_val, list):
            continue
        files = [item.strip() for item in entry_val if isinstance(item, str) and item.strip()]
        result[entry_key.strip()] = files
    return result


def _build_manifest_payload(
    *,
    scope: str,
    resolved_plugin_root: Path | str,
    agents: Sequence[str],
    command_skills: Sequence[str],
    vendored_skills_list: Sequence[str],
    copied_vendored_skills: Sequence[str] = (),
    owned_skill_files: Mapping[str, Sequence[str]] | None = None,
    wrapped_skills: Sequence[str],
    wrapped_vendored_skills: Sequence[str],
    bundled_protocols: Sequence[str] = (),
    bundled_references: Sequence[str] = (),
    bundled_hooks: Sequence[str] = (),
    owned_assets: Sequence[str] = (),
    include_mcp: bool,
    include_skills: bool,
    installed: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "scope": scope,
        "installed": installed,
        "generatedAt": _datetime.datetime.now(_datetime.timezone.utc).isoformat(),
        "counts": {
            "agents": len(agents),
            "commandSkills": len(command_skills),
            "vendoredSkills": len(vendored_skills_list),
        },
        "agentNames": list(agents),
        "commandSkillNames": list(command_skills),
        "vendoredSkillNames": list(vendored_skills_list),
        "copiedVendoredSkills": sorted(set(copied_vendored_skills)),
        "ownedSkillFiles": {
            key: sorted(set(values))
            for key, values in sorted((owned_skill_files or {}).items())
        },
        "wrappedSkillNames": sorted(set(wrapped_skills)),
        "wrappedVendoredSkillNames": list(wrapped_vendored_skills),
        "bundledProtocols": sorted(set(bundled_protocols)),
        "bundledReferences": sorted(set(bundled_references)),
        "bundledHooks": sorted(set(bundled_hooks)),
        "ownedAssets": list(owned_assets),
        "includeMcp": include_mcp,
        "includeSkills": include_skills,
    }
    if scope != "workspace":
        payload["sourcePlugin"] = str(resolved_plugin_root)
    return payload


def _validate_safe_rel_posix_path(entry: Any, label: str) -> str:
    """Validate one manifest-tracked relative POSIX file path (R32-S4)."""
    if (
        not isinstance(entry, str)
        or not entry
        or entry != entry.strip()
        or entry.startswith("/")
        or entry.endswith("/")
        or "\\" in entry
        or "\x00" in entry
        or "//" in entry
    ):
        raise AntigravityInstallError(
            f"manifest {label} contains invalid relative path: {entry!r}"
        )
    for part in entry.split("/"):
        _validate_safe_asset_name(part, label)
    return entry


def _validate_manifest_rel_path_list(
    manifest: Mapping[str, Any] | None, key: str
) -> list[str]:
    """Strictly validate a manifest relative-POSIX-path list when ``key`` is present (R64-C-B1)."""
    if not isinstance(manifest, Mapping) or key not in manifest:
        return []
    raw_items = manifest[key]
    if not isinstance(raw_items, list):
        raise AntigravityInstallError(f"manifest {key} must be a list")
    return [_validate_safe_rel_posix_path(entry, key) for entry in raw_items]


def _validate_uninstall_manifest_entries(
    loaded: Mapping[str, Any],
) -> tuple[
    list[str],
    list[str],
    list[str],
    set[str],
    list[str],
    dict[str, list[str]],
    list[str],
    list[str],
    list[str],
]:
    """Pre-validate all uninstall manifest entry collections before any filesystem mutation (R31-S1 / R32-S4 / R64-C-B1)."""
    validated_assets: list[str] = []
    if "ownedAssets" in loaded:
        raw_assets = loaded["ownedAssets"]
        if not isinstance(raw_assets, list):
            raise AntigravityInstallError("manifest ownedAssets must be a list")
        for entry in raw_assets:
            if not isinstance(entry, str) or not entry or "\\" in entry or "\x00" in entry:
                raise AntigravityInstallError(
                    f"manifest ownedAssets contains invalid asset path: {entry!r}"
                )
            asset_parts = Path(entry).parts
            if len(asset_parts) != 2 or asset_parts[0] != "assets":
                raise AntigravityInstallError(
                    f"manifest ownedAssets contains invalid asset path: {entry!r}"
                )
            validated_assets.append(_validate_safe_entry_name(asset_parts[1], "asset"))
    else:
        # Legacy manifests omitting ownedAssets default to assets/logo.svg; explicit [] preserves it.
        validated_assets = [_validate_safe_entry_name(Path(LOGO_REL_PATH).parts[1], "asset")]

    validated_agents: list[str] = []
    if "agentNames" in loaded:
        raw_agents = loaded["agentNames"]
        # R16-S4: non-list agentNames fails safe by preserving user-owned agents/*.md;
        # list entries are strictly validated before any file is unlinked (R31-S1).
        if isinstance(raw_agents, list):
            for entry in raw_agents:
                validated_agents.append(_validate_safe_entry_name(entry, "agent"))

    def _validate_name_list(key: str, label: str) -> list[str]:
        if key not in loaded:
            return []
        raw_items = loaded[key]
        if not isinstance(raw_items, list):
            raise AntigravityInstallError(f"manifest {key} must be a list")
        return [_validate_safe_entry_name(entry, label) for entry in raw_items]

    validated_copied = _validate_name_list("copiedVendoredSkills", "vendored skill")
    validated_wrapped = set(_validate_name_list("wrappedVendoredSkillNames", "vendored skill"))
    validated_commands = _validate_name_list("commandSkillNames", "command skill")

    validated_owned_skill_files: dict[str, list[str]] = {}
    if "ownedSkillFiles" in loaded:
        raw_skill_files = loaded["ownedSkillFiles"]
        if not isinstance(raw_skill_files, Mapping):
            raise AntigravityInstallError("manifest ownedSkillFiles must be an object")
        for skill_key, rel_list in raw_skill_files.items():
            safe_skill = _validate_safe_entry_name(skill_key, "owned skill")
            if not isinstance(rel_list, list):
                raise AntigravityInstallError(
                    f"manifest ownedSkillFiles[{safe_skill!r}] must be a list"
                )
            validated_owned_skill_files[safe_skill] = [
                _validate_safe_rel_posix_path(rel, f"ownedSkillFiles[{safe_skill!r}]")
                for rel in rel_list
            ]

    validated_protocols = _validate_manifest_rel_path_list(loaded, "bundledProtocols")
    validated_references = _validate_manifest_rel_path_list(loaded, "bundledReferences")
    validated_hooks = _validate_manifest_rel_path_list(loaded, "bundledHooks")
    return (
        validated_assets,
        validated_agents,
        validated_copied,
        validated_wrapped,
        validated_commands,
        validated_owned_skill_files,
        validated_protocols,
        validated_references,
        validated_hooks,
    )
