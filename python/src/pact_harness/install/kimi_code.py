"""Reversible per-user installation for the native Kimi Code adapter."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import tomllib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from ..errors import PactHarnessError
from ..paths import (
    find_harness_root,
    resolve_kimi_code_home,
    resolve_plugin_root,
    resolve_python,
    resolve_state_root,
)

PLUGIN_ID = "pact-harness"
PLUGIN_MANIFEST = "kimi.plugin.json"
OWNERSHIP_NAME = "kimi-code-install.json"
OWNERSHIP_SCHEMA = 1
MODES = frozenset({"shadow", "enforce"})
SUPPORTED_CLI = "2.10.0"
SUPPORTED_DESKTOP = "1.7.0"
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_ASSET_BYTES = 32 * 1024 * 1024
_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
_EXCLUDED_SOURCE_DIRS = frozenset({".git", "__pycache__", "fixtures", "tests"})
_HOST_IDENTITY_VARS = ("KIMI_CODE_SESSION_ID", "KIMI_CODE_WORKSPACE_ID")
_HOST_LIMITATIONS = (
    "Kimi fails open if a hook cannot launch or times out; enforced shims must return an explicit deny",
    "serialize PACT specialists because parallel subagent frames lack deterministic agent identity",
    "TaskCompleted is advisory through TurnStarted notifications; TeammateIdle has no clean host bridge",
    "SubagentStop is observation-only; ordinary print mode may omit Stop and SessionEnd",
    "plugin slash-command execution is unverified outside the interactive TUI on Kimi 2.10.0",
)


class KimiCodeInstallError(PactHarnessError):
    """An install, uninstall, or health check could not be completed safely."""


@dataclass(frozen=True, slots=True)
class KimiInstallResult:
    mode: str
    kimi_home: Path
    state_root: Path
    plugin_root: Path
    manifest_path: Path
    python: str
    installed: int
    preserved: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": "kimi-code",
            "mode": self.mode,
            "kimi_home": str(self.kimi_home),
            "state_root": str(self.state_root),
            "plugin_root": str(self.plugin_root),
            "manifest_path": str(self.manifest_path),
            "python": self.python,
            "installed": self.installed,
            "preserved": list(self.preserved),
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class KimiUninstallResult:
    kimi_home: Path
    state_root: Path
    plugin_root: Path
    removed: int
    preserved: tuple[str, ...] = ()
    activation_removed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": "kimi-code",
            "kimi_home": str(self.kimi_home),
            "state_root": str(self.state_root),
            "plugin_root": str(self.plugin_root),
            "removed": self.removed,
            "preserved": list(self.preserved),
            "activation_removed": self.activation_removed,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _absolute(path: Path) -> Path:
    expanded = Path(path).expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded
    return Path(os.path.abspath(expanded))


def _parts(relative: str | PurePosixPath) -> tuple[str, ...]:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise KimiCodeInstallError(f"unsafe relative path: {relative!s}")
    return pure.parts


def _ensure_root(path: Path) -> int:
    target = _absolute(path)
    if target.is_symlink():
        raise KimiCodeInstallError(f"refusing symlinked install root: {target}")
    try:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise KimiCodeInstallError(f"cannot create install root {target}: {exc}") from exc
    try:
        return os.open(target, _DIR_FLAGS)
    except OSError as exc:
        raise KimiCodeInstallError(f"cannot safely open install root {target}: {exc}") from exc


def _open_root(path: Path) -> int:
    target = _absolute(path)
    if target.is_symlink():
        raise KimiCodeInstallError(f"refusing symlinked root: {target}")
    try:
        return os.open(target, _DIR_FLAGS)
    except OSError as exc:
        raise KimiCodeInstallError(f"cannot safely open {target}: {exc}") from exc


def _open_dir(root_fd: int, relative: str | PurePosixPath, *, create: bool = False) -> int:
    fd = os.dup(root_fd)
    try:
        for part in _parts(relative):
            try:
                next_fd = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, mode=0o700, dir_fd=fd)
                next_fd = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except Exception:
        os.close(fd)
        raise


def _parent_dir(root_fd: int, relative: str, *, create: bool = False) -> tuple[int, str]:
    parts = _parts(relative)
    parent = PurePosixPath(*parts[:-1])
    fd = os.dup(root_fd) if len(parts) == 1 else _open_dir(root_fd, parent, create=create)
    return fd, parts[-1]


def _read_bytes(root_fd: int, relative: str, *, limit: int = MAX_ASSET_BYTES) -> bytes:
    parent_fd, name = _parent_dir(root_fd, relative)
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=parent_fd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise KimiCodeInstallError(f"not a regular file: {relative}")
            if info.st_size > limit:
                raise KimiCodeInstallError(f"file exceeds the {limit}-byte limit: {relative}")
            chunks: list[bytes] = []
            remaining = limit + 1
            while remaining:
                chunk = os.read(fd, min(1024 * 1024, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
            if len(data) > limit:
                raise KimiCodeInstallError(f"file exceeds the {limit}-byte limit: {relative}")
            return data
        finally:
            os.close(fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise KimiCodeInstallError(f"cannot safely read {relative}: {exc}") from exc
    finally:
        os.close(parent_fd)


def _write_bytes(root_fd: int, relative: str, data: bytes, *, mode: int = 0o600) -> None:
    parent_fd, name = _parent_dir(root_fd, relative, create=True)
    temporary = f".pact-tmp-{uuid.uuid4().hex}"
    fd: int | None = None
    try:
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            mode,
            dir_fd=parent_fd,
        )
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fchmod(fd, mode)
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        os.fsync(parent_fd)
    except OSError as exc:
        raise KimiCodeInstallError(f"cannot atomically write {relative}: {exc}") from exc
    finally:
        if fd is not None:
            os.close(fd)
        try:
            os.unlink(temporary, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        except OSError:
            pass
        os.close(parent_fd)


def _unlink(root_fd: int, relative: str) -> None:
    parent_fd, name = _parent_dir(root_fd, relative)
    try:
        os.unlink(name, dir_fd=parent_fd)
    except FileNotFoundError:
        pass
    finally:
        os.close(parent_fd)


def _tree(root_fd: int) -> tuple[dict[str, os.stat_result], set[str]]:
    files: dict[str, os.stat_result] = {}
    directories: set[str] = set()

    def walk(fd: int, prefix: PurePosixPath) -> None:
        try:
            entries = list(os.scandir(fd))
        except OSError as exc:
            raise KimiCodeInstallError(f"cannot enumerate install tree {prefix}: {exc}") from exc
        for entry in sorted(entries, key=lambda item: item.name):
            relative = prefix / entry.name
            if entry.name in _EXCLUDED_SOURCE_DIRS and not prefix.parts:
                continue
            if entry.is_symlink():
                raise KimiCodeInstallError(f"refusing symlink in managed tree: {relative}")
            if entry.is_dir(follow_symlinks=False):
                directories.add(relative.as_posix())
                child_fd = os.open(entry.name, _DIR_FLAGS, dir_fd=fd)
                try:
                    walk(child_fd, relative)
                finally:
                    os.close(child_fd)
                continue
            if not entry.is_file(follow_symlinks=False):
                raise KimiCodeInstallError(f"refusing non-regular managed asset: {relative}")
            files[relative.as_posix()] = entry.stat(follow_symlinks=False)

    walk(root_fd, PurePosixPath())
    return files, directories


def _copy_tree(source_fd: int, destination_fd: int) -> None:
    files, _ = _tree(source_fd)
    for relative, info in files.items():
        _write_bytes(
            destination_fd,
            relative,
            _read_bytes(source_fd, relative),
            mode=stat.S_IMODE(info.st_mode),
        )


def _remove_tree(root_fd: int, relative: str) -> None:
    parent_fd, name = _parent_dir(root_fd, relative)
    try:
        try:
            fd = os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
        except FileNotFoundError:
            return
        try:
            files, directories = _tree(fd)
            for child in files:
                _unlink(fd, child)
            for child in sorted(directories, key=lambda item: len(PurePosixPath(item).parts), reverse=True):
                child_parent, child_name = _parent_dir(fd, child)
                try:
                    os.rmdir(child_name, dir_fd=child_parent)
                except FileNotFoundError:
                    pass
                finally:
                    os.close(child_parent)
        finally:
            os.close(fd)
        os.rmdir(name, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def _load_json(root_fd: int, relative: str, *, missing: Any = None) -> Any:
    try:
        raw = _read_bytes(root_fd, relative, limit=MAX_JSON_BYTES)
    except FileNotFoundError:
        return missing
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KimiCodeInstallError(f"invalid JSON in {relative}: {exc}") from exc


def _json_bytes(document: Any) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve_adapter_source(source: Path | None) -> Path:
    if source is not None:
        candidate = _absolute(source)
    else:
        root = find_harness_root()
        if root is None:
            raise KimiCodeInstallError(
                "harness root not found; run from a full checkout or pass --adapter-root"
            )
        candidate = root / "adapters" / "kimi-code"
    if candidate.is_symlink() or not candidate.is_dir():
        raise KimiCodeInstallError(f"Kimi adapter source is not a real directory: {candidate}")
    if not (candidate / PLUGIN_MANIFEST).is_file():
        raise KimiCodeInstallError(f"Kimi adapter manifest missing: {candidate / PLUGIN_MANIFEST}")
    return candidate


def _resolve_roots(
    kimi_home: Path | None,
    state_root: Path | None,
    env: Mapping[str, str] | None,
) -> tuple[Path, Path]:
    environ = os.environ if env is None else env
    kimi = _absolute(kimi_home) if kimi_home is not None else _absolute(resolve_kimi_code_home(env=environ))
    state = (
        _absolute(state_root)
        if state_root is not None
        else _absolute(resolve_state_root(adapter="kimi-code", env=environ).path)
    )
    if kimi == state or kimi in state.parents or state in kimi.parents:
        raise KimiCodeInstallError(
            f"KIMI_CODE_HOME and PACT_HOME must be distinct, non-nested roots: {kimi}, {state}"
        )
    return kimi, state


def scrubbed_environment(
    values: Mapping[str, str] | None = None,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build an allowlisted child environment with no inherited host identity."""
    base = os.environ if base_env is None else base_env
    allowed = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")
    result = {name: base[name] for name in allowed if base.get(name)}
    result.update(
        {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }
    )
    if values:
        result.update({str(key): str(value) for key, value in values.items()})
    for name in _HOST_IDENTITY_VARS:
        result.pop(name, None)
    return result


