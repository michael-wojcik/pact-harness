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
import re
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
    lines = [
        MANAGED_BEGIN,
        "- id: pact-dsh",
        "  config:",
        f"    mode: {mode}",
        "    enforceGates:",
    ]
    for gate in enforce_gates:
        lines.append(f"      - {gate}")
    lines.extend(render_gates_section(gates))
    if playbook is not None:
        lines.append(f"    playbook: {playbook}")
    if interpreter:
        lines.append(f"    python: {interpreter}")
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
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped == MANAGED_BEGIN or stripped == MANAGED_END:
            continue
        if stripped in {"- id: pact-dsh", "config:"}:
            continue
        if stripped.startswith("mode:"):
            mode = stripped.split(":", 1)[1].strip()
            section = None
        elif stripped.startswith("enforceGates:"):
            section = "enforce"
            rest = stripped.split(":", 1)[1].strip()
            if rest.startswith("[]"):
                enforce_gates = []
        elif stripped.startswith(f"{GATES_KEY}:"):
            section = "gates"
            rest = stripped.split(":", 1)[1].strip()
            if rest.startswith("{") and rest.endswith("}"):
                body = rest[1:-1].strip()
                if body:
                    for pair in body.split(","):
                        key, _, value = pair.partition(":")
                        if key.strip():
                            gates[key.strip().strip("'\"")] = value.strip().strip("'\"")
        elif stripped.startswith("playbook:"):
            playbook = stripped.split(":", 1)[1].strip()
            section = None
        elif stripped.startswith("python:"):
            interpreter = stripped.split(":", 1)[1].strip()
            section = None
        elif section == "enforce" and stripped.startswith("- "):
            enforce_gates.append(stripped[2:].strip())
        elif section == "gates":
            key, _, value = stripped.partition(":")
            if key.strip() and value.strip():
                gates[key.strip()] = value.strip()
    return ProfileTable(
        patch_path=Path(),
        mode=mode,
        enforce_gates=tuple(enforce_gates),
        gates=gates,
        playbook=playbook,
        interpreter=interpreter,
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
        directory = home / "profiles" / profile
        patch = directory / "cordis.patch.yml"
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
    )


def edit_profile_table(
    target: ProfileTarget,
    changes: Mapping[str, str] | None = None,
    *,
    all_mode: str | None = None,
    matrix_ids: Iterable[str] | None = None,
    dry_run: bool = False,
) -> EditOutcome:
    """Update the `gates:` table and re-render the managed block idempotently."""
    table = read_profile_table(target)
    if table is None:
        raise ModeTableError(
            f"no pact-harness block in {target.patch_path}; "
            f"run pact install dsh --profile {target.profile}"
        )
    for gate, mode in (changes or {}).items():
        if mode not in MODES:
            raise ModeTableError(f"mode must be one of {sorted(MODES)}, got {mode!r}")
    if all_mode is not None and all_mode not in MODES:
        raise ModeTableError(f"mode must be one of {sorted(MODES)}, got {all_mode!r}")
    gates = dict(table.gates)
    if all_mode is not None:
        ids = tuple(matrix_ids or ())
        if not ids:
            raise ModeTableError("--all needs the gate matrix to name every gate")
        gates = {gate: all_mode for gate in ids}
    for gate, mode in (changes or {}).items():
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
        target.patch_path.write_text(new_text, encoding="utf-8")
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
    "render_gates_section",
    "render_managed_block",
    "resolve_target",
    "strip_managed_block",
]
