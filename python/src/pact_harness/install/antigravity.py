"""Install and uninstall PACT as a native Antigravity plugin.

Location: python/src/pact_harness/install/antigravity.py
Summary: Orchestration facade that installs, updates, preflights, and uninstalls
         PACT as a native Antigravity plugin under global
         (``~/.gemini/config/plugins/pact/``) or workspace
         (``<target>/.agents/plugins/pact/``) plugin roots, delegating safe
         filesystem/manifest helpers to ``_antigravity_fs.py``, rendering and
         link retargeting to ``_antigravity_render.py``, and the pure-stdlib
         fail-closed hook shim to standalone ``_antigravity_hook_shim.py``.
Used by: pact_harness.cli (_cmd_install_antigravity, _cmd_uninstall_antigravity),
         pact_harness.install, and pact_harness.state_contract.

Runtime plugin discovery in Antigravity loads ``hooks.json`` strictly from the
plugin root (never ``hooks/hooks.json``), uses flat handler lists for
``SessionStart``, ``PreInvocation``, ``PostInvocation``, and ``Stop``, and
grouped matcher objects for ``PreToolUse`` and ``PostToolUse``.

Note: ``ANTIGRAVITY_CONFIG_DIR`` is a PACT installer destination override only;
``agy`` itself does not natively read ``ANTIGRAVITY_CONFIG_DIR`` and loads
global plugins from ``~/.gemini/config/plugins/`` unless registered in
``~/.gemini/config/plugins.json``.
"""

from __future__ import annotations

import json
import os
import posixpath
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence

from ..adapters.antigravity_bridge import (
    DEFAULT_ENFORCE_GATES,
    DEFAULT_MODE,
    DEFAULT_ROLE,
    INCOMPATIBLE_ENFORCE_GATES,
    MATRIX_GATE_IDS,
    UnsafeStatePathError,
    validate_warm_socket,
    assert_no_control_chars_in_path as assert_no_control_chars_in_path,
    optional_path as optional_path,
)
from ..errors import VendorError
from ..paths import find_harness_root, resolve_state_root
from ..playbook.compile import (
    PlaybookError,
    antigravity_platform_notes,
    compile_playbook,
    split_frontmatter,
)
from ..playbook.model import Command, Persona
from ..vendor import load_pin
from ._antigravity_fs import (
    MANIFEST_NAME as MANIFEST_NAME,
    PLUGIN_NAME as PLUGIN_NAME,
    CONFIG_NAME as CONFIG_NAME,
    LOGO_REL_PATH as LOGO_REL_PATH,
    MAX_MANIFEST_BYTES as MAX_MANIFEST_BYTES,
    MAX_CONFIG_BYTES as MAX_CONFIG_BYTES,
    SCHEMA_VERSION as SCHEMA_VERSION,
    _VALID_SCOPES as _VALID_SCOPES,
    _VALID_ROLES as _VALID_ROLES,
    _MODES as _MODES,
    _SAFE_ENTRY_NAME_RE as _SAFE_ENTRY_NAME_RE,
    _UNSAFE_PATH_CONTROL_RE as _UNSAFE_PATH_CONTROL_RE,
    _IGNORED_VENDORED_METADATA_FILES as _IGNORED_VENDORED_METADATA_FILES,
    _IGNORED_VENDORED_SUFFIXES as _IGNORED_VENDORED_SUFFIXES,
    _WORKSPACE_DEFAULT_PYTHON as _WORKSPACE_DEFAULT_PYTHON,
    AntigravityInstallError as AntigravityInstallError,
    _safe_home as _safe_home,
    _safe_expanduser as _safe_expanduser,
    resolve_antigravity_home as resolve_antigravity_home,
    _resolve_base_and_destination as _resolve_base_and_destination,
    resolve_plugin_target as resolve_plugin_target,
    _normalize_enforce_gates as _normalize_enforce_gates,
    _validate_safe_entry_name as _validate_safe_entry_name,
    _validate_safe_asset_name as _validate_safe_asset_name,
    _resolve_contained_asset as _resolve_contained_asset,
    _lstat_mode as _lstat_mode,
    _lstat_or_none as _lstat_or_none,
    _assert_dir_searchable as _assert_dir_searchable,
    _is_real_dir_strict as _is_real_dir_strict,
    _is_real_file_strict as _is_real_file_strict,
    _stat_is_dir_strict as _stat_is_dir_strict,
    _iterdir_strict as _iterdir_strict,
    _is_owned_skill_link as _is_owned_skill_link,
    _is_owned_wrapped_vendored_dir as _is_owned_wrapped_vendored_dir,
    _assert_not_symlink as _assert_not_symlink,
    _assert_no_dot_segments as _assert_no_dot_segments,
    _assert_no_parent_traversal as _assert_no_parent_traversal,
    _assert_non_symlink_config_path as _assert_non_symlink_config_path,
    _has_unsafe_path_control as _has_unsafe_path_control,
    _assert_no_unsafe_path_control as _assert_no_unsafe_path_control,
    _sanitize_note_text as _sanitize_note_text,
    _normalize_config_path as _normalize_config_path,
    ANTIGRAVITY_PYTHON_BASENAME_RE as ANTIGRAVITY_PYTHON_BASENAME_RE,
    normalize_antigravity_python as normalize_antigravity_python,
    _assert_state_root_dir_or_missing as _assert_state_root_dir_or_missing,
    _assert_contained_destination as _assert_contained_destination,
    _ensure_contained_dirs as _ensure_contained_dirs,
    _assert_absent_or_real_dir as _assert_absent_or_real_dir,
    _assert_absent_or_non_dir_file as _assert_absent_or_non_dir_file,
    _preflight_destination_entries as _preflight_destination_entries,
    _is_python_rel_path as _is_python_rel_path,
    _audit_source_tree_against_destination as _audit_source_tree_against_destination,
    _validated_source_vendored_skills as _validated_source_vendored_skills,
    _validate_source_plugin_tree as _validate_source_plugin_tree,
    _build_command_stem_map as _build_command_stem_map,
    _vendored_skill_full_ref_name as _vendored_skill_full_ref_name,
    _resolve_owned_previous_wrapped_commands as _resolve_owned_previous_wrapped_commands,
    _audit_wrapped_skill_target as _audit_wrapped_skill_target,
    _ensure_real_dir as _ensure_real_dir,
    _write_bytes_nofollow as _write_bytes_nofollow,
    _write_text_nofollow as _write_text_nofollow,
    _is_ignored_vendored_entry as _is_ignored_vendored_entry,
    _read_regular_file_bytes as _read_regular_file_bytes,
    _copy_skill_tree as _copy_skill_tree,
    _prune_empty_subdirs as _prune_empty_subdirs,
    _unlink_bytecode_for_py as _unlink_bytecode_for_py,
    _unlink_tracked_rel_file as _unlink_tracked_rel_file,
    _prune_stale_tracked_files as _prune_stale_tracked_files,
    _remove_owned_copied_tree as _remove_owned_copied_tree,
    _has_symlink_ancestor_within as _has_symlink_ancestor_within,
    _safe_resolve_within as _safe_resolve_within,
    _file_mode_or_default as _file_mode_or_default,
    _read_regular_json_nofollow as _read_regular_json_nofollow,
    _read_and_validate_manifest as _read_and_validate_manifest,
    _read_existing_config as _read_existing_config,
    _parse_optional_path_field as _parse_optional_path_field,
    _parse_preserved_config as _parse_preserved_config,
    _remove_owned_command_skill as _remove_owned_command_skill,
    _remove_owned_wrapped_vendored_skill as _remove_owned_wrapped_vendored_skill,
    _extract_manifest_str_list as _extract_manifest_str_list,
    _extract_manifest_file_map as _extract_manifest_file_map,
    _build_manifest_payload as _build_manifest_payload,
    _validate_safe_rel_posix_path as _validate_safe_rel_posix_path,
    _validate_manifest_rel_path_list as _validate_manifest_rel_path_list,
    _validate_uninstall_manifest_entries as _validate_uninstall_manifest_entries,
)
from ._antigravity_render import (
    MAX_RULE_BYTES as MAX_RULE_BYTES,
    MAX_SKILL_BODY_BYTES as MAX_SKILL_BODY_BYTES,
    _ORCHESTRATOR_TOOLS as _ORCHESTRATOR_TOOLS,
    _READ_ONLY_REVIEWER_ROLES as _READ_ONLY_REVIEWER_ROLES,
    _READ_ONLY_REVIEWER_TOOLS as _READ_ONLY_REVIEWER_TOOLS,
    _READ_ONLY_REVIEWER_TOOL_ALLOWLIST as _READ_ONLY_REVIEWER_TOOL_ALLOWLIST,
    _SPECIALIST_TOOLS as _SPECIALIST_TOOLS,
    _CANONICAL_TO_ANTIGRAVITY_TOOLS as _CANONICAL_TO_ANTIGRAVITY_TOOLS,
    _CLAUDE_ORCHESTRATOR_INVOKE as _CLAUDE_ORCHESTRATOR_INVOKE,
    _ANTIGRAVITY_ORCHESTRATOR_INVOKE as _ANTIGRAVITY_ORCHESTRATOR_INVOKE,
    _default_orchestrator_notes as _default_orchestrator_notes,
    _DEFAULT_ORCHESTRATOR_NOTES as _DEFAULT_ORCHESTRATOR_NOTES,
    _DEFAULT_ORCHESTRATOR_NOTES_NO_MCP as _DEFAULT_ORCHESTRATOR_NOTES_NO_MCP,
    _PACT_LOGO_SVG as _PACT_LOGO_SVG,
    _WRAPPED_EXCERPT_MAX_BYTES as _WRAPPED_EXCERPT_MAX_BYTES,
    _WRAPPED_MAX_HEADINGS as _WRAPPED_MAX_HEADINGS,
    _yaml_field as _yaml_field,
    _SUGGESTED_COMMAND_PROMPTS as _SUGGESTED_COMMAND_PROMPTS,
    _render_plugin_json as _render_plugin_json,
    _render_hooks_json as _render_hooks_json,
    _render_hook_shim as _render_hook_shim,
    _render_mcp_config as _render_mcp_config,
    _compute_coverage_counts as _compute_coverage_counts,
    _render_rules_md as _render_rules_md,
    _tools_for_persona as _tools_for_persona,
    _render_agent_md as _render_agent_md,
    _extract_skill_outline as _extract_skill_outline,
    _render_wrapped_skill_md as _render_wrapped_skill_md,
    _render_command_skill_md as _render_command_skill_md,
    _strip_inline_portable_plugin_root_note as _strip_inline_portable_plugin_root_note,
    _transform_vendored_skill_md as _transform_vendored_skill_md,
    _MD_LINK_RE as _MD_LINK_RE,
    _FENCE_OPEN_RE as _FENCE_OPEN_RE,
    _FENCE_CLOSE_PREFIX_RE as _FENCE_CLOSE_PREFIX_RE,
    _WRAPPED_CMD_LINK_RE as _WRAPPED_CMD_LINK_RE,
    _fence_open_token as _fence_open_token,
    _is_fence_close as _is_fence_close,
    _inline_code_ranges as _inline_code_ranges,
    _rewrite_markdown_links as _rewrite_markdown_links,
    _shift_wrapped_skill_links as _shift_wrapped_skill_links,
    _rewrite_command_sibling_links as _rewrite_command_sibling_links,
    _rewrite_bundled_doc_links as _rewrite_bundled_doc_links,
    _ATX_HEADING_RE as _ATX_HEADING_RE,
    _GFM_CODE_TOKEN_RE as _GFM_CODE_TOKEN_RE,
    _GFM_SLUG_STRIP_RE as _GFM_SLUG_STRIP_RE,
    _is_ascii_word_char as _is_ascii_word_char,
    _stash_gfm_code_spans as _stash_gfm_code_spans,
    _unwrap_gfm_links as _unwrap_gfm_links,
    _unwrap_gfm_delimiter as _unwrap_gfm_delimiter,
    _strip_markdown_inline_for_slug as _strip_markdown_inline_for_slug,
    _gfm_heading_slug as _gfm_heading_slug,
    _extract_gfm_heading_anchors as _extract_gfm_heading_anchors,
    _rewrite_markdown_links_with_fragments as _rewrite_markdown_links_with_fragments,
    _retarget_split_skill_anchors as _retarget_split_skill_anchors,
    _relativize_plugin_refs as _relativize_plugin_refs,
    _CLAUDE_SKILL_REF_RE as _CLAUDE_SKILL_REF_RE,
    _VENDORED_CMD_STEM_RE as _VENDORED_CMD_STEM_RE,
    _rewrite_skill_dir_refs as _rewrite_skill_dir_refs,
    _rewrite_vendored_skill_command_links as _rewrite_vendored_skill_command_links,
    _install_wrapped_vendored_skill as _install_wrapped_vendored_skill,
)


__all__ = [
    "MANIFEST_NAME",
    "PLUGIN_NAME",
    "CONFIG_NAME",
    "LOGO_REL_PATH",
    "MAX_MANIFEST_BYTES",
    "MAX_CONFIG_BYTES",
    "SCHEMA_VERSION",
    "_VALID_SCOPES",
    "_VALID_ROLES",
    "_MODES",
    "MODES",
    "VALID_ROLES",
    "optional_path",
    "normalize_config_path",
    "normalize_enforce_gates",
    "validate_known_enforce_gates",
    "assert_non_symlink_config_path",
    "assert_no_control_chars_in_path",
    "assert_no_dot_segments",
    "_SAFE_ENTRY_NAME_RE",
    "_UNSAFE_PATH_CONTROL_RE",
    "_IGNORED_VENDORED_METADATA_FILES",
    "_IGNORED_VENDORED_SUFFIXES",
    "_WORKSPACE_DEFAULT_PYTHON",
    "AntigravityInstallError",
    "_safe_home",
    "_safe_expanduser",
    "resolve_antigravity_home",
    "_resolve_base_and_destination",
    "resolve_plugin_target",
    "_known_gate_ids",
    "_normalize_enforce_gates",
    "_validate_known_enforce_gates",
    "_validate_safe_entry_name",
    "_validate_safe_asset_name",
    "_resolve_contained_asset",
    "_is_owned_skill_link",
    "_is_owned_wrapped_vendored_dir",
    "_assert_not_symlink",
    "_assert_no_dot_segments",
    "_assert_no_parent_traversal",
    "_assert_non_symlink_config_path",
    "_has_unsafe_path_control",
    "_assert_no_unsafe_path_control",
    "_normalize_config_path",
    "ANTIGRAVITY_PYTHON_BASENAME_RE",
    "normalize_antigravity_python",
    "_assert_state_root_dir_or_missing",
    "_assert_contained_destination",
    "_ensure_contained_dirs",
    "_assert_absent_or_real_dir",
    "_assert_absent_or_non_dir_file",
    "_preflight_destination_entries",
    "_is_python_rel_path",
    "_audit_source_tree_against_destination",
    "_validated_source_vendored_skills",
    "_validate_source_plugin_tree",
    "_build_command_stem_map",
    "_vendored_skill_full_ref_name",
    "_resolve_owned_previous_wrapped_commands",
    "_audit_wrapped_skill_target",
    "_ensure_real_dir",
    "_write_bytes_nofollow",
    "_write_text_nofollow",
    "_is_ignored_vendored_entry",
    "_read_regular_file_bytes",
    "_copy_skill_tree",
    "_prune_empty_subdirs",
    "_unlink_bytecode_for_py",
    "_unlink_tracked_rel_file",
    "_prune_stale_tracked_files",
    "_remove_owned_copied_tree",
    "_has_symlink_ancestor_within",
    "_safe_resolve_within",
    "_file_mode_or_default",
    "_read_regular_json_nofollow",
    "_read_and_validate_manifest",
    "_read_existing_config",
    "_parse_optional_path_field",
    "_parse_preserved_config",
    "_remove_owned_command_skill",
    "_remove_owned_wrapped_vendored_skill",
    "_extract_manifest_str_list",
    "_extract_manifest_file_map",
    "_build_manifest_payload",
    "_validate_safe_rel_posix_path",
    "_validate_manifest_rel_path_list",
    "_validate_uninstall_manifest_entries",
    "MAX_RULE_BYTES",
    "MAX_SKILL_BODY_BYTES",
    "_ORCHESTRATOR_TOOLS",
    "_READ_ONLY_REVIEWER_ROLES",
    "_READ_ONLY_REVIEWER_TOOLS",
    "_READ_ONLY_REVIEWER_TOOL_ALLOWLIST",
    "_SPECIALIST_TOOLS",
    "_CANONICAL_TO_ANTIGRAVITY_TOOLS",
    "_CLAUDE_ORCHESTRATOR_INVOKE",
    "_ANTIGRAVITY_ORCHESTRATOR_INVOKE",
    "_default_orchestrator_notes",
    "_DEFAULT_ORCHESTRATOR_NOTES",
    "_DEFAULT_ORCHESTRATOR_NOTES_NO_MCP",
    "_PACT_LOGO_SVG",
    "_WRAPPED_EXCERPT_MAX_BYTES",
    "_WRAPPED_MAX_HEADINGS",
    "_yaml_field",
    "_SUGGESTED_COMMAND_PROMPTS",
    "_render_plugin_json",
    "_render_hooks_json",
    "_render_hook_shim",
    "_render_mcp_config",
    "_compute_coverage_counts",
    "_render_rules_md",
    "_tools_for_persona",
    "_render_agent_md",
    "_extract_skill_outline",
    "_render_wrapped_skill_md",
    "_render_command_skill_md",
    "_transform_vendored_skill_md",
    "_MD_LINK_RE",
    "_FENCE_OPEN_RE",
    "_FENCE_CLOSE_PREFIX_RE",
    "_WRAPPED_CMD_LINK_RE",
    "_fence_open_token",
    "_is_fence_close",
    "_inline_code_ranges",
    "_rewrite_markdown_links",
    "_shift_wrapped_skill_links",
    "_rewrite_command_sibling_links",
    "_rewrite_bundled_doc_links",
    "_ATX_HEADING_RE",
    "_GFM_CODE_TOKEN_RE",
    "_GFM_SLUG_STRIP_RE",
    "_is_ascii_word_char",
    "_stash_gfm_code_spans",
    "_unwrap_gfm_links",
    "_unwrap_gfm_delimiter",
    "_strip_markdown_inline_for_slug",
    "_gfm_heading_slug",
    "_extract_gfm_heading_anchors",
    "_rewrite_markdown_links_with_fragments",
    "_retarget_split_skill_anchors",
    "_relativize_plugin_refs",
    "_CLAUDE_SKILL_REF_RE",
    "_VENDORED_CMD_STEM_RE",
    "_rewrite_skill_dir_refs",
    "_rewrite_vendored_skill_command_links",
    "_install_wrapped_vendored_skill",
    "AntigravityInstallResult",
    "AntigravityUninstallResult",
    "_detect_checkout_src",
    "_predict_wrapped_skills",
    "_preflight_nested_owned_entries",
    "preflight_install_destination",
    "install_antigravity",
    "uninstall_antigravity",
]


