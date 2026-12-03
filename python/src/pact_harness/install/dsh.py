"""Install the bridge into a DeepSeek Harness profile.

Two edits, and the split matters.

The bundle itself is registered by DSH's own tooling (`dsh plugin add`), which
initialises the profile from the host's template, writes the dependency and
runs pnpm. Reimplementing that would drift from the host's layout, so the
installer shells out and reports what it ran.

The enforcement policy is not a bundle concern: it is a deployment choice, so
it goes into the profile's own patch layer as a managed block. The block is
delimited and stripped before it is rewritten, which makes install idempotent
and uninstall honest — the installer never removes a line it does not own.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..capabilities import Tier
from ..errors import PactHarnessError
from .modes import (
    MANAGED_BEGIN,
    MANAGED_END,
    MODES,
    apply_managed_block,
    is_empty_sequence,
    parse_profile_table,
    read_profile_text,
    render_managed_block,
    strip_managed_block,
    validate_profile_name,
    write_profile_text,
)

PACKAGE_NAME = "@pact-harness/dsh"

_DEFAULT_MACOS_CLI = (
    Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")
)

_DEFAULT_GATES: tuple[str, ...] = ("merge_guard_pre", "git_commit_check")

_MODES = MODES

#: Profiles owned by the DeepSeek Harness desktop app (Electron). The app
#: materialises and boots them, so the installer must never create one from a
#: template and never tells a user to boot one from the CLI: it appends only its
#: managed block plus the compiled playbook, and leaves bundle registration to
#: the app's plugin manager when the CLI cannot target an Electron profile.
GUI_PROFILES: frozenset[str] = frozenset({"desktop"})


def is_gui_profile(profile: str) -> bool:
    """Whether this profile belongs to the desktop app rather than the CLI."""
    return profile in GUI_PROFILES


class InstallError(PactHarnessError):
    """The install could not be completed."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """One external command the installer ran."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True, slots=True)
