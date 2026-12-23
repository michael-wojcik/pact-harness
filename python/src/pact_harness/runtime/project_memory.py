"""Pinned project-memory resolver RPC for the DSH adapter (F-08 / A16).

The DSH adapter must not guess where project memory lives. This module loads
the pinned plugin's own resolver and drift helpers from the worker's plugin
tree and answers one bounded request in an isolated forked child. It never
creates, edits, or deletes project or state files: it only reads.

The pinned session baseline must pass BOTH containment checks against the
request's state root: a normalized lexical check (collapsing ``..`` without
touching disk) and a canonical resolved check (following symlinks). Only then
is ``baselinePath`` returned as the canonical absolute target
``baseline_path.resolve(strict=False)`` — the physical path even when
``request.stateRoot`` is a symlink alias. The request echoes the raw stateRoot,
and ``sessionDir`` stays exactly as the pinned resolver produced it; neither
is rewritten by baseline canonicalization.

Real symlink cycles in the baseline, state-root operand, or pinned session
directory are refused with a stable typed ``resolver_mismatch`` on every
supported Python version. An explicit strict stdlib realpath probe rejects
ELOOP before our lenient ``Path.resolve(strict=False)`` because newer
interpreters stopped raising on loops. Python 3.12's pinned session-path
builder can instead raise RuntimeError on a cyclic parent before returning;
the adapter classifies that failure by probing the baseline/parent first and
then the pinned session candidate, never by matching exception text, without
modifying the pinned plugin. Baseline and state-root loop diagnoses keep their
stable messages; cyclic session-directory leaves report the session message.
All inspection is point-in-time metadata reading: it does not pin directory
handles across checks (no ``openat2``-style race exclusion) and never mutates
project or state files.
"""

from __future__ import annotations

import contextlib
import errno
import os
import sys
import threading
from pathlib import Path
from typing import Any, Iterator, Mapping

from ..errors import PactHarnessError

RESOLVER_TYPE = "resolve_project_memory"

ERROR_USER_GLOBAL = "user_global_document_refused"
ERROR_UNAVAILABLE = "resolver_unavailable"
ERROR_MISMATCH = "resolver_mismatch"
ERROR_INVALID_REQUEST = "invalid_resolver_request"

PATH_INPUTS = ("cwd", "projectDir", "stateRoot")
REQUIRED_INPUTS = ("cwd", "projectDir", "sessionId", "stateRoot")
_BASELINE_LOOP_MESSAGE = (
    "cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components"
)
_STATE_ROOT_LOOP_MESSAGE = "cannot canonicalise state root: symlink loop detected while resolving state root"
_SESSION_LOOP_MESSAGE = (
    "cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory"
)