@dataclass(frozen=True, slots=True)
class AntigravityInstallResult:
    """What the Antigravity plugin installer created or updated."""

    scope: str
    plugin_dir: Path
    config_path: Path
    hooks_path: Path
    mcp_config_path: Path | None
    rules_path: Path
    mode: str
    enforce_gates: tuple[str, ...]
    default_role: str
    gates: Mapping[str, str] = field(default_factory=dict)
    state_root: Path | None = None
    warm_socket: Path | None = None
    agents: tuple[str, ...] = ()
    command_skills: tuple[str, ...] = ()
    vendored_skills: tuple[str, ...] = ()
    skipped_skills: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """A JSON-shaped view for the CLI."""
        return {
            "scope": self.scope,
            "plugin_dir": str(self.plugin_dir),
            "config_path": str(self.config_path),
            "hooks_path": str(self.hooks_path),
            "mcp_config_path": (
                str(self.mcp_config_path) if self.mcp_config_path is not None else None
            ),
            "rules_path": str(self.rules_path),
            "mode": self.mode,
            "enforce_gates": list(self.enforce_gates),
            "gates": dict(sorted(self.gates.items())),
            "default_role": self.default_role,
            "state_root": str(self.state_root) if self.state_root is not None else None,
            "warm_socket": str(self.warm_socket) if self.warm_socket is not None else None,
            "agents": list(self.agents),
            "command_skills": list(self.command_skills),
            "vendored_skills": list(self.vendored_skills),
            "skipped_skills": list(self.skipped_skills),
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class AntigravityUninstallResult:
    """What the Antigravity plugin uninstaller removed."""

    scope: str
    plugin_dir: Path
    removed: bool
    manifest: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """A JSON-shaped view for the CLI."""
        return {
            "scope": self.scope,
            "plugin_dir": str(self.plugin_dir),
            "removed": self.removed,
            "manifest": dict(self.manifest),
            "notes": list(self.notes),
        }


def _known_gate_ids() -> frozenset[str]:
    """Return known vendored PACT gate IDs from the Antigravity gate matrix or bridge fallback."""
    from ..conformance.gates import GateMatrixError, harness_matrix_path, load_matrix

    harness_root = find_harness_root()
    if harness_root is None:
        return frozenset(MATRIX_GATE_IDS)
    try:
        matrix = load_matrix(harness_matrix_path(harness_root, "antigravity"))
    except GateMatrixError as exc:
        raise AntigravityInstallError(f"gate matrix unreadable: {exc}") from exc
    return frozenset(row.gate for row in matrix.gates())


def _validate_known_enforce_gates(
    gates: Sequence[str],
    *,
    known_gate_ids: frozenset[str] | None = None,
    hint: str = "",
) -> None:
    """Validate normalized gate IDs against the vendored gate matrix SSOT."""
    resolved_known = _known_gate_ids() if known_gate_ids is None else known_gate_ids
    unknown = [gate for gate in gates if gate not in resolved_known]
    if unknown:
        raise AntigravityInstallError(
            f'unknown gate "{unknown[0]}"; '
            f'known: {", ".join(sorted(resolved_known))}{hint}'
        )


#: Public non-underscored aliases for cross-package callers (ARC-S2); keep
#: `_`-prefixed names exported above for backward compatibility.
MODES = _MODES
VALID_ROLES = _VALID_ROLES
normalize_config_path = _normalize_config_path
normalize_enforce_gates = _normalize_enforce_gates
validate_known_enforce_gates = _validate_known_enforce_gates
assert_non_symlink_config_path = _assert_non_symlink_config_path
assert_no_dot_segments = _assert_no_dot_segments


def _detect_checkout_src() -> Path | None:
    """Detect the checkout's ``python/src`` directory so shims work outside a venv."""
    def _is_init_file(root: Path) -> bool:
        try:
            return stat.S_ISREG(os.stat(root / "pact_harness" / "__init__.py").st_mode)
        except (OSError, ValueError):
            return False

    harness_root = find_harness_root()
    if harness_root is not None:
        try:
            candidate = (harness_root / "python" / "src").resolve()
        except (OSError, RuntimeError):
            candidate = None
        if candidate is not None and _is_init_file(candidate):
            return candidate
    try:
        package_src = Path(__file__).resolve().parents[2]
    except (OSError, RuntimeError, IndexError):
        return None
    if package_src.name == "src" and _is_init_file(package_src):
        return package_src
    return None


def _source_dir_has_files(
    source_dir: Path,
    *,
    containment_root: Path,
    file_filter: Callable[[str], bool] | None = None,
    reject_source_symlinks: bool = False,
) -> bool:
    """Return True when ``source_dir`` has at least one copyable regular file matching ``file_filter``."""
    src_st = _lstat_or_none(source_dir, "source directory")
    if src_st is None:
        return False
    if stat.S_ISLNK(src_st.st_mode):
        if reject_source_symlinks:
            return False
    elif not stat.S_ISDIR(src_st.st_mode):
        return False
    resolved_src = _resolve_contained_asset(source_dir, containment_root)
    if not _stat_is_dir_strict(resolved_src, "source directory"):
        return False
    try:
        root_st = os.stat(resolved_src)
    except (OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot stat source directory {source_dir}: {exc}"
        ) from exc
    visited: set[tuple[int, int]] = {(root_st.st_dev, root_st.st_ino)}

    def _scan(cur_dir: Path, rel_prefix: str) -> bool:
        for child in _iterdir_strict(cur_dir, "source directory"):
            if _is_ignored_vendored_entry(child.name):
                continue
            child_rel = f"{rel_prefix}/{child.name}" if rel_prefix else child.name
            try:
                child_lstat = os.lstat(child)
            except (OSError, ValueError) as exc:
                raise AntigravityInstallError(
                    f"cannot inspect vendored entry {child}: {exc}"
                ) from exc
            if stat.S_ISLNK(child_lstat.st_mode):
                if reject_source_symlinks:
                    continue
                target = _resolve_contained_asset(child, containment_root)
                try:
                    target_st = os.stat(target)
                except (OSError, ValueError) as exc:
                    raise AntigravityInstallError(
                        f"cannot stat resolved symlink {child} -> {target}: {exc}"
                    ) from exc
            else:
                target = child
                target_st = child_lstat
            if stat.S_ISDIR(target_st.st_mode):
                dir_key = (target_st.st_dev, target_st.st_ino)
                if dir_key in visited:
                    continue
                visited.add(dir_key)
                if _scan(target, child_rel):
                    return True
            elif stat.S_ISREG(target_st.st_mode):
                if file_filter is None or file_filter(child_rel):
                    return True
        return False

    return _scan(resolved_src, "")


def _predict_wrapped_skills(
    destination: Path,
    *,
    resolved_plugin_root: Path,
    playbook: Any | None,
    skill_entries: Sequence[tuple[str, Path]],
    previous_command_set: set[str],
    previous_copied_vendored: set[str],
    previous_wrapped_vendored: set[str],
    previous_source_roots: Sequence[Path],
    scope: str,
    command_stem_map: Mapping[str, str],
    always_predict: bool = False,
    split_targets_out: dict[str, tuple[str, set[str], set[str]]] | None = None,
) -> dict[str, tuple[str, bool]]:
    """Pure read-only in-memory prediction of every owned skill that will wrap in Step 8 or Step 8c.

    Returns ``{skill_name: (full_ref_name, is_command)}`` without writing a
    single byte to disk, faithfully mirroring Step 8 transformations and
    Step 8c fixed-point ``#anchor`` retargeting (R78-Cold-S1).
    """
    skills_dir = destination / "skills"
    if not _is_real_dir_strict(skills_dir, "skills directory") and not always_predict:
        return {}
    portable_ws = scope == "workspace"

    owned_vendored_to_install: list[tuple[str, Path]] = []
    has_existing_real_owned_dir = False
    for skill_name, resolved_skill_dir in skill_entries:
        dest_entry = skills_dir / skill_name
        dest_st = _lstat_or_none(dest_entry, "vendored skill")
        if dest_st is not None:
            if stat.S_ISLNK(dest_st.st_mode):
                if not _is_owned_skill_link(dest_entry, previous_source_roots):
                    continue
            else:
                if not stat.S_ISDIR(dest_st.st_mode):
                    continue
                is_owned_dest = (
                    skill_name in previous_copied_vendored
                    or _is_owned_wrapped_vendored_dir(
                        dest_entry,
                        skill_name,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    )
                )
                if not is_owned_dest:
                    continue
                has_existing_real_owned_dir = True
        owned_vendored_to_install.append((skill_name, resolved_skill_dir))

    owned_commands_to_install: list[tuple[str, Any]] = []
    if playbook is not None:
        for command in playbook.commands:
            cmd_name = _validate_safe_entry_name(command.name, "command skill")
            cmd_dir = skills_dir / cmd_name
            is_owned_cmd = cmd_name in previous_command_set
            cmd_st = _lstat_or_none(cmd_dir, "command skill directory")
            if not is_owned_cmd and cmd_st is not None:
                continue
            if cmd_st is not None and stat.S_ISDIR(cmd_st.st_mode):
                has_existing_real_owned_dir = True
            owned_commands_to_install.append((cmd_name, command))

    if not has_existing_real_owned_dir and not always_predict:
        return {}

    split_targets: dict[str, tuple[str, set[str], set[str]]] = {}
    predicted_wraps: dict[str, tuple[str, bool]] = {}
    unwrapped_skills: dict[str, tuple[str, str, bool]] = {}

    for skill_name, resolved_skill_dir in owned_vendored_to_install:
        full_ref_name = _vendored_skill_full_ref_name(resolved_skill_dir)
        full_ref_rel = f"references/{full_ref_name}"
        skill_md_path = _resolve_contained_asset(
            resolved_skill_dir / "SKILL.md", resolved_skill_dir
        )
        skill_md_bytes, _ = _read_regular_file_bytes(
            skill_md_path, allow_verified_symlink=False
        )
        try:
            skill_md_text = skill_md_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AntigravityInstallError(
                f"vendored skill file {skill_md_path} is not valid UTF-8: {exc}"
            ) from exc
        rewritten = _transform_vendored_skill_md(
            skill_md_text,
            skill_name=skill_name,
            destination=destination,
            scope=scope,
            resolved_plugin_root=resolved_plugin_root,
            command_stem_map=command_stem_map,
            rel_depth=0,
        )
        if len(rewritten.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
            front, body = split_frontmatter(rewritten)
            shifted_full = _shift_wrapped_skill_links(
                rewritten,
                command_stem_map=command_stem_map,
            )
            raw_declared = front.get("name")
            cand_name = raw_declared.strip() if isinstance(raw_declared, str) else ""
            declared_name = (
                cand_name
                if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
                else skill_name
            )
            declared_desc = (
                str(front.get("description") or "").strip() or f"PACT {skill_name} skill"
            )
            wrapper_md = _render_wrapped_skill_md(
                name=declared_name,
                description=declared_desc,
                full_body=body,
                full_ref_rel=full_ref_rel,
                portable_plugin_root_note=(
                    portable_ws and "${PACT_PLUGIN_ROOT}" in shifted_full
                ),
                full_ref_bytes=len(shifted_full.encode("utf-8")),
            )
            predicted_wraps[skill_name] = (full_ref_name, False)
            split_targets[skill_name] = (
                full_ref_rel,
                _extract_gfm_heading_anchors(wrapper_md),
                _extract_gfm_heading_anchors(shifted_full),
            )
        else:
            # R79-Cold-N2: Step 8c reads installed SKILL.md via Path.read_text(encoding="utf-8")
            # (universal newlines translating CRLF/CR -> LF) before checking MAX_SKILL_BODY_BYTES.
            unwrapped_skills[skill_name] = (
                rewritten.replace("\r\n", "\n").replace("\r", "\n"),
                full_ref_name,
                False,
            )

    for cmd_name, command in owned_commands_to_install:
        skill_relativized_body = _relativize_plugin_refs(
            command.body,
            resolved_plugin_root,
            portable_workspace=portable_ws,
            installed_plugin_dir=destination,
            link_depth=2,
            command_stem_map=command_stem_map,
        )
        skill_depth_body = _rewrite_command_sibling_links(
            skill_relativized_body,
            command_stem_map=command_stem_map,
            parent_prefix="../",
        )
        relativized_cmd = Command(
            name=command.name,
            description=command.description,
            argument_hint=command.argument_hint,
            body=skill_depth_body,
            source=command.source,
        )
        rendered_skill_md, full_ref_body = _render_command_skill_md(
            relativized_cmd,
            portable_plugin_root_note=(portable_ws and "${PACT_PLUGIN_ROOT}" in skill_depth_body),
        )
        if full_ref_body is not None:
            full_ref_relativized = _relativize_plugin_refs(
                command.body,
                resolved_plugin_root,
                portable_workspace=portable_ws,
                installed_plugin_dir=destination,
                link_depth=3,
                command_stem_map=command_stem_map,
            )
            full_ref_disk_body = _rewrite_command_sibling_links(
                full_ref_relativized.lstrip("\n"),
                command_stem_map=command_stem_map,
                parent_prefix="../../",
            )
            if full_ref_disk_body and not full_ref_disk_body.endswith("\n"):
                full_ref_disk_body += "\n"
            wrapper_md = _render_wrapped_skill_md(
                name=cmd_name,
                description=command.description.strip() or f"PACT {cmd_name} command",
                full_body=full_ref_body,
                full_ref_rel="references/full.md",
                portable_plugin_root_note=(
                    portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_disk_body
                ),
                full_ref_bytes=len(full_ref_disk_body.encode("utf-8")),
            )
            predicted_wraps[cmd_name] = ("full.md", True)
            split_targets[cmd_name] = (
                "references/full.md",
                _extract_gfm_heading_anchors(wrapper_md),
                _extract_gfm_heading_anchors(full_ref_disk_body),
            )
        else:
            unwrapped_skills[cmd_name] = (
                rendered_skill_md.replace("\r\n", "\n").replace("\r", "\n"),
                "full.md",
                True,
            )

    if split_targets and unwrapped_skills:
        max_passes = len(unwrapped_skills) + 2
        for _ in range(max_passes):
            newly_wrapped = False
            for skill_name in list(unwrapped_skills):
                current_text, full_ref_name, is_cmd = unwrapped_skills[skill_name]
                virtual_parent = f"skills/{skill_name}"

                def _virtual_transform_pair(
                    path_part: str,
                    fragment: str,
                    _parent: str = virtual_parent,
                ) -> str:
                    if not path_part or path_part.startswith("/"):
                        return path_part
                    norm = posixpath.normpath(posixpath.join(_parent, path_part))
                    parts = norm.split("/")
                    if len(parts) != 3 or parts[0] != "skills" or parts[2] != "SKILL.md":
                        return path_part
                    target_skill = parts[1]
                    entry = split_targets.get(target_skill)
                    if entry is None:
                        return path_part
                    target_full_rel, stub_anchors, full_anchors = entry
                    frag_key = fragment.lower()
                    if frag_key in stub_anchors or frag_key not in full_anchors:
                        return path_part
                    return posixpath.relpath(
                        f"skills/{target_skill}/{target_full_rel}",
                        start=_parent,
                    )

                updated = _rewrite_markdown_links_with_fragments(
                    current_text, _virtual_transform_pair
                )
                if updated == current_text:
                    continue
                if len(updated.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
                    full_ref_rel = f"references/{full_ref_name}"
                    front, body = split_frontmatter(updated)
                    if is_cmd:
                        body = _strip_inline_portable_plugin_root_note(body)
                        full_ref_text = _shift_wrapped_skill_links(
                            body.lstrip("\n"),
                            command_stem_map=command_stem_map,
                            include_inline_code=True,
                        )
                        if full_ref_text and not full_ref_text.endswith("\n"):
                            full_ref_text += "\n"
                    else:
                        full_ref_text = _shift_wrapped_skill_links(
                            updated,
                            command_stem_map=command_stem_map,
                        )
                    raw_name = front.get("name")
                    cand_name = raw_name.strip() if isinstance(raw_name, str) else ""
                    declared_name = (
                        cand_name
                        if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
                        else skill_name
                    )
                    declared_desc = (
                        str(front.get("description") or "").strip()
                        or f"PACT {skill_name} skill"
                    )
                    wrapper_md = _render_wrapped_skill_md(
                        name=declared_name,
                        description=declared_desc,
                        full_body=body,
                        full_ref_rel=full_ref_rel,
                        portable_plugin_root_note=(
                            portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_text
                        ),
                        full_ref_bytes=len(full_ref_text.encode("utf-8")),
                    )
                    predicted_wraps[skill_name] = (full_ref_name, is_cmd)
                    split_targets[skill_name] = (
                        full_ref_rel,
                        _extract_gfm_heading_anchors(wrapper_md),
                        _extract_gfm_heading_anchors(full_ref_text),
                    )
                    del unwrapped_skills[skill_name]
                    newly_wrapped = True
                else:
                    unwrapped_skills[skill_name] = (updated, full_ref_name, is_cmd)
            if not newly_wrapped:
                break

    if split_targets_out is not None:
        split_targets_out.update(split_targets)
    return predicted_wraps


def _preflight_nested_owned_entries(
    destination: Path,
    *,
    resolved_plugin_root: Path | None,
    playbook: Any | None,
    previous_agent_names: Sequence[str],
    previous_command_skills: Sequence[str],
    previous_wrapped_vendored: set[str],
    previous_copied_vendored: set[str],
    previous_owned_skill_files: Mapping[str, Sequence[str]] | None = None,
    owned_previous_wrapped_commands: Collection[str] | None = None,
    previous_bundled_protocols: Sequence[str],
    previous_bundled_references: Sequence[str],
    previous_bundled_hooks: Sequence[str] = (),
    previous_source_roots: Sequence[Path],
    include_skills: bool,
    validated_vendored_skills: Sequence[tuple[str, Path]] | None = None,
    scope: str = "global",
    command_stem_map: Mapping[str, str] | None = None,
) -> None:
    """Audit installer-owned nested files/dirs under protocols/, reference/, hooks/, agents/, and skills/ (R24-C-S3/R25-C-S1/R64-C-B1).

    Shared SSOT between ``preflight_install_destination()`` (before ``ensure_venv()``)
    and ``install_antigravity()`` so pre-existing symlinks or file/dir type collisions
    fail before any external or destination writes while preserving unowned user skills
    (R8-B1) and legacy F-01 upgrades.
    """
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    def _audit_relative_asset_no_symlink(
        root_dir: Path, rel_path: str, label: str
    ) -> None:
        parts = rel_path.replace("\\", "/").split("/")
        current = root_dir
        last_idx = len(parts) - 1
        for idx, part in enumerate(parts):
            safe_part = _validate_safe_asset_name(part, label)
            current = current / safe_part
            st = _lstat_or_none(current, label, action="modify")
            if st is None:
                break
            if stat.S_ISLNK(st.st_mode):
                raise AntigravityInstallError(
                    f"{_sanitize_note_text(current)} is a symlink; refusing to modify a symlinked {label}"
                )
            if idx < last_idx and not stat.S_ISDIR(st.st_mode):
                break

    def _audit_tracked_skill_rel_path(
        skill_dir: Path,
        rel_path: str,
        label: str,
        *,
        refuse_type_collisions: bool,
    ) -> None:
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        if not parts:
            return
        current = skill_dir
        last_idx = len(parts) - 1
        for idx, part in enumerate(parts):
            safe_part = _validate_safe_asset_name(part, label)
            current = current / safe_part
            st = _lstat_or_none(current, label, action="modify")
            if st is None:
                return
            if stat.S_ISLNK(st.st_mode):
                if not _is_owned_skill_link(current, previous_source_roots):
                    raise AntigravityInstallError(
                        f"{_sanitize_note_text(current)} is a symlink; refusing to modify a symlinked {label}"
                    )
                return
            if idx < last_idx:
                if not stat.S_ISDIR(st.st_mode):
                    if refuse_type_collisions:
                        raise AntigravityInstallError(
                            f"{current} exists and is not a directory"
                        )
                    return
                _assert_dir_searchable(current, label, action="modify")
            else:
                if refuse_type_collisions and stat.S_ISDIR(st.st_mode):
                    raise AntigravityInstallError(
                        f"{current} is a directory; refusing to overwrite {label}"
                    )

    def _audit_full_ref_entry(
        full_ref: Path, label: str, *, refuse_dir: bool
    ) -> None:
        st = _lstat_or_none(full_ref, label, action="modify")
        if st is None:
            return
        if stat.S_ISLNK(st.st_mode):
            if not _is_owned_skill_link(full_ref, previous_source_roots):
                raise AntigravityInstallError(
                    f"{_sanitize_note_text(full_ref)} is a symlink; refusing to modify a symlinked {label}"
                )
            return
        if refuse_dir and stat.S_ISDIR(st.st_mode):
            raise AntigravityInstallError(
                f"{full_ref} is a directory; refusing to overwrite {label}"
            )

    if resolved_plugin_root is not None:
        source_protocols_dir = resolved_plugin_root / "protocols"
        src_proto_st = _lstat_or_none(source_protocols_dir, "protocol source directory")
        if src_proto_st is not None and (
            stat.S_ISLNK(src_proto_st.st_mode) or stat.S_ISDIR(src_proto_st.st_mode)
        ):
            _audit_source_tree_against_destination(
                source_protocols_dir,
                protocols_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="protocol entry",
            )
    if _is_real_dir_strict(protocols_dir, "protocols directory"):
        for prev_proto in sorted(set(previous_bundled_protocols)):
            _audit_relative_asset_no_symlink(
                protocols_dir, prev_proto, "protocol entry"
            )

    if resolved_plugin_root is not None:
        source_reference_dir = resolved_plugin_root / "reference"
        src_ref_st = _lstat_or_none(source_reference_dir, "reference source directory")
        if src_ref_st is not None and (
            stat.S_ISLNK(src_ref_st.st_mode) or stat.S_ISDIR(src_ref_st.st_mode)
        ):
            _audit_source_tree_against_destination(
                source_reference_dir,
                reference_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="reference entry",
            )
    if _is_real_dir_strict(reference_dir, "reference directory"):
        for prev_ref in sorted(set(previous_bundled_references)):
            _audit_relative_asset_no_symlink(
                reference_dir, prev_ref, "reference entry"
            )

    if include_skills and resolved_plugin_root is not None:
        source_hooks_dir = resolved_plugin_root / "hooks"
        src_hooks_st = _lstat_or_none(source_hooks_dir, "hooks source directory")
        if src_hooks_st is not None and (
            stat.S_ISLNK(src_hooks_st.st_mode) or stat.S_ISDIR(src_hooks_st.st_mode)
        ):
            _audit_source_tree_against_destination(
                source_hooks_dir,
                hooks_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="hook entry",
                file_filter=_is_python_rel_path,
                reject_source_symlinks=True,
            )
    if _is_real_dir_strict(hooks_dir, "hooks directory"):
        for prev_hook in sorted(set(previous_bundled_hooks)):
            _audit_relative_asset_no_symlink(
                hooks_dir, prev_hook, "hook entry"
            )

    if _is_real_dir_strict(agents_dir, "agents directory"):
        checked_agents: set[str] = set()
        if playbook is not None:
            for persona in playbook.personas:
                agent_name = _validate_safe_entry_name(persona.name, "agent")
                checked_agents.add(agent_name)
                _assert_absent_or_non_dir_file(agents_dir / f"{agent_name}.md", "agent file")
        for prev_agent in sorted(set(previous_agent_names)):
            agent_name = _validate_safe_entry_name(prev_agent, "agent")
            if agent_name not in checked_agents:
                _assert_not_symlink(agents_dir / f"{agent_name}.md", "agent file")

    previous_command_set: set[str] = {
        _validate_safe_entry_name(prev_cmd, "command skill")
        for prev_cmd in previous_command_skills
    }
    compiled_command_names: list[str] = (
        [
            _validate_safe_entry_name(command.name, "command skill")
            for command in playbook.commands
        ]
        if playbook is not None
        else []
    )
    if _is_real_dir_strict(skills_dir, "skills directory"):
        preflight_command_names = (
            sorted(previous_command_set | set(compiled_command_names))
            if include_skills
            else sorted(previous_command_set)
        )
        for cmd_name in preflight_command_names:
            cmd_dir = skills_dir / cmd_name
            is_owned_cmd = cmd_name in previous_command_set
            cmd_st = _lstat_or_none(cmd_dir, "command skill directory", action="modify")
            if include_skills:
                # R8-B1: unowned pre-existing user entries under skills/<cmd_name>
                # will be skipped intact (matching vendored skills); only audit
                # installer-owned command skill directories we will write or prune.
                if not is_owned_cmd and cmd_st is not None:
                    continue
                cmd_is_dir = _assert_absent_or_real_dir(cmd_dir, "command skill directory")
            else:
                _assert_not_symlink(cmd_dir, "command skill directory")
                cmd_is_dir = cmd_st is not None and stat.S_ISDIR(cmd_st.st_mode)
                if cmd_is_dir:
                    _assert_dir_searchable(cmd_dir, "command skill directory", action="modify")
            if cmd_is_dir:
                if include_skills:
                    _assert_absent_or_non_dir_file(cmd_dir / "SKILL.md", "command skill file")
                    cmd_refs = cmd_dir / "references"
                    if _assert_absent_or_real_dir(
                        cmd_refs, "command skill references directory"
                    ):
                        _assert_absent_or_non_dir_file(
                            cmd_refs / "full.md", "command skill full reference"
                        )
                else:
                    _assert_not_symlink(cmd_dir / "SKILL.md", "command skill file")
                    cmd_refs = cmd_dir / "references"
                    cmd_refs_st = _lstat_or_none(
                        cmd_refs, "command skill references directory", action="modify"
                    )
                    if cmd_refs_st is not None:
                        if stat.S_ISLNK(cmd_refs_st.st_mode):
                            raise AntigravityInstallError(
                                f"{_sanitize_note_text(cmd_refs)} is a symlink; "
                                "refusing to modify a symlinked command skill references directory"
                            )
                        if stat.S_ISDIR(cmd_refs_st.st_mode):
                            _assert_dir_searchable(
                                cmd_refs, "command skill references directory", action="modify"
                            )
                            _assert_not_symlink(
                                cmd_refs / "full.md", "command skill full reference"
                            )
        for prev_wrapped_name in sorted(previous_wrapped_vendored):
            validated_wrapped = _validate_safe_entry_name(prev_wrapped_name, "vendored skill")
            wrapped_dir = skills_dir / validated_wrapped
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, validated_wrapped, previous_wrapped_vendored, previous_source_roots
            ):
                if include_skills:
                    _assert_absent_or_non_dir_file(
                        wrapped_dir / "SKILL.md", "vendored skill wrapper"
                    )
                    wrapped_refs = wrapped_dir / "references"
                    if _assert_absent_or_real_dir(
                        wrapped_refs, "vendored skill references"
                    ):
                        for full_ref_name in ("full.md", "full-skill.md"):
                            _audit_full_ref_entry(
                                wrapped_refs / full_ref_name,
                                "vendored skill full reference",
                                refuse_dir=True,
                            )
                else:
                    _assert_not_symlink(wrapped_dir / "SKILL.md", "vendored skill wrapper")
                    wrapped_refs = wrapped_dir / "references"
                    wrapped_refs_st = _lstat_or_none(
                        wrapped_refs, "vendored skill references", action="modify"
                    )
                    if wrapped_refs_st is not None:
                        if stat.S_ISLNK(wrapped_refs_st.st_mode):
                            raise AntigravityInstallError(
                                f"{_sanitize_note_text(wrapped_refs)} is a symlink; "
                                "refusing to modify a symlinked vendored skill references"
                            )
                        if stat.S_ISDIR(wrapped_refs_st.st_mode):
                            _assert_dir_searchable(
                                wrapped_refs, "vendored skill references", action="modify"
                            )
                            for full_ref_name in ("full.md", "full-skill.md"):
                                _audit_full_ref_entry(
                                    wrapped_refs / full_ref_name,
                                    "vendored skill full reference",
                                    refuse_dir=False,
                                )
        owned_files_map = previous_owned_skill_files or {}
        for prev_copied_name in sorted(previous_copied_vendored):
            validated_copied = _validate_safe_entry_name(prev_copied_name, "vendored skill")
            copied_dir = skills_dir / validated_copied
            copied_st = _lstat_or_none(copied_dir, "vendored skill directory", action="modify")
            if copied_st is not None and stat.S_ISDIR(copied_st.st_mode):
                _assert_dir_searchable(copied_dir, "vendored skill directory", action="modify")
                if include_skills:
                    _assert_absent_or_non_dir_file(
                        copied_dir / "SKILL.md", "vendored skill file"
                    )
                else:
                    _assert_not_symlink(copied_dir / "SKILL.md", "vendored skill file")
                if validated_copied in previous_wrapped_vendored:
                    copied_refs = copied_dir / "references"
                    if include_skills:
                        copied_refs_is_dir = _assert_absent_or_real_dir(
                            copied_refs, "vendored skill references"
                        )
                    else:
                        copied_refs_st = _lstat_or_none(
                            copied_refs, "vendored skill references", action="modify"
                        )
                        if copied_refs_st is not None and stat.S_ISLNK(copied_refs_st.st_mode):
                            raise AntigravityInstallError(
                                f"{_sanitize_note_text(copied_refs)} is a symlink; "
                                "refusing to modify a symlinked vendored skill references"
                            )
                        copied_refs_is_dir = (
                            copied_refs_st is not None
                            and stat.S_ISDIR(copied_refs_st.st_mode)
                        )
                        if copied_refs_is_dir:
                            _assert_dir_searchable(
                                copied_refs, "vendored skill references", action="modify"
                            )
                    if copied_refs_is_dir:
                        for full_ref_name in ("full.md", "full-skill.md"):
                            _audit_full_ref_entry(
                                copied_refs / full_ref_name,
                                "vendored skill full reference",
                                refuse_dir=include_skills,
                            )
                for tracked_rel in sorted(set(owned_files_map.get(validated_copied, ()))):
                    _audit_tracked_skill_rel_path(
                        copied_dir,
                        tracked_rel,
                        "vendored skill file",
                        refuse_type_collisions=include_skills,
                    )

    if resolved_plugin_root is not None and include_skills:
        skill_entries = (
            validated_vendored_skills
            if validated_vendored_skills is not None
            else _validated_source_vendored_skills(resolved_plugin_root)
        )
        for skill_name, resolved_skill_dir in skill_entries:
            dest_entry = skills_dir / skill_name
            dest_st = _lstat_or_none(dest_entry, "vendored skill")
            if dest_st is not None:
                if stat.S_ISLNK(dest_st.st_mode):
                    if not _is_owned_skill_link(dest_entry, previous_source_roots):
                        continue
                else:
                    if not stat.S_ISDIR(dest_st.st_mode):
                        continue
                    is_owned_dest = (
                        skill_name in previous_copied_vendored
                        or _is_owned_wrapped_vendored_dir(
                            dest_entry,
                            skill_name,
                            previous_wrapped_vendored,
                            previous_source_roots,
                        )
                    )
                    if not is_owned_dest:
                        continue
            _audit_source_tree_against_destination(
                resolved_skill_dir,
                dest_entry,
                containment_root=resolved_skill_dir,
                previous_source_roots=previous_source_roots,
                label="vendored skill file",
            )

        # R78-Cold-S1: audit synthesized wrapper targets (references/full*.md) before any
        # disk write for every owned skill predicted to wrap directly or after Step 8c
        # fixed-point anchor retargeting.
        if _is_real_dir_strict(skills_dir, "skills directory"):
            owned_files_map = previous_owned_skill_files or {}
            owned_wrapped_cmd_set = (
                set(owned_previous_wrapped_commands)
                if owned_previous_wrapped_commands is not None
                else set(previous_command_set)
            )
            effective_cmd_map = (
                command_stem_map
                if command_stem_map is not None
                else _build_command_stem_map(playbook)
            )
            predicted_wraps = _predict_wrapped_skills(
                destination,
                resolved_plugin_root=resolved_plugin_root,
                playbook=playbook,
                skill_entries=skill_entries,
                previous_command_set=previous_command_set,
                previous_copied_vendored=previous_copied_vendored,
                previous_wrapped_vendored=previous_wrapped_vendored,
                previous_source_roots=previous_source_roots,
                scope=scope,
                command_stem_map=effective_cmd_map,
            )
            for wrapped_name, (full_ref_name, is_cmd) in sorted(predicted_wraps.items()):
                if is_cmd:
                    allow_existing = wrapped_name in owned_wrapped_cmd_set
                else:
                    full_ref_rel = f"references/{full_ref_name}"
                    prev_tracked = set(owned_files_map.get(wrapped_name, ()))
                    allow_existing = (
                        full_ref_rel in prev_tracked
                        or (
                            wrapped_name in previous_wrapped_vendored
                            and wrapped_name not in owned_files_map
                        )
                    )
                _audit_wrapped_skill_target(
                    skills_dir / wrapped_name,
                    full_ref_name=full_ref_name,
                    is_command=is_cmd,
                    previous_source_roots=previous_source_roots,
                    allow_existing_regular_file=allow_existing,
                )


def _reconcile_effective_policy(
    *,
    mode: str | None,
    normalized_enforce: tuple[str, ...] | None,
    effective_mode: str,
    effective_enforce_gates: tuple[str, ...],
    effective_gates: Mapping[str, str],
    prior_mode: str | None,
    preserved: bool,
    scope: str,
    default_enforce_gates: tuple[str, ...],
    known_gate_ids: set[str] | frozenset[str],
) -> tuple[str, tuple[str, ...], dict[str, str], list[str]]:
    """Validate and reconcile effective mode, enforceGates, and per-gate overrides.

    Pure helper shared between ``preflight_install_destination()`` and
    ``install_antigravity()`` so preflight and install compute byte-identical
    effective policy (including ``--mode enforce`` Tier T2 auto-pinning,
    ``--mode shadow`` pruning/restoration, and ``--mode off`` clearing).
    """
    notes: list[str] = []
    reconciled_gates = dict(effective_gates)

    # Cold r04 N1 / MIN-07: validate any explicit --enforce-gate names before
    # mode == "off" checks or clears effective_enforce_gates so typos never pass silently.
    if normalized_enforce is not None:
        _validate_known_enforce_gates(
            normalized_enforce, known_gate_ids=known_gate_ids
        )
        # R81-Cold-S2: reject contradictory --mode off + non-empty --enforce-gate
        # (including inheriting mode="off" on reinstall without --mode).
        if effective_mode == "off" and normalized_enforce:
            mode_origin = (
                "--mode off"
                if mode == "off"
                else "existing mode='off' configuration"
            )
            raise AntigravityInstallError(
                f"--enforce-gate ({', '.join(normalized_enforce)}) cannot be combined "
                f"with {mode_origin}; pass --mode shadow or --mode enforce, or omit "
                "--enforce-gate"
            )

    # R9-N2 / MIN-07: validate preserved enforceGates BEFORE effective_mode == "off"
    # wipes effective_enforce_gates so typos never pass silently (symmetric with R8-S2).
    preserved_hint = (
        "; run `pact install antigravity --reset` to restore the defaults"
        if preserved and scope == "global"
        else ""
    )
    if normalized_enforce is None and effective_enforce_gates:
        _validate_known_enforce_gates(
            effective_enforce_gates,
            known_gate_ids=known_gate_ids,
            hint=preserved_hint,
        )

    # R8-S2: validate preserved per-gate override keys against known vendored gate IDs.
    if reconciled_gates:
        _validate_known_enforce_gates(
            sorted(reconciled_gates),
            known_gate_ids=known_gate_ids,
            hint=preserved_hint,
        )

    if effective_mode == "off":
        effective_enforce_gates = ()
    elif prior_mode == "off":
        # COLD-R109-S1: entries inside a prior mode="off" config were inert at
        # runtime. Clear stale per-gate overrides (and stale enforceGates when
        # no explicit --enforce-gate was passed) BEFORE shadow/enforce
        # reconciliation so direct mode="off" -> --mode shadow/--mode enforce
        # matches the 2-step sequence (plain reinstall -> --mode ...) and never
        # silently activates dead "enforce" overrides or lets inert entries
        # suppress default git_commit_check restoration or Tier T2 pinning.
        if normalized_enforce is None and effective_enforce_gates:
            effective_enforce_gates = ()
        if reconciled_gates:
            cleared_prior_off = sorted(reconciled_gates)
            reconciled_gates = {}
            notes.append(
                "prior mode='off' cleared stale inert per-gate gates override(s): "
                f"{', '.join(cleared_prior_off)}"
            )

    # R12-S1: in shadow mode (without explicit --enforce-gate), prune any gate
    # from enforceGates whose preserved gates entry explicitly sets "shadow" or
    # "off" so plain reinstalls and `--mode shadow` never contradict or silently
    # promote a demoted gate back to enforce.
    demoted_from_enforce = False
    if effective_mode == "shadow" and normalized_enforce is None and reconciled_gates:
        pruned_shadow_or_off = [
            gate
            for gate in effective_enforce_gates
            if reconciled_gates.get(gate) in ("shadow", "off")
        ]
        if pruned_shadow_or_off:
            effective_enforce_gates = tuple(
                gate
                for gate in effective_enforce_gates
                if reconciled_gates.get(gate) not in ("shadow", "off")
            )
            if prior_mode == "shadow" and any(
                gate not in INCOMPATIBLE_ENFORCE_GATES for gate in pruned_shadow_or_off
            ):
                demoted_from_enforce = True
            notes.append(
                "shadow mode removed shadowed/disabled gate(s) from enforceGates: "
                f"{', '.join(pruned_shadow_or_off)}"
            )

    # R03-BLK-03, R04-BLK-01 & COLD-R108-S3: reconcile stale per-gate overrides
    # and enforceGates whenever effective_mode == "off" (both explicit --mode off
    # and plain reinstalls over hand-edited mode="off") and on explicit --mode shadow.
    if effective_mode == "off" and reconciled_gates:
        cleared_off = sorted(reconciled_gates)
        reconciled_gates = {}
        mode_label = "--mode off" if mode == "off" else "mode='off'"
        notes.append(
            f"{mode_label} cleared existing per-gate gates override(s): "
            f"{', '.join(cleared_off)}"
        )
    elif mode == "shadow":
        # R13-N1: snapshot explicitly shadowed/off overrides BEFORE clearing
        # redundant shadow entries so default-restoration below cannot silently
        # promote a gate the user explicitly set to "shadow" or "off".
        preserved_shadow_or_off = {
            gate
            for gate, gate_mode in reconciled_gates.items()
            if gate_mode in ("shadow", "off")
        }
        if reconciled_gates:
            cleared_shadow: list[str] = []
            for gate in list(reconciled_gates):
                gate_mode = reconciled_gates[gate]
                if (
                    gate in INCOMPATIBLE_ENFORCE_GATES
                    and gate_mode in ("shadow", "enforce")
                ) or (
                    gate_mode == "shadow" and gate not in effective_enforce_gates
                ):
                    reconciled_gates.pop(gate, None)
                    cleared_shadow.append(gate)
            if cleared_shadow:
                notes.append(
                    "--mode shadow cleared redundant/installer-pinned gates entry(ies): "
                    f"{', '.join(sorted(cleared_shadow))}"
                )
        if normalized_enforce is None:
            removed_incompatible = [
                gate
                for gate in effective_enforce_gates
                if gate in INCOMPATIBLE_ENFORCE_GATES
            ]
            if removed_incompatible:
                effective_enforce_gates = tuple(
                    gate
                    for gate in effective_enforce_gates
                    if gate not in INCOMPATIBLE_ENFORCE_GATES
                )
                notes.append(
                    "--mode shadow removed Tier T2-incompatible gate(s) from enforceGates: "
                    f"{', '.join(removed_incompatible)}"
                )
            should_restore_defaults = (
                prior_mode == "off"
                or (prior_mode == "enforce" and not effective_enforce_gates)
                or (bool(removed_incompatible) and not effective_enforce_gates)
            )
            if should_restore_defaults and not demoted_from_enforce:
                restorable = tuple(
                    gate
                    for gate in default_enforce_gates
                    if gate not in preserved_shadow_or_off
                )
                if restorable and effective_enforce_gates != restorable:
                    effective_enforce_gates = restorable
                    notes.append(
                        "--mode shadow restored default enforceGates: "
                        f"{', '.join(restorable)}"
                    )

    # MIN-07: validate preserved enforce_gates against known vendored gate IDs.
    hint = (
        "; run `pact install antigravity --reset` to restore the defaults"
        if preserved and scope == "global" and normalized_enforce is None
        else ""
    )
    _validate_known_enforce_gates(
        effective_enforce_gates, known_gate_ids=known_gate_ids, hint=hint
    )

    # BLK-07: explicit CLI --enforce-gate always takes effect over conflicting gates[g].
    if normalized_enforce is not None:
        for gate in normalized_enforce:
            if reconciled_gates.get(gate) in ("off", "shadow"):
                reconciled_gates.pop(gate, None)

    # BLK-02 & Cold r02 S2: auto-pin Tier T2-incompatible gates to shadow under
    # --mode enforce unless explicitly opted in via --enforce-gate; persist an
    # explicit opt-in as gates[gate] = "enforce" so plain global reinstalls
    # preserve it instead of re-shadowing.
    if effective_mode == "enforce":
        explicit_opt_in = set(normalized_enforce or ())
        shadowed_t2: list[str] = []
        for incompatible_gate in INCOMPATIBLE_ENFORCE_GATES:
            if incompatible_gate in explicit_opt_in:
                reconciled_gates[incompatible_gate] = "enforce"
                continue
            if incompatible_gate not in reconciled_gates:
                reconciled_gates[incompatible_gate] = "shadow"
            if reconciled_gates.get(incompatible_gate) == "shadow":
                shadowed_t2.append(incompatible_gate)
        if shadowed_t2:
            task_board_gates = [
                gate
                for gate in ("acceptance_stall_launcher", "dispatch_gate")
                if gate in shadowed_t2
            ]
            reason_clauses: list[str] = []
            if task_board_gates:
                reason_clauses.append(
                    f"a native task board/scheduler for {' and '.join(task_board_gates)}"
                )
            if "merge_guard_pre" in shadowed_t2:
                reason_clauses.append("ask_question output for merge_guard_pre")
            rationale_prefix = (
                f"Antigravity lacks {', and '.join(reason_clauses)}; "
                if reason_clauses
                else ""
            )
            notes.append(
                "warning: --mode enforce keeps Tier T2-incompatible gate(s) shadowed: "
                f"{', '.join(shadowed_t2)} ({rationale_prefix}"
                "pass --enforce-gate <gate> to opt in explicitly)"
            )
        # R11-S1: prune any gate from enforceGates whose effective gates entry is
        # shadowed or off so pact-config.json and CLI summaries never contradict.
        pruned_contradictory = [
            gate
            for gate in effective_enforce_gates
            if reconciled_gates.get(gate) in ("shadow", "off")
        ]
        if pruned_contradictory:
            effective_enforce_gates = tuple(
                gate
                for gate in effective_enforce_gates
                if reconciled_gates.get(gate) not in ("shadow", "off")
            )
            notes.append(
                "--mode enforce removed shadowed/disabled gate(s) from enforceGates: "
                f"{', '.join(pruned_contradictory)}"
            )

    return effective_mode, effective_enforce_gates, reconciled_gates, notes


def _preflight_rules_md_size(
    destination: Path,
    *,
    resolved_plugin_root: Path,
    playbook: Any,
    source_vendored_skills: Sequence[tuple[str, Path]],
    previous_command_set: set[str],
    previous_copied_vendored: set[str],
    previous_wrapped_vendored: set[str],
    previous_source_roots: Sequence[Path],
    scope: str,
    include_mcp: bool,
    include_skills: bool,
    effective_mode: str,
    effective_enforce_gates: Sequence[str],
    effective_gates: Mapping[str, str],
    effective_default_role: str,
    effective_state_root: Path | None,
    coverage_counts: (
        tuple[int, int, int, int, int, int]
        | tuple[int, int, int, int, int, int, int]
        | None
    ) = None,
    command_stem_map: Mapping[str, str] | None = None,
) -> None:
    """Pure read-only ``MAX_RULE_BYTES`` pre-render and virtual Step 8c retarget check (COLD-R86-S2 / COLD-R90-S2).

    Performs zero filesystem writes. Shared between
    ``preflight_install_destination()`` (so ``pact install antigravity --venv``
    rejects oversized rules BEFORE ``ensure_venv()`` runs) and
    ``install_antigravity()`` (protecting reinstalls before any disk writes).
    """
    skills_dir = destination / "skills"
    source_protocols_dir = resolved_plugin_root / "protocols"
    source_reference_dir = resolved_plugin_root / "reference"
    source_hooks_dir = resolved_plugin_root / "hooks"
    resolved_coverage = (
        coverage_counts
        if coverage_counts is not None
        else _compute_coverage_counts(resolved_plugin_root)
    )
    resolved_stem_map = (
        command_stem_map
        if command_stem_map is not None
        else _build_command_stem_map(playbook)
    )

    preflight_agents = [
        _validate_safe_entry_name(persona.name, "agent")
        for persona in playbook.personas
    ]
    preflight_copied_vendored: list[str] = []
    preflight_generated_commands: list[str] = []
    preflight_skipped_count = 0
    if include_skills:
        for skill_name, _resolved_skill_dir in source_vendored_skills:
            dest_entry = skills_dir / skill_name
            is_tracked_copied = skill_name in previous_copied_vendored
            is_legacy_wrapped = _is_owned_wrapped_vendored_dir(
                dest_entry,
                skill_name,
                previous_wrapped_vendored,
                previous_source_roots,
            )
            dest_st = _lstat_or_none(dest_entry, "vendored skill")
            if dest_st is not None:
                if stat.S_ISLNK(dest_st.st_mode):
                    if _is_owned_skill_link(dest_entry, previous_source_roots):
                        preflight_copied_vendored.append(skill_name)
                    else:
                        preflight_skipped_count += 1
                elif not stat.S_ISDIR(dest_st.st_mode) or (
                    not is_tracked_copied and not is_legacy_wrapped
                ):
                    preflight_skipped_count += 1
                else:
                    preflight_copied_vendored.append(skill_name)
            else:
                preflight_copied_vendored.append(skill_name)
        for command in playbook.commands:
            cmd_name = _validate_safe_entry_name(command.name, "command skill")
            cmd_dir = skills_dir / cmd_name
            is_owned_cmd = cmd_name in previous_command_set
            cmd_st = _lstat_or_none(cmd_dir, "command skill directory")
            if not is_owned_cmd and cmd_st is not None:
                preflight_skipped_count += 1
            else:
                preflight_generated_commands.append(cmd_name)

    preflight_has_protocols = _source_dir_has_files(
        source_protocols_dir, containment_root=resolved_plugin_root
    )
    preflight_has_references = _source_dir_has_files(
        source_reference_dir, containment_root=resolved_plugin_root
    )
    preflight_has_hooks = include_skills and _source_dir_has_files(
        source_hooks_dir,
        containment_root=resolved_plugin_root,
        file_filter=_is_python_rel_path,
        reject_source_symlinks=True,
    )
    preflight_rules_text = _render_rules_md(
        mode=effective_mode,
        enforce_gates=effective_enforce_gates,
        gates=effective_gates,
        default_role=effective_default_role,
        include_mcp=include_mcp,
        coverage_counts=resolved_coverage,
        agent_count=len(preflight_agents),
        specialist_count=sum(
            1 for agent_name in preflight_agents if agent_name != "pact-orchestrator"
        ),
        command_count=len(preflight_generated_commands),
        vendored_skill_count=len(preflight_copied_vendored),
        workflow_commands=preflight_generated_commands,
        scope=scope,
        skipped_skill_count=preflight_skipped_count,
        include_skills=include_skills,
        has_bundled_hooks=preflight_has_hooks,
        has_bundled_references=preflight_has_references,
        has_bundled_protocols=preflight_has_protocols,
        state_root=effective_state_root,
    )
    preflight_rules_bytes = len(preflight_rules_text.encode("utf-8"))
    if preflight_rules_bytes > MAX_RULE_BYTES:
        raise AntigravityInstallError(
            f"generated rules/AGENTS.md is {preflight_rules_bytes} UTF-8 bytes, exceeding "
            f"MAX_RULE_BYTES ({MAX_RULE_BYTES})"
        )
    if include_skills and "SKILL.md#" in preflight_rules_text:
        preflight_split_targets: dict[str, tuple[str, set[str], set[str]]] = {}
        _predict_wrapped_skills(
            destination,
            resolved_plugin_root=resolved_plugin_root,
            playbook=playbook,
            skill_entries=source_vendored_skills,
            previous_command_set=previous_command_set,
            previous_copied_vendored=previous_copied_vendored,
            previous_wrapped_vendored=previous_wrapped_vendored,
            previous_source_roots=previous_source_roots,
            scope=scope,
            command_stem_map=resolved_stem_map,
            always_predict=True,
            split_targets_out=preflight_split_targets,
        )
        if preflight_split_targets:
            def _virtual_rules_retarget(path_part: str, fragment: str) -> str:
                if not path_part or path_part.startswith("/"):
                    return path_part
                norm = posixpath.normpath(posixpath.join("rules", path_part))
                parts = norm.split("/")
                if len(parts) != 3 or parts[0] != "skills" or parts[2] != "SKILL.md":
                    return path_part
                target_skill = parts[1]
                entry = preflight_split_targets.get(target_skill)
                if entry is None:
                    return path_part
                target_full_rel, stub_anchors, full_anchors = entry
                frag_key = fragment.lower()
                if frag_key in stub_anchors or frag_key not in full_anchors:
                    return path_part
                return posixpath.relpath(
                    f"skills/{target_skill}/{target_full_rel}",
                    start="rules",
                )

            retargeted_preflight_rules = _rewrite_markdown_links_with_fragments(
                preflight_rules_text, _virtual_rules_retarget
            )
            retargeted_preflight_bytes = len(retargeted_preflight_rules.encode("utf-8"))
            if retargeted_preflight_bytes > MAX_RULE_BYTES:
                raise AntigravityInstallError(
                    f"retargeted rules/AGENTS.md is {retargeted_preflight_bytes} UTF-8 bytes, "
                    f"exceeding MAX_RULE_BYTES ({MAX_RULE_BYTES})"
                )


def _validate_preserved_warm_socket(
    warm_path: Path,
    *,
    state_root: Path | None = None,
    warm_worker: bool = True,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> None:
    """Validate preserved ``warmSocket`` via runtime ``validate_warm_socket`` (R108-SEC-M3 / COLD-R108-S1 / R109-COD-B2 / R113-ARCH-N3)."""
    reset_hint = "; run `pact install antigravity --reset` to restore the defaults"
    validation_state_root = state_root
    if validation_state_root is None:
        try:
            validation_state_root = resolve_state_root(
                adapter="antigravity", env=env, home=home
            ).path
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"preserved warmSocket {_sanitize_note_text(warm_path)} is invalid: "
                f"cannot resolve default stateRoot: {_sanitize_note_text(exc)}{reset_hint}"
            ) from exc
    try:
        validate_warm_socket(
            warm_path,
            state_root=validation_state_root,
            allow_missing_permissive_owned_parent=bool(warm_worker),
            env=env,
            home=home,
        )
    except (UnsafeStatePathError, OSError, ValueError) as exc:
        raise AntigravityInstallError(
            f"preserved warmSocket {_sanitize_note_text(warm_path)} is invalid: "
            f"{_sanitize_note_text(exc)}{reset_hint}"
        ) from exc


def preflight_install_destination(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    plugin_root: Path | str | None = None,
    reset: bool = False,
    mode: str | None = None,
    enforce_gates: Sequence[str] | None = None,
    default_role: str | None = None,
    explicit_state_root: Path | str | None = None,
    explicit_python: str | None = None,
    include_mcp: bool = True,
    include_skills: bool = True,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path | None:
    """Pure read-only destination and preserved-config preflight before external writes (R11-S2/R24-C-S3/R63-S1/COLD-R90-S2).

    Performs zero filesystem writes. Validates ``mode``, ``default_role``,
    ``enforce_gates``, ``explicit_state_root``, ``explicit_python``,
    destination containment, manifest ownership / non-empty foreign destination
    refusal, generated root-file, subdirectory, and nested owned-entry
    collision safety, preserved global ``pact-config.json`` (``enforceGates``,
    ``gates``, ``stateRoot``, ``warmSocket``, ``python`` unless overridden by
    ``explicit_state_root`` / ``explicit_python``), and ``MAX_RULE_BYTES`` for
    generated/retargeted ``rules/AGENTS.md`` when ``plugin_root`` is supplied.
    Returns the validated preserved ``stateRoot`` on global reinstall when
    ``explicit_state_root`` is None and ``reset`` is False; otherwise returns
    None.
    """
    if mode is not None and mode not in _MODES:
        raise AntigravityInstallError(
            f"unknown mode {mode!r}; expected one of {', '.join(sorted(_MODES))}"
        )
    if default_role is not None and default_role not in _VALID_ROLES:
        raise AntigravityInstallError(
            f"default_role must be one of {sorted(_VALID_ROLES)}, got {default_role!r}"
        )
    normalized_enforce = (
        _normalize_enforce_gates(enforce_gates) if enforce_gates is not None else None
    )
    known_gate_ids = _known_gate_ids()
    if normalized_enforce is not None:
        _validate_known_enforce_gates(
            normalized_enforce, known_gate_ids=known_gate_ids
        )
        if mode == "off" and normalized_enforce:
            raise AntigravityInstallError(
                f"--enforce-gate ({', '.join(normalized_enforce)}) cannot be combined "
                "with --mode off; pass --mode shadow or --mode enforce, or omit "
                "--enforce-gate"
            )
    normalized_explicit_state: Path | None = None
    if explicit_state_root is not None:
        normalized_explicit_state = _normalize_config_path(
            explicit_state_root,
            "stateRoot",
            require_absolute=True,
            env=env,
            home=home,
        )
        _assert_state_root_dir_or_missing(normalized_explicit_state, "stateRoot")
    if explicit_python is not None:
        normalize_antigravity_python(
            explicit_python,
            scope=scope,
            label="--python",
            env=env,
            home=home,
        )

    resolved_plugin_root: Path | None = None
    compiled_playbook: Any | None = None
    validated_skills: list[tuple[str, Path]] | None = None
    if plugin_root is not None:
        raw_plugin_root = _assert_no_unsafe_path_control(plugin_root, "pluginRoot")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_plugin_root):
            raise AntigravityInstallError(
                "pluginRoot must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(raw_plugin_root)}"
            )
        source = _safe_expanduser(plugin_root, "pluginRoot", env=env, home=home)
        source_text = str(source)
        _assert_no_unsafe_path_control(source_text, "pluginRoot")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in source_text):
            raise AntigravityInstallError(
                "pluginRoot must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(source_text)}"
            )
        try:
            source_st = os.stat(source)
            source_is_dir = stat.S_ISDIR(source_st.st_mode)
        except (FileNotFoundError, NotADirectoryError):
            source_is_dir = False
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot inspect pluginRoot {_sanitize_note_text(source)}: {_sanitize_note_text(exc)}"
            ) from exc
        if not source_is_dir:
            raise AntigravityInstallError(
                f"{_sanitize_note_text(source)} is not a PACT plugin tree (missing hooks/hooks.json)"
            )
        try:
            resolved_plugin_root = source.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve pluginRoot {_sanitize_note_text(source)}: {_sanitize_note_text(exc)}"
            ) from exc
        resolved_text = str(resolved_plugin_root)
        _assert_no_unsafe_path_control(resolved_text, "pluginRoot")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_text):
            raise AntigravityInstallError(
                "pluginRoot must not contain lone UTF-16 surrogate characters: "
                f"{_sanitize_note_text(resolved_text)}"
            )
        if any(ch != " " and ch.isspace() for ch in resolved_text):
            raise AntigravityInstallError(
                "pluginRoot must not contain non-ASCII-space whitespace: "
                f"{_sanitize_note_text(resolved_text)!r}"
            )
        validated_skills = _validate_source_plugin_tree(
            resolved_plugin_root, display_source=source
        )
        try:
            compiled_playbook = compile_playbook(
                resolved_plugin_root,
                platform="antigravity",
            )
        except (PlaybookError, UnicodeDecodeError) as exc:
            raise AntigravityInstallError(
                f"failed to compile playbook: {_sanitize_note_text(exc)}"
            ) from exc

    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    destination = _assert_contained_destination(base, rel_parts, action="install")

    manifest_path = destination / MANIFEST_NAME
    _assert_not_symlink(manifest_path, "manifest")
    existing_manifest: dict[str, Any] | None = None
    if _lstat_or_none(manifest_path, "manifest") is not None:
        existing_manifest = _read_and_validate_manifest(manifest_path, expected_scope=scope)
    elif _is_real_dir_strict(destination, "destination") and _iterdir_strict(
        destination, "destination"
    ):
        raise AntigravityInstallError(
            f"{destination} is not empty and has no {MANIFEST_NAME}; "
            "refusing to overwrite a directory this installer does not own"
        )

    _preflight_destination_entries(
        destination,
        include_mcp=include_mcp,
        include_skills=include_skills,
    )

    previous_source_roots: list[Path] = (
        [resolved_plugin_root] if resolved_plugin_root is not None else []
    )
    previous_agent_names: list[str] = []
    previous_command_skills: list[str] = []
    previous_wrapped_vendored: set[str] = set()
    previous_copied_vendored: set[str] = set()
    previous_owned_skill_files: dict[str, list[str]] = {}
    previous_bundled_protocols: list[str] = []
    previous_bundled_references: list[str] = []
    previous_bundled_hooks: list[str] = []
    if existing_manifest is not None:
        prev_source = existing_manifest.get("sourcePlugin")
        if isinstance(prev_source, str) and prev_source.strip():
            previous_source_roots.append(Path(prev_source))
        previous_agent_names = _extract_manifest_str_list(existing_manifest, "agentNames")
        previous_command_skills = _extract_manifest_str_list(
            existing_manifest, "commandSkillNames"
        )
        previous_wrapped_vendored = set(
            _extract_manifest_str_list(existing_manifest, "wrappedVendoredSkillNames")
        )
        previous_copied_vendored = set(
            _extract_manifest_str_list(existing_manifest, "copiedVendoredSkills")
        )
        previous_owned_skill_files = _extract_manifest_file_map(
            existing_manifest, "ownedSkillFiles"
        )
        previous_bundled_protocols = _extract_manifest_str_list(
            existing_manifest, "bundledProtocols"
        )
        previous_bundled_references = _extract_manifest_str_list(
            existing_manifest, "bundledReferences"
        )
        previous_bundled_hooks = _validate_manifest_rel_path_list(
            existing_manifest, "bundledHooks"
        )

    owned_previous_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        existing_manifest,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
    )
    _preflight_nested_owned_entries(
        destination,
        resolved_plugin_root=resolved_plugin_root,
        playbook=compiled_playbook,
        previous_agent_names=previous_agent_names,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
        previous_copied_vendored=previous_copied_vendored,
        previous_owned_skill_files=previous_owned_skill_files,
        owned_previous_wrapped_commands=owned_previous_wrapped_commands,
        previous_bundled_protocols=previous_bundled_protocols,
        previous_bundled_references=previous_bundled_references,
        previous_bundled_hooks=previous_bundled_hooks,
        previous_source_roots=previous_source_roots,
        include_skills=include_skills,
        validated_vendored_skills=validated_skills,
        scope=scope,
    )

    config_path = destination / CONFIG_NAME
    preserved_state_root: Path | None = None
    preserved_python_for_preflight: str | None = None
    default_enforce_gates = tuple(DEFAULT_ENFORCE_GATES)
    preserved_global = (
        scope == "global"
        and not reset
        and _lstat_or_none(config_path, "config") is not None
    )
    effective_mode = mode if mode is not None else str(DEFAULT_MODE)
    effective_enforce_gates = (
        normalized_enforce if normalized_enforce is not None else default_enforce_gates
    )
    effective_gates: dict[str, str] = {}
    effective_default_role = (
        default_role if default_role is not None else str(DEFAULT_ROLE)
    )
    if preserved_global:
        existing_raw = _read_existing_config(config_path)
        (
            existing_mode,
            existing_enforce,
            existing_gates,
            existing_role,
            existing_state_root,
            existing_warm_socket,
            existing_python,
            existing_warm_worker,
        ) = _parse_preserved_config(
            existing_raw,
            config_path,
            default_enforce_gates=default_enforce_gates,
            env=env,
            home=home,
            validate_python=(explicit_python is None),
            validate_state_root=(explicit_state_root is None),
        )
        preserved_python_for_preflight = existing_python
        effective_mode = mode if mode is not None else existing_mode
        effective_enforce_gates = (
            normalized_enforce if normalized_enforce is not None else existing_enforce
        )
        effective_gates = dict(existing_gates)
        effective_default_role = (
            default_role if default_role is not None else existing_role
        )
        (
            effective_mode,
            effective_enforce_gates,
            effective_gates,
            _reconcile_notes,
        ) = _reconcile_effective_policy(
            mode=mode,
            normalized_enforce=normalized_enforce,
            effective_mode=effective_mode,
            effective_enforce_gates=effective_enforce_gates,
            effective_gates=effective_gates,
            prior_mode=existing_mode,
            preserved=True,
            scope=scope,
            default_enforce_gates=default_enforce_gates,
            known_gate_ids=known_gate_ids,
        )
        preserved_hint = (
            "; run `pact install antigravity --reset` to restore the defaults"
        )
        if explicit_state_root is None and existing_state_root is not None:
            preserved_state_root = _normalize_config_path(
                existing_state_root,
                "stateRoot",
                hint=preserved_hint,
                require_absolute=True,
                env=env,
                home=home,
            )
            _assert_state_root_dir_or_missing(
                preserved_state_root,
                "preserved stateRoot",
                hint=preserved_hint,
            )
        if existing_warm_socket is not None:
            normalized_warm = _normalize_config_path(
                existing_warm_socket,
                "warmSocket",
                hint=preserved_hint,
                require_absolute=True,
                env=env,
                home=home,
            )
            effective_preflight_state_root = (
                normalized_explicit_state
                if normalized_explicit_state is not None
                else preserved_state_root
            )
            _validate_preserved_warm_socket(
                normalized_warm,
                state_root=effective_preflight_state_root,
                warm_worker=existing_warm_worker,
                env=env,
                home=home,
            )
    else:
        (
            effective_mode,
            effective_enforce_gates,
            effective_gates,
            _reconcile_notes,
        ) = _reconcile_effective_policy(
            mode=mode,
            normalized_enforce=normalized_enforce,
            effective_mode=effective_mode,
            effective_enforce_gates=effective_enforce_gates,
            effective_gates=effective_gates,
            prior_mode=None,
            preserved=False,
            scope=scope,
            default_enforce_gates=default_enforce_gates,
            known_gate_ids=known_gate_ids,
        )
    if (
        scope == "global"
        and explicit_python is None
        and preserved_python_for_preflight is None
    ):
        normalize_antigravity_python(
            sys.executable,
            scope="global",
            label="default python",
            hint="; pass --python <path-to-python3> to select a supported Python interpreter",
            env=env,
            home=home,
        )
    if compiled_playbook is not None and resolved_plugin_root is not None:
        previous_command_set: set[str] = {
            _validate_safe_entry_name(prev_cmd, "command skill")
            for prev_cmd in previous_command_skills
        }
        effective_state_root = (
            normalized_explicit_state
            if normalized_explicit_state is not None
            else preserved_state_root
        )
        _preflight_rules_md_size(
            destination,
            resolved_plugin_root=resolved_plugin_root,
            playbook=compiled_playbook,
            source_vendored_skills=(validated_skills or []) if include_skills else [],
            previous_command_set=previous_command_set,
            previous_copied_vendored=previous_copied_vendored,
            previous_wrapped_vendored=previous_wrapped_vendored,
            previous_source_roots=previous_source_roots,
            scope=scope,
            include_mcp=include_mcp,
            include_skills=include_skills,
            effective_mode=effective_mode,
            effective_enforce_gates=effective_enforce_gates,
            effective_gates=effective_gates,
            effective_default_role=effective_default_role,
            effective_state_root=effective_state_root,
        )
    return preserved_state_root


