"""The prose a platform kit deliberately leaves in its Claude Code form.

Compiling PACT's artifacts for another platform rewrites paths and placeholders
because those do not survive the move. Prose is different: pulling a sentence out
of a paragraph is how a compiler silently changes meaning, and rewriting every
call site is not a P5-sized change. The honest middle is a declaration registry:
each platform-only token in the prose is *classified* -- declared with a pinned
count and a rationale, or scheduled for a rewrite -- and any occurrence the
registry does not account for still warns.

Two properties make the registry a control rather than a comment:

* the count is pinned, so new prose cannot slip in unwarned (a drifted pin is a
  finding, and the witness that requires zero warnings fails until it is
  re-declared or rewritten);
* a token with no declaration for the platform warns even when the count is
  small, so a new platform-only pattern is visible on the first build.

Counting covers every emitted body -- personas and commands, excluding commands
that are excluded from the platform. It does NOT cover skill summaries,
protocols or references: those are referenced by path, not compiled into the
platform document, so their prose is not rewritten or delivered by the kit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from ..adapters.registry import normalize_adapter_id

#: Dispositions a declaration can name. Declaring a token means the platform
#: notes explain the difference and the count is pinned (a rewrite ledger may
#: follow); rewriting means the prose is expected to lose the token; removing
#: means the sentence is expected to disappear from the kit.
DISPOSITIONS: frozenset[str] = frozenset({"declare", "rewrite", "remove"})

#: Platforms whose prose is PACT's native Claude Code language. The measured
#: tokens are correct there, so nothing is declared and nothing warns.
NATIVE_PLATFORMS: frozenset[str] = frozenset({"claude-code"})

#: Every prose token the compiler measures. A token here that has no declaration
#: for a non-native platform makes its occurrences undeclared prose.
PROSE_PATTERNS: tuple[str, ...] = ("ToolSearch", "python3")


@dataclass(frozen=True, slots=True)
class ProseDeclaration:
    """One classified prose token on one platform.

    ``pattern`` is a literal substring, not a regular expression: the tokens are
    names in prose (``ToolSearch``, ``python3``), and a literal keeps the count
    reproducible by hand when a declaration is updated.
    """

    platform: str
    pattern: str
    expected_count: int
    disposition: str
    rationale: str

    def __post_init__(self) -> None:
        if not self.platform or not self.platform.strip():
            raise ValueError("declaration needs a platform")
        if not self.pattern:
            raise ValueError("declaration needs a pattern")
        if self.disposition not in DISPOSITIONS:
            raise ValueError(
                f"disposition must be one of {sorted(DISPOSITIONS)}, got {self.disposition!r}"
            )
        if self.expected_count < 0:
            raise ValueError("expected_count must be non-negative")
        if not self.rationale.strip():
            raise ValueError(
                "a declaration needs a rationale; the count is the control, the reason is the record"
            )
        if self.pattern not in PROSE_PATTERNS:
            raise ValueError(
                f"pattern {self.pattern!r} is not a measured prose token "
                f"({', '.join(PROSE_PATTERNS)}); add it to PROSE_PATTERNS first"
            )

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view, for tests and diagnostics."""
        return {
            "platform": self.platform,
            "pattern": self.pattern,
            "expected_count": self.expected_count,
            "disposition": self.disposition,
            "rationale": self.rationale,
        }


