"""A03: engine fold order, typed turn_stop detection and envelope versions."""

from __future__ import annotations

import sys
from pathlib import Path

from pact_harness import engine as engine_module
from pact_harness.adapters.base import LegacyFrame
from pact_harness.contract import Directive, EventV1, SessionRef, ToolRef
from pact_harness.engine import EngineConfig, evaluate, fold
from pact_harness.runtime.abi import HookRun
from pact_harness.runtime.decode import TURN_STOP_MISSING_REASON, DecodedHook, decode_hook_output
from pact_harness.runtime.env import HookEnv
from pact_harness.runtime.launch import HookResult
from pact_harness.runtime.registry import HookRegistration
from pact_harness.contract import EnvelopeMeta, EnvelopeV1, EnvelopeV2, envelope_for, dumps_envelope, loads_envelope


def run_of(hook: str, *directives: Directive, problem: str | None = None) -> HookRun:
    registration = HookRegistration(
        event="PreToolUse",
        group_index=0,
        command_index=0,
        matcher=None,
        script=Path("/tmp") / f"{hook}.py",
        hook=hook,
        timeout_s=None,
        async_=False,
    )
    result = HookResult(
        hook=hook,
        script=registration.script,
        exit=0,
        stdout=b"",
        stderr=b"",
        duration_ms=1,
    )
    return HookRun(
        registration=registration,
        result=result,
        decoded=DecodedHook(directives=tuple(directives), problem=problem),
    )


def event_of() -> EventV1:
    return EventV1(
        id="evt-a03",
        kind="tool.pre",
        at="2026-12-17T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess-a03", cwd="/tmp"),
        tool=ToolRef(canonical="Edit", native="edit", input={}),
    )


def kinds(directives) -> list[str]:
    return [directive.kind for directive in directives]


class StubAdapter:
    id = "dsh"

    def legacy_stdin(self, event: EventV1) -> LegacyFrame:
        return LegacyFrame(data=b"{}", source="stub")

    def hook_env(self, event: EventV1, context) -> HookEnv:
        return HookEnv(values={})

    def render(self, directives, event: EventV1):
        return list(directives)


def evaluate_with(monkeypatch, runs: tuple[HookRun, ...]) -> EnvelopeV1 | EnvelopeV2:
    monkeypatch.setattr(engine_module, "registry_for", lambda plugin_root: object())
    captured = {}

    def fake_run_event(registry, manifest_event, **kwargs):
        captured["manifest_event"] = manifest_event
        captured["runs"] = runs
        return runs

    monkeypatch.setattr(engine_module, "run_event", fake_run_event)
    config = EngineConfig(
        adapter_id="dsh",
        plugin_root=Path("/nonexistent/plugin"),
        state_root=Path("/nonexistent/state"),
        python=sys.executable,
    )
    envelope = evaluate(event_of(), config, adapter=StubAdapter())
    assert captured["manifest_event"] == "PreToolUse"
    return envelope


def test_deny_precedes_turn_stop(monkeypatch) -> None:
    deny = Directive.deny("blocked", rule="dispatch_gate")
    stop = Directive.turn_stop("budget exhausted")
    # Fold order is refusal first regardless of hook order.
    assert kinds(fold((run_of("stop_hook", stop), run_of("deny_hook", deny)), event_of())) == [
        "deny",
        "turn_stop",
    ]
    assert kinds(fold((run_of("deny_hook", deny), run_of("stop_hook", stop)), event_of())) == [
        "deny",
        "turn_stop",
    ]
    # A single hook emitting both (call5 shape) and separate hooks both land v2.
    both = run_of("combined", deny, stop)
    envelope = evaluate_with(monkeypatch, (both,))
    assert isinstance(envelope, EnvelopeV2)
    assert kinds(envelope.directives) == ["deny", "turn_stop"]
    assert envelope.directives[0].reason == "blocked"
    assert envelope.directives[1].stop_reason == "budget exhausted"
    separate = evaluate_with(monkeypatch, (run_of("stop_hook", stop), run_of("deny_hook", deny)))
    assert isinstance(separate, EnvelopeV2)
    assert kinds(separate.directives) == ["deny", "turn_stop"]