class ResolverError(PactHarnessError):
    """A typed failure from the pinned project-memory resolver."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def error_response(code: str, message: str) -> dict[str, Any]:
    return {
        "type": RESOLVER_TYPE,
        "status": "error",
        "ok": False,
        "code": code,
        "error": message,
        "message": message,
    }


def _invalid(message: str) -> ResolverError:
    return ResolverError(ERROR_INVALID_REQUEST, message)


def _validated_inputs(request: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(request, Mapping):
        raise _invalid("resolve_project_memory request must be an object")
    values: dict[str, str] = {}
    for key in REQUIRED_INPUTS:
        value = request.get(key)
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise _invalid(f"resolve_project_memory.{key} must be a non-empty string")
        if key in PATH_INPUTS and not os.path.isabs(value):
            raise _invalid(f"resolve_project_memory.{key} must be an absolute path")
        values[key] = value
    team_name = request.get("teamName")
    if team_name is not None and not isinstance(team_name, str):
        raise _invalid("resolve_project_memory.teamName must be a string when present")
    values["teamName"] = team_name or ""
    return values


_PINNED_IMPORT_LOCK = threading.RLock()


@contextlib.contextmanager
def _pinned_modules(plugin_root: Path) -> Iterator[tuple[Any, ...]]:
    """Load the requested tree without trusting process-global import caches.

    An in-process caller may already have imported another package named
    shared (for example a warm worker imported from a different tree earlier
    in the same process). Python caches modules process-wide, so import the
    pinned reader under a private temporary namespace, verify its provenance,
    then restore every prior module and path entry.
    """
    root = Path(plugin_root)
    hooks_dir = root / "hooks"
    expected = hooks_dir / "shared" / "claude_md_manager.py"
    drift_expected = hooks_dir / "shared" / "claude_md_drift.py"
    if not expected.is_file() or not drift_expected.is_file():
        raise ResolverError(
            ERROR_UNAVAILABLE,
            f"pinned PACT resolver is unavailable: {plugin_root} has no hooks/shared resolver tree",
        )
    hooks_real = hooks_dir.resolve()
    root_real = root.resolve()
    hooks_text = str(hooks_real)
    with _PINNED_IMPORT_LOCK:
        pinned_top_names = {"shared"}
        for child in hooks_dir.iterdir():
            if child.is_file() and child.suffix == ".py":
                pinned_top_names.add(child.stem)
            elif child.is_dir() and (child / "__init__.py").is_file():
                pinned_top_names.add(child.name)

        def belongs_to_pinned_namespace(name: str) -> bool:
            return any(name == top or name.startswith(top + ".") for top in pinned_top_names)

        saved_modules = {
            name: module
            for name, module in list(sys.modules.items())
            if belongs_to_pinned_namespace(name)
        }
        for name in saved_modules:
            sys.modules.pop(name, None)
        # Another tree's hooks directory may already be earlier on sys.path.
        # Put the requested tree first, then restore the exact prior path.
        original_path = list(sys.path)
        sys.path[:] = [hooks_text, *(entry for entry in original_path if entry != hooks_text)]
        before_import = set(sys.modules)
        try:
            try:
                from shared import claude_md_drift as drift  # noqa: PLC0415
                from shared import claude_md_manager as manager  # noqa: PLC0415
                from shared import pact_context as context  # noqa: PLC0415
                from shared import paths as pinned_paths  # noqa: PLC0415
                from shared import project_scope as scope  # noqa: PLC0415
            except Exception as exc:  # noqa: BLE001 -- typed unavailable, never guessed
                raise ResolverError(
                    ERROR_UNAVAILABLE,
                    f"pinned PACT resolver could not be imported from {plugin_root}: {type(exc).__name__}: {exc}",
                ) from exc
            for label, module, expected_file in (
                ("claude_md_manager", manager, expected),
                ("claude_md_drift", drift, drift_expected),
                ("pact_context", context, hooks_dir / "shared" / "pact_context.py"),
                ("project_scope", scope, hooks_dir / "shared" / "project_scope.py"),
                ("paths", pinned_paths, hooks_dir / "shared" / "paths.py"),
            ):
                module_file = getattr(module, "__file__", None)
                if not isinstance(module_file, str):
                    raise ResolverError(ERROR_MISMATCH, f"pinned module shared.{label} has no source file")
                try:
                    resolved = Path(module_file).resolve()
                    expected_resolved = expected_file.resolve()
                except OSError as exc:
                    raise ResolverError(ERROR_MISMATCH, f"cannot verify pinned module {label}: {exc}") from exc
                if resolved != expected_resolved:
                    raise ResolverError(
                        ERROR_MISMATCH,
                        f"pinned module shared.{label} came from {resolved}, not the requested plugin tree {expected_resolved}",
                    )
            if drift._BASELINE != "claude-md-baseline.json":
                raise ResolverError(
                    ERROR_MISMATCH,
                    f"pinned drift baseline filename changed: {drift._BASELINE!r}",
                )
            yield manager, drift, context, scope, pinned_paths
        finally:
            for name, module in list(sys.modules.items()):
                if name in before_import:
                    continue
                module_file = getattr(module, "__file__", None)
                if not isinstance(module_file, str):
                    continue
                try:
                    module_path = Path(module_file).resolve()
                    if module_path.is_relative_to(hooks_real) or module_path.is_relative_to(root_real):
                        sys.modules.pop(name, None)
                except OSError:
                    continue
            sys.modules.update(saved_modules)
            sys.path[:] = original_path


def _load_pinned(plugin_root: Path) -> tuple[Any, ...]:
    """Import the pinned shared modules and prove they came from plugin_root."""
    with _pinned_modules(plugin_root) as pinned:
        return pinned


@contextlib.contextmanager
def _isolated_environment(cwd: str, project_dir: str, state_root: str, context) -> Iterator[None]:
    """Run the pinned reader with the adapter's process environment only."""
    keys = ("CLAUDE_CONFIG_DIR", "CLAUDE_PROJECT_DIR")
    saved_env = {key: os.environ.get(key) for key in keys}
    try:
        saved_cwd = os.getcwd()
    except OSError:
        saved_cwd = None
    reset = getattr(context, "reset_for_tests", None)
    try:
        os.environ["CLAUDE_CONFIG_DIR"] = state_root
        os.environ["CLAUDE_PROJECT_DIR"] = project_dir
        os.chdir(cwd)
        if callable(reset):
            reset()
        yield
    finally:
        if callable(reset):
            with contextlib.suppress(Exception):
                reset()
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if saved_cwd is not None:
            with contextlib.suppress(OSError):
                os.chdir(saved_cwd)


