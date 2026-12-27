"""The P3 state contract: one owner per persisted path, declared once.

docs/state-contract.md is the human table; this module is its machine copy and
python/tests/test_state_contract.py binds the two so they cannot drift. The four
COMPAT_WRITES are the ceiling: a fifth write into the user home needs a docs
change reviewed with the table (P3 design section 1, rule b).
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .paths import (
    expand_tilde_path_strict,
    is_symlink_strict,
    is_temp_root,
    resolve_backlog_dir,
    resolve_compat_root,
    resolve_memory_dir,
    resolve_raw_env_override,
    resolve_reject_eloop as _resolve_reject_eloop,
    resolve_safe_home,
)

CONTRACT_ARTIFACT = "docs/state-contract.md"

#: Owner vocabulary: exactly one owner per row.
PACT_HOME = "PACT_HOME"
VENDOR_HARDCODED = "VENDOR-HARDCODED"
PROJECT = "PROJECT"
HOST = "HOST"

OWNERS: tuple[str, ...] = (PACT_HOME, VENDOR_HARDCODED, PROJECT, HOST)

#: The declared Claude-compat writes. A fifth one needs a docs change (rule b).
COMPAT_WRITES: tuple[str, ...] = (
    "memory-db",
    "project-memory",
    "backlog",
    "agent-memory",
)


@dataclass(frozen=True, slots=True)
class ContractRow:
    """One row of the committed state contract."""

    path: str
    resolved_under: str
    owner: str
    mechanism: str
    evidence: str

    def to_dict(self) -> dict[str, str]:
        """A JSON-shaped view for pact paths / doctor."""
        return {
            "path": self.path,
            "resolved_under": self.resolved_under,
            "owner": self.owner,
            "mechanism": self.mechanism,
            "evidence": self.evidence,
        }


#: Human table rows, in the same order as docs/state-contract.md.
CONTRACT: tuple[ContractRow, ...] = (
    ContractRow(
        path="sessions",
        resolved_under="`PACT_HOME/pact-sessions/{slug}/{sid}/`",
        owner=PACT_HOME,
        mechanism="`CLAUDE_CONFIG_DIR=PACT_HOME` (the bridge exports the state root at activation)",
        evidence="`adapters/dsh/index.js:665-683`; `tools/memory-lane.sh` 23/23 (G-38); `docs/platforms/dsh.md:142-146`",
    ),
    ContractRow(
        path="journal + session context",
        resolved_under="same dir (`session-journal.jsonl`, `pact-session-context.json`)",
        owner=PACT_HOME,
        mechanism="same redirect",
        evidence="`pact_harvest.py:64-110` resolves the harvest root",
    ),
    ContractRow(
        path="teams + roster",
        resolved_under="`PACT_HOME/teams/{team}/` (+ `inboxes/<name>.json`)",
        owner=PACT_HOME,
        mechanism="redirect + Claude-shaped roster mirror",
        evidence="`docs/platforms/dsh.md` roster section; `adapters/antigravity_bridge.py` (`ensure_team`, `record_team_member`); bootstrap-marker regression",
    ),
    ContractRow(
        path="tasks",
        resolved_under="`PACT_HOME/tasks/{team}/{id}.json`",
        owner=PACT_HOME,
        mechanism="redirect + write-through mirror",
        evidence="`docs/platforms/dsh.md:118-126`; `test_task_mirror_emit`, `test_task_gate_vocabulary`",
    ),
    ContractRow(
        path="session tracking",
        resolved_under="`PACT_HOME/pact-memory/session-tracking/`",
        owner=PACT_HOME,
        mechanism="redirect (`track_files.py:50`, accessor B1)",
        evidence="vendor `config.py` docstring: the tracker reads `CLAUDE_CONFIG_DIR`",
    ),
    ContractRow(
        path="filler + acceptance-wait state",
        resolved_under="`PACT_HOME/pact-filler-state/`",
        owner=PACT_HOME,
        mechanism="`CLAUDE_CONFIG_DIR=PACT_HOME` redirect; per-session counters and watcher locks",
        evidence="vendor `wait_filler_gate.py:61,129`; `acceptance_stall_gate.py:1504,1863`; `pact_wait.py:250`; `session_end.py:1367-1402`",
    ),
    ContractRow(
        path="memory DB data",
        resolved_under="`PACT_HOME/memory/memory.db`",
        owner=PACT_HOME,
        mechanism="compat symlink at the pinned path (G-12)",
        evidence="P3 design section 4; W5 lane leg",
    ),
    ContractRow(
        path="memory DB pinned path",
        resolved_under="`~/.claude/pact-memory/memory.db`",
        owner=VENDOR_HARDCODED,
        mechanism="**compat #1**: symlink to the canonical store (D1=C)",
        evidence="vendor `config.py:154-186`; `pact memory status` reports this path",
    ),
    ContractRow(
        path="project memory",
        resolved_under="`<project>/.claude/CLAUDE.md`",
        owner=PROJECT,
        mechanism="**compat #2**: declared; lanes pin `CLAUDE_PROJECT_DIR` + scratch cwd",
        evidence="vendor `claude_md_manager.py`; G-38 witness (design 3.4)",
    ),
    ContractRow(
        path="project memory (reserved)",
        resolved_under="`PACT_HOME/projects/<slug>/memory.md`",
        owner=PACT_HOME,
        mechanism="reserved for the P4 mirror; **not written in P3**",
        evidence="P3 design section 3.4 decision",
    ),
    ContractRow(
        path="backlog",
        resolved_under="`~/.claude/pact-backlog`",
        owner=VENDOR_HARDCODED,
        mechanism="**compat #3**: home-pinned by design (D3), no override",
        evidence="vendor `paths.py:60-84`; `paths.resolve_backlog_dir`",
    ),
    ContractRow(
        path="agent memory / ledger",
        resolved_under="`~/.claude/agent-memory/{agent}/`",
        owner=VENDOR_HARDCODED,
        mechanism="**compat #4**: platform-given root; P4 provisions",
        evidence="`docs/preparation/p1-memory-research.md` section 4 step 8",
    ),
    ContractRow(
        path="logs / caches",
        resolved_under="`PACT_HOME/logs`, `PACT_HOME/cache`",
        owner=PACT_HOME,
        mechanism="none needed",
        evidence="`docs/plan.md:253` state-root policy",
    ),
    ContractRow(
        path="venv",
        resolved_under="`PACT_HOME/venv`",
        owner=PACT_HOME,
        mechanism="`pact install --venv`",
        evidence="`install/venv.py:51-54`",
    ),
    ContractRow(
        path="compat root",
        resolved_under="`PACT_HOME/claude-compat`",
        owner=PACT_HOME,
        mechanism="sandbox `HOME` redirect",
        evidence="P3 design sections 2.2-2.3; the `state-contract` lane",
    ),
    ContractRow(
        path="agent definitions",
        resolved_under="`PACT_HOME/agents/` (symlinks into the vendored plugin tree)",
        owner=PACT_HOME,
        mechanism="the unmodified session_init hook links them under the resolved config root (asset links)",
        evidence="state-contract lane audit (discovered by W3)",
    ),
    ContractRow(
        path="protocols link",
        resolved_under="`PACT_HOME/protocols/pact-plugin` (+ the Claude-shaped `claude-compat/home/.claude/protocols/pact-plugin`) — symlinks to the plugin tree",
        owner=PACT_HOME,
        mechanism="install links; the targets are read-only assets (asset links)",
        evidence="state-contract lane audit (discovered by W3)",
    ),
    ContractRow(
        path="bridge activation + worker socket",
        resolved_under="`PACT_HOME/pact-harness/` (`dsh-activation.json`, worker socket)",
        owner=PACT_HOME,
        mechanism="written by the bridge at activation; the socket is transient",
        evidence="`cli.py` doctor reads dsh-activation.json; state-contract lane audit",
    ),
    ContractRow(
        path="wake ledger",
        resolved_under="`PACT_HOME/pact-harness/wake-ledger-<team>.jsonl`",
        owner=PACT_HOME,
        mechanism="written by the bridge (append-only, best-effort) on send/consumption; per-team file; doctor surfaces unconfirmed/stale entries — visibility, not delivery proof",
        evidence="`pact doctor` `wake_ledger`; lifecycle lane `wake-ledger-dispatch-consumed`",
    ),
    ContractRow(
        path="Kimi PACT board",
        resolved_under="`PACT_HOME/kimi-code/board/projects/<project-hash>/` (`state.json`, `state.lock`, transient `.state.*.tmp`)",
        owner=PACT_HOME,
        mechanism="domain-separated SHA-256 of the canonical project dir; locked atomic writes through dir_fd/O_NOFOLLOW",
        evidence="`test_kimi_code_board.py` dual-project/stdio/symlink/mode/sentinel witnesses (M10)",
    ),
    ContractRow(
        path="Kimi canonical HANDOFF journal",
        resolved_under="`PACT_HOME/kimi-code/board/projects/<project-hash>/sessions/<safe-sid>-<12hex-sha256(sid)>/session-journal.jsonl`",
        owner=PACT_HOME,
        mechanism="state-lock-serialized canonical JSONL append through dir_fd/O_NOFOLLOW; event_id dedup recovers pending_journal after crashes",
        evidence="`test_kimi_code_board.py` vendored schema/harvest revision and crash/dedup recovery witnesses (M10)",
    ),
    ContractRow(
        path="xdg config root",
        resolved_under="`PACT_HOME/config/` (`XDG_CONFIG_HOME` in the sandbox)",
        owner=PACT_HOME,
        mechanism="the sandbox pins XDG_CONFIG_HOME/XDG_CACHE_HOME under PACT_HOME; production keeps the user's XDG roots",
        evidence="state-contract lane (design 2.3 env); S4 aligned the auditor allowance",
    ),
    ContractRow(
        path="DSH profile (host config)",
        resolved_under="`$DSH_HOME/profiles/{profile}`",
        owner=HOST,
        mechanism="`DSH_HOME` env; the profile's adapter link resolves into the checkout (asset link)",
        evidence="`install/dsh.py:123-128,338`",
    ),
    ContractRow(
        path="antigravity bridge state",
        resolved_under="`PACT_HOME/pact-harness/` (`antigravity-activation.json`, `antigravity-pending-<session>.jsonl`, `antigravity-shadow.jsonl`, `antigravity-shadow.jsonl.1`, `antigravity-roles.json`, `ag-<hash>.sock` / `antigravity.sock`, `*.identity.json`, `.antigravity-pending.lock`, `.antigravity-roles.json.lock`, `.antigravity-shadow.jsonl.lock`, `.antigravity-worker.start.lock`, `.legacy-projection.lock`, transient `.*.tmp` / `*.tmp`)",
        owner=PACT_HOME,
        mechanism="written by the Antigravity bridge (0600, symlinks refused); pending queue drained atomically on PreInvocation and PostInvocation; warm-worker socket/identity/start-lock and shared legacy-projection lock live here",
        evidence="`adapters/antigravity_bridge.py`; `mcp/board_legacy.py`; `cli.py` doctor reads `antigravity-activation.json` and worker identity",
    ),
    ContractRow(
        path="Antigravity plugin (host config)",
        resolved_under="`$ANTIGRAVITY_CONFIG_DIR/plugins/pact` (default `~/.gemini/config/plugins/pact`; workspace `<project>/.agents/plugins/pact`)",
        owner=HOST,
        mechanism="`ANTIGRAVITY_CONFIG_DIR` PACT installer destination override (not read natively by `agy`, or `--antigravity-home` / `--scope workspace`); all skills copied as real files (zero external symlinks)",
        evidence="`install/antigravity.py` (`resolve_antigravity_home`, `resolve_plugin_target`)",
    ),
    ContractRow(
        path="Antigravity PACT board",
        resolved_under="`PACT_HOME/antigravity/board/projects/<project-hash>/` (`state.json`, `state.lock`, transient `.state.*.tmp`) + `PACT_HOME/antigravity/` (`legacy-project.json`, `legacy.lock`)",
        owner=PACT_HOME,
        mechanism="domain-separated SHA-256 of the canonical project dir (`namespace='antigravity'`); strict 0700 dirs, 0600 files, O_NOFOLLOW/O_NONBLOCK, project-scoped flock, shared `.legacy-projection.lock`",
        evidence="`test_antigravity_board.py` lifecycle, isolation, bridge-adoption, symlink, FIFO, and mode witnesses",
    ),
    ContractRow(
        path="Antigravity canonical HANDOFF journal",
        resolved_under="`PACT_HOME/antigravity/board/projects/<project-hash>/sessions/<safe-sid>-<12hex-sha256(sid)>/session-journal.jsonl`",
        owner=PACT_HOME,
        mechanism="state-lock-serialized canonical JSONL append through dir_fd/O_NOFOLLOW (`namespace='antigravity'`); event_id dedup recovers pending_journal after crashes",
        evidence="`test_antigravity_board.py` canonical HANDOFF journal and harvest revision witnesses",
    ),
)

#: Every VENDOR-HARDCODED row must name the compat class that covers it.
ROW_COMPAT: dict[str, str] = {
    "memory DB pinned path": "memory-db",
    "project memory": "project-memory",
    "backlog": "backlog",
    "agent memory / ledger": "agent-memory",
}


#: The sandbox auditor's allowlist, bound to CONTRACT by the parity tests so
#: the auditor and the committed contract cannot drift (test-integrity T-B1).
AUDITOR_ALLOWED_TOP: tuple[str, ...] = (
    "pact-sessions",
    "teams",
    "tasks",
    "memory",
    "logs",
    "cache",
    "venv",
    "projects",
    "config",
    "agents",
    "pact-memory",
    "pact-filler-state",
    "protocols",
    "dsh",
    "pact-harness",
    "kimi-code",
    "antigravity",
)

#: The home compat classes the auditor allows under claude-compat/home/.claude.
AUDITOR_ALLOWED_COMPAT_HOME: tuple[str, ...] = (
    "pact-memory",
    "pact-backlog",
    "agent-memory",
)

#: The compat root row is special-cased by the auditor (only the declared home
#: classes are allowed inside it), so it is not a generic allowed top.
AUDITOR_COMPAT_ROOT_TOP: str = "claude-compat"

#: Asset links are allowed only in these declared install locations (S1).
AUDITOR_ASSET_LINK_TOP: tuple[str, ...] = ("agents", "protocols", "dsh")
AUDITOR_ASSET_LINK_COMPAT_PART: str = "protocols"

#: The declared project-memory write (compat #2) and the writer's lock beside it.
AUDITOR_ALLOWED_PROJECT: tuple[str, ...] = (".claude/CLAUDE.md",)
AUDITOR_ALLOWED_PROJECT_LOCK: str = ".claude/.CLAUDE.md.lock"

#: The lane's own scratch repo metadata (lane scaffolding, not product state).
AUDITOR_LANE_SCAFFOLDING: tuple[str, ...] = (".git",)


@dataclass(frozen=True, slots=True)
class Resolved:
    """One declared compat write, resolved as the vendor resolves it."""

    id: str
    path: Path
    exists: bool
    kind: str
    target: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "path": str(self.path),
            "exists": self.exists,
            "kind": self.kind,
        }
        if self.target is not None:
            payload["target"] = self.target
        return payload


def _kind(path: Path) -> tuple[bool, str, str | None]:
    """Classify a path without following the final symlink for the kind."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False, "missing", None
    except (OSError, ValueError):
        return False, "unreadable", None
    if stat.S_ISLNK(st.st_mode):
        try:
            return True, "symlink", str(_resolve_reject_eloop(path))
        except (OSError, RuntimeError, ValueError):
            return True, "symlink", None
    if stat.S_ISREG(st.st_mode):
        return True, "file", None
    if stat.S_ISDIR(st.st_mode):
        return True, "directory", None
    return True, "other", None


