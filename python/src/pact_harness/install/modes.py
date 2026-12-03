"""The per-gate mode table: read it from a profile, edit it, render it.

The enforcement policy is a deployment choice, so it lives in the DSH profile's
managed patch block -- the same block `pact install dsh` writes. This module is
the one reader/editor/renderer for that block's `gates:` mapping, shared by
`pact mode` and `pact install` (\"same renderer\" in the P2 design, decision A4):

* the matrix (docs/conformance/gate-matrix.json) is the DECLARED baseline;
* this table is the runtime truth a user edits;
* the bridge records the resolved result in dsh-activation.json, and the doctor
  compares it with the patch to warn on drift.

Editing is deliberately line-based rather than YAML-library-based: the harness is
stdlib-only, and the block's grammar is the six keys this module writes. The
block is stripped and re-rendered, which keeps the edit idempotent and never
touches a line the installer did not write.
"""

from __future__ import annotations

import difflib
import errno
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..errors import PactHarnessError

#: Markers around the installer-owned block (owned here so the renderer and the
#: parser cannot disagree; install/dsh.py re-imports them).
MANAGED_BEGIN = "# >>> pact-harness managed (pact install dsh)"
MANAGED_END = "# <<< pact-harness managed"

MODES = frozenset({"off", "shadow", "enforce"})
GATES_KEY = "gates"

_BLOCK_RE = re.compile(
    r"(?ms)^" + re.escape(MANAGED_BEGIN) + r".*?^" + re.escape(MANAGED_END) + r"\n?"
)

#: A profile is one directory name under `profiles/`, never a path.
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

#: Gate ids are the matrix's ids and the bridge's map keys.
_GATE_ID_RE = re.compile(r"^[a-z0-9_]+$")

#: Keys of the managed block itself. A gate id equal to one of these would be
#: re-read as the block key on the next parse and corrupt the profile (S1), so
#: the id grammar excludes them.
RESERVED_GATE_IDS: frozenset[str] = frozenset(
    {"id", "config", "mode", "enforceGates", "gates", "playbook", "python"}
)


class ModeTableError(PactHarnessError):
    """The profile patch cannot be read or edited as a mode table."""


@dataclass(frozen=True, slots=True)
class ProfileTarget:
    """One DSH profile that carries a pact-harness block."""

    profile: str
    profile_dir: Path
    patch_path: Path


@dataclass(frozen=True, slots=True)
class ProfileTable:
    """The parsed contents of one managed block."""

    patch_path: Path
    mode: str
    enforce_gates: tuple[str, ...]
    gates: Mapping[str, str]
    playbook: str | None = None
    interpreter: str | None = None
    profile: str | None = None
    #: Shape problems found while parsing (N3): a container that is valid YAML
    #: but the wrong shape for the bridge, e.g. `gates:` as a sequence.
    problems: tuple[str, ...] = ()

    def settings(self) -> dict[str, Any]:
        """The shape the bridge's normalizeConfig reads and the doctor evaluates."""
        return {
            "mode": self.mode,
            "enforceGates": list(self.enforce_gates),
            "gates": dict(self.gates),
        }

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "profile": self.profile,
            "patch_path": str(self.patch_path),
            "mode": self.mode,
            "enforceGates": list(self.enforce_gates),
            "gates": dict(sorted(self.gates.items())),
            "playbook": self.playbook,
            "python": self.interpreter,
            "problems": list(self.problems),
        }


