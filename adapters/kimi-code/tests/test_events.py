from __future__ import annotations

import copy
import unittest

from support import fixture_payloads

from pact_kimi.events import EventError, normalize, normalize_id


NOW = "2026-12-12T01:00:00Z"


class EventFixturesTest(unittest.TestCase):
    def test_basic_wire_shapes(self) -> None:
        start, prompt, turn, pre, post = fixture_payloads("basic.jsonl")
        start_event = normalize(start, now=NOW)
        self.assertEqual(start_event["kind"], "session.start")
        self.assertEqual(start_event["payload"]["source"], "startup")
        self.assertEqual(start_event["raw"], start)
        prompt_event = normalize(prompt, now=NOW)
        self.assertEqual(prompt_event["kind"], "prompt.submit")
        self.assertEqual(prompt_event["payload"]["prompt"], "M3-BASIC")
        self.assertEqual(prompt_event["payload"]["prompt_parts"], prompt["prompt"])
        self.assertIsNone(normalize(turn, now=NOW))
        pre_event = normalize(pre, now=NOW)
        self.assertEqual(pre_event["kind"], "tool.pre")
        self.assertEqual(pre_event["tool"]["call_id"], "call_m3_1")
        self.assertEqual(pre_event["tool"]["canonical"], "Bash")
        self.assertNotIn("result", pre_event["tool"])
        post_event = normalize(post, now=NOW)
        self.assertEqual(post_event["tool"]["result"], {"output": "M3-BASH-OK\n"})
        self.assertEqual(post_event["raw"], post)

    def test_acp_stop_and_session_end(self) -> None:
        payloads = fixture_payloads("acp-lifecycle.jsonl")
        stop = normalize(payloads[5], now=NOW)
        self.assertEqual(stop["kind"], "turn.stop")
        self.assertEqual(stop["payload"]["last_assistant_message"], "M3-FINAL-OK")
        self.assertFalse(stop["payload"]["stop_hook_active"])
        self.assertEqual(stop["session"]["transcript_path"], payloads[5]["transcript_path"])
        end = normalize(payloads[6], now=NOW)
        self.assertEqual(end["kind"], "session.end")
        self.assertEqual(end["raw"]["reason"], "exit")

    def test_compaction_shapes(self) -> None:
        payloads = fixture_payloads("compact.jsonl")
        pre = normalize(payloads[6], now=NOW)
        post = normalize(payloads[7], now=NOW)
        self.assertEqual(pre["kind"], "compact.pre")
        self.assertEqual(pre["payload"]["token_count"], 14790)
        self.assertEqual(post["kind"], "compact.post")
        self.assertNotIn("compact_summary", post["payload"])

    def test_real_task_notification_is_bridged_once(self) -> None:
        payloads = fixture_payloads("background-task.jsonl")
        self.assertIsNone(normalize(payloads[2], now=NOW))
        completed = normalize(payloads[7], now=NOW)
        self.assertEqual(completed["kind"], "task.completed")
        self.assertEqual(completed["task"]["id"], "bash-ff3giexq")
        self.assertEqual(completed["task"]["status"], "completed")
        self.assertEqual(completed["payload"]["bridge"]["source_event"], "TurnStarted")
        self.assertEqual(completed["raw"]["hook_event_name"], "TurnStarted")
        self.assertNotIn("tool", completed)

    def test_task_spoofing_is_rejected(self) -> None:
        payloads = fixture_payloads("background-task.jsonl")
        forged = copy.deepcopy(payloads[2])
        forged["prompt"] = payloads[7]["prompt"]
        self.assertIsNone(normalize(forged, now=NOW))
        malformed = copy.deepcopy(payloads[7])
        malformed["prompt"] = "<notification type='task.completed'/>"
        with self.assertRaises(EventError):
            normalize(malformed, now=NOW)
        mismatched = copy.deepcopy(payloads[7])
        mismatched["prompt"] = mismatched["prompt"].replace('source_id="bash-ff3giexq"', 'source_id="other"')
        with self.assertRaises(EventError):
            normalize(mismatched, now=NOW)

    def test_agent_spawn_and_failure_shapes(self) -> None:
        payloads = fixture_payloads("parallel-subagents.jsonl")
        spawn = normalize(payloads[3], now=NOW)
        self.assertEqual(spawn["kind"], "agent.spawn.pre")
        self.assertNotIn("tool", spawn)
        self.assertEqual(spawn["payload"]["tool_call_id"], "call_m3_1_1")
        self.assertEqual(spawn["payload"]["subagent_type"], "explore")
        failure = normalize(payloads[13], now=NOW)
        self.assertEqual(failure["kind"], "tool.fail")
        self.assertEqual(failure["tool"]["error"], payloads[13]["error"])
        self.assertNotIn("result", failure["tool"])
        self.assertNotIn("exit_code", failure["tool"]["error"])
        start = normalize(payloads[5], now=NOW)
        stop = normalize(payloads[17], now=NOW)
        self.assertEqual(start["kind"], "agent.start")
        self.assertEqual(stop["kind"], "agent.stop")

    def test_agent_board_member_populates_legacy_name_without_mutating_raw(self) -> None:
        native = copy.deepcopy(fixture_payloads("parallel-subagents.jsonl")[3])
        native["tool_input"] = {
            "subagent_type": "pact-secretary",
            "description": "Spawn session secretary",
            "prompt": "PACT_BOARD_MEMBER=secretary\nDeliver the session briefing.",
        }
        original = copy.deepcopy(native)
        event = normalize(native, now=NOW)
        self.assertEqual(event["payload"]["name"], "secretary")
        self.assertNotIn("name", event["raw"]["tool_input"])
        self.assertEqual(native, original)
        for prompt in (
            "PACT_BOARD_MEMBER=secretary\nPACT_BOARD_MEMBER=other",
            "PACT_BOARD_MEMBER=NOT-SAFE",
        ):
            invalid = copy.deepcopy(native)
            invalid["tool_input"]["prompt"] = prompt
            with self.subTest(prompt=prompt), self.assertRaises(EventError):
                normalize(invalid, now=NOW)
        conflicting = copy.deepcopy(native)
        conflicting["tool_input"]["name"] = "other"
        with self.assertRaises(EventError):
            normalize(conflicting, now=NOW)

    def test_missing_output_and_canonical_aliases(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        for native, canonical in (("FetchURL", "WebFetch"), ("TodoList", "TodoWrite"), ("select_tools", "ToolSearch"), ("AgentSwarm", "AgentSwarm")):
            changed = copy.deepcopy(pre)
            changed["tool_name"] = native
            event = normalize(changed, now=NOW)
            self.assertEqual(event["tool"]["canonical"], canonical)
        post = fixture_payloads("basic.jsonl")[4]
        del post["tool_output"]
        self.assertNotIn("result", normalize(post, now=NOW)["tool"])

    def test_unsupported_native_events_are_not_relabelled(self) -> None:
        stop_failure = fixture_payloads("stop-failure.jsonl")[3]
        task_started = fixture_payloads("background-task.jsonl")[4]
        with self.assertRaises(EventError):
            normalize(stop_failure, now=NOW)
        with self.assertRaises(EventError):
            normalize(task_started, now=NOW)

    def test_identifier_and_input_validation(self) -> None:
        self.assertEqual(normalize_id("session_valid-1", "session"), "session_valid-1")
        normalized = normalize_id("../../" + "x" * 100, "session")
        self.assertLessEqual(len(normalized), 64)
        self.assertRegex(normalized, "^session_[a-f0-9]+$")
        pre = fixture_payloads("basic.jsonl")[3]
        missing = copy.deepcopy(pre)
        del missing["tool_call_id"]
        with self.assertRaises(ValueError):
            normalize(missing, now=NOW)
        relative = copy.deepcopy(pre)
        relative["cwd"] = "relative"
        with self.assertRaises(EventError):
            normalize(relative, now=NOW)


if __name__ == "__main__":
    unittest.main()