def _source_identity(manager, drift, resolve_managed_document) -> dict[str, Any]:
    source_file = Path(resolve_managed_document.__code__.co_filename).resolve()
    drift_file = Path(drift.__file__).resolve()
    return {
        "module": resolve_managed_document.__module__,
        "function": resolve_managed_document.__qualname__,
        "file": str(source_file),
        "firstLine": resolve_managed_document.__code__.co_firstlineno,
        "pluginRoot": str(Path(manager.__file__).resolve().parents[2]),
        "baselineFile": str(drift_file),
        "baselineConstant": drift._BASELINE,
        "baselineWriter": drift._write_baseline.__qualname__,
        "baselineWriterLine": drift._write_baseline.__code__.co_firstlineno,
    }


def _reject_symlink_loop(path: Path, subject: str) -> None:
    """Fail closed when a real symlink loop is reachable from ``path``.

    ``os.path.realpath(strict=True)`` raises ``OSError`` with ``errno.ELOOP``
    for a cycle on every supported Python version, including interpreters where
    the later lenient ``Path.resolve(strict=False)`` silently returns an
    unresolved path. Only the loop failure is promoted here; absent suffixes
    (ENOENT/ENOTDIR), dangling links, and other path errors remain governed by
    the existing resolve and containment logic. This is metadata inspection
    only: it writes nothing and does not pin handles against concurrent change.
    """
    try:
        os.path.realpath(path, strict=True)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            if subject == "state root":
                message = _STATE_ROOT_LOOP_MESSAGE
            elif subject == "pinned session directory":
                message = _SESSION_LOOP_MESSAGE
            else:
                message = _BASELINE_LOOP_MESSAGE
            raise ResolverError(
                ERROR_MISMATCH,
                message,
            ) from exc


def _pinned_session_candidate(context: Any, state_root: str, project_dir: str, session_id: str) -> Path:
    """Return the pinned session leaf for loop classification, not as a result.

    Mirrors the pinned builder's slug/session sanitising without calling its
    lenient resolve. Only used to attribute a real ELOOP to the baseline/parent
    or to the session leaf when Python 3.12 raises before returning a path.
    """
    slug = context.project_slug(project_dir)
    safe_slug = context._UNSAFE_SLUG_CHARS_RE.sub("_", slug) if slug else slug
    safe_session = context._UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id))
    return Path(state_root) / "pact-sessions" / safe_slug / safe_session