#: The declarations in force. Pinned counts are measured over every emitted body
#: (personas + non-excluded commands); see measure_prose().
#:
#: The python3 pin is 135 at PACT 4.8.42 (131 at 4.8.41), not the 129 the pre-P5
#: compiler reported: that counter measured commands only and skipped the one
#: excluded command, so the two persona occurrences (pact-orchestrator,
#: pact-secretary) were invisible. The declaration covers every emitted body,
#: which is the scope that can drift.
DECLARATIONS: tuple[ProseDeclaration, ...] = (
    ProseDeclaration(
        platform="dsh",
        pattern="ToolSearch",
        expected_count=16,
        disposition="declare",
        rationale=(
            "The DSH platform notes state that ToolSearch does not exist here and that all "
            "tools are already loaded, so the sentences are true once the note is read. "
            "Sixteen paragraph edits would risk changing meaning for no behavioural gain."
        ),
    ),
    ProseDeclaration(
        platform="dsh",
        pattern="python3",
        expected_count=135,
        disposition="declare",
        rationale=(
            "Plugin-relative paths are rewritten absolute, so every call runs unchanged; the "
            "harness verbs are preferable where one exists and the rewrite ledger starts with "
            "the highest-value sites. The count covers every emitted body (135 = 2 persona "
            "occurrences + 133 command occurrences; PACT 4.8.42 adds four command invocations "
            "to the 131 = 2 + 129 measured at 4.8.41); the pre-P5 counter measured commands "
            "only and reported 129, leaving the persona occurrences uncounted."
        ),
    ),
    ProseDeclaration(
        platform="antigravity",
        pattern="ToolSearch",
        expected_count=16,
        disposition="declare",
        rationale=(
            "The Antigravity platform notes state that ToolSearch does not exist here and that "
            "all tools are already loaded, so the prose remains accurate once the platform notes "
            "are read. Rewriting sixteen prose sites would risk altering meaning for no "
            "behavioural gain."
        ),
    ),
    ProseDeclaration(
        platform="antigravity",
        pattern="python3",
        expected_count=135,
        disposition="declare",
        rationale=(
            "Direct python3 helper invocations run via run_command on Antigravity: standalone "
            "compiled playbooks resolve paths against {plugin_root}, while installed plugins "
            "rewrite bundled skill script paths to portable repo-relative (workspace) or "
            "installed-plugin (global) paths and instruct operators to prefix CLI helpers "
            "(pact_harvest.py, session_journal.py, pact-memory) with "
            'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}" (or CLAUDE_CONFIG_DIR=<shell-quoted '
            "stateRoot> on --state-root-pinned installs) so they share the active PACT state "
            "root. The pinned count covers every emitted body (135 = 2 persona occurrences + 133 "
            "non-excluded command occurrences at PACT 4.9.12)."
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class ProseFinding:
    """One prose problem: undeclared occurrences, or a drifted pinned count."""

    platform: str
    pattern: str
    expected: int
    actual: int
    kind: str
    message: str

    def to_dict(self) -> dict[str, object]:
        """A JSON-shaped view, for tests and diagnostics."""
        return {
            "platform": self.platform,
            "pattern": self.pattern,
            "expected": self.expected,
            "actual": self.actual,
            "kind": self.kind,
            "message": self.message,
        }


def validate_declarations(
    declarations: Sequence[ProseDeclaration] = DECLARATIONS,
) -> None:
    """Refuse a registry that hides a token instead of classifying it.

    One declaration per (platform, pattern) is the whole contract: a duplicate
    would let two pins disagree, and a declaration on a native platform would
    claim a problem that platform does not have.
    """
    seen: set[tuple[str, str]] = set()
    for declaration in declarations:
        canonical_platform = normalize_adapter_id(declaration.platform)
        if not canonical_platform:
            raise ValueError("declaration needs a platform")
        if declaration.platform != canonical_platform:
            raise ValueError(
                f"declaration platform {declaration.platform!r} must use canonical id "
                f"{canonical_platform!r}"
            )
        key = (canonical_platform, declaration.pattern)
        if key in seen:
            raise ValueError(f"duplicate prose declaration for {key}")
        if canonical_platform in NATIVE_PLATFORMS:
            raise ValueError(
                f"declaration for native platform {canonical_platform!r} is meaningless"
            )
        seen.add(key)


def declaration_for(
    platform: str,
    pattern: str,
    declarations: Sequence[ProseDeclaration] = DECLARATIONS,
) -> ProseDeclaration | None:
    """The declaration covering one token on one platform, or None."""
    canonical = normalize_adapter_id(platform)
    for declaration in declarations:
        if normalize_adapter_id(declaration.platform) == canonical and declaration.pattern == pattern:
            return declaration
    return None


def declarations_for(
    platform: str,
    declarations: Sequence[ProseDeclaration] = DECLARATIONS,
) -> tuple[ProseDeclaration, ...]:
    """Every declaration for one platform, in registry order."""
    canonical = normalize_adapter_id(platform)
    return tuple(item for item in declarations if normalize_adapter_id(item.platform) == canonical)


def measure_prose(texts: Iterable[str], pattern: str) -> int:
    """Count one token across every emitted body."""
    return sum(text.count(pattern) for text in texts)


def check_prose(
    platform: str,
    texts: Iterable[str],
    *,
    declarations: Sequence[ProseDeclaration] | None = None,
) -> tuple[ProseFinding, ...]:
    """Classify the prose for one platform, returning what is not accounted for.

    An empty result means every occurrence of every measured token is covered by
    a declaration whose pinned count still holds. The result is empty by
    construction for a native platform, where these tokens are correct prose.
    """
    platform = normalize_adapter_id(platform)
    if platform in NATIVE_PLATFORMS:
        return ()
    # Resolved at call time (not bound as a default) so a test can substitute a
    # drifted registry and prove the compiler's warning path actually bites.
    active = DECLARATIONS if declarations is None else declarations
    validate_declarations(active)
    counted = tuple(texts)
    findings: list[ProseFinding] = []
    for pattern in PROSE_PATTERNS:
        actual = measure_prose(counted, pattern)
        declaration = declaration_for(platform, pattern, active)
        if declaration is None:
            if not actual:
                continue
            findings.append(
                ProseFinding(
                    platform=platform,
                    pattern=pattern,
                    expected=0,
                    actual=actual,
                    kind="undeclared",
                    message=(
                        f"{actual} {pattern!r} occurrence(s) in prose with no {platform} "
                        "declaration; declare it with a pinned count and a rationale, or "
                        "rewrite the prose"
                    ),
                )
            )
            continue
        if actual != declaration.expected_count:
            findings.append(
                ProseFinding(
                    platform=platform,
                    pattern=pattern,
                    expected=declaration.expected_count,
                    actual=actual,
                    kind="drift",
                    message=(
                        f"declared {pattern!r} count drifted on {platform}: "
                        f"declared {declaration.expected_count}, measured {actual} across "
                        "the emitted bodies; update the declaration with the prose change"
                    ),
                )
            )
    return tuple(findings)