def _hook_environment(
    *,
    python: str,
    kimi_home: Path,
    state_root: Path,
    pact_plugin_root: Path,
    pythonpath: Path,
    mode: str,
) -> dict[str, str]:
    socket_path = state_root / "pact-harness" / "kimi-code.sock"
    return {
        "PACT_PYTHON": python,
        "PACT_HOME": str(state_root),
        "CLAUDE_CONFIG_DIR": str(state_root),
        "KIMI_CODE_HOME": str(kimi_home),
        "PACT_ADAPTER": "kimi-code",
        "PACT_PLUGIN_ROOT": str(pact_plugin_root),
        "PACT_KIMI_MODE": mode,
        "PACT_KIMI_SOCKET": str(socket_path),
        "PYTHONPATH": str(pythonpath),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
    }


def _hook_command(command: str, environment: Mapping[str, str]) -> str:
    try:
        arguments = shlex.split(command)
    except ValueError as exc:
        raise KimiCodeInstallError(f"invalid hook command {command!r}: {exc}") from exc
    if not arguments or arguments[0] not in {"python", "python3", "python3.12"}:
        raise KimiCodeInstallError(f"hook command must start with Python 3: {command!r}")
    if not any(argument.endswith("pact_kimi_hook.py") for argument in arguments[1:]):
        raise KimiCodeInstallError(f"hook command does not invoke pact_kimi_hook.py: {command!r}")
    assignments = [f"{name}={value}" for name, value in environment.items()]
    invocation = [environment["PACT_PYTHON"], *arguments[1:]]
    if "-P" not in invocation:
        invocation.insert(1, "-P")
    if "-S" not in invocation:
        invocation.insert(2, "-S")
    rendered = ["/usr/bin/env", "-i", *assignments, *invocation]
    return shlex.join(rendered)


