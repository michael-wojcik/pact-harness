"""Adapter discovery.

Detection follows the same rule as the rest of the harness: prefer an explicit
answer, then a platform marker, and never guess past a marker that contradicts
another. Naming an unimplemented adapter produces a message rather than a silent
fallback to a different one.

Detection returns a shipped id for an unmarked host and for platform markers. An
explicit `PACT_ADAPTER` is alias-normalised but otherwise passed through, so a
typo reaches the resolver's message instead of being silently guessed at;
`agy` (shorthand CLI alias for `antigravity`) and `generic` (legacy alias for
`mcp`) are the aliases in that path today. Because the portable adapter was
named after the MCP transport it speaks rather than the "generic platform"
idea, `generic` is normalised on the way in rather than left to fail resolution
later. Before that alias existed, `detect_adapter({})` returned `generic` on a
host with no platform markers while `get_adapter("generic")` refused it and the
shipped id was `mcp`, so `pact doctor` called the platform unimplemented on
exactly the host where the shipped adapter is the answer (G-17).
"""

from __future__ import annotations

import os
from typing import Mapping

from .base import PlatformAdapter


class NotImplementedAdapterError(NotImplementedError):
    """The adapter was named but is not part of this build."""


_IMPLEMENTED = ("antigravity", "claude-code", "dsh", "kimi-code", "mcp")

#: Shorthand and legacy ids accepted for an adapter whose canonical id is the
#: value. Aliases keep shorthand CLI names (such as ``agy``) and legacy
#: documented ids (such as ``generic``) resolving instead of failing as
#: unimplemented.
ADAPTER_ALIASES: Mapping[str, str] = {"agy": "antigravity", "generic": "mcp"}


def normalize_adapter_id(adapter_id: str) -> str:
    """Map a legacy or aliased adapter id to the shipped one."""
    candidate = adapter_id.strip()
    return ADAPTER_ALIASES.get(candidate, candidate)


def available_adapters() -> tuple[str, ...]:
    """Adapter ids this build implements."""
    return _IMPLEMENTED


def detect_adapter(env: Mapping[str, str] | None = None) -> str:
    """Guess the platform from the environment, returning a shipped id.

    The unmarked case is the shipped portable adapter (`mcp`), not the old
    `generic` alias: detection answers "which adapter should run here", and an
    id this build refuses is never that answer. An explicit `PACT_ADAPTER` is
    normalised the same way but otherwise returned as given, so a typo still
    reaches the resolver's message instead of being silently guessed at.
    """
    environ = os.environ if env is None else env
    explicit = (environ.get("PACT_ADAPTER") or "").strip()
    if explicit:
        return normalize_adapter_id(explicit)
    if (environ.get("DSH_SESSION_ID") or "").strip() or (environ.get("DSH_PROFILE") or "").strip():
        return "dsh"
    if (environ.get("KIMI_PLUGIN_ROOT") or "").strip():
        return "kimi-code"
    if (environ.get("CLAUDE_PLUGIN_ROOT") or "").strip():
        return "claude-code"
    if (
        (environ.get("ANTIGRAVITY_PLUGIN_ROOT") or "").strip()
        or (environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
        or (environ.get("ANTIGRAVITY_SESSION_ID") or "").strip()
        or (environ.get("AGY_SESSION_ID") or "").strip()
        or (environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
        or (environ.get("ANTIGRAVITY_AGENT") or "").strip()
    ):
        return "antigravity"
    return "mcp"


def get_adapter(adapter_id: str) -> PlatformAdapter:
    """Return the adapter for an id (or an alias of one), refusing everything else."""
    canonical = normalize_adapter_id(adapter_id)
    if canonical == "antigravity":
        from .antigravity import AntigravityAdapter

        return AntigravityAdapter()
    if canonical == "claude-code":
        from .claude_code import ClaudeCodeAdapter

        return ClaudeCodeAdapter()
    if canonical == "dsh":
        from .dsh import DshAdapter

        return DshAdapter()
    if canonical == "kimi-code":
        from .kimi_code import KimiCodeAdapter

        return KimiCodeAdapter()
    if canonical == "mcp":
        from .portable import PortableAdapter

        return PortableAdapter()
    raise NotImplementedAdapterError(
        f"adapter {canonical!r} is not implemented in this build; "
        f"available: {', '.join(_IMPLEMENTED)}"
    )