def resolved_compat_writes(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Resolved]:
    """Resolve the four declared compat writes for the current environment.

    The resolutions mirror what the unmodified vendor resolves: the memory store
    honours PACT_TEST_MEMORY_DIR (test-only, see the D2 guard), the backlog and
    agent-memory roots are home-pinned, and the project-memory file lives under
    CLAUDE_PROJECT_DIR (or the cwd).
    """
    environ = os.environ if env is None else env
    resolved_home = resolve_safe_home(env=environ, home=home)
    base = Path.cwd() if cwd is None else Path(cwd)
    project = _project_dir(environ, base, resolved_home)
    raw_test_memory = environ.get("PACT_TEST_MEMORY_DIR")
    test_memory_text = (
        resolve_raw_env_override(raw_test_memory, "PACT_TEST_MEMORY_DIR")
        if raw_test_memory is not None
        else None
    )
    memory_dir = (
        expand_tilde_path_strict(test_memory_text, env=environ, home=resolved_home)
        if test_memory_text is not None
        else resolve_memory_dir(home=resolved_home)
    )
    paths = {
        "memory-db": memory_dir / "memory.db",
        "project-memory": project / ".claude" / "CLAUDE.md",
        "backlog": resolve_backlog_dir(home=resolved_home),
        "agent-memory": resolved_home / ".claude" / "agent-memory",
    }
    resolved: dict[str, Resolved] = {}
    for class_id in COMPAT_WRITES:
        path = paths[class_id]
        exists, kind, target = _kind(path)
        resolved[class_id] = Resolved(
            id=class_id, path=path, exists=exists, kind=kind, target=target
        )
    return resolved