def install_antigravity(
    plugin_root: Path,
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    mode: str | None = None,
    enforce_gates: Sequence[str] | None = None,
    default_role: str | None = None,
    reset: bool = False,
    include_mcp: bool = True,
    include_skills: bool = True,
    python: str | None = None,
    state_root: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> AntigravityInstallResult:
    """Install or update PACT as a native Antigravity plugin.

    Global reinstalls preserve ``mode``, ``enforceGates``, ``gates``,
    ``defaultRole``, ``stateRoot``, ``warmSocket``, and pinned ``python`` from
    the existing ``pact-config.json`` unless overridden on the CLI or via
    ``reset=True``. Workspace reinstalls never carry forward any policy field
    from an existing workspace ``pact-config.json``; they always compute fresh
    safe defaults plus explicit CLI arguments.
    """
    raw_plugin_root = _assert_no_unsafe_path_control(plugin_root, "pluginRoot")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_plugin_root):
        raise AntigravityInstallError(
            "pluginRoot must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_note_text(raw_plugin_root)}"
        )
    source = _safe_expanduser(plugin_root, "pluginRoot", env=env, home=home)
    source_text = str(source)
    _assert_no_unsafe_path_control(source_text, "pluginRoot")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in source_text):
        raise AntigravityInstallError(
            "pluginRoot must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_note_text(source_text)}"
        )
    try:
        source_st = os.stat(source)
        source_is_dir = stat.S_ISDIR(source_st.st_mode)
    except (FileNotFoundError, NotADirectoryError):
        source_is_dir = False
    except (OSError, RuntimeError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot inspect pluginRoot {_sanitize_note_text(source)}: {_sanitize_note_text(exc)}"
        ) from exc
    if not source_is_dir:
        raise AntigravityInstallError(
            f"{_sanitize_note_text(source)} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    try:
        resolved_plugin_root = source.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve pluginRoot {_sanitize_note_text(source)}: {_sanitize_note_text(exc)}"
        ) from exc
    resolved_text = str(resolved_plugin_root)
    _assert_no_unsafe_path_control(resolved_text, "pluginRoot")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_text):
        raise AntigravityInstallError(
            "pluginRoot must not contain lone UTF-16 surrogate characters: "
            f"{_sanitize_note_text(resolved_text)}"
        )
    if any(ch != " " and ch.isspace() for ch in resolved_text):
        raise AntigravityInstallError(
            "pluginRoot must not contain non-ASCII-space whitespace: "
            f"{_sanitize_note_text(resolved_text)!r}"
        )
    validated_vendored_skills = _validate_source_plugin_tree(
        resolved_plugin_root, display_source=source
    )

    cleaned_python: str | None = None
    if python is not None:
        cleaned_python = normalize_antigravity_python(
            python,
            scope=scope,
            label="--python",
            env=env,
            home=home,
        )

    if mode is not None and mode not in _MODES:
        raise AntigravityInstallError(
            f"mode must be one of {sorted(_MODES)}, got {mode!r}"
        )
    if default_role is not None and default_role not in _VALID_ROLES:
        raise AntigravityInstallError(
            f"default_role must be one of {sorted(_VALID_ROLES)}, got {default_role!r}"
        )
    normalized_enforce = (
        _normalize_enforce_gates(enforce_gates) if enforce_gates is not None else None
    )

    explicit_state_root: Path | None = None
    if state_root is not None:
        explicit_state_root = _normalize_config_path(
            state_root,
            "stateRoot",
            require_absolute=True,
            env=env,
            home=home,
        )
        _assert_state_root_dir_or_missing(explicit_state_root, "stateRoot")

    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    # BLK-06: verify every intermediate path component and containment BEFORE any read/write.
    destination = _assert_contained_destination(base, rel_parts, action="install")

    manifest_path = destination / MANIFEST_NAME
    _assert_not_symlink(manifest_path, "manifest")

    existing_manifest: dict[str, Any] | None = None
    if _lstat_or_none(manifest_path, "manifest") is not None:
        existing_manifest = _read_and_validate_manifest(
            manifest_path, expected_scope=scope
        )
    elif _is_real_dir_strict(destination, "destination") and _iterdir_strict(
        destination, "destination"
    ):
        raise AntigravityInstallError(
            f"{destination} is not empty and has no {MANIFEST_NAME}; "
            "refusing to overwrite a directory this installer does not own"
        )

    previous_source_roots: list[Path] = [resolved_plugin_root]
    previous_agent_names: list[str] = []
    previous_command_skills: list[str] = []
    previous_wrapped_vendored: set[str] = set()
    previous_copied_vendored: set[str] = set()
    previous_owned_skill_files: dict[str, list[str]] = {}
    has_previous_owned_skill_files = (
        existing_manifest is not None and "ownedSkillFiles" in existing_manifest
    )
    previous_bundled_protocols: list[str] = []
    previous_bundled_references: list[str] = []
    previous_bundled_hooks: list[str] = []
    if existing_manifest is not None:
        prev_source = existing_manifest.get("sourcePlugin")
        if isinstance(prev_source, str) and prev_source.strip():
            previous_source_roots.append(Path(prev_source))
        previous_agent_names = _extract_manifest_str_list(existing_manifest, "agentNames")
        previous_command_skills = _extract_manifest_str_list(
            existing_manifest, "commandSkillNames"
        )
        previous_wrapped_vendored = set(
            _extract_manifest_str_list(existing_manifest, "wrappedVendoredSkillNames")
        )
        previous_copied_vendored = set(
            _extract_manifest_str_list(existing_manifest, "copiedVendoredSkills")
        )
        previous_owned_skill_files = _extract_manifest_file_map(
            existing_manifest, "ownedSkillFiles"
        )
        previous_bundled_protocols = _extract_manifest_str_list(
            existing_manifest, "bundledProtocols"
        )
        previous_bundled_references = _extract_manifest_str_list(
            existing_manifest, "bundledReferences"
        )
        previous_bundled_hooks = _validate_manifest_rel_path_list(
            existing_manifest, "bundledHooks"
        )

    notes: list[str] = []
    default_mode = str(DEFAULT_MODE)
    default_enforce_gates = tuple(DEFAULT_ENFORCE_GATES)
    default_role_value = str(DEFAULT_ROLE)

    config_path = destination / CONFIG_NAME
    # Refuse symlinked pact-config.json unconditionally — even on --reset or
    # when the symlink is dangling (where Path.exists() returns False).
    _assert_not_symlink(config_path, "config")
    preserved = _lstat_or_none(config_path, "config") is not None and not reset

    effective_warm_socket: Path | None = None
    effective_warm_worker: bool = True
    preserved_python: str | None = None
    prior_mode: str | None = None
    if preserved and scope == "workspace":
        # R02-BLK-02: workspace reinstalls NEVER trust or carry forward ANY
        # policy field from an existing workspace pact-config.json. Always
        # compute fresh safe defaults plus explicit CLI arguments.
        effective_mode = mode if mode is not None else default_mode
        effective_enforce_gates = (
            normalized_enforce if normalized_enforce is not None else default_enforce_gates
        )
        effective_gates: dict[str, str] = {}
        effective_default_role = (
            default_role if default_role is not None else default_role_value
        )
        effective_state_root = explicit_state_root
        try:
            existing_raw = _read_existing_config(config_path)
            (
                existing_mode,
                existing_enforce,
                existing_gates,
                existing_role,
                existing_state_root,
                existing_warm_socket,
                existing_python,
                existing_warm_worker,
            ) = _parse_preserved_config(
                existing_raw,
                config_path,
                default_enforce_gates=default_enforce_gates,
                env=env,
                home=home,
                validate_python=False,
            )
        except AntigravityInstallError:
            notes.append(
                "workspace reinstall discarded unreadable existing pact-config.json "
                "and applied fresh defaults"
            )
        else:
            discarded_cli: list[str] = []
            discarded_config_only: list[str] = []
            if mode is None and existing_mode != default_mode:
                discarded_cli.append("mode")
            if normalized_enforce is None and existing_enforce != default_enforce_gates:
                discarded_cli.append("enforceGates")
            if default_role is None and existing_role != default_role_value:
                discarded_cli.append("defaultRole")
            if existing_state_root is not None and explicit_state_root is None:
                discarded_cli.append("stateRoot")
            if (
                existing_python is not None
                and python is None
                and existing_python != _WORKSPACE_DEFAULT_PYTHON
            ):
                discarded_cli.append("python")
            if existing_gates:
                discarded_config_only.append("gates")
            if existing_warm_socket is not None:
                discarded_config_only.append("warmSocket")
            if existing_warm_worker is not True:
                discarded_config_only.append("warmWorker")
            if discarded_cli or discarded_config_only:
                parts: list[str] = []
                if discarded_cli:
                    parts.append(
                        f"{', '.join(discarded_cli)} (pass explicit CLI flags to apply)"
                    )
                if discarded_config_only:
                    parts.append(
                        f"{', '.join(discarded_config_only)} "
                        "(config-only; edit pact-config.json manually if needed)"
                    )
                notes.append(
                    "workspace reinstall did not carry forward existing pact-config.json "
                    f"setting(s): {'; '.join(parts)}"
                )
    elif preserved:
        existing_raw = _read_existing_config(config_path)
        (
            existing_mode,
            existing_enforce,
            existing_gates,
            existing_role,
            existing_state_root,
            existing_warm_socket,
            existing_python,
            existing_warm_worker,
        ) = _parse_preserved_config(
            existing_raw,
            config_path,
            default_enforce_gates=default_enforce_gates,
            env=env,
            home=home,
            validate_python=(cleaned_python is None),
            validate_state_root=(explicit_state_root is None),
        )
        prior_mode = existing_mode
        effective_mode = mode if mode is not None else existing_mode
        if normalized_enforce is not None:
            effective_enforce_gates = normalized_enforce
        else:
            effective_enforce_gates = existing_enforce
        effective_default_role = default_role if default_role is not None else existing_role
        effective_gates = dict(existing_gates)
        if explicit_state_root is not None:
            effective_state_root = explicit_state_root
        elif existing_state_root is not None:
            effective_state_root = _normalize_config_path(
                existing_state_root,
                "stateRoot",
                hint="; run `pact install antigravity --reset` to restore the defaults",
                require_absolute=True,
                env=env,
                home=home,
            )
            _assert_state_root_dir_or_missing(
                effective_state_root,
                "preserved stateRoot",
                hint="; run `pact install antigravity --reset` to restore the defaults",
            )
        else:
            effective_state_root = None

        effective_warm_worker = existing_warm_worker
        if existing_warm_socket is not None:
            effective_warm_socket = _normalize_config_path(
                existing_warm_socket,
                "warmSocket",
                hint="; run `pact install antigravity --reset` to restore the defaults",
                require_absolute=True,
                env=env,
                home=home,
            )
            _validate_preserved_warm_socket(
                effective_warm_socket,
                state_root=effective_state_root,
                warm_worker=effective_warm_worker,
                env=env,
                home=home,
            )
        preserved_python = existing_python
    else:
        effective_mode = mode if mode is not None else default_mode
        effective_enforce_gates = (
            normalized_enforce if normalized_enforce is not None else default_enforce_gates
        )
        effective_gates = {}
        effective_default_role = (
            default_role if default_role is not None else default_role_value
        )
        effective_state_root = explicit_state_root

    known_gate_ids = _known_gate_ids()
    (
        effective_mode,
        effective_enforce_gates,
        effective_gates,
        reconcile_notes,
    ) = _reconcile_effective_policy(
        mode=mode,
        normalized_enforce=normalized_enforce,
        effective_mode=effective_mode,
        effective_enforce_gates=effective_enforce_gates,
        effective_gates=effective_gates,
        prior_mode=prior_mode,
        preserved=preserved,
        scope=scope,
        default_enforce_gates=default_enforce_gates,
        known_gate_ids=known_gate_ids,
    )
    notes.extend(reconcile_notes)

    pact_version = ""
    commit = ""
    harness_root = find_harness_root()
    if harness_root is not None:
        try:
            pin = load_pin(harness_root)
            pact_version = pin.pact_version
            commit = pin.commit
        except VendorError:
            pass

    try:
        playbook = compile_playbook(
            resolved_plugin_root,
            platform="antigravity",
            pact_version=pact_version,
            commit=commit,
        )
    except (PlaybookError, UnicodeDecodeError) as exc:
        raise AntigravityInstallError(
            f"failed to compile playbook: {_sanitize_note_text(exc)}"
        ) from exc

    source_vendored_skills = validated_vendored_skills if include_skills else []
    coverage_counts = _compute_coverage_counts(resolved_plugin_root)
    command_stem_map = _build_command_stem_map(playbook)
    owned_previous_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        existing_manifest,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
    )

    # Pre-flight symlink and type-collision audit on every installer-owned file
    # and subdirectory before writing a single byte so a planted symlink or
    # regular-file collision (R06-N4) cannot corrupt external files or leave a
    # half-written reinstall.
    plugin_json_path = destination / "plugin.json"
    hooks_path = destination / "hooks.json"
    assets_dir = destination / "assets"
    logo_path = assets_dir / "logo.svg"
    scripts_dir = destination / "scripts"
    hook_shim_path = scripts_dir / "pact-hook.py"
    mcp_target_path = destination / "mcp_config.json"
    rules_dir = destination / "rules"
    rules_path = rules_dir / "AGENTS.md"
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    _preflight_destination_entries(
        destination,
        include_mcp=include_mcp,
        include_skills=include_skills,
    )
    _preflight_nested_owned_entries(
        destination,
        resolved_plugin_root=resolved_plugin_root,
        playbook=playbook,
        previous_agent_names=previous_agent_names,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
        previous_copied_vendored=previous_copied_vendored,
        previous_owned_skill_files=previous_owned_skill_files,
        owned_previous_wrapped_commands=owned_previous_wrapped_commands,
        previous_bundled_protocols=previous_bundled_protocols,
        previous_bundled_references=previous_bundled_references,
        previous_bundled_hooks=previous_bundled_hooks,
        previous_source_roots=previous_source_roots,
        include_skills=include_skills,
        validated_vendored_skills=validated_vendored_skills,
        scope=scope,
        command_stem_map=command_stem_map,
    )
    source_protocols_dir = resolved_plugin_root / "protocols"
    source_reference_dir = resolved_plugin_root / "reference"
    source_hooks_dir = resolved_plugin_root / "hooks"
    previous_command_set: set[str] = {
        _validate_safe_entry_name(prev_cmd, "command skill")
        for prev_cmd in previous_command_skills
    }

    # COLD-R86-S2 / COLD-R90-S2: Pre-render and validate MAX_RULE_BYTES for
    # rules/AGENTS.md BEFORE creating or mutating any directory/file on disk
    # (protecting reinstalls where fresh_install=False cannot roll back Steps
    # 1-8a). Keep Step 8b/8c checks as defense-in-depth.
    _preflight_rules_md_size(
        destination,
        resolved_plugin_root=resolved_plugin_root,
        playbook=playbook,
        source_vendored_skills=source_vendored_skills,
        previous_command_set=previous_command_set,
        previous_copied_vendored=previous_copied_vendored,
        previous_wrapped_vendored=previous_wrapped_vendored,
        previous_source_roots=previous_source_roots,
        scope=scope,
        include_mcp=include_mcp,
        include_skills=include_skills,
        effective_mode=effective_mode,
        effective_enforce_gates=effective_enforce_gates,
        effective_gates=effective_gates,
        effective_default_role=effective_default_role,
        effective_state_root=effective_state_root,
        coverage_counts=coverage_counts,
        command_stem_map=command_stem_map,
    )

    detected_checkout_src = _detect_checkout_src()
    if scope == "workspace":
        pinned_python = cleaned_python or _WORKSPACE_DEFAULT_PYTHON
        effective_checkout_src: Path | None = None
        if detected_checkout_src is not None:
            notes.append(
                "workspace install omitted machine-local checkout paths "
                "(_CHECKOUT_SRC/pluginRoot); ensure pact-harness is installed "
                "in the target Python environment (or PYTHONPATH is set) AND "
                "PACT_PLUGIN_ROOT (or a local harness checkout / pact dev link) "
                "is configured"
            )
    else:
        if cleaned_python is not None:
            pinned_python = cleaned_python
        elif preserved_python is not None:
            pinned_python = preserved_python
        else:
            pinned_python = normalize_antigravity_python(
                sys.executable,
                scope="global",
                label="default python",
                hint="; pass --python <path-to-python3> to select a supported Python interpreter",
                env=env,
                home=home,
            )
        effective_checkout_src = detected_checkout_src

    fresh_install = existing_manifest is None
    dest_before_st = _lstat_or_none(destination, "destination")
    destination_existed_before = dest_before_st is not None
    destination_was_empty = (
        dest_before_st is not None
        and stat.S_ISDIR(dest_before_st.st_mode)
        and not _iterdir_strict(destination, "destination")
    )

    destination = _ensure_contained_dirs(base, rel_parts)

    try:
        # MIN-06: write an initial valid manifest early on fresh installs so a
        # mid-install error can never brick retries, and roll back if needed.
        if fresh_install:
            initial_manifest = _build_manifest_payload(
                scope=scope,
                resolved_plugin_root=resolved_plugin_root,
                agents=(),
                command_skills=(),
                vendored_skills_list=(),
                copied_vendored_skills=(),
                owned_skill_files={},
                wrapped_skills=(),
                wrapped_vendored_skills=(),
                bundled_protocols=(),
                bundled_references=(),
                bundled_hooks=(),
                include_mcp=include_mcp,
                include_skills=include_skills,
            )
            _write_text_nofollow(
                manifest_path,
                json.dumps(initial_manifest, indent=2, sort_keys=True) + "\n",
            )

        # 1) assets/logo.svg (plugin.json is written at 8a after skills/ populates generated_commands)
        _ensure_real_dir(assets_dir)
        _write_text_nofollow(logo_path, _PACT_LOGO_SVG)

        # 2) hooks.json at plugin root (NEVER hooks/hooks.json); relative ./scripts/pact-hook.py
        _write_text_nofollow(
            hooks_path,
            json.dumps(_render_hooks_json(pinned_python), indent=2) + "\n",
        )

        # 3) scripts/pact-hook.py (pure-stdlib fail-closed executable shim)
        _ensure_real_dir(scripts_dir)
        _write_text_nofollow(
            hook_shim_path,
            _render_hook_shim(effective_checkout_src),
            mode=0o755,
        )

        # 4) pact-config.json (omit machine-local pluginRoot on workspace scope)
        config_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "mode": effective_mode,
            "enforceGates": list(effective_enforce_gates),
            "gates": dict(sorted(effective_gates.items())),
            "defaultRole": effective_default_role,
            "python": pinned_python,
            "warmWorker": effective_warm_worker,
        }
        if scope == "global":
            config_payload["pluginRoot"] = str(resolved_plugin_root)
        if effective_state_root is not None:
            config_payload["stateRoot"] = str(effective_state_root)
        if effective_warm_socket is not None:
            config_payload["warmSocket"] = str(effective_warm_socket)
        _write_text_nofollow(
            config_path,
            json.dumps(config_payload, indent=2, sort_keys=True) + "\n",
        )

        # 5) mcp_config.json
        mcp_config_path: Path | None = mcp_target_path
        if include_mcp:
            if scope == "global":
                mcp_payload = _render_mcp_config(
                    pinned_python,
                    resolved_plugin_root,
                    scope="global",
                    checkout_src=effective_checkout_src,
                    state_root=effective_state_root,
                )
            else:
                mcp_payload = _render_mcp_config(
                    pinned_python,
                    None,
                    scope="workspace",
                    checkout_src=None,
                    state_root=effective_state_root,
                )
            _write_text_nofollow(
                mcp_config_path,
                json.dumps(mcp_payload, indent=2) + "\n",
            )
        else:
            _assert_not_symlink(mcp_config_path, "MCP config")
            if _is_real_file_strict(mcp_config_path, "MCP config"):
                mcp_config_path.unlink()
            mcp_config_path = None

        # 6) Bundled protocols/ and reference/ (real files, zero symlinks, F-07)
        portable_ws = scope == "workspace"
        bundled_protocols: list[str] = []
        if _stat_is_dir_strict(source_protocols_dir, "protocol source directory"):
            bundled_protocols = _copy_skill_tree(
                source_protocols_dir,
                protocols_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
            )
            _rewrite_bundled_doc_links(
                protocols_dir,
                bundled_protocols,
                resolved_plugin_root=resolved_plugin_root,
                portable_workspace=portable_ws,
                include_skills=include_skills,
                command_stem_map=command_stem_map,
                installed_plugin_dir=destination,
            )
            if previous_bundled_protocols:
                _prune_stale_tracked_files(
                    protocols_dir, previous_bundled_protocols, bundled_protocols
                )
        elif previous_bundled_protocols and _is_real_dir_strict(
            protocols_dir, "protocols directory"
        ):
            _remove_owned_copied_tree(
                protocols_dir,
                previous_bundled_protocols,
                source_roots=previous_source_roots,
                notes=notes,
            )

        bundled_references: list[str] = []
        if _stat_is_dir_strict(source_reference_dir, "reference source directory"):
            bundled_references = _copy_skill_tree(
                source_reference_dir,
                reference_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
            )
            _rewrite_bundled_doc_links(
                reference_dir,
                bundled_references,
                resolved_plugin_root=resolved_plugin_root,
                portable_workspace=portable_ws,
                include_skills=include_skills,
                command_stem_map=command_stem_map,
                installed_plugin_dir=destination,
            )
            if previous_bundled_references:
                _prune_stale_tracked_files(
                    reference_dir, previous_bundled_references, bundled_references
                )
        elif previous_bundled_references and _is_real_dir_strict(
            reference_dir, "reference directory"
        ):
            _remove_owned_copied_tree(
                reference_dir,
                previous_bundled_references,
                source_roots=previous_source_roots,
                notes=notes,
            )

        # 6b) Bundled hooks/**/*.py (real regular files, zero symlinks, R64-C-B1)
        # Copied skill scripts (e.g., skills/pact-memory/scripts/pact_session.py)
        # resolve <plugin_dir>/hooks on sys.path to import shared.* and pin_caps.
        bundled_hooks: list[str] = []
        if include_skills and _stat_is_dir_strict(
            source_hooks_dir, "hooks source directory"
        ):
            bundled_hooks = _copy_skill_tree(
                source_hooks_dir,
                hooks_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                file_filter=_is_python_rel_path,
                reject_source_symlinks=True,
            )
            if bundled_hooks:
                if previous_bundled_hooks:
                    _prune_stale_tracked_files(
                        hooks_dir, previous_bundled_hooks, bundled_hooks
                    )
            elif previous_bundled_hooks and _is_real_dir_strict(
                hooks_dir, "hooks directory"
            ):
                _remove_owned_copied_tree(
                    hooks_dir,
                    previous_bundled_hooks,
                    source_roots=previous_source_roots,
                    notes=notes,
                )
        elif previous_bundled_hooks and _is_real_dir_strict(
            hooks_dir, "hooks directory"
        ):
            _remove_owned_copied_tree(
                hooks_dir,
                previous_bundled_hooks,
                source_roots=previous_source_roots,
                notes=notes,
            )

        # 7) agents/<persona.name>.md (+ prune stale owned agents on upgrade)
        _ensure_real_dir(agents_dir)
        has_bundled_protocols = bool(bundled_protocols)
        has_bundled_references = bool(bundled_references)
        agent_platform_notes = (
            playbook.platform_notes
            if (
                include_mcp
                and include_skills
                and has_bundled_protocols
                and has_bundled_references
                and effective_state_root is None
            )
            else antigravity_platform_notes(
                include_mcp=include_mcp,
                include_skills=include_skills,
                has_bundled_protocols=has_bundled_protocols,
                has_bundled_references=has_bundled_references,
                state_root=effective_state_root,
            )
        )
        generated_agents: list[str] = []
        for persona in playbook.personas:
            agent_name = _validate_safe_entry_name(persona.name, "agent")
            agent_path = agents_dir / f"{agent_name}.md"
            relativized_persona = Persona(
                name=persona.name,
                description=persona.description,
                body=_relativize_plugin_refs(
                    persona.body,
                    resolved_plugin_root,
                    portable_workspace=portable_ws,
                    installed_plugin_dir=destination,
                    include_skills=include_skills,
                    link_depth=1,
                    command_stem_map=command_stem_map,
                ),
                source=persona.source,
                metadata=persona.metadata,
            )
            _write_text_nofollow(
                agent_path,
                _render_agent_md(
                    relativized_persona,
                    platform_notes=agent_platform_notes,
                    include_mcp=include_mcp,
                    include_skills=include_skills,
                    has_bundled_protocols=has_bundled_protocols,
                    state_root=effective_state_root,
                ),
            )
            generated_agents.append(agent_name)
        generated_agent_set = set(generated_agents)
        for prev_agent in previous_agent_names:
            validated_agent = _validate_safe_entry_name(prev_agent, "agent")
            if validated_agent not in generated_agent_set:
                stale_agent = agents_dir / f"{validated_agent}.md"
                if _is_real_file_strict(stale_agent, "agent file"):
                    stale_agent.unlink()

        # 8) skills/ (zero symlinks: real copied vendored skills + compiled command skills)
        copied_vendored: list[str] = []
        owned_skill_files: dict[str, list[str]] = {}
        skipped_skills: list[str] = []
        generated_commands: list[str] = []
        wrapped_command_skills: list[str] = []
        wrapped_vendored_skills: list[str] = []
        wrapped_vendored_refs: dict[str, str] = {}
        source_vendored_full_ref_names: dict[str, str] = {}

        if include_skills:
            _ensure_real_dir(skills_dir)

            current_vendored_names: set[str] = set()
            for skill_name, resolved_skill_dir in source_vendored_skills:
                current_vendored_names.add(skill_name)
                source_vendored_full_ref_names[skill_name] = _vendored_skill_full_ref_name(
                    resolved_skill_dir
                )
                dest_entry = skills_dir / skill_name

                is_tracked_copied = skill_name in previous_copied_vendored
                is_legacy_wrapped = _is_owned_wrapped_vendored_dir(
                    dest_entry,
                    skill_name,
                    previous_wrapped_vendored,
                    previous_source_roots,
                )

                dest_st = _lstat_or_none(dest_entry, "vendored skill")
                if dest_st is not None:
                    if stat.S_ISLNK(dest_st.st_mode):
                        if _is_owned_skill_link(dest_entry, previous_source_roots):
                            dest_entry.unlink()
                        else:
                            skipped_skills.append(skill_name)
                            notes.append(
                                f"{_sanitize_note_text(dest_entry)} is a link this installer does not own; left alone"
                            )
                            continue
                    elif not stat.S_ISDIR(dest_st.st_mode):
                        skipped_skills.append(skill_name)
                        notes.append(
                            f"{_sanitize_note_text(dest_entry)} already exists and is not a directory; left alone"
                        )
                        continue
                    elif not is_tracked_copied and not is_legacy_wrapped:
                        skipped_skills.append(skill_name)
                        notes.append(
                            f"{_sanitize_note_text(dest_entry)} already exists and is not owned by this installer; "
                            "left alone"
                        )
                        continue

                skill_md_path = _resolve_contained_asset(
                    resolved_skill_dir / "SKILL.md", resolved_skill_dir
                )
                skill_md_bytes, _ = _read_regular_file_bytes(
                    skill_md_path, allow_verified_symlink=False
                )
                try:
                    skill_md_text = skill_md_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise AntigravityInstallError(
                        f"vendored skill file {skill_md_path} is not valid UTF-8: {exc}"
                    ) from exc
                def _skill_md_transform(
                    text: str,
                    rel_depth: int = 0,
                    *,
                    _skill_name: str = skill_name,
                ) -> str:
                    return _transform_vendored_skill_md(
                        text,
                        skill_name=_skill_name,
                        destination=destination,
                        scope=scope,
                        resolved_plugin_root=resolved_plugin_root,
                        command_stem_map=command_stem_map,
                        rel_depth=rel_depth,
                    )

                rewritten_skill_md_text = _skill_md_transform(skill_md_text, 0)
                front, body = split_frontmatter(rewritten_skill_md_text)
                needs_wrap = len(rewritten_skill_md_text.encode("utf-8")) > MAX_SKILL_BODY_BYTES

                prev_files = previous_owned_skill_files.get(skill_name, ())
                if not needs_wrap:
                    if is_legacy_wrapped:
                        _remove_owned_wrapped_vendored_skill(
                            dest_entry, previous_source_roots, notes
                        )
                    written = _copy_skill_tree(
                        resolved_skill_dir,
                        dest_entry,
                        containment_root=resolved_skill_dir,
                        previous_source_roots=previous_source_roots,
                        md_transform=_skill_md_transform,
                    )
                    if prev_files:
                        _prune_stale_tracked_files(dest_entry, prev_files, written)
                    copied_vendored.append(skill_name)
                    owned_skill_files[skill_name] = written
                else:
                    full_ref_rel = f"references/{source_vendored_full_ref_names[skill_name]}"
                    allow_existing_full_ref = (
                        full_ref_rel in set(prev_files)
                        or (
                            skill_name in previous_wrapped_vendored
                            and skill_name not in previous_owned_skill_files
                        )
                    )
                    written = _install_wrapped_vendored_skill(
                        source_skill_dir=resolved_skill_dir,
                        dest_skill_dir=dest_entry,
                        skill_name=skill_name,
                        frontmatter=front,
                        body=body,
                        previous_source_roots=previous_source_roots,
                        previous_tracked_files=prev_files,
                        command_stem_map=command_stem_map,
                        md_transform=_skill_md_transform,
                        portable_workspace=portable_ws,
                        wrapped_ref_out=wrapped_vendored_refs,
                        allow_existing_full_ref=allow_existing_full_ref,
                    )
                    copied_vendored.append(skill_name)
                    wrapped_vendored_skills.append(skill_name)
                    owned_skill_files[skill_name] = written

            # Prune stale vendored skills (copied dirs, legacy symlinks & legacy wrapped dirs).
            for prev_copied in sorted(previous_copied_vendored):
                validated_copied = _validate_safe_entry_name(prev_copied, "vendored skill")
                if validated_copied not in current_vendored_names:
                    _remove_owned_copied_tree(
                        skills_dir / validated_copied,
                        previous_owned_skill_files.get(prev_copied, ()),
                        source_roots=previous_source_roots,
                        notes=notes,
                        allow_untracked_fallback=not has_previous_owned_skill_files,
                    )
            for prev_wrapped in sorted(previous_wrapped_vendored):
                validated_wrapped = _validate_safe_entry_name(prev_wrapped, "vendored skill")
                if validated_wrapped not in current_vendored_names:
                    stale_wrapped = skills_dir / validated_wrapped
                    if _is_owned_wrapped_vendored_dir(
                        stale_wrapped,
                        validated_wrapped,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    ):
                        _remove_owned_wrapped_vendored_skill(
                            stale_wrapped, previous_source_roots, notes
                        )
            for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
                if entry.name not in current_vendored_names and _is_owned_skill_link(
                    entry, previous_source_roots
                ):
                    entry.unlink()

            current_command_names: set[str] = set()
            for command in playbook.commands:
                cmd_name = _validate_safe_entry_name(command.name, "command skill")
                current_command_names.add(cmd_name)
                cmd_dir = skills_dir / cmd_name
                is_owned_cmd = cmd_name in previous_command_set
                cmd_st = _lstat_or_none(cmd_dir, "command skill directory")
                if not is_owned_cmd and cmd_st is not None:
                    skipped_skills.append(cmd_name)
                    safe_cmd_dir = _sanitize_note_text(cmd_dir)
                    if stat.S_ISLNK(cmd_st.st_mode):
                        notes.append(
                            f"{safe_cmd_dir} is a link this installer does not own; left alone"
                        )
                    elif not stat.S_ISDIR(cmd_st.st_mode):
                        notes.append(
                            f"{safe_cmd_dir} already exists and is not a directory; left alone"
                        )
                    else:
                        notes.append(
                            f"{safe_cmd_dir} already exists and is not owned by this installer; "
                            "left alone"
                        )
                    continue
                _ensure_real_dir(cmd_dir)
                skill_relativized_body = _relativize_plugin_refs(
                    command.body,
                    resolved_plugin_root,
                    portable_workspace=portable_ws,
                    installed_plugin_dir=destination,
                    link_depth=2,
                    command_stem_map=command_stem_map,
                )
                skill_depth_body = _rewrite_command_sibling_links(
                    skill_relativized_body,
                    command_stem_map=command_stem_map,
                    parent_prefix="../",
                )
                relativized_cmd = Command(
                    name=command.name,
                    description=command.description,
                    argument_hint=command.argument_hint,
                    body=skill_depth_body,
                    source=command.source,
                )
                rendered_skill_md, full_ref_body = _render_command_skill_md(
                    relativized_cmd,
                    portable_plugin_root_note=(
                        portable_ws and "${PACT_PLUGIN_ROOT}" in skill_depth_body
                    ),
                )
                if full_ref_body is not None:
                    _audit_wrapped_skill_target(
                        cmd_dir,
                        full_ref_name="full.md",
                        is_command=True,
                        previous_source_roots=previous_source_roots,
                        allow_existing_regular_file=(
                            cmd_name in owned_previous_wrapped_commands
                        ),
                    )
                    refs_dir = cmd_dir / "references"
                    _ensure_real_dir(refs_dir)
                    full_ref_path = refs_dir / "full.md"
                    full_ref_relativized = _relativize_plugin_refs(
                        command.body,
                        resolved_plugin_root,
                        portable_workspace=portable_ws,
                        installed_plugin_dir=destination,
                        link_depth=3,
                        command_stem_map=command_stem_map,
                    )
                    full_ref_disk_body = _rewrite_command_sibling_links(
                        full_ref_relativized.lstrip("\n"),
                        command_stem_map=command_stem_map,
                        parent_prefix="../../",
                    )
                    if full_ref_disk_body and not full_ref_disk_body.endswith("\n"):
                        full_ref_disk_body += "\n"
                    _write_text_nofollow(full_ref_path, full_ref_disk_body)
                    needs_plugin_root_note = (
                        portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_disk_body
                    )
                    wrapper_md = _render_wrapped_skill_md(
                        name=cmd_name,
                        description=command.description.strip() or f"PACT {cmd_name} command",
                        full_body=full_ref_body,
                        full_ref_rel="references/full.md",
                        portable_plugin_root_note=needs_plugin_root_note,
                        full_ref_bytes=len(full_ref_disk_body.encode("utf-8")),
                    )
                    _write_text_nofollow(cmd_dir / "SKILL.md", wrapper_md)
                    wrapped_command_skills.append(cmd_name)
                else:
                    _write_text_nofollow(cmd_dir / "SKILL.md", rendered_skill_md)
                    stale_refs = cmd_dir / "references"
                    if (
                        cmd_name in owned_previous_wrapped_commands
                        and _is_real_dir_strict(stale_refs, "command skill references directory")
                    ):
                        stale_full = stale_refs / "full.md"
                        if _is_real_file_strict(stale_full, "command skill full reference"):
                            stale_full.unlink()
                        if not any(stale_refs.iterdir()):
                            stale_refs.rmdir()
                generated_commands.append(cmd_name)

            # Prune stale command skills removed in a newer PACT version.
            for prev_cmd in sorted(previous_command_set):
                if prev_cmd not in current_command_names:
                    _remove_owned_command_skill(
                        skills_dir / prev_cmd,
                        notes,
                        remove_full_ref=(prev_cmd in owned_previous_wrapped_commands),
                    )
        else:
            if _is_real_dir_strict(skills_dir, "skills directory"):
                for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
                    if _is_owned_skill_link(entry, previous_source_roots):
                        entry.unlink()
                for prev_copied in sorted(previous_copied_vendored):
                    validated_copied = _validate_safe_entry_name(prev_copied, "vendored skill")
                    _remove_owned_copied_tree(
                        skills_dir / validated_copied,
                        previous_owned_skill_files.get(prev_copied, ()),
                        source_roots=previous_source_roots,
                        notes=notes,
                        allow_untracked_fallback=not has_previous_owned_skill_files,
                    )
                for prev_wrapped in sorted(previous_wrapped_vendored):
                    validated_wrapped = _validate_safe_entry_name(
                        prev_wrapped, "vendored skill"
                    )
                    wrapped_dir = skills_dir / validated_wrapped
                    if _is_owned_wrapped_vendored_dir(
                        wrapped_dir,
                        validated_wrapped,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    ):
                        _remove_owned_wrapped_vendored_skill(
                            wrapped_dir, previous_source_roots, notes
                        )
                for cmd_name in sorted(previous_command_set):
                    _remove_owned_command_skill(
                        skills_dir / cmd_name,
                        notes,
                        remove_full_ref=(cmd_name in owned_previous_wrapped_commands),
                    )
                if not any(skills_dir.iterdir()):
                    skills_dir.rmdir()
            notes.append("skills skipped (--no-skills)")

        for note in playbook.notes:
            notes.append(f"playbook note: {_sanitize_note_text(note)}")
        for warning in playbook.warnings:
            notes.append(f"playbook warning: {_sanitize_note_text(warning)}")

        # 8a) plugin.json (rendered after skills/ so suggestedPrompts only lists installed commands)
        _write_text_nofollow(
            plugin_json_path,
            json.dumps(
                _render_plugin_json(
                    installed_commands=generated_commands,
                    include_skills=include_skills,
                    include_mcp=include_mcp,
                ),
                indent=2,
            )
            + "\n",
        )

        # 8b) rules/AGENTS.md (rendered after skills/ so packaged counts reflect actual installed skills)
        rules_text = _render_rules_md(
            mode=effective_mode,
            enforce_gates=effective_enforce_gates,
            gates=effective_gates,
            default_role=effective_default_role,
            include_mcp=include_mcp,
            coverage_counts=coverage_counts,
            agent_count=len(generated_agents),
            specialist_count=sum(
                1 for agent_name in generated_agents if agent_name != "pact-orchestrator"
            ),
            command_count=len(generated_commands),
            vendored_skill_count=len(copied_vendored),
            workflow_commands=generated_commands,
            scope=scope,
            skipped_skill_count=len(skipped_skills),
            include_skills=include_skills,
            has_bundled_hooks=bool(bundled_hooks),
            has_bundled_references=bool(bundled_references),
            has_bundled_protocols=bool(bundled_protocols),
            state_root=effective_state_root,
        )
        rules_bytes = len(rules_text.encode("utf-8"))
        if rules_bytes > MAX_RULE_BYTES:
            raise AntigravityInstallError(
                f"generated rules/AGENTS.md is {rules_bytes} UTF-8 bytes, exceeding "
                f"MAX_RULE_BYTES ({MAX_RULE_BYTES})"
            )
        _ensure_real_dir(rules_dir)
        _write_text_nofollow(rules_path, rules_text)

        # 8c) R43-C-N1 / R44-C-B2 / R44-C-S1 / R44-C-N1: retarget #anchor links pointing at
        # split SKILL.md stubs to references/full*.md strictly across installer-owned Markdown
        # files (including rules/AGENTS.md written in 8b, excluding unowned/skipped user files).
        if include_skills:
            wrapped_skill_refs: dict[str, str] = {
                cmd_name: "references/full.md" for cmd_name in wrapped_command_skills
            }
            for vend_name in wrapped_vendored_skills:
                wrapped_skill_refs[vend_name] = wrapped_vendored_refs.get(
                    vend_name, "references/full.md"
                )
            if wrapped_skill_refs:
                owned_md_files: list[Path] = []
                for rel_proto in bundled_protocols:
                    if rel_proto.endswith(".md"):
                        owned_md_files.append(protocols_dir / rel_proto)
                for rel_ref in bundled_references:
                    if rel_ref.endswith(".md"):
                        owned_md_files.append(reference_dir / rel_ref)
                for agent_name in generated_agents:
                    owned_md_files.append(agents_dir / f"{agent_name}.md")
                for vend_name in copied_vendored:
                    for rel_skill_file in owned_skill_files.get(vend_name, ()):
                        if rel_skill_file.endswith(".md"):
                            owned_md_files.append(skills_dir / vend_name / rel_skill_file)
                for cmd_name in generated_commands:
                    owned_md_files.append(skills_dir / cmd_name / "SKILL.md")
                    if cmd_name in wrapped_command_skills:
                        owned_md_files.append(skills_dir / cmd_name / "references" / "full.md")
                owned_md_files.append(rules_path)
                _retarget_split_skill_anchors(
                    destination,
                    wrapped_skill_refs=wrapped_skill_refs,
                    owned_md_files=owned_md_files,
                    owned_skill_names=set(copied_vendored) | set(generated_commands),
                    owned_skill_files=owned_skill_files,
                    wrapped_command_skills=wrapped_command_skills,
                    wrapped_vendored_skills=wrapped_vendored_skills,
                    command_skill_names=generated_commands,
                    command_stem_map=command_stem_map,
                    portable_workspace=portable_ws,
                    previous_source_roots=previous_source_roots,
                    source_vendored_full_ref_names=source_vendored_full_ref_names,
                    previous_owned_skill_files=previous_owned_skill_files,
                    previous_wrapped_vendored=previous_wrapped_vendored,
                    owned_previous_wrapped_commands=owned_previous_wrapped_commands,
                )
                post_rules_bytes = len(rules_path.read_bytes())
                if post_rules_bytes > MAX_RULE_BYTES:
                    raise AntigravityInstallError(
                        f"retargeted rules/AGENTS.md is {post_rules_bytes} UTF-8 bytes, "
                        f"exceeding MAX_RULE_BYTES ({MAX_RULE_BYTES})"
                    )

        # 9) .pact-antigravity.json manifest (final complete inventory)
        manifest = _build_manifest_payload(
            scope=scope,
            resolved_plugin_root=resolved_plugin_root,
            agents=generated_agents,
            command_skills=generated_commands,
            vendored_skills_list=copied_vendored,
            copied_vendored_skills=copied_vendored,
            owned_skill_files=owned_skill_files,
            wrapped_skills=wrapped_command_skills + wrapped_vendored_skills,
            wrapped_vendored_skills=wrapped_vendored_skills,
            bundled_protocols=bundled_protocols,
            bundled_references=bundled_references,
            bundled_hooks=bundled_hooks,
            owned_assets=(LOGO_REL_PATH,),
            include_mcp=include_mcp,
            include_skills=include_skills,
        )
        _write_text_nofollow(
            manifest_path,
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    except BaseException:
        dest_rb_mode = _lstat_mode(destination)
        if fresh_install and dest_rb_mode is not None and stat.S_ISDIR(dest_rb_mode):
            if not destination_existed_before:
                shutil.rmtree(destination, ignore_errors=True)
            elif destination_was_empty:
                for child in list(destination.iterdir()):
                    try:
                        child_rb_mode = _lstat_mode(child)
                        if child_rb_mode is None or not stat.S_ISDIR(child_rb_mode):
                            child.unlink()
                        else:
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass
        raise

    return AntigravityInstallResult(
        scope=scope,
        plugin_dir=destination,
        config_path=config_path,
        hooks_path=hooks_path,
        mcp_config_path=mcp_config_path,
        rules_path=rules_path,
        mode=effective_mode,
        enforce_gates=effective_enforce_gates,
        default_role=effective_default_role,
        gates=dict(sorted(effective_gates.items())),
        state_root=effective_state_root,
        warm_socket=effective_warm_socket,
        agents=tuple(generated_agents),
        command_skills=tuple(generated_commands),
        vendored_skills=tuple(copied_vendored),
        skipped_skills=tuple(skipped_skills),
        notes=tuple(notes),
    )


def uninstall_antigravity(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> AntigravityUninstallResult:
    """Remove an Antigravity plugin directory created by this installer.

    Refuses symlinked ancestors/targets and unverified or cross-scope manifests,
    and preserves user-owned entries inside ``skills/`` rather than blindly
    deleting them with ``shutil.rmtree``.
    """
    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    # BLK-06: verify ancestor symlink containment BEFORE any existence check or delete.
    destination = _assert_contained_destination(base, rel_parts, action="uninstall")

    dest_st = _lstat_or_none(destination, "destination", action="uninstall")
    if dest_st is None:
        raise AntigravityInstallError(
            f"{destination} does not exist; nothing installed to remove"
        )
    if not stat.S_ISDIR(dest_st.st_mode):
        raise AntigravityInstallError(
            f"{destination} is not a directory; refusing to remove"
        )

    manifest_path = destination / MANIFEST_NAME
    manifest_st = _lstat_or_none(manifest_path, "manifest", action="uninstall")
    if manifest_st is None or stat.S_ISLNK(manifest_st.st_mode) or not stat.S_ISREG(manifest_st.st_mode):
        raise AntigravityInstallError(
            f"{destination} has no {MANIFEST_NAME}; "
            "refusing to remove a directory that is not ours"
        )
    loaded = _read_and_validate_manifest(manifest_path, expected_scope=scope)
    if loaded.get("installed") is False:
        raise AntigravityInstallError(
            f"{destination} has no installed PACT plugin "
            "(only preserved non-installer entries remain)"
        )

    notes: list[str] = []
    source_roots: list[Path] = []
    prev_source = loaded.get("sourcePlugin")
    if isinstance(prev_source, str) and prev_source.strip():
        source_roots.append(Path(prev_source))

    has_agent_names_field = "agentNames" in loaded
    has_owned_skill_files_field = "ownedSkillFiles" in loaded
    (
        owned_asset_names,
        owned_agents,
        owned_copied_vendored,
        owned_wrapped_vendored,
        owned_commands,
        owned_skill_files,
        owned_protocols,
        owned_references,
        owned_hooks,
    ) = _validate_uninstall_manifest_entries(loaded)
    owned_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        loaded,
        previous_command_skills=owned_commands,
        previous_wrapped_vendored=owned_wrapped_vendored,
    )

    # Remove installer-owned root files (never follow symlinks).
    for root_file in ("plugin.json", "hooks.json", CONFIG_NAME, "mcp_config.json"):
        file_path = destination / root_file
        file_mode = _lstat_mode(file_path)
        if file_mode is not None and stat.S_ISREG(file_mode):
            file_path.unlink()

    # FUT-04: remove installer-owned assets (assets/logo.svg) while preserving user files.
    assets_dir = destination / "assets"
    assets_mode = _lstat_mode(assets_dir)
    if assets_mode is not None and stat.S_ISDIR(assets_mode):
        for safe_asset in owned_asset_names:
            asset_file = assets_dir / safe_asset
            asset_mode = _lstat_mode(asset_file)
            if asset_mode is not None and stat.S_ISREG(asset_mode):
                asset_file.unlink()
        if not any(assets_dir.iterdir()):
            assets_dir.rmdir()

    # Remove scripts/pact-hook.py (+ any runtime bytecode cache)
    scripts_dir = destination / "scripts"
    scripts_mode = _lstat_mode(scripts_dir)
    if scripts_mode is not None and stat.S_ISDIR(scripts_mode):
        shim = scripts_dir / "pact-hook.py"
        shim_mode = _lstat_mode(shim)
        if shim_mode is None or not stat.S_ISLNK(shim_mode):
            if shim_mode is not None and stat.S_ISREG(shim_mode):
                shim.unlink()
            _unlink_bytecode_for_py(shim)
        if not any(scripts_dir.iterdir()):
            scripts_dir.rmdir()

    # Remove rules/AGENTS.md
    rules_dir = destination / "rules"
    rules_mode = _lstat_mode(rules_dir)
    if rules_mode is not None and stat.S_ISDIR(rules_mode):
        rules_file = rules_dir / "AGENTS.md"
        rules_file_mode = _lstat_mode(rules_file)
        if rules_file_mode is not None and stat.S_ISREG(rules_file_mode):
            rules_file.unlink()
        if not any(rules_dir.iterdir()):
            rules_dir.rmdir()

    # Remove owned agents/*.md
    agents_dir = destination / "agents"
    agents_mode = _lstat_mode(agents_dir)
    if agents_mode is not None and stat.S_ISDIR(agents_mode):
        if has_agent_names_field:
            for safe_name in owned_agents:
                agent_file = agents_dir / f"{safe_name}.md"
                agent_mode = _lstat_mode(agent_file)
                if agent_mode is not None and stat.S_ISREG(agent_mode):
                    agent_file.unlink()
        else:
            for agent_file in sorted(agents_dir.glob("*.md")):
                agent_mode = _lstat_mode(agent_file)
                if agent_mode is not None and stat.S_ISREG(agent_mode):
                    agent_file.unlink()
        if not any(agents_dir.iterdir()):
            agents_dir.rmdir()

    # Remove bundled protocols/ and reference/ while preserving user-added files.
    protocols_dir = destination / "protocols"
    protocols_mode = _lstat_mode(protocols_dir) if owned_protocols else None
    if owned_protocols and protocols_mode is not None and stat.S_ISDIR(protocols_mode):
        _remove_owned_copied_tree(
            protocols_dir,
            owned_protocols,
            source_roots=source_roots,
            notes=notes,
        )
    reference_dir = destination / "reference"
    reference_mode = _lstat_mode(reference_dir) if owned_references else None
    if owned_references and reference_mode is not None and stat.S_ISDIR(reference_mode):
        _remove_owned_copied_tree(
            reference_dir,
            owned_references,
            source_roots=source_roots,
            notes=notes,
        )
    hooks_dir = destination / "hooks"
    hooks_mode = _lstat_mode(hooks_dir) if owned_hooks else None
    if owned_hooks and hooks_mode is not None and stat.S_ISDIR(hooks_mode):
        _remove_owned_copied_tree(
            hooks_dir,
            owned_hooks,
            source_roots=source_roots,
            notes=notes,
        )

    # MIN-04 & F-01: remove only installer-owned skills (copied + legacy links + wrapped + commands)
    # and preserve user-owned skills.
    skills_dir = destination / "skills"
    skills_mode = _lstat_mode(skills_dir)
    if skills_mode is not None and stat.S_ISDIR(skills_mode):
        for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
            if _is_owned_skill_link(entry, source_roots):
                entry.unlink()
        for safe_name in sorted(set(owned_copied_vendored)):
            _remove_owned_copied_tree(
                skills_dir / safe_name,
                owned_skill_files.get(safe_name, ()),
                source_roots=source_roots,
                notes=notes,
                allow_untracked_fallback=not has_owned_skill_files_field,
            )
        for safe_name in sorted(owned_wrapped_vendored):
            wrapped_dir = skills_dir / safe_name
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, safe_name, owned_wrapped_vendored, source_roots
            ):
                _remove_owned_wrapped_vendored_skill(wrapped_dir, source_roots, notes)
        for safe_name in owned_commands:
            _remove_owned_command_skill(
                skills_dir / safe_name,
                notes,
                remove_full_ref=(safe_name in owned_wrapped_commands),
            )
        remaining_skills = sorted(entry.name for entry in skills_dir.iterdir())
        if not remaining_skills:
            skills_dir.rmdir()
        else:
            safe_skills = [
                _sanitize_note_text(name) or "<unprintable>" for name in remaining_skills
            ]
            notes.append(
                f"preserved user-owned skills in {_sanitize_note_text(skills_dir)}: "
                f"{', '.join(safe_skills)}"
            )

    remaining_root = sorted(
        entry.name for entry in destination.iterdir() if entry.name != MANIFEST_NAME
    )
    if not remaining_root:
        manifest_path.unlink()
        destination.rmdir()
    else:
        # Cold r02 S5: retain a valid empty ownership manifest when user-owned
        # entries keep destination non-empty so future reinstalls succeed cleanly
        # without touching the user's preserved skills.
        stub_manifest = _build_manifest_payload(
            scope=scope,
            resolved_plugin_root=prev_source.strip() if isinstance(prev_source, str) else "",
            agents=(),
            command_skills=(),
            vendored_skills_list=(),
            wrapped_skills=(),
            wrapped_vendored_skills=(),
            include_mcp=False,
            include_skills=False,
            installed=False,
        )
        _write_text_nofollow(
            manifest_path,
            json.dumps(stub_manifest, indent=2, sort_keys=True) + "\n",
        )
        safe_root = [
            _sanitize_note_text(name) or "<unprintable>" for name in remaining_root
        ]
        notes.append(
            f"left {_sanitize_note_text(destination)} intact with empty ownership manifest because "
            f"non-installer entries remain: {', '.join(safe_root)}"
        )

    return AntigravityUninstallResult(
        scope=scope,
        plugin_dir=destination,
        removed=True,
        manifest=loaded,
        notes=tuple(notes),
    )
