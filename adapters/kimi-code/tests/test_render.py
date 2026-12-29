from __future__ import annotations

import importlib.util
import json
import re
import unittest

from support import PLUGIN_ROOT, evaluation_response, fixture_payloads

from pact_kimi.render import (
    MAX_REFUSAL_CHARS,
    TRUNCATION_MARKER,
    failure_result,
    observation_blocks,
    render_success,
)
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
        expected_marked = ("y" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], expected_marked)
        self.assertEqual(enforced.stderr, expected_marked)
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {expected_marked}")

    def test_exact_8000_char_reason_preserves_tail_across_enforce_shadow_and_deferred(self) -> None:
        tail = "EXACT-8000-TAIL-MARKER"
        reason = ("r" * (MAX_REFUSAL_CHARS - len(tail))) + tail
        self.assertEqual(len(reason), MAX_REFUSAL_CHARS)
        response = evaluation_response([{"kind": "deny", "reason": reason, "rule": "wait_filler_gate"}])

        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], reason)
        self.assertEqual(enforced.stderr, reason)
        self.assertNotIn("[text truncated;", enforced.stderr)

        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {reason}")
        self.assertTrue(shadow.output["systemMessage"].endswith(tail))

        deferred_enforced = render_success(self.pre, evaluation_response(), mode="enforce", deferred=[reason])
        self.assertEqual(deferred_enforced.exit_code, 2)
        self.assertEqual(deferred_enforced.stderr, f"PACT deferred refusal: {reason}")
        self.assertTrue(deferred_enforced.stderr.endswith(tail))

        deferred_shadow = render_success(self.pre, evaluation_response(), mode="shadow", deferred=[reason])
        self.assertEqual(deferred_shadow.exit_code, 0)
        self.assertEqual(deferred_shadow.output["systemMessage"], f"PACT deferred refusal (shadow): {reason}")
        self.assertTrue(deferred_shadow.output["systemMessage"].endswith(tail))

    def test_decode_truncation_marker_is_preserved_verbatim_and_controls_are_scrubbed(self) -> None:
        marked = ("d" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER
        self.assertEqual(len(marked), MAX_REFUSAL_CHARS + len(TRUNCATION_MARKER))
        response = evaluation_response([{"kind": "deny", "reason": marked, "rule": "wait_filler_gate"}])

        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], marked)
        self.assertEqual(enforced.stderr, marked)
        self.assertEqual(enforced.stderr.count("[text truncated;"), 1)

        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {marked}")

        dirty = "head\x00\x07\x1b\x7f\x80\x9f\u200b\u200c\u200d\u200e\u200f\u202a\u202e\u2060\u2066\u2069\ufeff\ud800\udfff\n\ttail"
        dirty_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": dirty, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(dirty_res.stderr, "head\ufffd\ufffd\n\ttail")
        self.assertEqual(dirty_res.output["hookSpecificOutput"]["permissionDecisionReason"], "head\ufffd\ufffd\n\ttail")
        dirty_res.stderr.encode("utf-8")

    def test_real_vendored_wait_filler_gate_tier3_reason_renders_untruncated(self) -> None:
        plugin_root = PLUGIN_ROOT.parents[1] / "vendor" / "pact-plugin" / "pact-plugin"
        hook_path = plugin_root / "hooks" / "wait_filler_gate.py"
        self.assertTrue(hook_path.is_file(), hook_path)
        spec = importlib.util.spec_from_file_location("_pact_kimi_v4912_wait_filler_gate", hook_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        hook_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook_mod)

        arm_cmd = (
            f'python3 "{plugin_root / "hooks" / "pact_wait.py"}" '
            "--team session-kimi-v4912 --task TASK_ID --predicate handoff --deadline 900"
        )
        rendered = hook_mod._TIER3_REASON.format(count=3, total=3, command=arm_cmd)
        self.assertGreater(len(rendered), 4000)
        self.assertLess(len(rendered), MAX_REFUSAL_CHARS)

        response = evaluation_response([{"kind": "deny", "reason": rendered, "rule": "wait_filler_gate"}])
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.stderr, rendered)
        self.assertNotIn("[text truncated;", enforced.stderr)
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {rendered}")
        for clause in (
            "schedule_wakeup",
            "never delivery evidence",
            "CronCreate",
            "something only YOU can write",
            "anything else (a user reply, a message)",
        ):
            self.assertIn(clause, enforced.stderr)
            self.assertIn(clause, shadow.output["systemMessage"])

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