def _expand(value: str, home: Path) -> Path:
    """Expand ~ against the caller-supplied home, not the process environment."""
    return expand_tilde_path_strict(value, home=home)


def _project_dir(environ: Mapping[str, str], cwd: Path, home: Path) -> Path:
    raw_project = environ.get("CLAUDE_PROJECT_DIR")
    text = (
        resolve_raw_env_override(raw_project, "CLAUDE_PROJECT_DIR")
        if raw_project is not None
        else None
    )
    return (
        expand_tilde_path_strict(text, env=environ, home=home)
        if text is not None
        else cwd
    )


def resolve_row(
    row_id: str,
    *,
    state_root: Path,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> tuple[Path, ...]:
    """Resolve one contract row to the path(s) it names.

    Raises KeyError for an unknown row: the parity test resolves every row, so a
    row without a resolver is a contract the code cannot back.

    Note: ``Antigravity plugin (host config)`` resolves the global host plugin
    directory (``$ANTIGRAVITY_CONFIG_DIR/plugins/pact``); workspace-scoped
    installs live under ``<project>/.agents/plugins/pact`` via
    ``resolve_plugin_target(scope="workspace", target=...)``.
    """
    environ = os.environ if env is None else env
    resolved_home = resolve_safe_home(env=environ, home=home)
    base = Path.cwd() if cwd is None else Path(cwd)
    state = Path(state_root)
    # C7: one resolver per HOST row, not a second copy of its rules.
    from .install.antigravity import PLUGIN_NAME as ANTIGRAVITY_PLUGIN_NAME
    from .install.antigravity import resolve_antigravity_home
    from .install.dsh import resolve_dsh_home

    resolvers = {
        "sessions": lambda: (state / "pact-sessions",),
        "journal + session context": lambda: (state / "pact-sessions",),
        "teams + roster": lambda: (state / "teams",),
        "tasks": lambda: (state / "tasks",),
        "session tracking": lambda: (state / "pact-memory" / "session-tracking",),
        "filler + acceptance-wait state": lambda: (state / "pact-filler-state",),
        "memory DB data": lambda: (state / "memory" / "memory.db",),
        "memory DB pinned path": lambda: (
            resolve_memory_dir(home=resolved_home) / "memory.db",
        ),
        "project memory": lambda: (
            _project_dir(environ, base, resolved_home) / ".claude" / "CLAUDE.md",
        ),
        "project memory (reserved)": lambda: (state / "projects",),
        "backlog": lambda: (resolve_backlog_dir(home=resolved_home),),
        "agent memory / ledger": lambda: (resolved_home / ".claude" / "agent-memory",),
        "logs / caches": lambda: (state / "logs", state / "cache"),
        "venv": lambda: (state / "venv",),
        "compat root": lambda: (resolve_compat_root(state),),
        "agent definitions": lambda: (state / "agents",),
        "protocols link": lambda: (state / "protocols",),
        "bridge activation + worker socket": lambda: (state / "pact-harness",),
        "wake ledger": lambda: (state / "pact-harness",),
        "Kimi PACT board": lambda: (state / "kimi-code" / "board" / "projects",),
        "Kimi canonical HANDOFF journal": lambda: (
            state / "kimi-code" / "board" / "projects",
        ),
        "xdg config root": lambda: (state / "config",),
        "DSH profile (host config)": lambda: (
            resolve_dsh_home(env=environ, home=resolved_home) / "profiles",
        ),
        "antigravity bridge state": lambda: (state / "pact-harness",),
        "Antigravity plugin (host config)": lambda: (
            resolve_antigravity_home(env=environ, home=resolved_home)
            / "plugins"
            / ANTIGRAVITY_PLUGIN_NAME,
        ),
        "Antigravity PACT board": lambda: (
            state / "antigravity" / "board" / "projects",
        ),
        "Antigravity canonical HANDOFF journal": lambda: (
            state / "antigravity" / "board" / "projects",
        ),
    }
    resolver = resolvers.get(row_id)
    if resolver is None:
        raise KeyError(f"no resolver for contract row {row_id!r}")
    return resolver()


def contract_payload(
    *,
    state_root: Path,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """The payload keys pact paths and pact doctor both report (design 1.3)."""
    return {
        "compat_root": str(resolve_compat_root(Path(state_root))),
        "compat_writes": {
            class_id: entry.to_dict()
            for class_id, entry in resolved_compat_writes(
                env=env, home=home, cwd=cwd
            ).items()
        },
        "state_contract": [row.to_dict() for row in CONTRACT],
        "contract_artifact": CONTRACT_ARTIFACT,
    }


def _inside(path: Path, root: Path) -> bool:
    """Whether path resolves at or under root (used by the S2 containment checks)."""
    try:
        resolved = _resolve_reject_eloop(Path(path))
        anchor = _resolve_reject_eloop(Path(root))
    except (OSError, RuntimeError, ValueError):
        return False
    return resolved == anchor or anchor in resolved.parents


def _safe_resolve_str(path: Path) -> str:
    """Resolve ``path`` for diagnostic formatting without crashing on symlink loops."""
    try:
        return str(_resolve_reject_eloop(path))
    except (OSError, RuntimeError, ValueError):
        return str(path)


def _canonical_memory_problems(state: Path) -> tuple[list[str], bool]:
    """Run the three HOME-independent canonical-memory checks in a single lstat pass.

    Returns ``(problems, canonical_is_file)`` so :func:`contract_problems` can
    reuse ``canonical_is_file`` for the four HOME-pinned compat checks without a
    second ``lstat`` or duplicated inspection logic.
    """
    problems: list[str] = []
    memory_dir = state / "memory"
    canonical = memory_dir / "memory.db"
    # S2: a symlinked canonical path puts the store outside PACT_HOME while the
    # compat link still resolves, so equality alone would stay green.
    memory_dir_unreadable = False
    try:
        memory_dir_is_sym = is_symlink_strict(memory_dir)
    except (OSError, ValueError) as exc:
        memory_dir_is_sym = False
        memory_dir_unreadable = True
        problems.append(
            "memory_canonical_unreadable: cannot inspect canonical memory "
            f"directory ({memory_dir}): {exc}"
        )
    if memory_dir_is_sym:
        problems.append(
            "memory_canonical_symlinked: the canonical memory directory is a "
            f"symlink ({memory_dir}); the canonical store must live under PACT_HOME"
        )

    canonical_is_sym = False
    canonical_is_file = False
    if not memory_dir_unreadable:
        try:
            canonical_is_sym = is_symlink_strict(canonical)
        except (OSError, ValueError) as exc:
            problems.append(
                "memory_canonical_unreadable: cannot inspect canonical store "
                f"path ({canonical}): {exc}"
            )
        else:
            if canonical_is_sym:
                problems.append(
                    "memory_canonical_symlinked: the canonical store path is a symlink "
                    f"({canonical}); the canonical store must be a regular file"
                )
            else:
                try:
                    canonical_st = os.lstat(canonical)
                except (FileNotFoundError, NotADirectoryError):
                    canonical_st = None
                except (OSError, ValueError) as exc:
                    canonical_st = None
                    problems.append(
                        "memory_canonical_unreadable: cannot inspect canonical store "
                        f"path ({canonical}): {exc}"
                    )
                if canonical_st is not None and stat.S_ISREG(canonical_st.st_mode):
                    canonical_is_file = True

    if canonical_is_file and not canonical_is_sym and not _inside(canonical, state):
        problems.append(
            "memory_canonical_outside_pact_home: the canonical store resolves "
            f"outside PACT_HOME ({_safe_resolve_str(canonical)} is not under {_safe_resolve_str(state)})"
        )
    return problems, canonical_is_file


def _test_memory_dir_problems(
    state: Path | None, environ: Mapping[str, str]
) -> list[str]:
    """Validate ``PACT_TEST_MEMORY_DIR`` and enforce the D2 temp-root guard."""
    raw_test_memory = environ.get("PACT_TEST_MEMORY_DIR")
    test_memory_text = (
        resolve_raw_env_override(raw_test_memory, "PACT_TEST_MEMORY_DIR")
        if raw_test_memory is not None
        else None
    )
    if test_memory_text is not None and state is not None and not is_temp_root(state):
        return [
            "test_memory_dir_outside_temp_root: PACT_TEST_MEMORY_DIR is a "
            "test-only override and must be paired with a throwaway PACT_HOME "
            f"under a temp root (resolved state root: {state})"
        ]
    return []


def canonical_contract_problems(
    *,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> list[str]:
    """Run the four HOME-independent state-contract checks (R115-SEC-L3).

    Never resolves ``HOME``, allowing ``pact doctor`` to fail closed on
    canonical-store tampering and ``PACT_TEST_MEMORY_DIR`` violations even when
    ``HOME`` is unset or invalid:

    1. ``memory_canonical_symlinked``: the canonical memory directory or store
       is a symlink rather than living under PACT_HOME as a regular file.
    2. ``memory_canonical_outside_pact_home``: the canonical store resolves
       outside PACT_HOME.
    3. ``memory_canonical_unreadable``: cannot inspect the canonical memory
       directory or store (e.g. ``EACCES``/``ELOOP``).
    4. ``test_memory_dir_outside_temp_root``: ``PACT_TEST_MEMORY_DIR`` is set
       while the resolved state root is not a temp root (D2 test-only guard).

    Raises ``ValueError`` when ``PACT_TEST_MEMORY_DIR`` is malformed. When
    ``state_root`` is ``None``, canonical-store checks are skipped cleanly
    without consulting ``HOME`` while ``PACT_TEST_MEMORY_DIR`` validation still
    runs.
    """
    environ = os.environ if env is None else env
    state = Path(state_root) if state_root is not None else None
    problems: list[str] = []
    if state is not None:
        canonical_problems, _ = _canonical_memory_problems(state)
        problems.extend(canonical_problems)
    problems.extend(_test_memory_dir_problems(state, environ))
    return problems


def contract_problems(
    *,
    state_root: Path,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> list[str]:
    """The eight doctor errors the state contract owns (design 1.3 plus S2 / R112-SEC-N3).

    Shares its four HOME-independent checks (items 2, 3, 4, and 8) with
    :func:`canonical_contract_problems` and adds the four HOME-pinned compat
    checks (items 1, 5, 6, and 7):

    1. ``memory_compat_symlink_missing``: a canonical store exists but the pinned
       path is not a symlink to it (a migration switched the data file without
       the compat link, or drift).
    2. ``memory_canonical_symlinked``: the canonical memory directory or store
       is a symlink rather than living under PACT_HOME as a regular file.
    3. ``memory_canonical_outside_pact_home``: the canonical store resolves
       outside PACT_HOME.
    4. ``memory_canonical_unreadable``: cannot inspect the canonical memory
       directory or store (e.g. ``EACCES``/``ELOOP``).
    5. ``memory_compat_target_outside_pact_home``: the pinned compat symlink
       resolves outside PACT_HOME.
    6. ``memory_compat_target_missing``: the pinned compat symlink is dangling
       because the canonical store is gone.
    7. ``memory_compat_unreadable``: cannot inspect or resolve the pinned compat
       symlink or its target (e.g. ``EACCES``/``ELOOP``).
    8. ``test_memory_dir_outside_temp_root``: ``PACT_TEST_MEMORY_DIR`` is set
       while the resolved state root is not a temp root (D2 test-only guard).
    """
    environ = os.environ if env is None else env
    resolved_home = resolve_safe_home(env=environ, home=home)
    state = Path(state_root)
    canonical = state / "memory" / "memory.db"
    pinned = resolve_memory_dir(home=resolved_home) / "memory.db"
    problems, canonical_is_file = _canonical_memory_problems(state)

    try:
        pinned_is_sym = is_symlink_strict(pinned)
    except (OSError, ValueError) as exc:
        problems.append(
            "memory_compat_unreadable: cannot inspect pinned compat path "
            f"({pinned}): {exc}"
        )
    else:
        if pinned_is_sym:
            try:
                pinned_target = _resolve_reject_eloop(pinned)
            except (OSError, RuntimeError, ValueError) as exc:
                problems.append(
                    "memory_compat_unreadable: cannot resolve pinned compat symlink "
                    f"({pinned}): {exc}"
                )
            else:
                if not _inside(pinned_target, state):
                    problems.append(
                        "memory_compat_target_outside_pact_home: the pinned compat symlink "
                        f"resolves outside PACT_HOME ({pinned_target} is not under "
                        f"{_safe_resolve_str(state)})"
                    )
                else:
                    pinned_target_exists = False
                    pinned_target_err: Exception | None = None
                    try:
                        os.stat(pinned)
                        pinned_target_exists = True
                    except (FileNotFoundError, NotADirectoryError):
                        pinned_target_exists = False
                    except (OSError, ValueError) as exc:
                        pinned_target_err = exc
                    if pinned_target_err is not None:
                        problems.append(
                            "memory_compat_unreadable: cannot inspect pinned compat "
                            f"target ({pinned} -> {pinned_target}): {pinned_target_err}"
                        )
                    elif not pinned_target_exists:
                        problems.append(
                            "memory_compat_target_missing: the pinned compat symlink is "
                            f"dangling ({pinned} -> {pinned_target}); the canonical store is gone"
                        )
                    elif canonical_is_file:
                        try:
                            resolved_canonical = _resolve_reject_eloop(canonical)
                        except (OSError, RuntimeError, ValueError):
                            resolved_canonical = None
                        if resolved_canonical is None or pinned_target != resolved_canonical:
                            problems.append(
                                "memory_compat_symlink_missing: the canonical store exists at "
                                f"{canonical} but {pinned} does not resolve to it"
                            )
        elif canonical_is_file:
            problems.append(
                "memory_compat_symlink_missing: the canonical store exists at "
                f"{canonical} but {pinned} is not a symlink to it"
            )

    problems.extend(_test_memory_dir_problems(state, environ))
    return problems