def _render_plugin_manifest(
    source: Mapping[str, Any],
    environment: Mapping[str, str],
) -> dict[str, Any]:
    if source.get("name") != PLUGIN_ID:
        raise KimiCodeInstallError(f"Kimi plugin name must be {PLUGIN_ID!r}")
    hooks = source.get("hooks")
    if not isinstance(hooks, list) or not hooks:
        raise KimiCodeInstallError("Kimi plugin manifest must declare hooks")
    rendered = dict(source)
    rendered_hooks: list[dict[str, Any]] = []
    for hook in hooks:
        if not isinstance(hook, Mapping) or not isinstance(hook.get("command"), str):
            raise KimiCodeInstallError("every Kimi hook must be an object with a command")
        event = hook.get("event")
        if not isinstance(event, str) or not event:
            raise KimiCodeInstallError("every Kimi hook must name an event")
        updated = dict(hook)
        updated["command"] = _hook_command(hook["command"], environment)
        rendered_hooks.append(updated)
    rendered["hooks"] = rendered_hooks
    servers = source.get("mcpServers")
    if not isinstance(servers, Mapping) or not isinstance(servers.get("pact"), Mapping):
        raise KimiCodeInstallError("Kimi plugin manifest must declare the pact MCP server")
    rendered_servers = {str(name): dict(value) for name, value in servers.items() if isinstance(value, Mapping)}
    pact = rendered_servers["pact"]
    if pact.get("command") not in {"python", "python3", "python3.12"}:
        raise KimiCodeInstallError("the pact MCP server must use Python 3")
    arguments = pact.get("args")
    if not isinstance(arguments, list) or not all(isinstance(item, str) for item in arguments):
        raise KimiCodeInstallError("the pact MCP server args must be a string array")
    pact["command"] = environment["PACT_PYTHON"]
    pact["args"] = list(arguments)
    for flag in ("-P", "-S"):
        if flag not in pact["args"]:
            pact["args"].insert(0, flag)
    existing_env = pact.get("env", {})
    if not isinstance(existing_env, Mapping):
        raise KimiCodeInstallError("the pact MCP server env must be an object")
    pact["env"] = {**existing_env, **environment}
    rendered_servers["pact"] = pact
    rendered["mcpServers"] = rendered_servers
    return rendered


