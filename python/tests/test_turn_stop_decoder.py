"""A02: decoder extraction of hook turn-stop intent."""

from __future__ import annotations

import json

import pytest

from pact_harness.contract import TURN_STOP_REASON_MAX_CHARS
from pact_harness.runtime.decode import TURN_STOP_MISSING_REASON, decode_hook_output


def run(payload, *, exit_code=0):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return decode_hook_output(hook="sample_hook", exit_code=exit_code, stdout=data, stderr=b"")


def kinds(decoded):
    return [d.kind for d in decoded.directives]


def test_continue_false_emits_turn_stop() -> None:
    decoded = run({"continue": False, "stopReason": "context budget exhausted"})
    assert kinds(decoded) == ["turn_stop"]
    directive = decoded.directives[0]
    assert directive.continue_ is False
    assert directive.stop_reason == "context budget exhausted"
    assert directive.to_dict() == {
        "kind": "turn_stop",
        "continue": False,
        "stop_reason": "context budget exhausted",
    }


def test_call5_combined_deny_turn_stop() -> None:
    decoded = run(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "outside the assigned worktree",
            },
            "continue": False,
            "stopReason": "stop after refusal",
        }
    )
    assert kinds(decoded) == ["deny", "turn_stop"]
    deny, turn_stop = decoded.directives
    assert deny.reason == "outside the assigned worktree"
    assert deny.rule == "sample_hook"
    assert turn_stop.continue_ is False
    assert turn_stop.stop_reason == "stop after refusal"


def test_stop_only_not_silent() -> None:
    decoded = run({"continue": False})
    assert kinds(decoded) == ["turn_stop"]
    assert decoded.directives[0].continue_ is False
    assert decoded.directives[0].stop_reason == TURN_STOP_MISSING_REASON == "(no stopReason supplied)"

    # stopReason alone is not a stop request; an ordinary payload stays silent.
    assert kinds(run({"stopReason": "just a reason"})) == ["silent"]
    assert kinds(run({"continue": False, "stopReason": "   "})) == ["turn_stop"]
    assert run({"continue": False, "stopReason": "   "}).directives[0].stop_reason == TURN_STOP_MISSING_REASON


@pytest.mark.parametrize("value", [True, False, None, 0, 1, "false", "False", [], {}, 0.0])
def test_continue_only_literal_false_is_a_stop(value) -> None:
    if value is False:
        assert kinds(run({"continue": value})) == ["turn_stop"]
    else:
        assert kinds(run({"continue": value})) == ["silent"]


def test_nonbool_and_oversize_safe() -> None:
    for value in (True, 0, 1, "false", None, [], {}):
        assert "turn_stop" not in kinds(run({"continue": value, "stopReason": "must not stop"}))

    oversize = "x" * (TURN_STOP_REASON_MAX_CHARS * 3 + 17)
    decoded = run({"continue": False, "stopReason": oversize})
    assert kinds(decoded) == ["turn_stop"]
    reason = decoded.directives[0].stop_reason
    assert len(reason) <= TURN_STOP_REASON_MAX_CHARS
    assert reason.startswith("x" * 100)
    assert "[text truncated; showing" in reason
    assert decoded.directives[0].to_dict()["stop_reason"] == reason

    hostile = run({"continue": False, "stopReason": "\x1b[31mstop\x1b[0m\x07 now\n"})
    assert hostile.directives[0].stop_reason == "stop now\n"
    assert "\x1b" not in hostile.directives[0].stop_reason
    assert "\x07" not in hostile.directives[0].stop_reason
    for non_string in (123, ["stop"], {"reason": "stop"}, True, None, "   "):
        stripped = run({"continue": False, "stopReason": non_string})
        assert stripped.directives[0].stop_reason == TURN_STOP_MISSING_REASON


def test_existing_decisions_coexist_with_turn_stop() -> None:
    allow = run({"hookSpecificOutput": {"permissionDecision": "defer"}, "continue": False})
    assert kinds(allow) == ["allow", "turn_stop"]
    ask = run({"hookSpecificOutput": {"permissionDecision": "ask", "permissionDecisionReason": "confirm"}, "continue": False})
    assert kinds(ask) == ["ask", "turn_stop"]
    context = run({"hookSpecificOutput": {"additionalContext": "read this"}, "continue": False})
    assert kinds(context) == ["inject", "turn_stop"]
    assert kinds(run({"hookSpecificOutput": {"permissionDecision": "deny"}, "continue": True})) == ["deny"]


def test_refusing_exit_with_continue_false_keeps_deny_first() -> None:
    decoded = run({"continue": False, "stopReason": "gate refused"}, exit_code=2)
    assert kinds(decoded) == ["deny", "turn_stop"]