@dataclass(frozen=True, slots=True)
class EditOutcome:
    """The result of one table edit (or dry run)."""

    profile: str | None
    patch_path: Path
    table: ProfileTable
    diff: tuple[str, ...]
    dry_run: bool

    @property
    def changed(self) -> bool:
        """Whether the patch text differs from what was on disk."""
        return any(line.startswith(("+", "-")) and not line.startswith(("+++", "---")) for line in self.diff)

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view for the CLI."""
        return {
            "profile": self.profile,
            "patch_path": str(self.patch_path),
            "changed": self.changed,
            "dry_run": self.dry_run,
            "diff": list(self.diff),
            "table": self.table.to_dict(),
        }


def validate_profile_name(profile: str) -> str:
    """Refuse a profile argument that is not one directory component."""
    if (
        not isinstance(profile, str)
        or not profile
        or profile in {".", ".."}
        or "/" in profile
        or "\\" in profile
        or _PROFILE_RE.match(profile) is None
    ):
        raise ModeTableError(
            f"invalid profile {profile!r}: must be a single path component "
            "(letters, digits, dot, dash or underscore)"
        )
    return profile


def validate_gate_id(gate: str) -> str:
    """Refuse a gate id that cannot be a matrix id or a YAML mapping key."""
    if not isinstance(gate, str) or _GATE_ID_RE.match(gate) is None:
        raise ModeTableError(
            f"invalid gate id {gate!r}: expected [a-z0-9_]+"
        )
    if gate in RESERVED_GATE_IDS:
        raise ModeTableError(
            f'invalid gate id "{gate}": reserved managed-block key'
        )
    return gate


def _yaml_quote(value: str) -> str:
    """Render one YAML scalar safely.

    File bytes cannot break out of the mapping: a quote, newline or comment
    introducer is escaped inside a double-quoted scalar (SECURITY S4).
    """
    return json.dumps(str(value), ensure_ascii=False)


def _yaml_value(raw: str) -> str:
    """Read back a scalar written by :func:`_yaml_quote` (or left bare)."""
    text = raw.strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        try:
            return str(json.loads(text))
        except ValueError:
            return text
    return text


def _resolve_write_target(path: Path) -> Path:
    """Follow a symlinked profile to its final target, refusing a cycle.

    A dotfiles-managed profile is a symlink; writing through os.replace onto the
    LINK would replace the link with a regular file and break the management. The
    final target is resolved first so the link survives and the real file updates
    (New-B). An unresolvable chain (cycle, ELOOP) is refused, never guessed.

    Symlink-loop behaviour is Python-version dependent: 3.12 raises
    RuntimeError('Symlink loop ...'), while 3.13/3.14 with `strict=False` return
    the unresolved path. Both are refused with the same version-independent
    message, and the post-resolve guard covers the returning variant.
    """
    try:
        resolved = path.resolve(strict=False)
    except RuntimeError as exc:
        if "symlink loop" in str(exc).lower():
            raise ModeTableError(
                f"cannot open {path}: unresolvable path (symlink cycle)"
            ) from exc
        raise ModeTableError(
            f"cannot open {path}: unresolvable path ({exc})"
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ModeTableError(
                f"cannot open {path}: unresolvable path (symlink cycle)"
            ) from exc
        raise ModeTableError(
            f"cannot open {path}: unresolvable path ({exc})"
        ) from exc
    # 3.13/3.14 return the unresolved path instead of raising on a symlink loop;
    # a result that is still a symlink means the chain never terminated.
    try:
        cyclic = resolved.is_symlink()
    except OSError:
        cyclic = False
    if cyclic:
        raise ModeTableError(
            f"cannot open {path}: unresolvable path (symlink cycle)"
        )
    try:
        was_link = path.is_symlink()
    except OSError:
        was_link = False
    if was_link and not resolved.exists():
        raise ModeTableError(
            f"cannot write {path}: symlink target does not exist"
        )
    return resolved


def _write_atomic(path: Path, text: str) -> None:
    """Replace one file atomically, in the same directory, or raise ModeTableError.

    Two mechanisms are deliberately separate (New-3 correction):

    * a read-only target is refused BEFORE any tempfile is created. os.replace
      is a rename that needs directory write permission, so chmod plus rename
      alone would still edit a 0444 file;
    * an editable target keeps its permission bits (0644/0664 survive), because
      a tempfile is created 0600 by default and replacing the inode would
      otherwise narrow the profile to owner-only.

    A symlinked target is resolved first so the link survives (New-B).
    """
    target = _resolve_write_target(path)
    directory = target.parent
    existing_mode: int | None = None
    try:
        stat_result = target.stat()
    except FileNotFoundError:
        stat_result = None
    except OSError as exc:
        raise ModeTableError(f"cannot write {path}: {exc}") from exc
    if stat_result is not None:
        mode = stat_result.st_mode & 0o777
        if (stat_result.st_mode & 0o222) == 0:
            # G-46: when the profile patch is a dotfiles symlink, report both the
            # link the caller named and the target whose mode forbids the write.
            target_note = f"; target: {target}" if target != path else ""
            raise ModeTableError(
                f"cannot write {path}: file is read-only (mode {mode:04o}{target_note})"
            )
        existing_mode = mode
    tmp_name: str | None = None
    try:
        handle = tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=directory,
            prefix=f".{path.name}.",
            delete=False,
        )
        tmp_name = handle.name
        with handle:
            handle.write(text)
        if existing_mode is not None:
            os.chmod(tmp_name, existing_mode)
        os.replace(tmp_name, target)
        tmp_name = None
    except OSError as exc:
        raise ModeTableError(f"cannot write {path}: {exc}") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def read_profile_text(path: Path) -> str | None:
    """Read one profile patch through the shared symlink resolver (G-46).

    Returns None only when the resolved target genuinely does not exist, which
    is how a fresh profile starts. A symlinked profile reads its target, while a
    cycle or a dangling link is refused with the same ModeTableError class the
    mode table uses: a broken link is not a new profile, and treating it as one
    would silently materialise a file the dotfiles manager owns.
    """
    try:
        target = _resolve_write_target(path)
    except ModeTableError as exc:
        # The write resolver owns the cycle/dangling wording; a read path says
        # "open" rather than "write" (same rewriting as resolve_target).
        raise ModeTableError(str(exc).replace("cannot write", "cannot open", 1)) from exc
    try:
        return target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ModeTableError(f"cannot open {path}: {exc}") from exc


def write_profile_text(path: Path, text: str) -> None:
    """Write one profile patch through the shared atomic, link-preserving writer."""
    _write_atomic(path, text)


def strip_managed_block(text: str) -> str:
    """Remove the installer-owned block, leaving every other line untouched."""
    return _BLOCK_RE.sub("", text)


def apply_managed_block(text: str, block: str) -> str:
    """Insert the managed block into a profile patch, idempotently."""
    stripped = strip_managed_block(text)
    if is_empty_sequence(stripped):
        kept = [
            line
            for line in stripped.splitlines()
            if line.strip().startswith("#") or (line.strip() and line.strip() != "[]")
        ]
        remainder = "\n".join(kept).rstrip()
        return (remainder + "\n" if remainder else "") + block
    remainder = stripped.rstrip()
    return remainder + "\n" + block


def render_gates_section(gates: Mapping[str, str] | None = None) -> list[str]:
    """The `gates:` lines of the managed block.

    Empty is rendered as the explicit empty mapping (`gates: {}`) so a fresh
    install seeds an editable table rather than YAML null (lead ruling 2).
    """
    items = sorted((str(gate), str(mode)) for gate, mode in (gates or {}).items())
    for gate, mode in items:
        validate_gate_id(gate)
        if mode not in MODES:
            raise ModeTableError(f"mode for gate {gate!r} must be one of {sorted(MODES)}, got {mode!r}")
    if not items:
        return [f"    {GATES_KEY}: {{}}"]
    lines = [f"    {GATES_KEY}:"]
    lines.extend(f"      {gate}: {mode}" for gate, mode in items)
    return lines


def render_managed_block(
    mode: str,
    enforce_gates: Sequence[str],
    *,
    gates: Mapping[str, str] | None = None,
    playbook: str | None = None,
    interpreter: str | None = None,
) -> str:
    """Render the whole installer-owned block (the one renderer)."""
    if mode not in MODES:
        raise ModeTableError(f"mode must be one of {sorted(MODES)}, got {mode!r}")
    # enforceGates is a YAML sequence of plain scalars; a crafted value would
    # otherwise break out of the mapping when the matrix (and therefore the
    # install-time membership check) is unavailable. Ids are the matrix grammar.
    validated_enforce = [validate_gate_id(str(gate)) for gate in enforce_gates]
    lines = [
        MANAGED_BEGIN,
        "- id: pact-dsh",
        "  config:",
        f"    mode: {mode}",
    ]
    if validated_enforce:
        lines.append("    enforceGates:")
        lines.extend(f"      - {gate}" for gate in validated_enforce)
    else:
        # G-45: a bare `enforceGates:` key is YAML null, and the bridge's loader
        # requires an array. Render the explicit empty list instead.
        lines.append("    enforceGates: []")
    lines.extend(render_gates_section(gates))
    if playbook is not None:
        lines.append(f"    playbook: {_yaml_quote(playbook)}")
    if interpreter:
        lines.append(f"    python: {_yaml_quote(interpreter)}")
    lines += [MANAGED_END]
    return "\n".join(lines) + "\n"


def is_empty_sequence(text: str) -> bool:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    return not lines or lines == ["[]"]


def parse_profile_table(text: str) -> ProfileTable | None:
    """Parse the managed block out of a patch file, or None when absent."""
    match = _BLOCK_RE.search(text)
    if match is None:
        return None
    lines = match.group(0).splitlines()
    mode = "shadow"
    enforce_gates: list[str] = []
    gates: dict[str, str] = {}
    playbook: str | None = None
    interpreter: str | None = None
    section: str | None = None
    problems: list[str] = []
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped == MANAGED_BEGIN or stripped == MANAGED_END:
            continue
        if stripped in {"- id: pact-dsh", "config:"}:
            continue
        # Nested entries are decided by INDENT first, so a gate whose id equals
        # a block key (e.g. "mode: off" inside gates:) cannot be re-read as the
        # block key itself (S1 defence in depth).
        indent = len(line) - len(line.lstrip(" "))
        if section == "enforce" and indent >= 6:
            if stripped.startswith("- "):
                enforce_gates.append(stripped[2:].strip())
            else:
                problems.append("enforceGates entries must be a list item")
            continue
        if section == "gates" and indent >= 6:
            if stripped.startswith("- "):
                problems.append("gates entries must be a mapping item")
                continue
            key, _, value = stripped.partition(":")
            if key.strip() and value.strip():
                gates[key.strip()] = _yaml_value(value)
            continue
        if stripped.startswith("mode:"):
            mode = stripped.split(":", 1)[1].strip()
            section = None
        elif stripped.startswith("enforceGates:"):
            rest = stripped.split(":", 1)[1].strip()
            if rest == "":
                section = "enforce"
            elif rest == "[]":
                enforce_gates = []
                section = None
            elif rest.startswith("[") and rest.endswith("]"):
                body = rest[1:-1].strip()
                enforce_gates = (
                    [item.strip().strip("'\"") for item in body.split(",") if item.strip()]
                    if body
                    else []
                )
                section = None
            else:
                problems.append("enforceGates must be a list")
                section = None
        elif stripped.startswith(f"{GATES_KEY}:"):
            rest = stripped.split(":", 1)[1].strip()
            if rest == "":
                section = "gates"
            elif rest.startswith("{") and rest.endswith("}"):
                section = None
                body = rest[1:-1].strip()
                if body:
                    for pair in body.split(","):
                        key, _, value = pair.partition(":")
                        if key.strip():
                            gates[key.strip().strip("'\"")] = value.strip().strip("'\"")
            else:
                problems.append("gates must be a mapping")
                section = None
        elif stripped.startswith("playbook:"):
            playbook = _yaml_value(stripped.split(":", 1)[1])
            section = None
        elif stripped.startswith("python:"):
            interpreter = _yaml_value(stripped.split(":", 1)[1])
            section = None
        elif section == "enforce" and stripped.startswith("- "):
            enforce_gates.append(stripped[2:].strip())
        elif section == "gates":
            key, _, value = stripped.partition(":")
            if key.strip() and value.strip():
                gates[key.strip()] = _yaml_value(value)
    return ProfileTable(
        patch_path=Path(),
        mode=mode,
        enforce_gates=tuple(enforce_gates),
        gates=gates,
        playbook=playbook,
        interpreter=interpreter,
        problems=tuple(problems),
    )


def find_profile_targets(dsh_home: Path) -> tuple[ProfileTarget, ...]:
    """Every profile under `dsh_home` whose patch carries a pact-harness block."""
    home = Path(dsh_home)
    profiles = home / "profiles"
    if not profiles.is_dir():
        return ()
    targets: list[ProfileTarget] = []
    for directory in sorted(profiles.iterdir()):
        patch = directory / "cordis.patch.yml"
        if not directory.is_dir() or not patch.is_file():
            continue
        try:
            text = patch.read_text(encoding="utf-8")
        except OSError:
            continue
        if MANAGED_BEGIN in text:
            targets.append(
                ProfileTarget(profile=directory.name, profile_dir=directory, patch_path=patch)
            )
    return tuple(targets)


def resolve_target(dsh_home: Path, profile: str | None = None) -> ProfileTarget:
    """The profile whose table is read/edited, or a refusal naming the fix."""
    home = Path(dsh_home)
    if profile:
        validate_profile_name(profile)
        directory = home / "profiles" / profile
        patch = directory / "cordis.patch.yml"
        try:
            _resolve_write_target(patch)
        except ModeTableError as exc:
            # The write resolver owns the cycle/dangling wording; a read/refusal
            # path says "open" rather than "write".
            raise ModeTableError(
                str(exc).replace("cannot write", "cannot open", 1)
            ) from exc
        text = patch.read_text(encoding="utf-8") if patch.is_file() else ""
        if MANAGED_BEGIN not in text:
            raise ModeTableError(
                f"no pact-harness block in {patch}; run pact install dsh --profile {profile}"
            )
        return ProfileTarget(profile=profile, profile_dir=directory, patch_path=patch)
    targets = find_profile_targets(home)
    if not targets:
        raise ModeTableError(
            f"no DSH profile with a pact-harness block under {home}; "
            "run pact install dsh --profile <name>"
        )
    if len(targets) > 1:
        names = ", ".join(target.profile for target in targets)
        raise ModeTableError(f"multiple pact-harness profiles found: {names}; pass --profile <name>")
    return targets[0]


def read_profile_table(target: ProfileTarget | Path) -> ProfileTable | None:
    """Read one target's table; None when the block is absent."""
    patch = target.patch_path if isinstance(target, ProfileTarget) else Path(target)
    try:
        text = patch.read_text(encoding="utf-8")
    except OSError:
        return None
    table = parse_profile_table(text)
    if table is None:
        return None
    profile = target.profile if isinstance(target, ProfileTarget) else patch.parent.name
    return ProfileTable(
        patch_path=patch,
        mode=table.mode,
        enforce_gates=table.enforce_gates,
        gates=table.gates,
        playbook=table.playbook,
        interpreter=table.interpreter,
        profile=profile,
        problems=table.problems,
    )


