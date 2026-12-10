"""The shared matcher grammar: exact, closed, and fail-closed.

W-A from the frozen contract (docs/architecture/upstream-pin-matcher-vocabulary.md
§6.2). Every accepted form yields the token tuple it names; every rejected form
fails with the stated reason; the compiled predicate is whole-string and never a
pattern that could widen a gate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime.matchers import (
    MAX_MATCHER_TOKENS,
    MATCHER_MAX_LENGTH,
    MatcherSyntaxError,
    matcher_matches,
    matcher_tokens,
    parse_matcher,
)
from pact_harness.runtime.registry import HookRegistry
from pact_harness.runtime.vocabulary import CANONICAL_TOOLS

from matcher_fixtures import ANCHORED_V494, anchored

#: Distinct non-empty matchers in the pinned v4.9.4 registry (35 registrations,
#: 9 matchers, measured). W-A asserts this so the equivalence witness cannot
#: silently iterate zero matchers; re-measure with any pin bump.
PINNED_MATCHER_COUNT = 9


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


ACCEPT_CASES = [
    (None, ()),
    ("", ()),
    ("   ", ()),
    ("Bash", ("Bash",)),
    ("Edit|Write", ("Edit", "Write")),
    ("TaskCreate|TaskUpdate", ("TaskCreate", "TaskUpdate")),
    (ANCHORED_V494, tuple(ANCHORED_V494[2:-2].split("|"))),
    ("^Agent|Bash$", ("Agent", "Bash")),
    ("^(Agent)$", ("Agent",)),
    ("Edit | Write", ("Edit", "Write")),
]


@pytest.mark.parametrize(("raw", "tokens"), ACCEPT_CASES)
def test_accepted_forms_and_tokens(raw: str | None, tokens: tuple[str, ...]) -> None:
    parsed = parse_matcher(raw)
    assert parsed.tokens == tokens
    assert parsed.raw == raw
    if tokens:
        assert parsed.pattern is not None
    else:
        assert parsed.pattern is None


REJECT_CASES = [
    ("^Agent", "unanchored pattern"),
    ("Agent$", "unanchored pattern"),
    ("Agent|bash.*", "token 'bash.*' is not a tool name"),
    ("Edit||Write", "empty alternative"),
    ("Edit|Edit", "duplicate tool name 'Edit'"),
    ("(Edit|Write)", "unanchored pattern"),
    ("^((A|B))$", "unbalanced group"),
    ("^(A|B", "unbalanced group"),
    ("A|B)$", "unbalanced group"),
    ("[AB]ash", "token '[AB]ash' is not a tool name"),
    ("A{,20}", "token 'A{,20}' is not a tool name"),
]


@pytest.mark.parametrize(("raw", "reason"), REJECT_CASES)
def test_rejected_forms_state_the_reason(raw: str, reason: str) -> None:
    with pytest.raises(MatcherSyntaxError) as caught:
        parse_matcher(raw)
    assert caught.value.reason == reason
    assert str(caught.value) == f"matcher {raw!r}: {reason}"


def test_escaped_close_paren_reports_the_measured_token() -> None:
    # Contract §2.2 row '^(Edit|Write\)$' expects "token 'Write\)' is not a
    # tool name"; its reason does not follow from §2.4's own group strip, whose
    # measured token is 'Write\\'. Measured behaviour wins and the divergence is
    # recorded in the contract's §8.3.
    with pytest.raises(MatcherSyntaxError) as caught:
        parse_matcher(r"^(Edit|Write\)$")
    assert caught.value.reason == r"token 'Write\\' is not a tool name"


def test_length_and_alternative_bounds() -> None:
    with pytest.raises(MatcherSyntaxError) as too_long:
        parse_matcher("A" * (MATCHER_MAX_LENGTH + 1))
    assert too_long.value.reason == f"too long ({MATCHER_MAX_LENGTH + 1} > {MATCHER_MAX_LENGTH})"

    names = [f"T{index}" for index in range(MAX_MATCHER_TOKENS + 1)]
    with pytest.raises(MatcherSyntaxError) as too_many:
        parse_matcher("|".join(names))
    assert too_many.value.reason == (
        f"too many alternatives ({MAX_MATCHER_TOKENS + 1} > {MAX_MATCHER_TOKENS})"
    )


def test_parse_is_cached() -> None:
    assert parse_matcher("Edit|Write") is parse_matcher("Edit|Write")


def test_absent_and_empty_matchers_admit_everything() -> None:
    for matcher in (None, "", "   "):
        assert matcher_tokens(matcher) == ()
        assert matcher_matches(matcher, "Edit")
        assert matcher_matches(matcher, None)


def test_matcher_without_tool_name_admits_one_call() -> None:
    # A matcher on an event that carries no tool is upstream's own choice;
    # admitting it keeps the harness from dropping a registration.
    assert matcher_matches("Edit|Write", None)


@pytest.mark.parametrize("name", sorted(CANONICAL_TOOLS))
def test_fullmatch_is_exactly_set_membership_for_pinned_matchers(name: str) -> None:
    registry = HookRegistry.from_plugin_root(plugin_root())
    matchers = sorted({item.matcher for item in registry.registrations if item.matcher})
    # Pin the measured size: an empty set would make this loop report a green
    # witness without executing a single assertion. v4.9.4 carries 9; re-measure
    # with any pin bump rather than deleting the assertion.
    assert len(matchers) == PINNED_MATCHER_COUNT, matchers
    for matcher in matchers:
        assert matcher_matches(matcher, name) == (name in matcher_tokens(matcher)), (matcher, name)
        # Wrapping an exact alternation in anchors does not widen it. A matcher
        # that already carries the anchors (v4.9.4 ships one) is used as-is:
        # re-wrapping would produce '^(^(...)$)$' and raise MatcherSyntaxError.
        anchored_form = anchored(matcher)
        assert anchored(anchored_form) == anchored_form, matcher
        assert matcher_matches(anchored_form, name) == (
            name in matcher_tokens(matcher)
        ), (matcher, name)


def test_fullmatch_rejects_prefixes_and_case_variants() -> None:
    assert matcher_matches("Edit|Write", "Edit")
    assert not matcher_matches("Edit|Write", "EditNotebook")
    assert not matcher_matches("Edit", "edit")