class InstallResult:
    """What the install did, and what it could not do."""

    profile: str
    profile_dir: Path
    patch_path: Path
    mode: str
    enforce_gates: tuple[str, ...]
    commands: tuple[CommandResult, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "profile": self.profile,
            "profile_dir": str(self.profile_dir),
            "patch_path": str(self.patch_path),
            "mode": self.mode,
            "enforce_gates": list(self.enforce_gates),
            "commands": [
                {"argv": list(command.argv), "returncode": command.returncode}
                for command in self.commands
            ],
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class UninstallResult:
    """What the uninstall removed."""

    profile: str
    profile_dir: Path
    patch_path: Path
    block_removed: bool
    commands: tuple[CommandResult, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "profile": self.profile,
            "profile_dir": str(self.profile_dir),
            "patch_path": str(self.patch_path),
            "block_removed": self.block_removed,
            "commands": [
                {"argv": list(command.argv), "returncode": command.returncode}
                for command in self.commands
            ],
            "notes": list(self.notes),
        }


def _as_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_dsh_home(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """Resolve the DSH configuration root."""
    import os

    environ = os.environ if env is None else env
    override = (environ.get("DSH_HOME") or "").strip()
    resolved_home = Path.home() if home is None else home
    if override == "~":
        return resolved_home
    if override.startswith("~/"):
        return resolved_home / override[2:]
    if override:
        return Path(override)
    return resolved_home / ".dsh"


def resolve_dsh_cli(env: Mapping[str, str] | None = None) -> str | None:
    """Find the dsh CLI, preferring an explicit override."""
    import os

    environ = os.environ if env is None else env
    override = (environ.get("DSH_CLI") or "").strip()
    if override:
        return override
    found = shutil.which("dsh")
    if found:
        return found
    if _DEFAULT_MACOS_CLI.is_file():
        return str(_DEFAULT_MACOS_CLI)
    return None


def resolve_adapter_dir(harness_root: Path | None = None) -> Path:
    """The bridged package directory inside this checkout."""
    from ..paths import find_harness_root

    root = harness_root if harness_root is not None else find_harness_root()
    if root is None:
        # UX: a pip/uv-tool-only install cannot locate a checkout by walking up
        # from site-packages, so the error has to name the ways out.
        raise InstallError(
            "harness root not found: the full DSH installer needs a harness "
            "checkout (it locates adapters/dsh and harness/pact-pin.json by "
            "walking up from the installed package). Run it from a clone — "
            "`uv tool install --editable ./python` (or `pip install -e ./python`) "
            "or `PYTHONPATH=python/src python -m pact_harness install dsh "
            "--profile <name>` — or register the published bundle without this "
            "installer: `dsh plugin --profile <name> add @pact-harness/dsh`"
        )
    candidate = root / "adapters" / "dsh"
    if not (candidate / "package.json").is_file():
        # Same checkout-confusion class: a root was found but it is not a full
        # harness checkout, so point at the same remedies.
        raise InstallError(
            f"bridge package not found: {candidate}; run from a full harness "
            "checkout (`uv tool install --editable ./python`, `pip install -e "
            "./python`, or `PYTHONPATH=python/src python -m pact_harness install "
            "dsh ...`) or register the published bundle: `dsh plugin --profile "
            "<name> add @pact-harness/dsh`"
        )
    return candidate


def managed_block(
    mode: str,
    enforce_gates: Sequence[str],
    playbook_path: Path | None = None,
    interpreter: str | None = None,
    gates: Mapping[str, str] | None = None,
) -> str:
    """Render the profile patch entry the installer owns.

    The interpreter is pinned into the block because the bridge spawns the
    harness worker with it. Leaving it to the ambient PATH means a profile
    installed from a virtualenv stops activating the moment DSH starts outside
    that virtualenv, with a "No module named pact_harness" that names the wrong
    problem.

    The gates: table is seeded EMPTY by an install (lead ruling 2): the matrix
    records the declared baseline, and pact mode edits this deployment's table.
    The renderer is shared with pact mode (install/modes.py), so the two cannot
    drift.
    """
    return render_managed_block(
        mode,
        enforce_gates,
        gates=gates,
        playbook=str(playbook_path) if playbook_path is not None else None,
        interpreter=interpreter,
    )


def _write_playbook(profile_dir: Path, adapter_dir: Path, notes: list[str]) -> Path | None:
    """Compile PACT's artifacts next to the profile, for the bridge to read.

    A failure here does not fail the install: the enforcement side still works
    without the personas, and a user who only wants the gates should not be
    blocked by a doc-compilation problem. The reason is reported as a note.
    """
    try:
        from ..paths import resolve_plugin_root
        from ..playbook.compile import PlaybookError, compile_playbook
        from ..vendor import VendorError, load_pin

        plugin_root = resolve_plugin_root()
        if plugin_root is None:
            notes.append("playbook not built: plugin root unresolved")
            return None
        pact_version = ""
        commit = ""
        try:
            pin = load_pin(Path(adapter_dir).parents[1])
            pact_version = pin.pact_version
            commit = pin.commit
        except (VendorError, IndexError):
            pass
        playbook = compile_playbook(
            plugin_root, platform="dsh", pact_version=pact_version, commit=commit
        )
    except Exception as exc:  # noqa: BLE001 -- reported, never fatal to the install
        notes.append(f"playbook not built: {type(exc).__name__}: {exc}")
        return None
    destination = profile_dir / "pact-playbook.json"
    destination.write_text(
        json.dumps(playbook.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    notes.append(f"playbook written: {destination}")
    # G-15: the compile warnings are prose-declaration findings; informational
    # exclusions travel on their own channel so a plain note never reads as a
    # claim that the kit is degraded.
    for note in playbook.notes:
        notes.append(f"playbook note: {note}")
    for warning in playbook.warnings:
        notes.append(f"playbook warning: {warning}")
    return destination


def _run(argv: Sequence[str], *, runner: Callable[..., subprocess.CompletedProcess[str]]) -> CommandResult:
    completed = runner(list(argv), capture_output=True, text=True, check=False)
    return CommandResult(
        argv=tuple(argv),
        returncode=int(completed.returncode),
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def _load_matrix() -> Any:
    """The committed gate matrix, or None only when there is no checkout.

    A wheel install (no harness root) has no matrix and falls back to constants
    plus format-only validation. A CHECKOUT whose matrix is unreadable/corrupt is
    a broken SSOT: returning None here would silently skip the enforceGates
    membership check and write a typo (N2), so it raises InstallError instead.
    """
    from ..conformance.gates import GateMatrixError, harness_matrix_path, load_matrix
    from ..paths import find_harness_root

    root = find_harness_root()
    if root is None:
        return None
    try:
        return load_matrix(harness_matrix_path(root))
    except GateMatrixError as exc:
        raise InstallError(f"gate matrix unreadable: {exc}") from exc


def _known_gate_ids() -> frozenset[str] | None:
    """Gate ids from the committed matrix, or None when it is unavailable.

    EnforceGates is a list the installer writes into the profile patch. An id
    that is not in the matrix is a typo that would otherwise be silently inert
    (FIX 4), so validate it when the evidence is readable and stay quiet when it
    is not (a wheel install has no matrix).
    """
    matrix = _load_matrix()
    if matrix is None:
        return None
    return frozenset(matrix.gate_ids())


def _default_enforce_gates() -> tuple[str, ...]:
    """The install-time enforce seed, derived from the matrix when readable.

    A second hand-maintained copy of the matrix's enforce rows drifts (S2). The
    constants stay as the wheel fallback; a test binds them to the matrix rows so
    the fallback cannot silently disagree either.
    """
    matrix = _load_matrix()
    if matrix is None:
        return _DEFAULT_GATES
    seeded = tuple(row.gate for row in matrix.rows if row.mode == "enforce")
    return seeded or _DEFAULT_GATES


def install_dsh(
    *,
    profile: str = "pact",
    dsh_home: Path | None = None,
    adapter_dir: Path | None = None,
    mode: str | None = None,
    enforce_gates: Sequence[str] | None = None,
    reset: bool = False,
    cli: str | None = None,
    register: bool = True,
    base_profile: str | None = "headless",
    interpreter: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: Mapping[str, str] | None = None,
) -> InstallResult:
    """Install the bridge into one profile.

    A profile created by registering a bundle alone has no application bundle,
    so it composes but cannot boot. When the profile does not exist yet and a
    base profile is named, the host's own template is materialised first. That
    ordering is why the flag is on this installer rather than in the docs: a
    quickstart that produces a profile which cannot start is not a quickstart.

    A GUI profile is the exception and never gets a template: the desktop app
    materialises and boots it, so the installer refuses a profile that does not
    exist yet (start the app once), appends only its managed block plus the
    playbook, and leaves bundle registration to the app's plugin manager when
    the CLI cannot target an Electron profile (G-19).

    A reinstall is a redeploy, not a reset (G-44): the block's mode and
    enforceGates are user state and are preserved unless the caller passes an
    explicit value or `reset=True`; a fresh profile takes the defaults.
    """
    # The profile is one directory name under profiles/, never a path: a crafted
    # value must not escape the DSH home (the same class as pact mode's guard).
    validate_profile_name(profile)
    if mode is not None and mode not in _MODES:
        raise InstallError(f"mode must be one of {sorted(_MODES)}, got {mode!r}")
    # G-44: a plain reinstall preserves the block's mode/enforceGates instead of
    # recomputing them from the install arguments; only an explicit flag (or
    # --reset) changes them. The effective values are derived below, after the
    # existing block has been read.

    home = dsh_home if dsh_home is not None else resolve_dsh_home(env)
    adapter = adapter_dir if adapter_dir is not None else resolve_adapter_dir()
    commands: list[CommandResult] = []
    notes: list[str] = []
    profile_dir = home / "profiles" / profile
    gui = is_gui_profile(profile)

    # Never fabricate an app-managed profile: the app owns its shape and its
    # boot, and a CLI-materialised template here would produce a profile the
    # Electron app does not own. The user starts the app once instead.
    if gui and not profile_dir.is_dir():
        raise InstallError(
            f"profile {profile!r} belongs to the DeepSeek Harness app and does not exist "
            "yet; start the app once so it creates the profile, then re-run the install"
        )

    if register:
        executable = cli if cli is not None else resolve_dsh_cli(env)
        if executable is None:
            if not gui:
                raise InstallError(
                    "dsh CLI not found: pass --dsh-cli, set DSH_CLI, or use --no-register"
                )
            notes.append(
                f"dsh CLI not found; profile {profile!r} is app-managed, so add "
                f"{PACKAGE_NAME} in the app's plugin manager"
            )
        # A GUI profile is never materialised from a template, even when one is
        # named: the app created it and a second template would contest it.
        template_profile = None if gui else base_profile
        if executable is not None:
            if template_profile and not (profile_dir / "package.json").is_file():
                template = _run(
                    [
                        executable,
                        "--profile",
                        profile,
                        "--from-default-profile",
                        template_profile,
                        "--dump-config",
                    ],
                    runner=runner,
                )
                commands.append(template)
                if template.returncode != 0:
                    notes.append(
                        f"could not materialise the {template_profile!r} profile template "
                        f"({template.returncode}); the profile may not boot"
                    )
            result = _run(
                [executable, "plugin", "--profile", profile, "add", str(adapter)],
                runner=runner,
            )
            commands.append(result)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                if gui:
                    # The app's plugin manager is the registration owner for an
                    # Electron profile; a CLI refusal is reported, not fatal.
                    notes.append(
                        f"the dsh CLI could not register {PACKAGE_NAME} in the app-managed "
                        f"profile ({result.returncode}: {detail}); add it in the app's plugin manager"
                    )
                else:
                    raise InstallError(
                        f"dsh plugin add failed ({result.returncode}): {detail}"
                    )
    else:
        notes.append("skipped dsh plugin add; the profile must be registered separately")

    profile_dir.mkdir(parents=True, exist_ok=True)
    if not (profile_dir / "package.json").is_file():
        notes.append(
            f"profile {profile!r} has no package.json; the patch was written but the profile is not composed yet"
        )

    playbook_path = _write_playbook(profile_dir, adapter, notes)

    environment = dict(env or {})
    pinned = (
        interpreter
        or environment.get("PACT_DSH_PYTHON")
        or environment.get("PACT_PYTHON")
        or sys.executable
    )
    patch_path = profile_dir / "cordis.patch.yml"
    # G-46: read through the same resolver `pact mode` uses, so a symlinked
    # profile reads its target and a cycle/dangling link is refused cleanly
    # instead of being treated as absent or replaced by a regular file.
    existing = read_profile_text(patch_path)
    existing_text = existing if existing is not None else "[]\n"
    # A reinstall is a redeploy, not a reset. The per-gate table is user state
    # edited by `pact mode`, so it survives the block rewrite; only a profile
    # with no managed block at all seeds the empty table (F1: silent loss).
    existing_table = parse_profile_table(existing_text)
    existing_gates = dict(existing_table.gates) if existing_table is not None else None
    # G-44: preserve on reinstall, unless the caller asked for a reset or gave an
    # explicit value for that field. A fresh profile takes the defaults.
    preserved = existing_table is not None and not reset
    if preserved:
        effective_mode = mode if mode is not None else existing_table.mode
        if enforce_gates is not None:
            effective_gates = tuple(enforce_gates)
        elif effective_mode == "off":
            effective_gates = ()
        else:
            effective_gates = existing_table.enforce_gates
    else:
        effective_mode = mode if mode is not None else "shadow"
        effective_gates = tuple(
            _default_enforce_gates() if enforce_gates is None else enforce_gates
        )
    if effective_mode not in _MODES:
        # A corrupt preserved value is NOT auto-repaired (lead ruling), but the
        # failure has to name the escape hatch that restores the defaults.
        raise InstallError(
            f"preserved mode {effective_mode!r} in {patch_path.name} is not one of "
            f"{sorted(_MODES)}; run `pact install dsh --reset --profile {profile}` "
            "to restore the defaults"
        )
    if effective_mode == "off":
        effective_gates = ()
    known_gate_ids = _known_gate_ids()
    if known_gate_ids is not None:
        unknown_gates = [gate for gate in effective_gates if gate not in known_gate_ids]
        if unknown_gates:
            hint = (
                "; run `pact install dsh --reset --profile "
                f"{profile}` to restore the defaults"
                if preserved and enforce_gates is None
                else ""
            )
            raise InstallError(
                f'unknown gate "{unknown_gates[0]}"; '
                f'known: {", ".join(sorted(known_gate_ids))}{hint}'
            )
    write_profile_text(
        patch_path,
        apply_managed_block(
            existing_text,
            managed_block(
                effective_mode, effective_gates, playbook_path, pinned, gates=existing_gates
            ),
        ),
    )

    if gui:
        notes.append(
            "restart DeepSeek Harness to pick up the profile patch; the app owns this "
            "profile, so the harness never boots it or dumps its config from the CLI"
        )

    return InstallResult(
        profile=profile,
        profile_dir=profile_dir,
        patch_path=patch_path,
        mode=effective_mode,
        enforce_gates=effective_gates,
        commands=tuple(commands),
        notes=tuple(notes),
    )


def uninstall_dsh(
    *,
    profile: str = "pact",
    dsh_home: Path | None = None,
    cli: str | None = None,
    unregister: bool = True,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: Mapping[str, str] | None = None,
) -> UninstallResult:
    """Remove the managed block and, optionally, the bundle."""
    home = dsh_home if dsh_home is not None else resolve_dsh_home(env)
    profile_dir = home / "profiles" / profile
    patch_path = profile_dir / "cordis.patch.yml"
    commands: list[CommandResult] = []
    notes: list[str] = []
    removed = False

    # G-46: uninstall reads and writes through the same resolver as install, so a
    # cycle or dangling link is refused instead of being silently skipped.
    existing = read_profile_text(patch_path)
    if existing is not None:
        stripped = strip_managed_block(existing)
        removed = stripped != existing
        write_profile_text(
            patch_path, stripped if not is_empty_sequence(stripped) else "[]\n"
        )

    # The compiled playbook is generated by this installer, so uninstall removes
    # it too. Leaving a 600 KB artifact behind would make "uninstalled" a lie.
    playbook_path = profile_dir / "pact-playbook.json"
    if playbook_path.is_file():
        playbook_path.unlink()

    gui = is_gui_profile(profile)
    if unregister:
        executable = cli if cli is not None else resolve_dsh_cli(env)
        if executable is None:
            if gui:
                notes.append(
                    f"the bundle registration of an app-managed profile belongs to the app; "
                    f"remove {PACKAGE_NAME} in its plugin manager"
                )
            else:
                notes.append("dsh CLI not found; the bundle was left registered")
        else:
            result = _run(
                [executable, "plugin", "--profile", profile, "remove", PACKAGE_NAME],
                runner=runner,
            )
            commands.append(result)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                if gui:
                    notes.append(
                        f"the dsh CLI could not unregister {PACKAGE_NAME} "
                        f"({result.returncode}: {detail}); remove it in the app's plugin manager"
                    )
                else:
                    notes.append(
                        f"dsh plugin remove exited {result.returncode}: {detail}"
                    )

    if gui:
        notes.append(
            "restart DeepSeek Harness to pick up the removal; the app owns this profile "
            "and the harness never boots it from the CLI"
        )

    return UninstallResult(
        profile=profile,
        profile_dir=profile_dir,
        patch_path=patch_path,
        block_removed=removed,
        commands=tuple(commands),
        notes=tuple(notes),
    )