def _activation(document: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if document is None:
        return {"version": 1, "plugins": []}, []
    if not isinstance(document, dict) or not isinstance(document.get("plugins"), list):
        raise KimiCodeInstallError("plugins/installed.json has an invalid shape")
    plugins = document["plugins"]
    if not all(isinstance(entry, dict) for entry in plugins):
        raise KimiCodeInstallError("plugins/installed.json contains a non-object plugin entry")
    return dict(document), list(plugins)


def _read_ownership(state_fd: int) -> dict[str, Any] | None:
    relative = f"pact-harness/{OWNERSHIP_NAME}"
    document = _load_json(state_fd, relative)
    if document is None:
        return None
    if not isinstance(document, dict) or document.get("schemaVersion") != OWNERSHIP_SCHEMA:
        raise KimiCodeInstallError(f"unsupported ownership manifest: {relative}")
    if document.get("platform") != "kimi-code" or not isinstance(document.get("files"), dict):
        raise KimiCodeInstallError(f"invalid ownership manifest: {relative}")
    for path, entry in document["files"].items():
        if not isinstance(path, str) or not isinstance(entry, dict):
            raise KimiCodeInstallError(f"invalid ownership file entry in {relative}")
        _parts(path)
        if not isinstance(entry.get("sha256"), str) or not entry["sha256"]:
            raise KimiCodeInstallError(f"invalid ownership hash for {path}")
    return document


def _validate_ownership_roots(ownership: Mapping[str, Any], kimi: Path, state: Path) -> None:
    if ownership.get("kimiHome") != str(kimi) or ownership.get("stateRoot") != str(state):
        raise KimiCodeInstallError(
            "ownership manifest belongs to different Kimi/PACT roots; use its original environment"
        )


def _swap_directories(managed_fd: int, staging: str, target: str, backup: str | None) -> None:
    if backup is not None:
        os.rename(target, backup, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
    try:
        os.rename(staging, target, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
    except Exception:
        if backup is not None:
            os.rename(backup, target, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
        raise


def install_kimi_code(
    *,
    source: Path | None = None,
    kimi_home: Path | None = None,
    state_root: Path | None = None,
    mode: str | None = None,
    python: str | None = None,
    env: Mapping[str, str] | None = None,
) -> KimiInstallResult:
    """Install or update the managed plugin, preserving user-modified assets."""
    if mode is not None and mode not in MODES:
        raise KimiCodeInstallError(f"mode must be one of {', '.join(sorted(MODES))}")
    environ = dict(os.environ if env is None else env)
    if python:
        environ["PACT_PYTHON"] = python
    resolution = resolve_python(env=environ)
    if resolution.runtime is None:
        raise KimiCodeInstallError("Python >= 3.12 is required for the Kimi adapter")
    runtime = resolution.runtime.executable
    source_root = _resolve_adapter_source(source)
    kimi, state = _resolve_roots(kimi_home, state_root, environ)
    pact_plugin = resolve_plugin_root(env=environ)
    if pact_plugin is None:
        raise KimiCodeInstallError("vendored PACT plugin root is unresolved")
    pythonpath = Path(__file__).resolve().parents[2]

    kimi_fd = _ensure_root(kimi)
    state_fd = _ensure_root(state)
    try:
        os.fchmod(state_fd, 0o700)
    except OSError as exc:
        os.close(state_fd)
        os.close(kimi_fd)
        raise KimiCodeInstallError(f"cannot secure PACT_HOME {state}: {exc}") from exc
    source_fd = _open_root(source_root)
    staging_name = f".{PLUGIN_ID}.staging-{uuid.uuid4().hex}"
    backup_name = f".{PLUGIN_ID}.backup-{uuid.uuid4().hex}"
    managed_relative = "plugins/managed"
    target_relative = f"{managed_relative}/{PLUGIN_ID}"
    installed_relative = "plugins/installed.json"
    ownership_relative = f"pact-harness/{OWNERSHIP_NAME}"
    managed_fd: int | None = None
    staging_fd: int | None = None
    target_fd: int | None = None
    old_installed_bytes: bytes | None = None
    old_ownership_bytes: bytes | None = None
    swapped = False
    had_target = False
    try:
        old_ownership = _read_ownership(state_fd)
        if old_ownership is not None:
            _validate_ownership_roots(old_ownership, kimi, state)
        if mode is None:
            previous_mode = old_ownership.get("mode") if old_ownership is not None else None
            mode = previous_mode if previous_mode in MODES else "shadow"
        environment = _hook_environment(
            python=runtime,
            kimi_home=kimi,
            state_root=state,
            pact_plugin_root=pact_plugin,
            pythonpath=pythonpath,
            mode=mode,
        )
        try:
            old_installed_bytes = _read_bytes(kimi_fd, installed_relative, limit=MAX_JSON_BYTES)
        except FileNotFoundError:
            old_installed_bytes = None
        old_ownership_bytes = (
            _read_bytes(state_fd, ownership_relative, limit=MAX_JSON_BYTES)
            if old_ownership is not None
            else None
        )
        installed_document, plugins = _activation(
            json.loads(old_installed_bytes) if old_installed_bytes is not None else None
        )
        existing_records = [entry for entry in plugins if entry.get("id") == PLUGIN_ID]
        managed_fd = _open_dir(kimi_fd, managed_relative, create=True)
        try:
            target_fd = os.open(PLUGIN_ID, _DIR_FLAGS, dir_fd=managed_fd)
        except FileNotFoundError:
            target_fd = None
        if old_ownership is None and (target_fd is not None or existing_records):
            raise KimiCodeInstallError(
                f"foreign Kimi plugin target {kimi / target_relative}; refusing to overwrite it"
            )
        if target_fd is not None:
            had_target = True
        source_files, _ = _tree(source_fd)
        source_manifest = _load_json(source_fd, PLUGIN_MANIFEST)
        if not isinstance(source_manifest, Mapping):
            raise KimiCodeInstallError("kimi.plugin.json must contain an object")
        rendered_manifest = _render_plugin_manifest(source_manifest, environment)
        source_bytes = {
            relative: (
                _json_bytes(rendered_manifest)
                if relative == PLUGIN_MANIFEST
                else _read_bytes(source_fd, relative)
            )
            for relative in source_files
        }
        current_files: dict[str, os.stat_result] = {}
        if target_fd is not None:
            current_files, _ = _tree(target_fd)
        old_files = old_ownership["files"] if old_ownership is not None else {}
        if not all(isinstance(key, str) and isinstance(value, dict) for key, value in old_files.items()):
            raise KimiCodeInstallError("ownership manifest files must be path/object entries")

        staging_fd = _open_dir(kimi_fd, f"{managed_relative}/{staging_name}", create=True)
        if target_fd is not None:
            _copy_tree(target_fd, staging_fd)
        new_entries: dict[str, dict[str, Any]] = {}
        preserved: list[str] = []
        for relative, data in source_bytes.items():
            old_entry = old_files.get(relative)
            current_info = current_files.get(relative)
            current_hash = None
            if current_info is not None and target_fd is not None:
                current_hash = _sha(_read_bytes(target_fd, relative))
            user_modified = False
            if current_info is not None:
                if old_entry is None:
                    user_modified = current_hash != _sha(data)
                else:
                    user_modified = current_hash != old_entry.get("sha256")
            if user_modified:
                preserved.append(relative)
                new_entries[relative] = {
                    "sha256": current_hash,
                    "sourceSha256": _sha(data),
                    "modified": True,
                }
                continue
            info = source_files[relative]
            _write_bytes(staging_fd, relative, data, mode=stat.S_IMODE(info.st_mode))
            new_entries[relative] = {"sha256": _sha(data), "sourceSha256": _sha(data)}
        for relative, old_entry in old_files.items():
            if relative in source_bytes or relative not in current_files or target_fd is None:
                continue
            current_hash = _sha(_read_bytes(target_fd, relative))
            if current_hash == old_entry.get("sha256"):
                _unlink(staging_fd, relative)
            else:
                preserved.append(relative)
                new_entries[relative] = {
                    "sha256": current_hash,
                    "sourceSha256": old_entry.get("sourceSha256"),
                    "modified": True,
                    "removedFromSource": True,
                }
        if target_fd is not None:
            os.close(target_fd)
            target_fd = None
        os.close(staging_fd)
        staging_fd = None
        os.close(managed_fd)
        managed_fd = None
        managed_fd = _open_dir(kimi_fd, managed_relative)
        _swap_directories(managed_fd, staging_name, PLUGIN_ID, backup_name if had_target else None)
        swapped = True

        timestamp = _now()
        previous_record = existing_records[0] if existing_records else {}
        record = {
            **previous_record,
            "id": PLUGIN_ID,
            "root": str(kimi / target_relative),
            "source": "local",
            "origin": "unknown",
            "enabled": True,
            "installedAt": previous_record.get("installedAt", timestamp),
            "updatedAt": timestamp,
        }
        updated_plugins = [entry for entry in plugins if entry.get("id") != PLUGIN_ID]
        updated_plugins.append(record)
        installed_document["version"] = 1
        installed_document["plugins"] = updated_plugins
        _write_bytes(kimi_fd, installed_relative, _json_bytes(installed_document))
        ownership = {
            "schemaVersion": OWNERSHIP_SCHEMA,
            "platform": "kimi-code",
            "pluginId": PLUGIN_ID,
            "kimiHome": str(kimi),
            "stateRoot": str(state),
            "pluginRoot": str(kimi / target_relative),
            "pactPluginRoot": str(pact_plugin),
            "python": runtime,
            "pythonpath": str(pythonpath),
            "mode": mode,
            "socket": environment["PACT_KIMI_SOCKET"],
            "source": str(source_root),
            "installedAt": old_ownership.get("installedAt", timestamp) if old_ownership else timestamp,
            "updatedAt": timestamp,
            "files": new_entries,
        }
        _write_bytes(state_fd, ownership_relative, _json_bytes(ownership))
        if had_target:
            _remove_tree(kimi_fd, f"{managed_relative}/{backup_name}")
        notes = ["restart Kimi Code or run /plugins reload to activate the managed plugin"]
        if preserved:
            notes.append("user-modified plugin files were preserved; review them before relying on new behavior")
        return KimiInstallResult(
            mode=mode,
            kimi_home=kimi,
            state_root=state,
            plugin_root=kimi / target_relative,
            manifest_path=state / ownership_relative,
            python=runtime,
            installed=len(new_entries),
            preserved=tuple(sorted(preserved)),
            notes=tuple(notes),
        )
    except (KimiCodeInstallError, OSError, ValueError) as exc:
        try:
            if swapped:
                if managed_fd is None:
                    managed_fd = _open_dir(kimi_fd, managed_relative)
                failed_name = f".{PLUGIN_ID}.failed-{uuid.uuid4().hex}"
                os.rename(PLUGIN_ID, failed_name, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                if had_target:
                    os.rename(backup_name, PLUGIN_ID, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                _remove_tree(kimi_fd, f"{managed_relative}/{failed_name}")
            if old_installed_bytes is not None:
                _write_bytes(kimi_fd, installed_relative, old_installed_bytes)
            else:
                _unlink(kimi_fd, installed_relative)
            if old_ownership_bytes is not None:
                _write_bytes(state_fd, ownership_relative, old_ownership_bytes)
            else:
                _unlink(state_fd, ownership_relative)
        except Exception as rollback_exc:
            raise KimiCodeInstallError(
                f"install failed ({exc}); rollback also failed ({rollback_exc})"
            ) from exc
        if isinstance(exc, KimiCodeInstallError):
            raise
        raise KimiCodeInstallError(f"Kimi install failed: {exc}") from exc
    finally:
        if target_fd is not None:
            os.close(target_fd)
        if staging_fd is not None:
            os.close(staging_fd)
        if managed_fd is not None:
            os.close(managed_fd)
        os.close(source_fd)
        os.close(state_fd)
        os.close(kimi_fd)


def uninstall_kimi_code(
    *,
    kimi_home: Path | None = None,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> KimiUninstallResult:
    """Remove only unchanged owned files and the adapter's activation record."""
    environ = os.environ if env is None else env
    kimi, state = _resolve_roots(kimi_home, state_root, environ)
    kimi_fd = _ensure_root(kimi)
    state_fd = _ensure_root(state)
    managed_relative = "plugins/managed"
    target_relative = f"{managed_relative}/{PLUGIN_ID}"
    installed_relative = "plugins/installed.json"
    ownership_relative = f"pact-harness/{OWNERSHIP_NAME}"
    staging_name = f".{PLUGIN_ID}.uninstall-{uuid.uuid4().hex}"
    backup_name = f".{PLUGIN_ID}.backup-{uuid.uuid4().hex}"
    managed_fd: int | None = None
    staging_fd: int | None = None
    swapped = False
    had_target = False
    old_installed_bytes: bytes | None = None
    ownership_bytes: bytes | None = None
    try:
        ownership = _read_ownership(state_fd)
        installed_document, plugins = _activation(_load_json(kimi_fd, installed_relative))
        records = [entry for entry in plugins if entry.get("id") == PLUGIN_ID]
        managed_fd = _open_dir(kimi_fd, managed_relative, create=True)
        try:
            target_fd = os.open(PLUGIN_ID, _DIR_FLAGS, dir_fd=managed_fd)
        except FileNotFoundError:
            target_fd = None
        if ownership is None:
            if target_fd is not None or records:
                raise KimiCodeInstallError("refusing to uninstall a foreign Kimi plugin")
            return KimiUninstallResult(kimi, state, kimi / target_relative, 0)
        _validate_ownership_roots(ownership, kimi, state)
        old_installed_bytes = _read_bytes(kimi_fd, installed_relative, limit=MAX_JSON_BYTES)
        ownership_bytes = _read_bytes(state_fd, ownership_relative, limit=MAX_JSON_BYTES)
        removed = 0
        preserved: list[str] = []
        if target_fd is not None:
            had_target = True
            current_files, _ = _tree(target_fd)
            staging_fd = _open_dir(kimi_fd, f"{managed_relative}/{staging_name}", create=True)
            _copy_tree(target_fd, staging_fd)
            for relative, entry in ownership["files"].items():
                if relative not in current_files:
                    continue
                current_hash = _sha(_read_bytes(target_fd, relative))
                if entry.get("modified") is True or current_hash != entry.get("sha256"):
                    preserved.append(relative)
                    continue
                _unlink(staging_fd, relative)
                removed += 1
            remaining_files, remaining_directories = _tree(staging_fd)
            for relative in sorted(
                remaining_directories,
                key=lambda item: len(PurePosixPath(item).parts),
                reverse=True,
            ):
                parent_fd, name = _parent_dir(staging_fd, relative)
                try:
                    try:
                        os.rmdir(name, dir_fd=parent_fd)
                    except OSError:
                        pass
                finally:
                    os.close(parent_fd)
            os.close(target_fd)
            target_fd = None
            os.close(staging_fd)
            staging_fd = None
            os.close(managed_fd)
            managed_fd = None
            managed_fd = _open_dir(kimi_fd, managed_relative)
            os.rename(PLUGIN_ID, backup_name, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
            try:
                if remaining_files:
                    os.rename(staging_name, PLUGIN_ID, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                else:
                    _remove_tree(kimi_fd, f"{managed_relative}/{staging_name}")
            except Exception:
                os.rename(backup_name, PLUGIN_ID, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                raise
            swapped = True
        installed_document["plugins"] = [entry for entry in plugins if entry.get("id") != PLUGIN_ID]
        _write_bytes(kimi_fd, installed_relative, _json_bytes(installed_document))
        _unlink(state_fd, ownership_relative)
        if had_target:
            _remove_tree(kimi_fd, f"{managed_relative}/{backup_name}")
        return KimiUninstallResult(
            kimi_home=kimi,
            state_root=state,
            plugin_root=kimi / target_relative,
            removed=removed,
            preserved=tuple(sorted(preserved)),
            activation_removed=bool(records),
        )
    except (KimiCodeInstallError, OSError, ValueError) as exc:
        try:
            if swapped:
                if managed_fd is None:
                    managed_fd = _open_dir(kimi_fd, managed_relative)
                try:
                    os.rename(PLUGIN_ID, staging_name, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                except FileNotFoundError:
                    pass
                os.rename(backup_name, PLUGIN_ID, src_dir_fd=managed_fd, dst_dir_fd=managed_fd)
                _remove_tree(kimi_fd, f"{managed_relative}/{staging_name}")
            if old_installed_bytes is not None:
                _write_bytes(kimi_fd, installed_relative, old_installed_bytes)
            if ownership_bytes is not None:
                _write_bytes(state_fd, ownership_relative, ownership_bytes)
        except Exception as rollback_exc:
            raise KimiCodeInstallError(
                f"uninstall failed ({exc}); rollback also failed ({rollback_exc})"
            ) from exc
        if isinstance(exc, KimiCodeInstallError):
            raise
        raise KimiCodeInstallError(f"Kimi uninstall failed: {exc}") from exc
    finally:
        if "target_fd" in locals() and target_fd is not None:
            os.close(target_fd)
        if staging_fd is not None:
            os.close(staging_fd)
        if managed_fd is not None:
            os.close(managed_fd)
        os.close(state_fd)
        os.close(kimi_fd)


def _doctor_error(errors: list[str], message: str) -> None:
    errors.append(f"kimi_code: {message}")


def _probe_cli(
    kimi: Path,
    state: Path,
    env: Mapping[str, str],
) -> dict[str, Any]:
    override = (env.get("KIMI_CLI") or "").strip()
    executable = override or shutil.which("kimi")
    if not executable:
        default = Path.home() / ".kimi-code" / "bin" / "kimi"
        executable = str(default) if default.is_file() else ""
    result: dict[str, Any] = {"executable": executable or None, "version": None, "config_ok": False}
    if not executable:
        result["error"] = "Kimi CLI 2.10.0 was not found; set KIMI_CLI"
        return result
    child_env = scrubbed_environment(
        {
            "KIMI_CODE_HOME": str(kimi),
            "PACT_HOME": str(state),
            "CLAUDE_CONFIG_DIR": str(state),
        },
        base_env=env,
    )
    try:
        version = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
            env=child_env,
        )
        config = subprocess.run(
            [executable, "doctor", "config"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
            env=child_env,
            cwd=kimi,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        result["error"] = f"Kimi CLI probe failed: {exc}"
        return result
    result["version"] = (version.stdout or version.stderr).strip().splitlines()[-1:] or [""]
    result["version"] = result["version"][0]
    result["config_ok"] = config.returncode == 0
    if version.returncode != 0:
        result["error"] = "kimi --version failed"
    elif result["version"] != SUPPORTED_CLI:
        result["error"] = f"unsupported Kimi CLI {result['version']!r}; expected {SUPPORTED_CLI}"
    elif config.returncode != 0:
        detail = " ".join((config.stderr or config.stdout).split())[:240]
        result["error"] = f"kimi doctor config failed: {detail or config.returncode}"
    return result


def _desktop_payload() -> dict[str, Any]:
    info = Path("/Applications/Kimi Code.app/Contents/Info.plist")
    payload: dict[str, Any] = {"version": None, "supported": None}
    if not info.is_file():
        payload["note"] = "Desktop 1.7.0 was not probed on this host"
        return payload
    try:
        with info.open("rb") as handle:
            document = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException) as exc:
        payload["error"] = f"cannot read Desktop Info.plist: {exc}"
        return payload
    version = document.get("CFBundleShortVersionString")
    payload["version"] = version
    payload["supported"] = version == SUPPORTED_DESKTOP
    if not payload["supported"]:
        payload["error"] = f"unsupported Desktop {version!r}; expected {SUPPORTED_DESKTOP}"
    return payload


def _mcp_probe(plugin_root: Path, server: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    command = server.get("command")
    arguments = server.get("args", [])
    if not isinstance(command, str) or not isinstance(arguments, list):
        return {"ok": False, "error": "pact MCP command/args are invalid"}
    child_env = scrubbed_environment(server.get("env") if isinstance(server.get("env"), Mapping) else {}, base_env=env)
    child_env["KIMI_PLUGIN_ROOT"] = str(plugin_root)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    try:
        completed = subprocess.run(
            [command, *[str(item) for item in arguments]],
            input="".join(json.dumps(item) + "\n" for item in requests),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
            cwd=plugin_root,
            env=child_env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"MCP process failed: {exc}"}
    responses: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            responses.append(value)
    tools: list[str] = []
    initialized = any(item.get("id") == 1 and isinstance(item.get("result"), dict) for item in responses)
    for item in responses:
        if item.get("id") == 2 and isinstance(item.get("result"), dict):
            listed = item["result"].get("tools")
            if isinstance(listed, list):
                tools = [tool.get("name") for tool in listed if isinstance(tool, dict) and isinstance(tool.get("name"), str)]
    ok = completed.returncode == 0 and initialized and bool(tools)
    result: dict[str, Any] = {"ok": ok, "initialized": initialized, "tools": sorted(tools)}
    if not ok:
        detail = " ".join(completed.stderr.split())[:240]
        result["error"] = f"MCP initialize/tools/list failed: {detail or completed.returncode}"
    return result


def _warm_probe(ownership: Mapping[str, Any], plugin_root: Path, env: Mapping[str, str]) -> dict[str, Any]:
    python = ownership.get("python")
    if not isinstance(python, str) or not python:
        return {"ok": False, "error": "warm health interpreter is not configured"}
    try:
        environment = _hook_environment(
            python=python,
            kimi_home=Path(str(ownership["kimiHome"])),
            state_root=Path(str(ownership["stateRoot"])),
            pact_plugin_root=Path(str(ownership["pactPluginRoot"])),
            pythonpath=Path(str(ownership["pythonpath"])),
            mode=str(ownership["mode"]),
        )
    except (KeyError, TypeError) as exc:
        return {"ok": False, "error": f"warm health environment is incomplete: {exc}"}
    child_env = scrubbed_environment(environment, base_env=env)
    child_env["KIMI_PLUGIN_ROOT"] = str(plugin_root)
    script = plugin_root / "hooks" / "pact_kimi_hook.py"
    try:
        completed = subprocess.run(
            [python, "-P", "-S", str(script), "--health"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            check=False,
            cwd=plugin_root,
            env=child_env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"warm health process failed: {exc}"}
    try:
        receipt = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"warm health returned malformed JSON: {exc}"}
    worker = receipt.get("worker") if isinstance(receipt, dict) else None
    ok = (
        completed.returncode == 0
        and isinstance(receipt, dict)
        and receipt.get("status") == "ok"
        and receipt.get("transport") == "warm"
        and isinstance(worker, dict)
        and worker.get("status") == "ok"
    )
    result = {"ok": ok, "receipt": receipt}
    if not ok:
        detail = receipt.get("error") if isinstance(receipt, dict) else None
        result["error"] = f"warm worker health failed: {detail or completed.returncode}"
    return result


def doctor_kimi_code(
    *,
    kimi_home: Path | None = None,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    probe_host: bool = True,
) -> dict[str, Any]:
    """Inspect activation, assets, configuration, hooks, MCP, and host limits."""
    environ = os.environ if env is None else env
    errors: list[str] = []
    warnings: list[str] = []
    notes = list(_HOST_LIMITATIONS)
    try:
        kimi, state = _resolve_roots(kimi_home, state_root, environ)
    except KimiCodeInstallError as exc:
        return {
            "installed": False,
            "errors": [f"kimi_code: {exc}"],
            "warnings": [],
            "notes": notes,
            "host_limitations": list(_HOST_LIMITATIONS),
        }
    payload: dict[str, Any] = {
        "installed": False,
        "kimi_home": str(kimi),
        "state_root": str(state),
        "plugin_root": str(kimi / "plugins" / "managed" / PLUGIN_ID),
        "activation": {"enabled": False},
        "coverage": {},
        "gates": {},
        "tool_claims": {},
        "config": {},
        "python": {},
        "host": {},
        "host_limitations": list(_HOST_LIMITATIONS),
        "errors": errors,
        "warnings": warnings,
        "notes": notes,
    }
    try:
        kimi_fd = _open_root(kimi)
        state_fd = _open_root(state)
    except KimiCodeInstallError as exc:
        _doctor_error(errors, str(exc))
        return payload
    try:
        try:
            ownership = _read_ownership(state_fd)
        except (KimiCodeInstallError, OSError) as exc:
            _doctor_error(errors, str(exc))
            return payload
        if ownership is None:
            _doctor_error(errors, f"not installed; missing {state / 'pact-harness' / OWNERSHIP_NAME}")
            return payload
        payload["installed"] = True
        payload["mode"] = ownership.get("mode")
        _validate_ownership_roots(ownership, kimi, state)
        if ownership.get("mode") not in MODES:
            _doctor_error(errors, "ownership manifest has an invalid mode")
        plugin_root = Path(str(ownership.get("pluginRoot")))
        expected_root = kimi / "plugins" / "managed" / PLUGIN_ID
        if plugin_root != expected_root:
            _doctor_error(errors, f"managed plugin root drift: {plugin_root} != {expected_root}")
        plugin_fd = _open_root(plugin_root)
        try:
            manifest = _load_json(plugin_fd, PLUGIN_MANIFEST)
            if not isinstance(manifest, dict):
                raise KimiCodeInstallError("managed kimi.plugin.json is not an object")
            files, _ = _tree(plugin_fd)
            for relative, entry in ownership["files"].items():
                if relative not in files:
                    _doctor_error(errors, f"owned plugin file is missing: {relative}")
                    continue
                actual = _sha(_read_bytes(plugin_fd, relative))
                if actual != entry.get("sha256"):
                    _doctor_error(errors, f"owned plugin file changed outside the manifest: {relative}")
                if entry.get("modified"):
                    warnings.append(f"kimi_code: user-modified plugin file preserved: {relative}")
            _, plugins = _activation(_load_json(kimi_fd, "plugins/installed.json"))
            records = [entry for entry in plugins if entry.get("id") == PLUGIN_ID]
            enabled = (
                len(records) == 1
                and records[0].get("enabled") is True
                and records[0].get("root") == str(expected_root)
            )
            payload["activation"] = {"enabled": enabled, "records": len(records)}
            if not enabled:
                _doctor_error(errors, "managed plugin is absent, disabled, duplicated, or has the wrong root")
            config_path = kimi / "config.toml"
            try:
                raw_config = _read_bytes(kimi_fd, "config.toml", limit=MAX_JSON_BYTES)
            except FileNotFoundError:
                raw_config = None
            if raw_config is None:
                payload["config"] = {"path": str(config_path), "present": False, "valid": True}
            else:
                try:
                    tomllib.loads(raw_config.decode("utf-8"))
                except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                    _doctor_error(errors, f"invalid config.toml: {exc}")
                    payload["config"] = {"path": str(config_path), "present": True, "valid": False}
                else:
                    payload["config"] = {"path": str(config_path), "present": True, "valid": True}
            hooks = manifest.get("hooks")
            events = sorted({hook.get("event") for hook in hooks if isinstance(hook, dict) and isinstance(hook.get("event"), str)}) if isinstance(hooks, list) else []
            payload["coverage"] = {"events": events, "registrations": len(hooks) if isinstance(hooks, list) else 0}
            if not isinstance(hooks, list) or not hooks:
                _doctor_error(errors, "managed plugin declares no hooks")
                hooks = []
            mode = ownership.get("mode")
            python = ownership.get("python")
            payload["python"] = {"executable": python, "configured": isinstance(python, str)}
            for index, hook in enumerate(hooks):
                command = hook.get("command") if isinstance(hook, dict) else None
                if not isinstance(command, str):
                    _doctor_error(errors, f"hook {index} has no command")
                    continue
                if f"PACT_KIMI_MODE={mode}" not in command:
                    _doctor_error(errors, f"hook {index} mode does not match {mode}")
                if f"PACT_HOME={state}" not in command or f"CLAUDE_CONFIG_DIR={state}" not in command:
                    _doctor_error(errors, f"hook {index} has split state roots")
                if "/usr/bin/env -i" not in command:
                    _doctor_error(errors, f"hook {index} does not use a scrubbed environment")
                try:
                    arguments = shlex.split(command)
                    script = next(item for item in arguments if item.endswith("pact_kimi_hook.py"))
                    expanded = script.replace("${KIMI_PLUGIN_ROOT}", str(plugin_root))
                    script_path = Path(expanded)
                    if not script_path.is_absolute():
                        script_path = plugin_root / script_path
                    relative_script = script_path.relative_to(plugin_root)
                    source = _read_bytes(
                        plugin_fd, PurePosixPath(relative_script).as_posix()
                    ).decode("utf-8")
                    ast.parse(source, filename=str(script_path))
                except (OSError, StopIteration, SyntaxError, ValueError) as exc:
                    _doctor_error(errors, f"hook {index} entrypoint is invalid: {exc}")
            runtime = resolve_python(env={"PACT_PYTHON": str(python or "")})
            configured_runtime = (
                runtime.runtime
                if runtime.runtime is not None and runtime.runtime.executable == python
                else None
            )
            payload["python"] = (
                configured_runtime.to_dict()
                if configured_runtime is not None
                else {"executable": python, "meets_floor": False}
            )
            if configured_runtime is None:
                _doctor_error(errors, f"configured Python >= 3.12 is unavailable: {python}")
            servers = manifest.get("mcpServers")
            pact = servers.get("pact") if isinstance(servers, dict) else None
            if not isinstance(pact, dict):
                _doctor_error(errors, "pact MCP server is missing")
            else:
                server_env = pact.get("env")
                if not isinstance(server_env, dict) or server_env.get("PACT_HOME") != str(state) or server_env.get("CLAUDE_CONFIG_DIR") != str(state) or server_env.get("KIMI_CODE_HOME") != str(kimi) or server_env.get("PACT_KIMI_MODE") != mode:
                    _doctor_error(errors, "pact MCP environment is drifted or split")
                if probe_host:
                    mcp = _mcp_probe(plugin_root, pact, environ)
                    payload["tool_claims"] = mcp
                    if not mcp.get("ok"):
                        _doctor_error(errors, mcp.get("error", "MCP health failed"))
                    warm = _warm_probe(ownership, plugin_root, environ)
                    payload["warm"] = warm
                    if not warm.get("ok"):
                        _doctor_error(errors, warm.get("error", "warm worker health failed"))
            payload["gates"] = {
                "mode": mode,
                "pre_tool_veto": "PreToolUse" in events,
                "turn_block": "Stop" in events,
            }
            if mode == "enforce" and not payload["gates"]["pre_tool_veto"]:
                _doctor_error(errors, "enforce mode has no PreToolUse veto hook")
            if probe_host:
                cli = _probe_cli(kimi, state, environ)
                desktop = _desktop_payload()
                payload["host"] = {"cli": cli, "desktop": desktop}
                if cli.get("error"):
                    _doctor_error(errors, cli["error"])
                if desktop.get("error"):
                    _doctor_error(errors, desktop["error"])
                if desktop.get("note"):
                    notes.append(desktop["note"])
        except (KimiCodeInstallError, OSError, ValueError) as exc:
            _doctor_error(errors, str(exc))
        finally:
            if "plugin_fd" in locals():
                os.close(plugin_fd)
    except (KimiCodeInstallError, OSError, ValueError) as exc:
        _doctor_error(errors, str(exc))
    finally:
        os.close(state_fd)
        os.close(kimi_fd)
    return payload


__all__ = [
    "KimiCodeInstallError",
    "KimiInstallResult",
    "KimiUninstallResult",
    "doctor_kimi_code",
    "install_kimi_code",
    "scrubbed_environment",
    "uninstall_kimi_code",
]