def _confined_baseline_path(baseline_path: Path, state_root: str | Path) -> Path:
    """Return the canonical baseline target only after both containment checks.

    First normalize both paths lexically (``os.path.normpath`` collapses ``..``
    as text, without following symlinks or touching disk) and require the
    baseline to be a strict descendant of the raw state root. Then resolve both
    operands with ``strict=False`` and require the canonical baseline to be a
    strict descendant of the canonical state root. A symlink alias naming the
    state root is supported because its canonical baseline lands under the
    canonical root; a symlinked parent or baseline that leads outside is
    refused. The returned path is always ``baseline_path.resolve(strict=False)``.
    Before resolving, an explicit strict realpath probe rejects any real symlink
    loop in either operand as typed ERROR_MISMATCH, including leaf self-cycles,
    multi-step leaf cycles, and cyclic parent components where newer Python
    lenient ``resolve(strict=False)`` would otherwise return an unresolved path.
    Lexical escape, resolved escape, and canonicalization failure are also typed
    ERROR_MISMATCH. Only reads path metadata without following cycles or writing
    files; the check is point-in-time and does not pin handles against a
    concurrent filesystem change between inspection steps.
    """
    lexical_root = Path(os.path.normpath(str(state_root)))
    lexical_baseline = Path(os.path.normpath(str(baseline_path)))
    try:
        lexical_relative = lexical_baseline.relative_to(lexical_root)
    except ValueError as exc:
        raise ResolverError(
            ERROR_MISMATCH,
            f"pinned baseline path {baseline_path} escapes adapter stateRoot {state_root} after lexical normalization",
        ) from exc
    if not lexical_relative.parts:
        raise ResolverError(
            ERROR_MISMATCH,
            f"pinned baseline path {baseline_path} is not contained below adapter stateRoot {state_root}",
        )
    _reject_symlink_loop(Path(state_root), "state root")
    _reject_symlink_loop(baseline_path, "pinned baseline path")
    try:
        canonical_root = Path(state_root).resolve(strict=False)
        canonical_baseline = baseline_path.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ResolverError(ERROR_MISMATCH, f"cannot canonicalise pinned baseline path: {exc}") from exc
    try:
        resolved_relative = canonical_baseline.relative_to(canonical_root)
    except ValueError as exc:
        raise ResolverError(
            ERROR_MISMATCH,
            f"resolved pinned baseline path {canonical_baseline} escapes canonical adapter stateRoot {canonical_root}",
        ) from exc
    if not resolved_relative.parts:
        raise ResolverError(
            ERROR_MISMATCH,
            f"resolved pinned baseline path {canonical_baseline} is not contained below canonical adapter stateRoot {canonical_root}",
        )
    return canonical_baseline


def _resolve_once(plugin_root: Path, inputs: dict[str, str]) -> dict[str, Any]:
    with _pinned_modules(plugin_root) as pinned:
        manager, drift, context, scope, pinned_paths = pinned
        return _resolve_with_pinned(plugin_root, inputs, manager, drift, context, scope, pinned_paths)


