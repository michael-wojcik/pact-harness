"""Decoding hook processes into directives: the complete measured shape set."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from pact_harness.contract import Directive
from pact_harness.runtime import decode as decode_module
from pact_harness.runtime.decode import (
    BLOCK_REASON_MAX_CHARS,
    COMPACT_INSTRUCTIONS_MAX_CHARS,
    CONTEXT_MAX_CHARS,
    DENY_REASON_MAX_CHARS,
    DIRECTIVE_TRUNCATION_MARKER,
    LAUNCH_ERROR_MAX_CHARS,
    PAYLOAD_EXTRACTION_SITES,
    SYSTEM_MESSAGE_MAX_CHARS,
    decode_hook_output,
)


def run(
    *,
    exit_code: int | None = 0,
    stdout: object = None,
    stderr: bytes = b"",
    timed_out: bool = False,
    launch_error: str | None = None,
    inject_target: str = "step",
):
    if stdout is None:
        data = b""
    elif isinstance(stdout, bytes):
        data = stdout
    else:
        data = json.dumps(stdout).encode("utf-8")
    return decode_hook_output(
        hook="sample_hook",
        exit_code=exit_code,
        stdout=data,
        stderr=stderr,
        timed_out=timed_out,
        launch_error=launch_error,
        inject_target=inject_target,
    )


def kinds(decoded) -> list[str]:
    return [directive.kind for directive in decoded.directives]


def test_suppress_output_is_silent() -> None:
    decoded = run(stdout={"suppressOutput": True})
    assert kinds(decoded) == ["silent"]


def test_empty_stdout_clean_exit_is_silent() -> None:
    assert kinds(run()) == ["silent"]


def test_suppress_with_hook_specific_output_is_silent() -> None:
    decoded = run(stdout={"suppressOutput": True, "hookSpecificOutput": {"hookEventName": "PreToolUse"}})
    assert kinds(decoded) == ["silent"]


def test_deny_carries_reason_and_rule() -> None:
    decoded = run(
        exit_code=2,
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "outside the worktree",
            }
        },
    )
    directive = decoded.directives[0]
    assert directive.kind == "deny"
    assert directive.reason == "outside the worktree"
    assert directive.rule == "sample_hook"


def test_ask_is_an_approval_request() -> None:
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": "confirm",
            }
        }
    )
    assert kinds(decoded) == ["ask"]
    assert decoded.directives[0].reason == "confirm"


def test_defer_allows_and_surfaces_the_reason() -> None:
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "defer",
                "permissionDecisionReason": "degraded",
            }
        }
    )
    assert kinds(decoded) == ["allow", "notify"]
    assert decoded.directives[1].text == "degraded"


def test_additional_context_becomes_an_injection() -> None:
    decoded = run(
        stdout={"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "do the thing"}},
        inject_target="user",
    )
    directive = decoded.directives[0]
    assert directive.kind == "inject"
    assert directive.target == "user"
    assert directive.source == "sample_hook"


def test_system_message_becomes_a_warning() -> None:
    decoded = run(stdout={"systemMessage": "heads up"})
    assert kinds(decoded) == ["notify"]
    assert decoded.directives[0].level == "warning"


def test_block_decision_is_a_turn_refusal() -> None:
    decoded = run(stdout={"decision": "block", "reason": "finish the handoff"})
    assert kinds(decoded) == ["block"]
    assert decoded.directives[0].reason == "finish the handoff"


def test_custom_instructions_is_the_compaction_channel() -> None:
    decoded = run(stdout={"custom_instructions": "summarise state"})
    assert kinds(decoded) == ["compact_instructions"]


def test_exit_two_with_stderr_only_denies() -> None:
    decoded = run(exit_code=2, stderr=b"secret detected")
    assert kinds(decoded) == ["deny"]
    reason = decoded.directives[0].reason or ""
    assert reason.startswith("[untrusted hook stderr]")
    assert "secret detected" in reason


def test_exit_two_without_any_reason_still_denies() -> None:
    decoded = run(exit_code=2)
    assert kinds(decoded) == ["deny"]


def test_exit_two_with_non_decision_json_still_denies() -> None:
    decoded = run(exit_code=2, stdout={"suppressOutput": True}, stderr=b"nope")
    assert kinds(decoded) == ["deny"]
    reason = decoded.directives[0].reason or ""
    assert reason.startswith("[untrusted hook stderr]")
    assert "nope" in reason


def test_malformed_json_on_a_clean_exit_is_a_decode_error() -> None:
    decoded = run(stdout=b"{not json")
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].stage == "decode"
    assert decoded.directives[0].fatal is False


def test_malformed_json_on_a_refusal_still_denies() -> None:
    decoded = run(exit_code=2, stdout=b"{not json", stderr=b"refused")
    assert kinds(decoded) == ["deny"]
    reason = decoded.directives[0].reason or ""
    assert reason.startswith("[untrusted hook stderr]")
    assert "refused" in reason


def test_unknown_permission_decision_fails_closed() -> None:
    decoded = run(
        stdout={"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "maybe"}}
    )
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].fatal is True


def test_unknown_top_level_decision_fails_closed() -> None:
    decoded = run(stdout={"decision": "shrug"})
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].fatal is True


def test_crash_is_an_exit_error_not_a_refusal() -> None:
    decoded = run(exit_code=1)
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].stage == "exit"
    assert decoded.directives[0].fatal is False


def test_timeout_is_an_exit_error() -> None:
    decoded = run(exit_code=None, timed_out=True)
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].fatal is False


def test_launch_failure_is_fatal() -> None:
    decoded = run(exit_code=None, launch_error="python3 not found")
    assert kinds(decoded) == ["hook_error"]
    assert decoded.directives[0].fatal is True
    assert decoded.directives[0].stage == "launch"


def test_unknown_top_level_keys_are_ignored() -> None:
    decoded = run(
        stdout={"suppressOutput": True, "pactGateHealth": {"hook": "x", "status": "failed"}}
    )
    assert kinds(decoded) == ["silent"]


def test_deny_and_context_together_keep_both() -> None:
    decoded = run(
        exit_code=2,
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "no",
                "additionalContext": "why",
            },
            "systemMessage": "blocked",
        },
    )
    assert kinds(decoded) == ["deny", "inject", "notify"]
    assert all(isinstance(directive, Directive) for directive in decoded.directives)


def test_a_decoded_injection_carries_the_emitting_gate() -> None:
    decoded = run(stdout={"hookSpecificOutput": {"additionalContext": "ctx"}})
    inject = next(d for d in decoded.directives if d.kind == "inject")
    assert inject.gate == "sample_hook"
    assert inject.source == "sample_hook"
    assert inject.to_dict()["gate"] == "sample_hook"


def test_a_decoded_block_carries_the_emitting_gate() -> None:
    decoded = run(stdout={"decision": "block", "reason": "finish the handoff"})
    block = next(d for d in decoded.directives if d.kind == "block")
    assert block.gate == "sample_hook"


def test_a_decoded_notification_carries_the_emitting_gate() -> None:
    decoded = run(stdout={"systemMessage": "heads up"})
    notify = next(d for d in decoded.directives if d.kind == "notify")
    assert notify.gate == "sample_hook"

    deferred = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "defer",
                "permissionDecisionReason": "heads up",
            }
        }
    )
    defer_notify = next(d for d in deferred.directives if d.kind == "notify")
    assert defer_notify.gate == "sample_hook"


def test_a_decoded_deny_keeps_rule_and_has_no_gate() -> None:
    decoded = run(exit_code=2, stderr=b"blocked")
    deny = next(d for d in decoded.directives if d.kind == "deny")
    assert deny.rule == "sample_hook"
    assert deny.gate is None
    assert "gate" not in deny.to_dict()


def test_payload_reason_is_sanitized_and_head_bounded() -> None:
    """G-66: the deny/ask reason is strip -> head-bound, never silently cut."""
    dirty = "\x1b[2Jtitle\x1b]0;x\x07clean\x1b[31mred\x1b[0m"
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": dirty,
            }
        }
    )
    deny = decoded.directives[0]
    assert deny.kind == "deny"
    reason = deny.reason or ""
    assert "\x1b" not in reason
    assert "\x07" not in reason
    assert reason == "titlecleanred"

    over = "A" * (DENY_REASON_MAX_CHARS + 1)
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "deny",
                "permissionDecisionReason": over,
            }
        }
    )
    reason = decoded.directives[0].reason or ""
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=DENY_REASON_MAX_CHARS)
    assert reason.startswith("A" * DENY_REASON_MAX_CHARS)
    assert marker in reason

    under = "B" * (DENY_REASON_MAX_CHARS - 1)
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "deny",
                "permissionDecisionReason": under,
            }
        }
    )
    assert decoded.directives[0].reason == under

    # Sanitize-then-bound: escape bytes do not consume the budget.
    padded = "\x1b[31m" * 500 + "useful"
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "deny",
                "permissionDecisionReason": padded,
            }
        }
    )
    assert decoded.directives[0].reason == "useful"


def test_block_reason_is_sanitized_and_head_bounded() -> None:
    decoded = run(stdout={"decision": "block", "reason": "\x1b[1mstop\x1b[0m now"})
    block = next(d for d in decoded.directives if d.kind == "block")
    assert block.reason == "stop now"

    over = "X" * (BLOCK_REASON_MAX_CHARS + 10)
    decoded = run(stdout={"decision": "block", "reason": over})
    block = next(d for d in decoded.directives if d.kind == "block")
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=BLOCK_REASON_MAX_CHARS)
    assert (block.reason or "").startswith("X" * BLOCK_REASON_MAX_CHARS)
    assert marker in (block.reason or "")

    empty = run(stdout={"decision": "block", "reason": "\x1b[0m"})
    block = next(d for d in empty.directives if d.kind == "block")
    assert block.reason == "PACT refused the turn end"


def test_additional_context_is_sanitized_and_head_bounded() -> None:
    decoded = run(
        stdout={"hookSpecificOutput": {"additionalContext": "\x1b[2mline\x1b[0m\nctx"}}
    )
    inject = next(d for d in decoded.directives if d.kind == "inject")
    assert inject.text == "line\nctx"

    corpus_shaped = ("row\n" * 1105)[:2211]
    decoded = run(
        stdout={"hookSpecificOutput": {"additionalContext": corpus_shaped}}
    )
    inject = next(d for d in decoded.directives if d.kind == "inject")
    assert inject.text == corpus_shaped

    over = "C" * (CONTEXT_MAX_CHARS + 1)
    decoded = run(stdout={"hookSpecificOutput": {"additionalContext": over}})
    inject = next(d for d in decoded.directives if d.kind == "inject")
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=CONTEXT_MAX_CHARS)
    assert (inject.text or "").startswith("C" * CONTEXT_MAX_CHARS)
    assert marker in (inject.text or "")

    fallback = run(stdout={"additionalContext": "top-level ctx"})
    inject = next(d for d in fallback.directives if d.kind == "inject")
    assert inject.text == "top-level ctx"


def test_system_message_and_custom_instructions_are_sanitized() -> None:
    decoded = run(stdout={"systemMessage": "\x1b[31mheads\x1b[0m up"})
    notify = next(d for d in decoded.directives if d.kind == "notify")
    assert notify.text == "heads up"

    over = "D" * (SYSTEM_MESSAGE_MAX_CHARS + 1)
    decoded = run(stdout={"systemMessage": over})
    notify = next(d for d in decoded.directives if d.kind == "notify")
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=SYSTEM_MESSAGE_MAX_CHARS)
    assert (notify.text or "").startswith("D" * SYSTEM_MESSAGE_MAX_CHARS)
    assert marker in (notify.text or "")

    decoded = run(stdout={"custom_instructions": "\x1b[1m\x1b[0msummarise state"})
    compact = next(d for d in decoded.directives if d.kind == "compact_instructions")
    assert compact.text == "summarise state"

    over = "E" * (COMPACT_INSTRUCTIONS_MAX_CHARS + 1)
    decoded = run(stdout={"custom_instructions": over})
    compact = next(d for d in decoded.directives if d.kind == "compact_instructions")
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=COMPACT_INSTRUCTIONS_MAX_CHARS)
    assert (compact.text or "").startswith("E" * COMPACT_INSTRUCTIONS_MAX_CHARS)
    assert marker in (compact.text or "")


def test_empty_after_sanitize_is_absent_and_keeps_the_fallback() -> None:
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "deny",
                "permissionDecisionReason": "\x1b[0m",
            }
        }
    )
    assert decoded.directives[0].reason == "PACT gate denied the call"

    for payload in (
        {"systemMessage": "\x1b[0m"},
        {"hookSpecificOutput": {"additionalContext": "\x1b[0m"}},
        {"custom_instructions": "\x1b[0m"},
    ):
        decoded = run(stdout=payload)
        assert kinds(decoded) == ["silent"], payload


def test_launch_error_splits_the_problem_sentence_from_the_message() -> None:
    decoded = run(exit_code=None, launch_error="python3 not found")
    assert decoded.problem == "hook launch failed"
    hook_error = decoded.directives[0]
    assert hook_error.stage == "launch"
    assert hook_error.fatal is True
    assert (hook_error.message or "").startswith("hook launch failed: ")
    assert "python3 not found" in (hook_error.message or "")

    dirty = run(exit_code=None, launch_error="\x1b[31mpython3 not found\x1b[0m")
    assert "\x1b" not in (dirty.directives[0].message or "")
    assert "python3 not found" in (dirty.directives[0].message or "")

    over = run(exit_code=None, launch_error="Z" * (LAUNCH_ERROR_MAX_CHARS + 1))
    marker = DIRECTIVE_TRUNCATION_MARKER.format(bound=LAUNCH_ERROR_MAX_CHARS)
    assert marker in (over.directives[0].message or "")

    empty = run(exit_code=None, launch_error="\x1b[0m")
    assert empty.problem == "hook launch failed"
    assert empty.directives[0].message == "hook launch failed"


def test_a_diagnostic_cannot_fake_a_gate_skip() -> None:
    """The gate-skip classifier keys on the BARE problem, never the message."""
    decoded = decode_hook_output(
        hook="dispatch_gate",
        exit_code=1,
        stdout=b"",
        stderr=b"Error: no file_path in the tool input\n",
    )
    assert decoded.problem == "hook exited 1"
    message = decoded.directives[0].message or ""
    assert "no file_path" in message
    # The engine's skip predicate (engine.py) is reproduced here: only the bare
    # problem can satisfy it, and the bare problem cannot contain the phrase.
    assert not (decoded.problem and "no file_path" in decoded.problem)


def test_payload_stays_raw_on_the_decoded_hook() -> None:
    dirty = "\x1b[31mraw\x1b[0m"
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "permissionDecision": "deny",
                "permissionDecisionReason": dirty,
            },
            "systemMessage": dirty,
        }
    )
    assert decoded.payload is not None
    assert decoded.payload["hookSpecificOutput"]["permissionDecisionReason"] == dirty
    assert decoded.payload["systemMessage"] == dirty
    assert decoded.directives[0].reason == "raw"


def _derived_payload_sites(source: str | None = None) -> dict[str, str]:
    """AST-scan the decoder for payload extraction sites (G-66)."""
    if source is None:
        source = Path(decode_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    sites: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "_directive_text"):
            continue
        assert node.args, "an extraction site must pass a payload value"
        argument = node.args[0]
        keys = {
            child.args[0].value
            for child in ast.walk(argument)
            if isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr == "get"
            and child.args
            and isinstance(child.args[0], ast.Constant)
            and isinstance(child.args[0].value, str)
        }
        if keys:
            assert len(keys) == 1, f"ambiguous extraction channels: {sorted(keys)}"
            channel = keys.pop()
        else:
            assert isinstance(argument, ast.Name), "unrecognized extraction expression"
            channel = argument.id
        bound_name = None
        for keyword in node.keywords:
            if keyword.arg == "bound":
                assert isinstance(keyword.value, ast.Name)
                bound_name = keyword.value.id
        assert bound_name is not None, f"{channel} does not name its policy bound"
        assert channel not in sites, f"duplicate extraction site for {channel}"
        sites[channel] = bound_name
    return sites


def test_every_payload_channel_is_manifested() -> None:
    derived = _derived_payload_sites()
    manifest = {site.channel: site.bound for site in PAYLOAD_EXTRACTION_SITES}
    assert len(manifest) == len(PAYLOAD_EXTRACTION_SITES) == 6
    assert set(derived) == set(manifest), (
        "unmanifested payload channel(s): "
        f"{sorted(set(derived) - set(manifest))}; "
        "manifest channel(s) with no extraction site: "
        f"{sorted(set(manifest) - set(derived))}"
    )
    for channel, bound_name in derived.items():
        assert getattr(decode_module, bound_name) == manifest[channel], (
            f"{channel} extracts under {bound_name}, manifest says {manifest[channel]}"
        )


def test_the_manifest_boundary_detects_a_new_unmanifested_site() -> None:
    """The AST control: a new extraction absent from the manifest is reported."""
    synthetic = '''

def decode_hook_output():
    return _directive_text(payload.get("newChannel"), bound=SYSTEM_MESSAGE_MAX_CHARS)

'''
    derived = _derived_payload_sites(source=synthetic)
    manifest = {site.channel for site in PAYLOAD_EXTRACTION_SITES}
    assert set(derived) - manifest == {"newChannel"}