def test_ordinary_envelope_stays_v1(monkeypatch) -> None:
    envelope = evaluate_with(
        monkeypatch,
        (
            run_of("dispatch_gate", Directive.inject("consider this", target="step", source="dispatch_gate", gate="dispatch_gate")),
            run_of("merge_guard_post", Directive.notify("advice")),
            run_of("deny_hook", Directive.deny("blocked", rule="deny_hook")),
        ),
    )
    assert isinstance(envelope, EnvelopeV1)
    assert not isinstance(envelope, EnvelopeV2)
    assert envelope.v == 1
    assert kinds(envelope.directives) == ["deny", "inject", "notify"]
    payload = envelope.to_dict()
    assert payload["v"] == 1
    assert "continue" not in str(payload)
    assert "stop_reason" not in str(payload)

    # An allow/silent-only ordinary evaluation is also v1.
    ordinary = evaluate_with(monkeypatch, (run_of("allow_hook", Directive.allow()),))
    assert isinstance(ordinary, EnvelopeV1)
    assert kinds(ordinary.directives) == ["silent"]


def test_turn_stop_only_is_v2(monkeypatch) -> None:
    stop = Directive.turn_stop("budget exhausted")
    assert kinds(fold((run_of("stop_hook", stop),), event_of())) == ["turn_stop"]
    envelope = evaluate_with(monkeypatch, (run_of("stop_hook", stop),))
    assert isinstance(envelope, EnvelopeV2)
    assert envelope.v == 2
    assert kinds(envelope.directives) == ["turn_stop"]
    payload = envelope.to_dict()
    assert payload["v"] == 2
    assert payload["directives"] == [
        {"kind": "turn_stop", "continue": False, "stop_reason": "budget exhausted"}
    ]


def test_manifest_includes_hook_and_gate_unchanged(monkeypatch) -> None:
    inject = Directive.inject("read me", target="step", source="dispatch_gate", gate="dispatch_gate")
    notify = Directive.notify("note", gate="merge_guard_post")
    envelope = evaluate_with(
        monkeypatch,
        (run_of("dispatch_gate", inject), run_of("merge_guard_post", notify)),
    )
    assert isinstance(envelope, EnvelopeV1)
    assert envelope.meta.hook == "dispatch_gate,merge_guard_post"
    assert envelope.meta.event == "tool.pre"
    assert envelope.meta.adapter == "dsh"
    assert envelope.directives[0].gate == "dispatch_gate"
    assert envelope.directives[0].source == "dispatch_gate"
    assert envelope.directives[1].gate == "merge_guard_post"
    serial = envelope.to_dict()
    assert serial["meta"]["hook"] == "dispatch_gate,merge_guard_post"
    assert serial["directives"][0]["gate"] == "dispatch_gate"
    assert serial["directives"][1]["gate"] == "merge_guard_post"

    stopped = evaluate_with(
        monkeypatch,
        (run_of("dispatch_gate", inject), run_of("stop_gate", Directive.turn_stop("stop"))),
    )
    assert isinstance(stopped, EnvelopeV2)
    assert stopped.meta.hook == "dispatch_gate,stop_gate"
    assert stopped.directives[0].gate == "dispatch_gate"
    assert stopped.directives[1].kind == "turn_stop"
    assert "gate" not in stopped.to_dict()["directives"][1]


def test_turn_stop_is_additive_and_preserves_relative_order() -> None:
    folded = fold(
        (
            run_of("a", Directive.inject("one", target="step", source="a")),
            run_of("b", Directive.turn_stop("stop")),
            run_of("c", Directive.notify("two")),
        ),
        event_of(),
    )
    assert kinds(folded) == ["inject", "turn_stop", "notify"]
    # Direct envelope_for/EnvelopeMeta helper agrees with evaluate version choice.
    meta = EnvelopeMeta(hook="a", event="tool.pre", adapter="dsh")
    assert isinstance(envelope_for(meta, folded), EnvelopeV2)
    assert isinstance(envelope_for(meta, (Directive.inject("one", target="step", source="a"),)), EnvelopeV1)


def decoded_run_of(hook: str, payload: dict) -> HookRun:
    """A HookRun whose directives came through the real payload decoder."""
    import json
    from pact_harness.runtime.decode import decode_hook_output

    decoded = decode_hook_output(
        hook=hook,
        exit_code=0,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
    )
    registration = HookRegistration(
        event="PreToolUse",
        group_index=0,
        command_index=0,
        matcher=None,
        script=Path("/tmp") / f"{hook}.py",
        hook=hook,
        timeout_s=None,
        async_=False,
    )
    result = HookResult(
        hook=hook,
        script=registration.script,
        exit=0,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
        duration_ms=1,
    )
    return HookRun(registration=registration, result=result, decoded=decoded)


