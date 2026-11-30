"""The one map from a contract event kind to the manifest event it runs.

Every consumer needed this map: the engine (to choose which hooks to run), the
DSH adapter (to synthesise the legacy frame), and the Claude Code adapter (to
decode an incoming frame and to re-synthesise one). Each held its own copy, so a
kind added to one and missed in the others would have produced a frame naming one
event while the registry ran another -- a drift that reads as a working hook. The
copies also blocked the G-03 coverage test, which would have had to become yet
another copy to know what the bridge claims to emit.

Keeping the map here makes the drift unrepresentable instead of merely tested:
there is one dict, both callers import it, and the coverage declaration in
`adapters/dsh/lib/events.js` is checked against the bridge rather than against a
copy of it.

The inverse is not a function: `PreToolUse` covers both `tool.pre` and
`agent.spawn.pre` (a delegation call is reported as its own kind so tool gates
do not see it). `KIND_BY_MANIFEST` therefore maps a manifest event to the tuple
of kinds it can carry, sorted for stable output.
"""

from __future__ import annotations

#: Contract event kind -> the manifest event name the vendored hooks declare.
MANIFEST_BY_KIND: dict[str, str] = {
    "session.start": "SessionStart",
    "session.end": "SessionEnd",
    "prompt.submit": "UserPromptSubmit",
    "tool.pre": "PreToolUse",
    "tool.post": "PostToolUse",
    "tool.fail": "PostToolUseFailure",
    "agent.spawn.pre": "PreToolUse",
    "agent.start": "SubagentStart",
    "agent.stop": "SubagentStop",
    "agent.idle": "TeammateIdle",
    "task.completed": "TaskCompleted",
    "compact.pre": "PreCompact",
    "compact.post": "PostCompact",
    "turn.stop": "Stop",
}


def _invert() -> dict[str, tuple[str, ...]]:
    """Manifest event -> every kind that runs it, sorted for stable output."""
    grouped: dict[str, list[str]] = {}
    for kind, manifest in MANIFEST_BY_KIND.items():
        grouped.setdefault(manifest, []).append(kind)
    return {manifest: tuple(sorted(kinds)) for manifest, kinds in grouped.items()}


#: Manifest event -> the kinds that map onto it (never lossy; PreToolUse has two).
KIND_BY_MANIFEST: dict[str, tuple[str, ...]] = _invert()

__all__ = ["KIND_BY_MANIFEST", "MANIFEST_BY_KIND"]
