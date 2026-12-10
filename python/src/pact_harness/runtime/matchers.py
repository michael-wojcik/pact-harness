"""The matcher grammar shared by every reader of the vendored hooks.json.

Location: python/src/pact_harness/runtime/matchers.py
Used by: runtime.registry (load + dispatch), upstream.inspect/verify/diff,
conformance.coverage/catalog/gates.

A matcher is one of three things: absent or empty (admits every call), a
pipe-separated list of exact tool names, or that same list wrapped in `^...$`
with at most one outer group. The grammar is deliberately closed. No other
construct is accepted, so a matcher can never become a prefix, substring or
wildcard rule, and a matcher the harness cannot interpret raises at load
instead of silently matching nothing.

Matching is whole-string: the parsed alternation is compiled once and applied
with `re.fullmatch`. Because every token is validated as a tool name
(`[A-Za-z][A-Za-z0-9_]*`), the compiled body contains no metacharacter and
fullmatch is exactly set membership for valid tool names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from ..errors import PactHarnessError

#: The longest matcher string the harness will interpret.
MATCHER_MAX_LENGTH: Final[int] = 256

#: The most alternatives one matcher may carry.
MAX_MATCHER_TOKENS: Final[int] = 64

#: The only token shape the grammar admits.
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")

__all__ = [
    "MATCHER_MAX_LENGTH",
    "MAX_MATCHER_TOKENS",
    "Matcher",
    "MatcherSyntaxError",
    "matcher_matches",
    "matcher_tokens",
    "parse_matcher",
]


class MatcherSyntaxError(PactHarnessError):
    """A matcher string the harness cannot interpret unambiguously."""

    def __init__(self, matcher: str | None, reason: str) -> None:
        self.matcher = matcher
        self.reason = reason
        super().__init__(f"matcher {matcher!r}: {reason}")


@dataclass(frozen=True, slots=True)
class Matcher:
    """One parsed matcher: the raw text, its tokens, and the compiled body."""

    raw: str | None
    tokens: tuple[str, ...]
    pattern: re.Pattern[str] | None

    def matches(self, tool_name: str | None) -> bool:
        """Whether this matcher admits one tool call.

        Absent or empty admits every call. A matcher on an event that carries
        no tool name is upstream's own choice, and admitting it keeps the
        harness from silently dropping a registration.
        """
        if self.pattern is None:
            return True
        if tool_name is None:
            return True
        return self.pattern.fullmatch(tool_name) is not None


@lru_cache(maxsize=512)
def parse_matcher(matcher: str | None) -> Matcher:
    """Parse one matcher string.

    Raises MatcherSyntaxError for any form outside the grammar. The caller
    decides whether that is a load failure (registry), a reported error
    (verify), or a skipped comparison (diff).
    """
    raw = matcher
    if raw is None or raw.strip() == "":
        return Matcher(raw, (), None)

    text = raw.strip()
    if len(text) > MATCHER_MAX_LENGTH:
        raise MatcherSyntaxError(raw, f"too long ({len(text)} > {MATCHER_MAX_LENGTH})")

    if "(" in text or ")" in text:
        # A group is legal only as the single outer group of an anchored
        # matcher. A group without anchors is rejected, not interpreted.
        if text.startswith("^") and text.endswith("$"):
            group = text[1:-1]
            if not (group.startswith("(") and group.endswith(")")):
                raise MatcherSyntaxError(raw, "unbalanced group")
            inner = group[1:-1]
            if "(" in inner or ")" in inner:
                raise MatcherSyntaxError(raw, "unbalanced group")
        elif text.startswith("(") and text.endswith(")"):
            raise MatcherSyntaxError(raw, "unanchored pattern")
        else:
            raise MatcherSyntaxError(raw, "unbalanced group")
    else:
        anchored_start = text.startswith("^")
        anchored_end = text.endswith("$")
        if anchored_start or anchored_end:
            if not (anchored_start and anchored_end):
                raise MatcherSyntaxError(raw, "unanchored pattern")
            inner = text[1:-1]
        else:
            inner = text

    parts = [part.strip() for part in inner.split("|")]
    if any(part == "" for part in parts):
        raise MatcherSyntaxError(raw, "empty alternative")

    tokens: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if _NAME.fullmatch(part) is None:
            raise MatcherSyntaxError(raw, f"token {part!r} is not a tool name")
        if part in seen:
            raise MatcherSyntaxError(raw, f"duplicate tool name {part!r}")
        seen.add(part)
        tokens.append(part)
    if len(tokens) > MAX_MATCHER_TOKENS:
        raise MatcherSyntaxError(raw, f"too many alternatives ({len(tokens)} > {MAX_MATCHER_TOKENS})")

    try:
        pattern = re.compile("|".join(tokens))
    except re.error as exc:  # defensive: every token was validated as a name
        raise MatcherSyntaxError(raw, f"pattern could not be compiled: {exc}") from exc
    return Matcher(raw, tuple(tokens), pattern)


def matcher_tokens(matcher: str | None) -> tuple[str, ...]:
    """The exact tool names a matcher admits; `()` means "admits every call"."""
    return parse_matcher(matcher).tokens


def matcher_matches(matcher: str | None, tool_name: str | None) -> bool:
    """Whether a matcher admits one tool call (kept for the existing callers)."""
    return parse_matcher(matcher).matches(tool_name)