def test_multiple_hook_turn_stops_coalesce_with_block_into_valid_v2(monkeypatch) -> None:
    block = decoded_run_of("stop_block_gate", {"decision": "block", "reason": "acceptance is incomplete"})
    first = decoded_run_of("first_stop_gate", {"continue": False, "stopReason": "first authored reason"})
    second = decoded_run_of("second_stop_gate", {"continue": False, "stopReason": "second reason must lose"})
    runs = (first, block, second)
    folded = fold(runs, event_of())
    assert kinds(folded) == ["block", "turn_stop"]
    stop = folded[1]
    assert isinstance(stop, Directive)
    assert stop.continue_ is False
    assert stop.stop_reason == "first authored reason"
    assert stop.gate == "first_stop_gate"
    assert folded[0].gate == "stop_block_gate"
    assert folded[0].reason == "acceptance is incomplete"

    envelope = evaluate_with(monkeypatch, runs)
    assert isinstance(envelope, EnvelopeV2)
    assert kinds(envelope.directives) == ["block", "turn_stop"]
    assert sum(d.kind == "turn_stop" for d in envelope.directives) == 1
    wire = envelope.to_dict()
    assert wire["v"] == 2
    encoded = dumps_envelope(envelope)
    round_tripped = loads_envelope(encoded)
    assert round_tripped == envelope
    assert dumps_envelope(round_tripped) == encoded
    assert [d["kind"] for d in wire["directives"]].count("turn_stop") == 1
    assert wire["directives"][0] == {
        "kind": "block",
        "reason": "acceptance is incomplete",
        "gate": "stop_block_gate",
    }
    assert wire["directives"][1] == {
        "kind": "turn_stop",
        "continue": False,
        "stop_reason": "first authored reason",
        "gate": "first_stop_gate",
    }


def test_turn_stop_coalescing_is_first_authored_reason_and_fallback_only_when_missing(monkeypatch) -> None:
    missing = Directive.turn_stop(TURN_STOP_MISSING_REASON)
    later = Directive.turn_stop("later authored reason")
    earlier = Directive.turn_stop("earlier authored reason")
    later_duplicate = Directive.turn_stop("second authored reason")

    # First stop has no usable reason: the first later authored reason wins,
    # while the single stop stays in the first stop's additive slot.
    mixed = fold(
        (
            run_of("advice_a", Directive.inject("before", target="step", source="advice_a")),
            run_of("missing_stop", missing),
            run_of("advice_b", Directive.notify("between")),
            run_of("later_stop", later),
            run_of("last_stop", later_duplicate),
        ),
        event_of(),
    )
    assert kinds(mixed) == ["inject", "turn_stop", "notify"]
    assert mixed[1].stop_reason == "later authored reason"
    assert mixed[1].continue_ is False
    assert mixed[1].gate is None

    # An earlier authored reason wins over every later one.
    authored_first = fold(
        (run_of("first_stop", earlier), run_of("second_stop", later_duplicate)),
        event_of(),
    )
    assert kinds(authored_first) == ["turn_stop"]
    assert authored_first[0].stop_reason == "earlier authored reason"
    assert authored_first[0].gate is None

    # Real decoder output distinguishes an authored reason equal to the
    # adapter's fixed fallback text from the fallback generated for a missing
    # reason. An authored literal is never replaced by a later hook's reason.
    literal = decoded_run_of(
        "literal_stop_gate", {"continue": False, "stopReason": TURN_STOP_MISSING_REASON}
    )
    later_real = decoded_run_of(
        "later_stop_gate", {"continue": False, "stopReason": "later reason loses"}
    )
    literal_first = fold((literal, later_real), event_of())
    assert kinds(literal_first) == ["turn_stop"]
    assert literal_first[0].stop_reason == TURN_STOP_MISSING_REASON
    assert literal_first[0].gate == "literal_stop_gate"

    # A genuinely missing decoded reason is replaced by the first later
    # authored reason, still represented by a single stop.
    real_missing = decoded_run_of("missing_stop_gate", {"continue": False})
    missing_then_authored = fold((real_missing, later_real), event_of())
    assert kinds(missing_then_authored) == ["turn_stop"]
    assert missing_then_authored[0].stop_reason == "later reason loses"
    assert missing_then_authored[0].gate == "later_stop_gate"

    # All missing reasons still produce exactly one stop with the fixed text.
    all_missing = fold(
        (run_of("missing_one", missing), run_of("missing_two", Directive.turn_stop(TURN_STOP_MISSING_REASON))),
        event_of(),
    )
    assert kinds(all_missing) == ["turn_stop"]
    assert all_missing[0].stop_reason == TURN_STOP_MISSING_REASON

    # Refusal, advisories and stop survive together, still one stop, valid v2.
    runs = (
        run_of("deny_gate", Directive.deny("blocked", rule="deny_gate")),
        run_of("a_stop", missing),
        run_of("b_advisory", Directive.inject("keep me", target="step", source="b_advisory")),
        run_of("c_stop", earlier),
    )
    envelope = evaluate_with(monkeypatch, runs)
    assert isinstance(envelope, EnvelopeV2)
    assert kinds(envelope.directives) == ["deny", "turn_stop", "inject"]
    assert envelope.directives[0].reason == "blocked"
    assert envelope.directives[1].stop_reason == "earlier authored reason"
    assert envelope.directives[2].text == "keep me"
    assert loads_envelope(dumps_envelope(envelope)) == envelope


