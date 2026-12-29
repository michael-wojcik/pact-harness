from __future__ import annotations

import json
import re
import unittest

from support import PLUGIN_ROOT, evaluation_response, fixture_payloads

from pact_kimi.render import MAX_REFUSAL_CHARS, failure_result, observation_blocks, render_success
from pact_kimi.transport import TransportError, validate_evaluation_response


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pre = fixture_payloads("basic.jsonl")[3]
        self.post = fixture_payloads("basic.jsonl")[4]

    def test_additional_context(self) -> None:
        start = fixture_payloads("basic.jsonl")[0]
        response = evaluation_response([{"kind": "inject", "text": "PACT context", "target": "step", "source": "pact"}])
        result = render_success(start, response, mode="enforce")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output["hookSpecificOutput"]["additionalContext"], "PACT context")

    def test_explicit_deny_and_shadow(self) -> None:
        response = evaluation_response([{"kind": "deny", "reason": "gate refused", "rule": "test_gate"}])
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        specific = enforced.output["hookSpecificOutput"]
        self.assertEqual(specific["permissionDecision"], "deny")
        self.assertEqual(specific["permissionDecisionReason"], "gate refused")
        self.assertEqual(enforced.stderr, "gate refused")
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertNotIn("hookSpecificOutput", shadow.output)
        self.assertIn("would refuse", shadow.output["systemMessage"])

    def test_tier3_denial_survives_untruncated_and_over_cap_truncates_at_8000(self) -> None:
        self.assertEqual(MAX_REFUSAL_CHARS, 8000)
        tail = " schedule_wakeup | never delivery evidence | CronCreate | own_write | other"
        for length in (4806, 5000):
            with self.subTest(length=length):
                reason = ("x" * (length - len(tail))) + tail
                self.assertEqual(len(reason), length)
                response = evaluation_response([{"kind": "deny", "reason": reason, "rule": "wait_filler_gate"}])
                enforced = render_success(self.pre, response, mode="enforce")
                self.assertEqual(enforced.exit_code, 2)
                self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], reason)
                self.assertEqual(enforced.stderr, reason)
                shadow = render_success(self.pre, response, mode="shadow")
                self.assertEqual(shadow.exit_code, 0)
                self.assertIn(reason, shadow.output["systemMessage"])
                for marker in ("schedule_wakeup", "never delivery evidence", "CronCreate", "own_write", "other"):
                    self.assertIn(marker, enforced.stderr)
                    self.assertIn(marker, shadow.output["systemMessage"])

        over_cap = "y" * (MAX_REFUSAL_CHARS + 1)
        response = evaluation_response([{"kind": "deny", "reason": over_cap, "rule": "wait_filler_gate"}])
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(len(enforced.output["hookSpecificOutput"]["permissionDecisionReason"]), MAX_REFUSAL_CHARS)
        self.assertEqual(len(enforced.stderr), MAX_REFUSAL_CHARS)
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(len(shadow.output["systemMessage"]), MAX_REFUSAL_CHARS)

    def test_full_input_and_output_rewrites(self) -> None:
        replacement = {"command": "printf safe", "timeout": 1000}
        pre_response = evaluation_response(host=[{"kind": "update_input", "input": replacement}])
        pre_result = render_success(self.pre, pre_response, mode="enforce")
        self.assertEqual(pre_result.output["hookSpecificOutput"]["updatedInput"], replacement)
        post_response = evaluation_response(host=[{"kind": "update_tool_output", "output": "replacement output"}])
        post_result = render_success(self.post, post_response, mode="enforce")
        self.assertEqual(post_result.output["hookSpecificOutput"]["updatedToolOutput"], "replacement output")
        shadow = render_success(self.pre, pre_response, mode="shadow")
        self.assertNotIn("hookSpecificOutput", shadow.output or {})
        self.assertIn("updatedInput", shadow.output["systemMessage"])

    def test_stop_block_and_continuation(self) -> None:
        stop = fixture_payloads("acp-lifecycle.jsonl")[5]
        response = evaluation_response([{"kind": "block", "reason": "finish handoff"}])
        blocked = render_success(stop, response, mode="enforce")
        self.assertEqual(blocked.exit_code, 2)
        repeated = dict(stop, stop_hook_active=True)
        downgraded = render_success(repeated, response, mode="enforce")
        self.assertEqual(downgraded.exit_code, 0)
        self.assertIn("suppressed", downgraded.output["systemMessage"])

    def test_subagent_stop_defers_and_next_tool_blocks(self) -> None:
        subagent_stop = fixture_payloads("parallel-subagents.jsonl")[17]
        response = evaluation_response([{"kind": "block", "reason": "bad handoff"}])
        self.assertEqual(observation_blocks(response), ["bad handoff"])
        observed = render_success(subagent_stop, response, mode="enforce")
        self.assertEqual(observed.exit_code, 0)
        self.assertIn("deferred", observed.output["systemMessage"])
        shadow = render_success(subagent_stop, response, mode="shadow")
        self.assertIn("shadow", shadow.output["systemMessage"])
        deferred = render_success(self.pre, evaluation_response(), mode="enforce", deferred=["bad handoff"])
        self.assertEqual(deferred.exit_code, 2)
        self.assertIn("bad handoff", deferred.stderr)

    def test_failures_deny_only_on_blockable_events(self) -> None:
        enforced = failure_result(self.pre, mode="enforce", reason="worker unavailable")
        self.assertEqual(enforced.exit_code, 2)
        malformed = failure_result(None, mode="enforce", reason="bad JSON")
        self.assertEqual(malformed.exit_code, 2)
        observed = failure_result(self.post, mode="enforce", reason="worker unavailable")
        self.assertEqual(observed.exit_code, 0)
        shadow = failure_result(self.pre, mode="shadow", reason="worker unavailable")
        self.assertEqual(shadow.exit_code, 0)
        self.assertIn("shadow", shadow.output["systemMessage"])

    def test_identity_refusal_and_deferred_failure(self) -> None:
        result = render_success(self.pre, evaluation_response(), mode="enforce", local_issue="ambiguous role")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("ambiguous role", result.stderr)

    def test_observation_only_ask_does_not_exit_two(self) -> None:
        response = evaluation_response([{"kind": "ask", "reason": "approval"}])
        result = render_success(self.post, response, mode="enforce")
        self.assertEqual(result.exit_code, 0)
        self.assertIn("observation-only", result.output["systemMessage"])

    def test_every_minimal_valid_core_directive_is_accepted(self) -> None:
        directives = [
            {"kind": "deny", "reason": "r"},
            {"kind": "ask"},
            {"kind": "cancel"},
            {"kind": "allow"},
            {"kind": "inject", "text": "t", "target": "step", "source": "pact"},
            {"kind": "notify", "text": "n", "level": "info"},
            {"kind": "block", "reason": "b"},
            {"kind": "compact_instructions", "text": "c"},
            {"kind": "silent"},
            {"kind": "hook_error", "hook": "h", "stage": "launch", "message": "m"},
        ]
        for directive in directives:
            with self.subTest(directive=directive):
                response = validate_evaluation_response(evaluation_response([directive]))
                self.assertEqual(response["envelope"]["directives"], [directive])

    def test_literal_vendored_skill_routes_resolve_after_rendering(self) -> None:
        legacy = 'Invoke Skill("PACT:bootstrap") immediately.'
        injected = render_success(
            fixture_payloads("basic.jsonl")[0],
            evaluation_response([{"kind": "inject", "text": legacy, "target": "step", "source": "pact"}]),
            mode="enforce",
        )
        denied = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": legacy, "rule": "test_gate"}]),
            mode="enforce",
        )
        surfaces = [
            injected.output["hookSpecificOutput"]["additionalContext"],
            denied.output["hookSpecificOutput"]["permissionDecisionReason"],
        ]
        manifest = json.loads((PLUGIN_ROOT / "kimi.plugin.json").read_text(encoding="utf-8"))
        for text in surfaces:
            skills = re.findall(r'Skill\("([^"]+)"\)', text)
            self.assertEqual(len(skills), 1)
            namespace, separator, command = skills[0].partition(":")
            self.assertTrue(separator)
            self.assertEqual(namespace, manifest["name"])
            self.assertEqual(command, "bootstrap")

    def test_malformed_worker_envelopes_are_rejected(self) -> None:
        bad_values = [
            [],
            {"type": "evaluate", "status": "ok"},
            evaluation_response([{"kind": "unknown"}]),
            evaluation_response([{"kind": "deny"}]),
            evaluation_response(host=[{"kind": "update_input", "input": []}]),
            evaluation_response(host=[{"kind": "update_tool_output", "output": [{"type": "image", "text": "not-text"}]}]),
        ]
        for value in bad_values:
            with self.subTest(value=value), self.assertRaises((TransportError, ValueError)):
                validate_evaluation_response(value)
        wrong_adapter = evaluation_response()
        wrong_adapter["envelope"]["meta"]["adapter"] = "dsh"
        with self.assertRaises(TransportError):
            validate_evaluation_response(wrong_adapter)


if __name__ == "__main__":
    unittest.main()