def _resolve_with_pinned(plugin_root: Path, inputs: dict[str, str], manager: Any, drift: Any, context: Any, scope: Any, pinned_paths: Any) -> dict[str, Any]:
    cwd = inputs["cwd"]
    project_dir = inputs["projectDir"]
    session_id = inputs["sessionId"]
    state_root = inputs["stateRoot"]
    if not os.path.isdir(cwd):
        raise ResolverError(ERROR_UNAVAILABLE, f"cwd is not an accessible directory: {cwd}")
    if not os.path.isdir(project_dir):
        raise ResolverError(ERROR_UNAVAILABLE, f"projectDir is not an accessible directory: {project_dir}")
    _reject_symlink_loop(Path(state_root), "state root")
    if not os.path.isdir(state_root):
        raise ResolverError(ERROR_UNAVAILABLE, f"stateRoot is not an accessible directory: {state_root}")

    resolve_managed_document = manager.resolve_managed_document
    with _isolated_environment(cwd, project_dir, state_root, context):
        configured = pinned_paths.get_claude_config_dir()
        try:
            configured_real = Path(configured).resolve()
            state_real = Path(state_root).resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ResolverError(ERROR_MISMATCH, f"cannot canonicalise state root: {exc}") from exc
        if configured_real != state_real:
            raise ResolverError(
                ERROR_MISMATCH,
                f"pinned config root {configured} does not match adapter stateRoot {state_root}",
            )

        try:
            session_root = scope.session_memory_root()
        except Exception as exc:  # noqa: BLE001 -- typed resolver failure
            raise ResolverError(
                ERROR_UNAVAILABLE,
                f"pinned session_memory_root failed: {type(exc).__name__}: {exc}",
            ) from exc
        root = session_root.root
        if root is None:
            cause = session_root.cause or "unknown"
            if cause in ("user_global", "home_unknown"):
                raise ResolverError(
                    ERROR_USER_GLOBAL,
                    f"project memory root for {project_dir} is refused as user-global ({cause})",
                )
            raise ResolverError(
                ERROR_UNAVAILABLE,
                f"project memory root is unknown for {project_dir} ({cause})",
            )
        try:
            document = resolve_managed_document(root)
        except manager.UserGlobalDocumentRefused as exc:
            raise ResolverError(ERROR_USER_GLOBAL, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 -- typed resolver failure
            raise ResolverError(
                ERROR_UNAVAILABLE,
                f"pinned resolve_managed_document failed: {type(exc).__name__}: {exc}",
            ) from exc

        try:
            session_dir_text = context.reconstruct_session_dir(project_dir, session_id)
        except RuntimeError as exc:
            # Python 3.12's pinned derivation raises RuntimeError for a cyclic
            # parent under the state root before returning. Attribute real
            # loops by inspecting the operands, never by matching error text:
            # baseline/parent first keeps its stable diagnosis, then the pinned
            # session leaf. A non-loop RuntimeError keeps the generic message.
            try:
                candidate = _pinned_session_candidate(context, state_root, project_dir, session_id)
                _reject_symlink_loop(candidate.parent / drift._BASELINE, "pinned baseline path")
                _reject_symlink_loop(candidate, "pinned session directory")
            except ResolverError:
                raise
            except Exception:  # noqa: BLE001 -- unable to attribute a real loop; keep generic mapping
                pass
            raise ResolverError(
                ERROR_MISMATCH,
                f"pinned session directory derivation failed: {type(exc).__name__}: {exc}",
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise ResolverError(
                ERROR_MISMATCH,
                f"pinned session directory derivation failed: {type(exc).__name__}: {exc}",
            ) from exc
        if not isinstance(session_dir_text, str) or not session_dir_text:
            raise ResolverError(ERROR_MISMATCH, "pinned session directory derivation returned no path")
        session_dir = Path(session_dir_text)
        baseline_path = session_dir.parent / drift._BASELINE
        baseline_real = str(_confined_baseline_path(baseline_path, state_root))
        # The pinned baseline check classifies baseline/parent loops first. A
        # cyclic session leaf (self or multi-step) leaves that sibling baseline
        # path intact, so inspect the returned session directory explicitly on
        # every interpreter, including versions whose lenient resolve returned it.
        _reject_symlink_loop(session_dir, "pinned session directory")

        target_path = Path(document.path)
        try:
            realpath = str(target_path.resolve(strict=False))
            base_real = str(Path(document.base).resolve(strict=False))
            root_real = str(Path(root).resolve(strict=False))
        except OSError as exc:
            raise ResolverError(ERROR_UNAVAILABLE, f"cannot canonicalise resolved target: {exc}") from exc
        source = _source_identity(manager, drift, resolve_managed_document)
        return {
            "type": RESOLVER_TYPE,
            "status": "ok",
            "ok": True,
            "target": {
                "path": str(target_path),
                "base": base_real,
                "realpath": realpath,
                "exists": bool(document.exists),
                "canonicalProjectRoot": root_real,
            },
            "baselinePath": baseline_real,
            "sessionDir": str(session_dir),
            "resolverSource": source,
            "request": {
                "cwd": cwd,
                "projectDir": project_dir,
                "sessionId": session_id,
                "stateRoot": state_root,
                "teamName": inputs.get("teamName", ""),
            },
        }


def resolve_project_memory(plugin_root: str | Path, request: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve one project-memory target through the pinned plugin resolver.

    Returns the JSON-ready RPC payload. Expected failures are typed with
    ``status: "error"``, ``ok: false`` and a stable ``code``; this function
    never writes any project or state file. On success, ``baselinePath`` is
    the canonical absolute ``baseline_path.resolve(strict=False)``, emitted
    only after both lexical and resolved containment checks pass (including
    when ``request.stateRoot`` is a symlink alias). The echoed request keeps
    the raw stateRoot and ``sessionDir`` keeps the pinned resolver's own path.
    A real symlink cycle in the baseline (including cyclic parent components),
    in ``request.stateRoot`` itself, or in the pinned session directory leaf
    (self or multi-step) is refused as typed ``resolver_mismatch`` rather than
    accepted as unresolved text. The resolver reads metadata without writing or
    creating any file; its checks are point-in-time and do not claim atomic
    exclusion of concurrent filesystem replacement (no ``openat2`` or pinned
    directory handles across checks).
    """
    try:
        inputs = _validated_inputs(request)
        return _resolve_once(Path(plugin_root), inputs)
    except ResolverError as exc:
        return error_response(exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001 -- typed unavailable, never guessed
        return error_response(ERROR_UNAVAILABLE, f"{type(exc).__name__}: {exc}")


__all__ = [
    "RESOLVER_TYPE",
    "ERROR_USER_GLOBAL",
    "ERROR_UNAVAILABLE",
    "ERROR_MISMATCH",
    "ERROR_INVALID_REQUEST",
    "ResolverError",
    "resolve_project_memory",
    "error_response",
]