def test_coalesced_turn_stop_keeps_ordinary_v1_bytes_unchanged(monkeypatch) -> None:
    runs = (
        run_of("advice_gate", Directive.inject("advice", target="step", source="advice_gate", gate="advice_gate")),
        run_of("deny_gate", Directive.deny("blocked", rule="deny_gate")),
    )
    envelope = evaluate_with(monkeypatch, runs)
    assert isinstance(envelope, EnvelopeV1)
    encoded = dumps_envelope(envelope)
    assert encoded == dumps_envelope(envelope)
    assert loads_envelope(encoded) == envelope
    assert envelope.to_dict()["v"] == 1
    assert "turn_stop" not in encoded


def test_turn_stop_attribution_follows_only_the_winning_decoded_author(monkeypatch) -> None:
    refusal = decoded_run_of(
        "merge_guard_pre",
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "unrelated refusal",
            }
        },
    )
    missing_a = decoded_run_of("fallback_owner_a", {"continue": False})
    missing_b = decoded_run_of("fallback_owner_b", {"continue": False})
    winner = decoded_run_of(
        "acceptance_stall_launcher",
        {"continue": False, "stopReason": "winning authored reason"},
    )
    losing = decoded_run_of(
        "stop_background_gate",
        {"continue": False, "stopReason": "losing authored reason"},
    )
    runs = (refusal, missing_a, missing_b, winner, losing)
    folded = fold(runs, event_of())
    assert kinds(folded) == ["deny", "turn_stop"]
    stop = folded[1]
    # Neither the unrelated enforced refusal, the first fallback owner, the
    # losing later author, nor the joined meta list becomes the origin.
    assert stop.stop_reason == "winning authored reason"
    assert stop.gate == "acceptance_stall_launcher"
    assert folded[0].rule == "merge_guard_pre"
    assert folded[0].gate is None
    envelope = evaluate_with(monkeypatch, runs)
    assert isinstance(envelope, EnvelopeV2)
    assert envelope.meta.hook == "merge_guard_pre,fallback_owner_a,fallback_owner_b,acceptance_stall_launcher,stop_background_gate"
    assert envelope.directives[0].kind == "deny"
    assert envelope.directives[1].gate == "acceptance_stall_launcher"
    wire = envelope.to_dict()
    assert wire["directives"][1]["gate"] == "acceptance_stall_launcher"
    assert wire["directives"][1]["stop_reason"] == "winning authored reason"
    assert loads_envelope(dumps_envelope(envelope)) == envelope

    # Without any authored reason, the first decoded fallback retains both
    # its fixed reason and its own origin.
    all_missing = fold((missing_a, missing_b), event_of())
    assert kinds(all_missing) == ["turn_stop"]
    assert all_missing[0].stop_reason == TURN_STOP_MISSING_REASON
    assert all_missing[0].gate == "fallback_owner_a"

    # If the first decoded stop authored its reason, that first author wins
    # over every later authored reason and attribution never shifts.
    first = decoded_run_of("first_owner", {"continue": False, "stopReason": "first authored"})
    first_wins = fold((first, losing), event_of())
    assert first_wins[0].stop_reason == "first authored"
    assert first_wins[0].gate == "first_owner"
