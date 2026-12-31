"""Decoding hook processes into directives: the complete measured shape set."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

from pact_harness import paths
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


def test_a_stderr_diagnostic_cannot_fake_a_gate_skip(monkeypatch) -> None:
    """B1/F1 end-to-end: a stderr diagnostic quoting 'no file_path' is not a skip."""
    import pact_harness.engine as engine_module
    from pact_harness.adapters.dsh import DshAdapter
    from pact_harness.contract.events import ActorRef, EventV1, SessionRef, ToolRef
    from pact_harness.engine import EngineConfig, evaluate
    from pact_harness.runtime.abi import HookRun
    from pact_harness.runtime.launch import HookResult
    from pact_harness.runtime.registry import HookRegistration

    # Registry and hook run are stubbed: the test drives the REAL engine over a
    # decoded stderr-derived failure, so the bare-problem claim has a witness in
    # production code rather than a hand-copied predicate.
    cwd = Path.cwd()
    monkeypatch.setattr(engine_module, "registry_for", lambda plugin_root: object())

    stderr = b"Error: no file_path in the tool input\n"
    decoded = decode_hook_output(
        hook="dispatch_gate", exit_code=1, stdout=b"", stderr=stderr
    )
    # The diagnostic still reaches the user through the message; the problem is
    # the bare outcome sentence and cannot satisfy the engine's predicate.
    assert decoded.problem == "hook exited 1"
    assert "no file_path" in (decoded.directives[0].message or "")
    registration = HookRegistration(
        event="PreToolUse",
        group_index=0,
        command_index=0,
        matcher="Edit",
        script=cwd / "probe.py",
        hook="dispatch_gate",
        timeout_s=5.0,
        async_=False,
    )
    result = HookResult(
        hook="dispatch_gate",
        script=cwd / "probe.py",
        exit=1,
        stdout=b"",
        stderr=stderr,
        duration_ms=1,
    )
    hook_run = HookRun(registration=registration, result=result, decoded=decoded)
    monkeypatch.setattr(engine_module, "run_event", lambda *args, **kwargs: (hook_run,))
    event = EventV1(
        id="evt_stderr_probe",
        kind="tool.pre",
        at="2026-12-09T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="probe", cwd=str(cwd), project_dir=str(cwd)),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(canonical="Edit", native="edit", input={"file_path": str(cwd / "README.md")}),
    )
    config = EngineConfig(
        adapter_id="dsh",
        plugin_root=cwd,
        state_root=Path("/tmp/pact-stderr-probe-state"),
        python="python3",
    )
    envelope = evaluate(event, config, adapter=DshAdapter())
    assert envelope.meta.gate_skips == ()
    assert envelope.directives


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
        if not (
            isinstance(func, ast.Name)
            and func.id in {"_directive_text", "_turn_stop_reason", "_turn_stop_flag"}
        ):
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
        # One channel may have more than one source site (additionalContext
        # has a nested and a top-level source); the policy bound must agree.
        assert sites.get(channel, bound_name) == bound_name, (
            f"{channel} extraction sites disagree on the bound: "
            f"{sites.get(channel)} vs {bound_name}"
        )
        sites[channel] = bound_name
    return sites


def test_every_payload_channel_is_manifested() -> None:
    derived = _derived_payload_sites()
    manifest = {site.channel: site.bound for site in PAYLOAD_EXTRACTION_SITES}
    assert len(manifest) == len(PAYLOAD_EXTRACTION_SITES)  # implied by key equality
    assert len({site.channel for site in PAYLOAD_EXTRACTION_SITES}) == len(
        PAYLOAD_EXTRACTION_SITES
    ), "duplicate channel in PAYLOAD_EXTRACTION_SITES"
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


# ─── B1/F1 (PR #39 review): a payload value never reaches problem or a directive ───

_PAYLOAD_ROOTS = frozenset({"payload", "specific"})
_SANITIZING_CALLS = frozenset(
    {
        "_directive_text",
        "_turn_stop_reason",
        "sanitize_directive_text",
        "sanitize_stream_text",
    }
)


class _PayloadRead(ast.NodeVisitor):
    """Detect a payload-rooted read, skipping the allowlisted sanitizers."""

    def __init__(self, derived: frozenset[str]) -> None:
        self.derived = derived
        self.found = False

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in _SANITIZING_CALLS:
            return  # the reviewed path: sanitized before any sink
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            node.attr == "get"
            and isinstance(node.value, ast.Name)
            and node.value.id in _PAYLOAD_ROOTS
        ):
            self.found = True
            return
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if isinstance(node.value, ast.Name) and node.value.id in _PAYLOAD_ROOTS:
            self.found = True
            return
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self.derived:
            self.found = True


def _reads_payload(node: ast.AST, derived: frozenset[str]) -> bool:
    visitor = _PayloadRead(derived)
    visitor.visit(node)
    return visitor.found


def _payload_derived_names(tree: ast.AST) -> frozenset[str]:
    """Locals assigned from a payload read that bypasses a sanitizer."""
    derived: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                continue
            name = node.targets[0].id
            if name in derived:
                continue
            if _reads_payload(node.value, frozenset(derived)):
                derived.add(name)
                changed = True
    return frozenset(derived)


def _unsafe_payload_sinks(source: str) -> list[str]:
    """The three sinks a payload value must never reach unsanitized.

    Dataflow-lite and deliberately conservative: it tracks local names assigned
    from a payload read that bypasses a sanitizer, then keys on the SINKS
    (f-string interpolation, a `problem` assignment, a `Directive.*` argument),
    not on payload reads, so legitimate control flow is not flagged. Honest
    limit: an alias through a helper function, an attribute alias not named
    payload/specific, or a container-mediated flow is not followed -- review
    remains the last line for those shapes.
    """
    tree = ast.parse(source)
    derived = _payload_derived_names(tree)
    bad: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            if _reads_payload(node, derived):
                bad.append(f"payload interpolation at line {node.lineno}")
            continue
        if isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == "problem"
                for target in node.targets
            ) and _reads_payload(node.value, derived):
                bad.append(f"payload value in problem at line {node.lineno}")
            continue
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "Directive"
            and _reads_payload(node, derived)
        ):
            bad.append(
                f"payload value in Directive.{node.func.attr} at line {node.lineno}"
            )
    return bad


def test_no_payload_value_reaches_problem_or_a_directive() -> None:
    """B1/F1: the real decoder has no unsanitized payload sink."""
    source = Path(decode_module.__file__).read_text(encoding="utf-8")
    sinks = _unsafe_payload_sinks(source)
    assert sinks == [], f"payload sink(s) outside the sanitizer: {sinks}"


def test_the_payload_sink_rule_detects_a_seventh_site() -> None:
    """B1/F1: the rule is not a closed loop -- a new unsafe shape fails."""
    problem_sink = '''

def decode_hook_output(payload, specific):
    decision = specific.get("permissionDecision")
    message = f"unknown permissionDecision {decision!r}"
    problem = message
    return problem

'''
    assert _unsafe_payload_sinks(problem_sink), "a seventh problem sink must be reported"
    directive_sink = '''

def decode_hook_output(payload):
    return Directive.notify(f"probe {payload.get('e')}")

'''
    assert _unsafe_payload_sinks(directive_sink), "a payload value in a Directive must be reported"


def test_the_payload_sink_rule_allows_a_sanitized_read() -> None:
    """The control: the reviewed sanitizer path is clean, including via a local."""
    clean = '''

def decode_hook_output(payload):
    text = _directive_text(payload.get("systemMessage"), bound=SYSTEM_MESSAGE_MAX_CHARS)
    return Directive.notify(text)

'''
    assert _unsafe_payload_sinks(clean) == []


def test_unknown_decision_problem_carries_no_payload_text() -> None:
    """B1/F1: the payload value never enters problem or message, both paths."""
    killed = "no file_path"
    cases = (
        (
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": killed}},
            "unknown permissionDecision",
        ),
        ({"decision": killed}, "unknown decision"),
    )
    for payload, expected in cases:
        decoded = run(stdout=payload)
        assert decoded.problem == expected
        assert killed not in (decoded.problem or "")
        message = decoded.directives[0].message or ""
        assert killed not in message
        assert message == expected


def test_an_oversized_unknown_decision_is_not_rendered() -> None:
    """B1/F1: an oversized payload value cannot become an unbounded message."""
    decoded = run(
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "A" * 100_000,
            }
        }
    )
    assert decoded.problem == "unknown permissionDecision"
    assert decoded.directives[0].message == "unknown permissionDecision"
    assert len(decoded.directives[0].message or "") < 100


def test_non_string_decision_values_use_the_fixed_sentence() -> None:
    """Cold-S1: a JSON-valid non-string decision is unknown, never a TypeError."""
    cases = (
        (
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": ["weird"]}},
            "unknown permissionDecision",
        ),
        (
            {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": {"nested": "secret"}}},
            "unknown permissionDecision",
        ),
        ({"decision": ["weird"]}, "unknown decision"),
        ({"decision": {"nested": "secret"}}, "unknown decision"),
    )
    for payload, expected in cases:
        decoded = run(stdout=payload)
        assert decoded.problem == expected, payload
        message = decoded.directives[0].message or ""
        assert message == expected
        assert "weird" not in message
        assert "secret" not in message


def test_the_engine_gate_skip_predicate_ignores_a_payload_no_file_path(monkeypatch) -> None:
    """B1/F1 end-to-end: a payload 'no file_path' cannot fabricate a GateSkip."""
    import pact_harness.engine as engine_module
    from dataclasses import replace
    from pact_harness.adapters.dsh import DshAdapter
    from pact_harness.contract.events import ActorRef, EventV1, SessionRef, ToolRef
    from pact_harness.engine import EngineConfig, evaluate
    from pact_harness.runtime.abi import HookRun
    from pact_harness.runtime.launch import HookResult
    from pact_harness.runtime.registry import HookRegistration

    # Registry and hook run are stubbed: the test asserts the ENGINE's
    # gate-skip predicate over a decoded payload, so no plugin tree is needed
    # (and no skip site is added to the frozen G-64 inventory).
    cwd = Path.cwd()
    monkeypatch.setattr(engine_module, "registry_for", lambda plugin_root: object())

    stdout = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "no file_path",
            }
        }
    ).encode("utf-8")
    decoded = decode_hook_output(
        hook="worktree_guard", exit_code=0, stdout=stdout, stderr=b""
    )
    registration = HookRegistration(
        event="PreToolUse",
        group_index=0,
        command_index=0,
        matcher="Edit",
        script=cwd / "probe.py",
        hook="worktree_guard",
        timeout_s=5.0,
        async_=False,
    )
    result = HookResult(
        hook="worktree_guard",
        script=cwd / "probe.py",
        exit=0,
        stdout=stdout,
        stderr=b"",
        duration_ms=1,
    )
    hook_run = HookRun(registration=registration, result=result, decoded=decoded)
    monkeypatch.setattr(engine_module, "run_event", lambda *args, **kwargs: (hook_run,))
    event = EventV1(
        id="evt_payload_probe",
        kind="tool.pre",
        at="2026-12-09T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="probe", cwd=str(cwd), project_dir=str(cwd)),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(canonical="Edit", native="edit", input={"file_path": str(cwd / "README.md")}),
    )
    config = EngineConfig(
        adapter_id="dsh",
        plugin_root=cwd,
        state_root=Path("/tmp/pact-payload-probe-state"),
        python="python3",
    )
    envelope = evaluate(event, config, adapter=DshAdapter())
    assert envelope.meta.gate_skips == ()
    assert envelope.directives

    # NEW-3 positive control: the classifier must FIRE for a decoded problem
    # that genuinely carries the phrase. A negative-only witness would stay green
    # if _skip_from stopped firing, which is the failure this assertion catches.
    positive = replace(decoded, problem="no file_path")
    positive_run = HookRun(registration=registration, result=result, decoded=positive)
    monkeypatch.setattr(engine_module, "run_event", lambda *args, **kwargs: (positive_run,))
    positive_envelope = evaluate(event, config, adapter=DshAdapter())
    assert [(skip.gate, skip.reason) for skip in positive_envelope.meta.gate_skips] == [
        ("worktree_guard", "no file_path")
    ]


def test_a_nested_additional_context_that_sanitizes_to_empty_falls_back() -> None:
    """F2: a nested value absent after sanitize must not suppress the fallback."""
    decoded = run(
        stdout={
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\x1b[2J"},
            "additionalContext": "legitimate advisory",
        }
    )
    assert [(d.kind, d.text) for d in decoded.directives] == [("inject", "legitimate advisory")]


def test_v4912_wait_filler_gate_tier3_lead_reason_is_not_truncated(tmp_path: Path) -> None:
    """C1 / D-01: real v4.9.12 wait_filler_gate subprocess Tier-3 lead denial (>4,000 chars) passes untruncated."""
    assert DENY_REASON_MAX_CHARS == 8000
    assert BLOCK_REASON_MAX_CHARS == 4000

    harness_root = paths.find_harness_root()
    assert harness_root is not None, "must run inside the harness checkout"
    plugin_root = paths.resolve_plugin_root(env={}, harness_root=harness_root)
    assert plugin_root is not None and plugin_root.is_dir(), "vendored submodule must be checked out"

    hook_path = plugin_root / "hooks" / "wait_filler_gate.py"
    assert hook_path.is_file(), f"missing vendored hook: {hook_path}"

    state_root = tmp_path / "state"
    home_dir = tmp_path / "home"
    proj_dir = tmp_path / "proj"
    home_dir.mkdir(mode=0o700)
    proj_dir.mkdir(parents=True, exist_ok=True)

    session_id = "49120002-2222-4222-8222-000000000002"
    team = f"session-{session_id[:8]}"
    (state_root / "teams" / team).mkdir(parents=True, exist_ok=True)
    (state_root / "teams" / team / "config.json").write_text(
        json.dumps(
            {
                "name": team,
                "createdAt": 0,
                "leadSessionId": session_id,
                "leadAgentId": "team-lead",
                "members": [{"name": "team-lead", "agentType": "pact-orchestrator"}],
            }
        ),
        encoding="utf-8",
    )
    (state_root / "tasks" / team).mkdir(parents=True, exist_ok=True)
    sess_dir = state_root / "pact-sessions" / proj_dir.name / session_id
    sess_dir.mkdir(parents=True, exist_ok=True)
    (sess_dir / "pact-session-context.json").write_text(
        json.dumps(
            {
                "team_name": team,
                "session_id": session_id,
                "project_dir": str(proj_dir),
                "plugin_root": str(plugin_root),
            }
        ),
        encoding="utf-8",
    )

    hook_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PACT_") and not k.startswith("CLAUDE_")
    }
    hook_env.update(
        {
            "HOME": str(home_dir),
            "CLAUDE_CONFIG_DIR": str(state_root),
            "PACT_HOME": str(state_root),
            "CLAUDE_PLUGIN_ROOT": str(plugin_root),
            "CLAUDE_PROJECT_DIR": str(proj_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    frame_bytes = json.dumps(
        {
            "session_id": session_id,
            "cwd": str(proj_dir),
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "sleep 5"},
        }
    ).encode("utf-8")

    proc: subprocess.CompletedProcess[bytes] | None = None
    for _ in range(3):
        proc = subprocess.run(
            [sys.executable, str(hook_path)],
            input=frame_bytes,
            capture_output=True,
            cwd=str(proj_dir),
            env=hook_env,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 2, f"unexpected wait_filler_gate exit {proc.returncode}: {proc.stderr!r}"

    assert proc is not None
    decoded_live = decode_hook_output(
        hook="wait_filler_gate",
        exit_code=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
    )
    assert decoded_live.directives[0].kind == "deny"
    rendered = decoded_live.directives[0].reason or ""
    assert len(rendered) > 4000, f"expected live v4.9.12 Tier-3 lead denial > 4000 chars, got {len(rendered)}"
    assert len(rendered) < DENY_REASON_MAX_CHARS
    assert "[text truncated;" not in rendered
    assert "FILLER-LOCK:" in rendered
    assert "PACT-WAIT-OUTLET:" in rendered

    tail_clauses = (
        "schedule_wakeup",
        "never delivery evidence",
        "CronCreate",
        "something only YOU can write",
        "do NOT arm and do not wait: write it now",
        "anything else (a user reply, a message)",
        "a reply or message arrives as its own turn",
    )
    for tail_clause in tail_clauses:
        assert tail_clause in rendered, f"missing tail clause {tail_clause!r} in live deny reason"

    # ask shares DENY_REASON_MAX_CHARS with deny; feed the same real Tier-3 denial payload.
    decoded_ask = run(
        exit_code=0,
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": rendered,
            }
        },
    )
    assert decoded_ask.directives[0].kind == "ask"
    ask_reason = decoded_ask.directives[0].reason or ""
    assert ask_reason == rendered
    assert "[text truncated;" not in ask_reason
    for tail_clause in tail_clauses:
        assert tail_clause in ask_reason, f"missing tail clause {tail_clause!r} in ask reason"

    exact = "E" * DENY_REASON_MAX_CHARS
    decoded_exact = run(
        exit_code=2,
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": exact,
            }
        },
    )
    assert decoded_exact.directives[0].reason == exact

    over = "W" * (DENY_REASON_MAX_CHARS + 1)
    decoded_over = run(
        exit_code=2,
        stdout={
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": over,
            }
        },
    )
    over_reason = decoded_over.directives[0].reason or ""
    assert over_reason.startswith("W" * DENY_REASON_MAX_CHARS)
    assert DIRECTIVE_TRUNCATION_MARKER.format(bound=DENY_REASON_MAX_CHARS) in over_reason
