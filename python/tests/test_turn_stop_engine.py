"""A03: engine fold order, typed turn_stop detection and envelope versions."""

from __future__ import annotations

import sys
from pathlib import Path

from pact_harness import engine as engine_module
from pact_harness.adapters.base import LegacyFrame
from pact_harness.contract import Directive, EventV1, SessionRef, ToolRef
from pact_harness.engine import EngineConfig, evaluate, fold
from pact_harness.runtime.abi import HookRun
from pact_harness.runtime.decode import DecodedHook
from pact_harness.runtime.env import HookEnv
from pact_harness.runtime.launch import HookResult
from pact_harness.runtime.registry import HookRegistration
from pact_harness.contract import EnvelopeMeta, EnvelopeV1, EnvelopeV2, envelope_for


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