def edit_profile_table(
    target: ProfileTarget,
    changes: Mapping[str, str] | None = None,
    *,
    all_mode: str | None = None,
    matrix_ids: Iterable[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    protected_gates: Iterable[str] = (),
) -> EditOutcome:
    """Update the `gates:` table and re-render the managed block idempotently.

    Hardening (SECURITY S4/S5, BACKEND S3): profile and gate ids are validated
    even when no matrix is available, a parity-proven gate cannot be switched
    `off` without `force`, and the write is atomic so a failed edit cannot
    leave a half-written profile.
    """
    table = read_profile_table(target)
    if table is None:
        raise ModeTableError(
            f"no pact-harness block in {target.patch_path}; "
            f"run pact install dsh --profile {target.profile}"
        )
    validated: dict[str, str] = {}
    for gate, mode in (changes or {}).items():
        validate_gate_id(str(gate))
        if mode not in MODES:
            raise ModeTableError(f"mode must be one of {sorted(MODES)}, got {mode!r}")
        validated[str(gate)] = mode
    if all_mode is not None and all_mode not in MODES:
        raise ModeTableError(f"mode must be one of {sorted(MODES)}, got {all_mode!r}")
    protected = {str(gate) for gate in protected_gates}
    if not force:
        disabling = sorted(
            gate for gate, mode in validated.items() if mode == "off" and gate in protected
        )
        if all_mode == "off":
            disabling.extend(sorted(protected))
        if disabling:
            raise ModeTableError(
                f'refusing to disable proven gate "{disabling[0]}" without --force; '
                "it has parity:proven"
            )
    gates = dict(table.gates)
    if all_mode is not None:
        ids = tuple(matrix_ids or ())
        if not ids:
            raise ModeTableError("--all needs the gate matrix to name every gate")
        gates = {gate: all_mode for gate in ids}
    for gate, mode in validated.items():
        gates[gate] = mode
    old_text = target.patch_path.read_text(encoding="utf-8")
    block = render_managed_block(
        table.mode,
        table.enforce_gates,
        gates=gates,
        playbook=table.playbook,
        interpreter=table.interpreter,
    )
    new_text = apply_managed_block(old_text, block)
    diff = tuple(
        line
        for line in difflib.unified_diff(
            old_text.splitlines(), new_text.splitlines(), lineterm="", n=1
        )
        if line.startswith(("@", "+", "-")) and not line.startswith(("+++", "---"))
    )
    if not dry_run:
        _write_atomic(target.patch_path, new_text)
    updated = parse_profile_table(new_text)
    if updated is None:
        raise ModeTableError(f"the rendered block disappeared from {target.patch_path}")
    return EditOutcome(
        profile=target.profile,
        patch_path=target.patch_path,
        table=ProfileTable(
            patch_path=target.patch_path,
            mode=updated.mode,
            enforce_gates=updated.enforce_gates,
            gates=updated.gates,
            playbook=updated.playbook,
            interpreter=updated.interpreter,
            profile=target.profile,
            problems=updated.problems,
        ),
        diff=diff,
        dry_run=dry_run,
    )


__all__ = [
    "EditOutcome",
    "GATES_KEY",
    "MANAGED_BEGIN",
    "MANAGED_END",
    "MODES",
    "ModeTableError",
    "ProfileTable",
    "ProfileTarget",
    "apply_managed_block",
    "edit_profile_table",
    "is_empty_sequence",
    "find_profile_targets",
    "parse_profile_table",
    "read_profile_table",
    "read_profile_text",
    "render_gates_section",
    "render_managed_block",
    "resolve_target",
    "strip_managed_block",
    "write_profile_text",
]
