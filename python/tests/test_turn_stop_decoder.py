"""A02: decoder extraction of hook turn-stop intent."""

from __future__ import annotations

import json

import pytest

from pact_harness.contract import TURN_STOP_REASON_MAX_CHARS
from pact_harness.runtime.decode import TURN_STOP_MISSING_REASON, decode_hook_output


def run(payload, *, exit_code=0, hook="sample_hook"):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return decode_hook_output(hook=hook, exit_code=exit_code, stdout=data, stderr=b"")


def kinds(decoded):
    return [d.kind for d in decoded.directives]


def test_continue_false_emits_turn_stop() -> None:
    decoded = run({"continue": False, "stopReason": "context budget exhausted"})
    assert kinds(decoded) == ["turn_stop"]
    directive = decoded.directives[0]
    assert directive.continue_ is False
    assert directive.stop_reason == "context budget exhausted"
    assert directive.gate == "sample_hook"
    assert directive.to_dict() == {
        "kind": "turn_stop",
        "continue": False,
        "stop_reason": "context budget exhausted",
        "gate": "sample_hook",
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
    assert turn_stop.gate == "sample_hook"


def test_unicode_astral_reason_bound_is_code_points_and_never_split() -> None:
    """Decoded stopReason bounds and truncates by code point, preserving whole astral characters."""
    astral = "\U0001f680"  # rocket, one code point / two UTF-16 code units
    # 1001 astral code points exceed 2000 UTF-16 code units. The decoder must
    # still retain them unchanged: its bound is measured in code points.
    astral_1001 = astral * 1001
    decoded_1001 = run({"continue": False, "stopReason": astral_1001}).directives[0]
    assert decoded_1001.stop_reason == astral_1001
    assert len(decoded_1001.stop_reason) == 1001
    assert decoded_1001.to_dict()["stop_reason"] == astral_1001
    # The decoder reserves space for its truncation marker inside the 2000
    # code point wire budget: 1952 code points fit without truncation, and
    # the next code point triggers a marked head-bound of 1952 + newline + marker.
    head = 1952
    exact = run({"continue": False, "stopReason": astral * head}).directives[0]
    assert exact.stop_reason == astral * head
    assert len(exact.stop_reason) == head
    truncated = run({"continue": False, "stopReason": astral * (head + 1)}).directives[0]
    assert truncated.stop_reason == astral * head + "\n[text truncated; showing first 1952 characters]"
    assert len(truncated.stop_reason) == TURN_STOP_REASON_MAX_CHARS
    assert len(truncated.stop_reason) == 1952 + 1 + 47
    # Not merely accepted: a 2001-code-point reason is head-bounded with a
    # fit-in-bound marker, and every retained character is a whole rocket.
    over = astral * (TURN_STOP_REASON_MAX_CHARS + 1)
    bounded = run({"continue": False, "stopReason": over}).directives[0].stop_reason
    assert len(bounded) <= TURN_STOP_REASON_MAX_CHARS
    assert "\n[text truncated; showing" in bounded
    prefix = bounded.split("\n[text truncated; showing", 1)[0]
    assert prefix and set(prefix) == {astral}
    assert prefix == astral * len(prefix)
    assert bounded.startswith(prefix)
    assert len(bounded) == TURN_STOP_REASON_MAX_CHARS
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in bounded)


def test_stop_only_not_silent() -> None:
    decoded = run({"continue": False})
    assert kinds(decoded) == ["turn_stop"]
    assert decoded.directives[0].continue_ is False
    assert decoded.directives[0].stop_reason == TURN_STOP_MISSING_REASON == "(no stopReason supplied)"
    assert decoded.directives[0].gate == "sample_hook"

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
    assert decoded.directives[1].gate == "sample_hook"


def test_stop_attribution_comes_only_from_the_actual_decoding_hook() -> None:
    # A payload cannot name, spoof, or erase the emitting hook. Its metadata
    # fields are ordinary hook output keys, never provenance.
    for hook in ("acceptance_stall_launcher", "stop_background_gate", "turn_stop_fixture"):
        payload = {
            "continue": False,
            "stopReason": "authored stop",
            "gate": "merge_guard_pre",
            "rule": "merge_guard_pre",
            "hook": "merge_guard_pre",
            "meta": {"hook": "merge_guard_pre"},
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "unrelated first refusal",
                "gate": "merge_guard_pre",
            },
        }
        decoded = run(payload, hook=hook)
        assert kinds(decoded) == ["deny", "turn_stop"]
        assert decoded.directives[0].rule == hook
        assert decoded.directives[1].gate == hook
        assert decoded.directives[1].stop_reason == "authored stop"
    # Even the adapter-supplied missing-reason fallback remains attributable.
    fallback = run({"continue": False, "gate": "merge_guard_pre"}, hook="acceptance_stall_launcher")
    assert fallback.directives[0].stop_reason == TURN_STOP_MISSING_REASON
    assert fallback.directives[0].gate == "acceptance_stall_launcher"
    # Non-stops remain non-stops when a payload carries gate-like fields;
    # an inject's gate is still the actual decoding hook, not payload text.
    ordinary = run({"hookSpecificOutput": {"additionalContext": "advice"}, "gate": "acceptance_stall_launcher"}, hook="ordinary_gate")
    assert kinds(ordinary) == ["inject"]
    assert ordinary.directives[0].gate == "ordinary_gate"
