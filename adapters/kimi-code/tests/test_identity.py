from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from support import fixture_payloads

from pact_kimi.identity import (
    IdentityError,
    IdentityStore,
    MAX_DEFERRED_JSON_BYTES,
    MAX_DEFERRED_REASON_CHARS,
    MAX_STATE_BYTES,
)
from pact_kimi.jsonutil import dumps


class IdentityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.root.chmod(0o700)
        self.basic = fixture_payloads("basic.jsonl")
        self.parallel = fixture_payloads("parallel-subagents.jsonl")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def store(self) -> IdentityStore:
        return IdentityStore(self.root)

    def test_deterministic_single_specialist_lifecycle(self) -> None:
        start = copy.deepcopy(self.basic[0])
        start["profile"] = "pact-orchestrator"
        spawn = copy.deepcopy(self.parallel[3])
        start["session_id"] = spawn["session_id"]
        start["cwd"] = spawn["cwd"]
        child_start = copy.deepcopy(self.parallel[5])
        child_stop = copy.deepcopy(self.parallel[17])
        parent_post = copy.deepcopy(self.parallel[21])
        child_tool = copy.deepcopy(self.basic[3])
        child_tool["session_id"] = spawn["session_id"]
        child_tool["cwd"] = spawn["cwd"]
        child_tool["tool_call_id"] = "call_child"
        child_turn_stop = copy.deepcopy(self.parallel[18])
        with self.store() as store:
            self.assertEqual(store.resolve(start).actor["role"], "lead")
            self.assertIsNone(store.resolve(spawn).issue)
            bound = store.resolve(child_start)
            self.assertEqual(bound.actor["role"], "teammate")
            self.assertEqual(bound.parent_call_id, "call_m3_1_1")
            tool = store.resolve(child_tool)
            self.assertEqual(tool.actor["type"], "explore")
            self.assertEqual(tool.parent_call_id, "call_m3_1_1")
            self.assertEqual(store.resolve(child_stop).actor["role"], "teammate")
            self.assertEqual(store.resolve(child_turn_stop).actor["role"], "teammate")
            self.assertEqual(store.resolve(parent_post).actor["role"], "lead")
            self.assertEqual(store.resolve(child_tool).actor["role"], "lead")

    def test_four_serial_specialists_survive_reordered_lifecycle_frames(self) -> None:
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        with self.store() as store:
            self.assertEqual(store.resolve(start).actor["role"], "lead")

        for index, member in enumerate(("secretary", "architect", "backend-coder", "test-engineer")):
            with self.subTest(member=member):
                agent_name = f"pact-{member}"
                agent_id = f"agent-{index}"
                spawn = copy.deepcopy(self.parallel[3])
                spawn["tool_call_id"] = f"call_spawn_{index}"
                spawn["tool_input"] = {
                    "subagent_type": agent_name,
                    "description": f"Spawn {member}",
                    "prompt": f"PACT_BOARD_MEMBER={member}\nReview {member}",
                }
                started = copy.deepcopy(self.parallel[5])
                started["agent_name"] = agent_name
                started["prompt"] = spawn["tool_input"]["prompt"]
                stopped = copy.deepcopy(self.parallel[17])
                stopped["agent_name"] = agent_name
                turn_stop = copy.deepcopy(self.parallel[18])
                turn_stop["transcript_path"] = turn_stop["transcript_path"].replace("agent-1", agent_id)
                result = copy.deepcopy(self.parallel[21])
                result["tool_call_id"] = spawn["tool_call_id"]
                result["tool_input"] = copy.deepcopy(spawn["tool_input"])
                result["tool_output"] = result["tool_output"].replace("agent-1", agent_id).replace(
                    "actual_subagent_type: explore", f"actual_subagent_type: {agent_name}"
                )
                registration = copy.deepcopy(self.basic[3])
                registration.update(
                    session_id=spawn["session_id"],
                    cwd=spawn["cwd"],
                    tool_call_id=f"call_registration_{index}",
                    tool_name="Skill",
                    tool_input={"skill": "pact-harness:pact-team-registration"},
                )
                registration_post = copy.deepcopy(registration)
                registration_post["hook_event_name"] = "PostToolUse"
                registration_post["tool_output"] = "registered"
                lead_tool = copy.deepcopy(self.basic[3])
                lead_tool.update(
                    session_id=spawn["session_id"],
                    cwd=spawn["cwd"],
                    tool_call_id=f"call_lead_{index}",
                )
                frames = [
                    (spawn, "lead"),
                    (registration, "teammate"),
                    (registration_post, "teammate"),
                    (started, "teammate"),
                    (turn_stop, "teammate"),
                    (stopped, "teammate"),
                    (result, "lead"),
                    (lead_tool, "lead"),
                ]
                if index == 1:
                    frames = [frames[0], frames[1], frames[2], frames[6], frames[3], frames[4], frames[5], frames[7]]
                elif index == 2:
                    frames = [frames[0], frames[1], frames[2], frames[4], frames[5], frames[3], frames[6], frames[7]]
                elif index == 3:
                    frames = [frames[0], frames[1], frames[3], frames[2], frames[6], frames[5], frames[4], frames[3], frames[7]]
                for native, expected_role in frames:
                    with self.store() as store:
                        decision = store.resolve(native)
                    self.assertIsNone(decision.issue, native)
                    self.assertEqual(decision.actor["role"], expected_role, native)
                    if expected_role == "teammate":
                        self.assertEqual(decision.actor["name"], agent_name)
                        self.assertEqual(decision.board_member, member)
                        self.assertEqual(decision.parent_call_id, spawn["tool_call_id"])

        end = copy.deepcopy(start)
        end["hook_event_name"] = "SessionEnd"
        with self.store() as store:
            self.assertIsNone(store.resolve(end).issue)
            self.assertIsNone(store.resolve(start).issue)

    def test_late_previous_generation_frames_do_not_mutate_next_specialist(self) -> None:
        for late_event in ("SubagentStart", "SubagentStop", "Stop"):
            with self.subTest(late_event=late_event):
                root = self.root / late_event
                root.mkdir(mode=0o700)
                start = copy.deepcopy(self.parallel[0])
                start["profile"] = "pact-orchestrator"
                frames = {}
                for generation, member in (("a", "architect"), ("b", "backend-coder")):
                    agent_name = f"pact-{member}"
                    agent_id = "agent-0" if generation == "a" else "agent-1"
                    spawn = copy.deepcopy(self.parallel[3])
                    spawn["tool_call_id"] = f"call_{generation}"
                    spawn["tool_input"] = {
                        "subagent_type": agent_name,
                        "description": f"Spawn {member}",
                        "prompt": f"PACT_BOARD_MEMBER={member}\nReview {member}",
                    }
                    started = copy.deepcopy(self.parallel[5])
                    started["agent_name"] = agent_name
                    started["prompt"] = spawn["tool_input"]["prompt"]
                    stopped = copy.deepcopy(self.parallel[17])
                    stopped["agent_name"] = agent_name
                    turn_stop = copy.deepcopy(self.parallel[18])
                    turn_stop["transcript_path"] = turn_stop["transcript_path"].replace("agent-1", agent_id)
                    result = copy.deepcopy(self.parallel[21])
                    result["tool_call_id"] = spawn["tool_call_id"]
                    result["tool_input"] = copy.deepcopy(spawn["tool_input"])
                    result["tool_output"] = result["tool_output"].replace("agent-1", agent_id).replace(
                        "actual_subagent_type: explore", f"actual_subagent_type: {agent_name}"
                    )
                    registration = copy.deepcopy(self.basic[3])
                    registration.update(
                        session_id=spawn["session_id"],
                        cwd=spawn["cwd"],
                        tool_call_id=f"call_registration_{generation}",
                        tool_name="Skill",
                        tool_input={"skill": "pact-harness:pact-team-registration"},
                    )
                    frames[generation] = {
                        "spawn": spawn,
                        "SubagentStart": started,
                        "SubagentStop": stopped,
                        "Stop": turn_stop,
                        "result": result,
                        "registration": registration,
                    }

                with IdentityStore(root) as store:
                    self.assertIsNone(store.resolve(start).issue)
                    self.assertIsNone(store.resolve(frames["a"]["spawn"]).issue)
                    self.assertIsNone(store.resolve(frames["a"]["SubagentStart"]).issue)
                    self.assertEqual(store.resolve(frames["a"]["result"]).actor["role"], "lead")
                    self.assertIsNone(store.resolve(frames["b"]["spawn"]).issue)
                    late = store.resolve(frames["a"][late_event])
                    self.assertIsNone(late.issue)
                    self.assertEqual(late.actor["name"], "pact-architect")
                    self.assertEqual(late.parent_call_id, "call_a")
                    registration = store.resolve(frames["b"]["registration"])
                    self.assertIsNone(registration.issue)
                    self.assertEqual(registration.actor["name"], "pact-backend-coder")
                    self.assertEqual(registration.parent_call_id, "call_b")
                    self.assertIsNone(store.resolve(frames["b"]["SubagentStart"]).issue)
                    self.assertIsNone(store.resolve(frames["b"]["Stop"]).issue)
                    self.assertIsNone(store.resolve(frames["b"]["SubagentStop"]).issue)
                    self.assertEqual(store.resolve(frames["b"]["result"]).actor["role"], "lead")
                    self.assertEqual(store.resolve(frames["b"]["registration"]).actor["role"], "lead")

    def test_child_stop_agent_id_must_match_agent_result(self) -> None:
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        result = copy.deepcopy(self.parallel[21])
        result["tool_output"] = result["tool_output"].replace("agent_id: agent-1", "agent_id: agent-0")
        with self.store() as store:
            store.resolve(start)
            store.resolve(self.parallel[3])
            store.resolve(self.parallel[5])
            stopped = store.resolve(self.parallel[18])
            self.assertIsNone(stopped.issue)
            mismatch = store.resolve(result)
            self.assertIn("changed the persisted agent id", mismatch.issue)
            self.assertEqual(mismatch.actor["role"], "unknown")
            child_tool = copy.deepcopy(self.basic[3])
            child_tool["session_id"] = start["session_id"]
            child_tool["cwd"] = start["cwd"]
            tool = store.resolve(child_tool)
            self.assertEqual(tool.actor["role"], "unknown")
            self.assertIsNotNone(tool.issue)

    def test_persisted_agent_resume_binding(self) -> None:
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        with self.store() as store:
            store.resolve(start)
            store.resolve(self.parallel[3])
            store.resolve(self.parallel[5])
            store.resolve(self.parallel[17])
            store.resolve(self.parallel[21])
            resume = copy.deepcopy(self.parallel[3])
            resume["tool_call_id"] = "call_resume_1"
            resume["tool_input"] = {"description": "Second review", "prompt": "Second review", "resume": "agent-1"}
            accepted = store.resolve(resume)
            self.assertIsNone(accepted.issue)
            resumed_start = copy.deepcopy(self.parallel[5])
            resumed_start["prompt"] = "<git-context status=\"unavailable\" reason=\"not-a-repo\"/>\n\nSecond review"
            bound = store.resolve(resumed_start)
            self.assertEqual(bound.actor["role"], "teammate")
            self.assertEqual(bound.parent_call_id, "call_resume_1")
            resumed_stop = copy.deepcopy(self.parallel[18])
            self.assertEqual(store.resolve(resumed_stop).actor["role"], "teammate")
            resumed_result = copy.deepcopy(self.parallel[21])
            resumed_result["tool_call_id"] = "call_resume_1"
            self.assertEqual(store.resolve(resumed_result).actor["role"], "lead")

    def test_resume_child_tool_may_precede_subagent_start(self) -> None:
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        with self.store() as store:
            store.resolve(start)
            store.resolve(self.parallel[3])
            store.resolve(self.parallel[5])
            store.resolve(self.parallel[17])
            store.resolve(self.parallel[21])
            resume = copy.deepcopy(self.parallel[3])
            resume["tool_call_id"] = "call_resume_early"
            resume["tool_input"] = {
                "description": "Resume review",
                "prompt": "PACT_BOARD_MEMBER=reviewer-1\nResume review",
                "resume": "agent-1",
            }
            self.assertIsNone(store.resolve(resume).issue)
            early_tool = copy.deepcopy(self.basic[3])
            early_tool["session_id"] = resume["session_id"]
            early_tool["cwd"] = resume["cwd"]
            early_tool["tool_call_id"] = "call_early_child"
            early = store.resolve(early_tool)
            self.assertIsNone(early.issue)
            self.assertEqual(early.actor["role"], "teammate")
            self.assertEqual(early.board_member, "reviewer-1")
            self.assertEqual(early.parent_call_id, "call_resume_early")
            resumed_start = copy.deepcopy(self.parallel[5])
            resumed_start["prompt"] = "<git-context status=\"unavailable\"/>\n\nPACT_BOARD_MEMBER=reviewer-1\nResume review"
            self.assertIsNone(store.resolve(resumed_start).issue)
            store.resolve(self.parallel[17])
            resumed_result = copy.deepcopy(self.parallel[21])
            resumed_result["tool_call_id"] = "call_resume_early"
            self.assertEqual(store.resolve(resumed_result).actor["role"], "lead")
            self.assertIsNone(store.resolve(copy.deepcopy(self.parallel[18])).issue)
            self.assertIsNone(store.resolve(copy.deepcopy(self.parallel[17])).issue)
            self.assertEqual(store.resolve(early_tool).actor["role"], "lead")

    def test_real_agent_resume_capture_replays_across_processes(self) -> None:
        from pact_kimi.events import normalize

        records = fixture_payloads("agent-resume.jsonl")
        decisions = []
        for native in records:
            with self.store() as store:
                decision = store.resolve(native)
            decisions.append(decision)
            self.assertIsNone(decision.issue, native)
            event = normalize(native, actor=decision.actor)
            if native["hook_event_name"] == "PreToolUse" and native["tool_name"] == "Agent":
                self.assertEqual(event["kind"], "agent.spawn.pre")
        resume_pre = [native for native in records if native["hook_event_name"] == "PreToolUse" and native["tool_name"] == "Agent"][1]
        self.assertEqual(resume_pre["tool_input"]["resume"], "agent-0")
        self.assertNotIn("subagent_type", resume_pre["tool_input"])
        self.assertIn("description", resume_pre["tool_input"])

    def test_description_is_required_for_fresh_and_resumed_agents(self) -> None:
        fresh = copy.deepcopy(self.parallel[3])
        del fresh["tool_input"]["description"]
        with self.store() as store:
            store.resolve(self.parallel[0])
            with self.assertRaises(IdentityError):
                store.resolve(fresh)
        records = fixture_payloads("agent-resume.jsonl")
        first_stage = records[:7]
        resumed = records[7]
        with self.store() as store:
            for native in first_stage:
                store.resolve(native)
            resumed["tool_input"].pop("description")
            with self.assertRaises(IdentityError):
                store.resolve(resumed)

    def test_board_member_marker_is_persistent_and_checked(self) -> None:
        spawn = copy.deepcopy(self.parallel[3])
        spawn["tool_input"]["prompt"] = "PACT_BOARD_MEMBER=reviewer-1\nReview"
        started = copy.deepcopy(self.parallel[5])
        started["prompt"] = "<git-context status=\"unavailable\" reason=\"not-a-repo\"/>\n\nPACT_BOARD_MEMBER=reviewer-1\nReview"
        with self.store() as store:
            store.resolve(self.parallel[0])
            store.resolve(spawn)
            decision = store.resolve(started)
            self.assertEqual(decision.board_member, "reviewer-1")
            store.resolve(self.parallel[17])
            store.resolve(self.parallel[21])
            resume = copy.deepcopy(spawn)
            resume["tool_call_id"] = "call_resume_member"
            resume["tool_input"] = {"description": "Re-check", "prompt": "PACT_BOARD_MEMBER=reviewer-1\nRe-check", "resume": "agent-1"}
            self.assertIsNone(store.resolve(resume).issue)
            resume["tool_input"]["prompt"] = "PACT_BOARD_MEMBER=reviewer-2\nRe-check"
            with self.assertRaises(IdentityError):
                store.resolve(resume)

    def test_unknown_resume_is_refused_without_type_failure(self) -> None:
        resume = copy.deepcopy(self.parallel[3])
        resume["tool_input"] = {"description": "Second review", "prompt": "Second review", "resume": "agent-missing"}
        with self.store() as store:
            store.resolve(self.parallel[0])
            decision = store.resolve(resume)
        self.assertIn("no persisted", decision.issue)
        self.assertEqual(decision.actor["role"], "unknown")

    def test_parallel_dispatch_never_infers_role(self) -> None:
        with self.store() as store:
            store.resolve(self.parallel[0])
            first = store.resolve(self.parallel[3])
            second = store.resolve(self.parallel[4])
            self.assertIsNone(first.issue)
            self.assertIn("parallel", second.issue)
            started = store.resolve(self.parallel[5])
            self.assertEqual(started.actor["role"], "unknown")
            self.assertIsNotNone(started.issue)
            tool = store.resolve(self.parallel[9])
            self.assertEqual(tool.actor["role"], "unknown")
            self.assertIsNotNone(tool.issue)

    def test_unmatched_start_and_prompt_mismatch_are_refused(self) -> None:
        with self.store() as store:
            store.resolve(self.parallel[0])
            unmatched = store.resolve(self.parallel[5])
            self.assertEqual(unmatched.actor["role"], "unknown")
            self.assertIsNotNone(unmatched.issue)
        other_root = Path(self.temporary.name) / "other"
        other_root.mkdir(mode=0o700)
        with IdentityStore(other_root) as store:
            store.resolve(self.parallel[0])
            store.resolve(self.parallel[3])
            mismatched = copy.deepcopy(self.parallel[5])
            mismatched["prompt"] = "different prompt"
            result = store.resolve(mismatched)
            self.assertIsNotNone(result.issue)
            self.assertEqual(result.actor["role"], "unknown")

    def test_configured_lead_rejects_contradictory_native_profile(self) -> None:
        captured = fixture_payloads("orchestrator-profile.jsonl")[0]
        for profile in ("coder", "explore", "pact-backend-coder"):
            captured["profile"] = profile
            root = Path(self.temporary.name) / f"conflict-{profile}"
            root.mkdir(mode=0o700)
            with IdentityStore(root, main_agent="pact-orchestrator") as store:
                decision = store.resolve(captured)
            self.assertEqual(decision.actor, {"role": "unknown"})
            self.assertIn("contradicts", decision.issue)

    def test_background_swarm_and_session_reset_cannot_bypass_serialization(self) -> None:
        background = copy.deepcopy(self.parallel[3])
        background["tool_input"]["run_in_background"] = True
        swarm = copy.deepcopy(self.parallel[3])
        swarm["tool_name"] = "AgentSwarm"
        with self.store() as store:
            store.resolve(self.parallel[0])
            refused = store.resolve(background)
            self.assertIn("background", refused.issue)
            self.assertEqual(refused.actor["role"], "unknown")
        other_root = Path(self.temporary.name) / "swarm-state"
        other_root.mkdir(mode=0o700)
        with IdentityStore(other_root) as store:
            store.resolve(self.parallel[0])
            self.assertIn("AgentSwarm", store.resolve(swarm).issue)
        third_root = Path(self.temporary.name) / "reset-state"
        third_root.mkdir(mode=0o700)
        with IdentityStore(third_root) as store:
            store.resolve(self.parallel[0])
            store.resolve(self.parallel[3])
            reset = store.resolve(self.parallel[0])
            self.assertIn("overlaps", reset.issue)
            self.assertEqual(reset.actor["role"], "unknown")

    def test_plain_profile_is_not_promoted_to_lead(self) -> None:
        with self.store() as store:
            actor = store.resolve(self.basic[0]).actor
            self.assertEqual(actor, {"role": "unknown"})

    def test_real_orchestrator_launch_requires_explicit_lead_configuration(self) -> None:
        captured = fixture_payloads("orchestrator-profile.jsonl")[0]
        self.assertEqual(captured["profile"], "agent")
        with self.store() as store:
            self.assertEqual(store.resolve(captured).actor, {"role": "unknown"})
        configured_root = Path(self.temporary.name) / "configured-lead"
        configured_root.mkdir(mode=0o700)
        with IdentityStore(configured_root, main_agent="pact-orchestrator") as store:
            self.assertEqual(store.resolve(captured).actor["role"], "lead")

    def test_deferred_refusal_is_durable_and_consumed_once(self) -> None:
        with self.store() as store:
            store.defer(self.basic[0], ["finish HANDOFF"])
            self.assertEqual(store.deferred(self.basic[0]), ["finish HANDOFF"])
        with self.store() as store:
            self.assertEqual(store.deferred(self.basic[0]), ["finish HANDOFF"])
            store.consume_deferred(self.basic[0])
            self.assertEqual(store.deferred(self.basic[0]), [])

    def test_deferred_refusal_preserves_tier3_length_and_truncates_over_8000(self) -> None:
        self.assertEqual(MAX_DEFERRED_REASON_CHARS, 8000)
        tail = " schedule_wakeup | never delivery evidence | CronCreate | own_write | other"
        for length in (4806, 5000):
            with self.subTest(length=length):
                sub_root = self.root / f"deferred-{length}"
                sub_root.mkdir(mode=0o700)
                reason = ("d" * (length - len(tail))) + tail
                with IdentityStore(sub_root) as store:
                    store.defer(self.basic[0], [reason])
                with IdentityStore(sub_root) as store:
                    reloaded = store.deferred(self.basic[0])
                    self.assertEqual(reloaded, [reason])
                    self.assertEqual(len(reloaded[0]), length)

        cap_root = self.root / "deferred-cap"
        cap_root.mkdir(mode=0o700)
        over_cap = "z" * (MAX_DEFERRED_REASON_CHARS + 1)
        expected_over_cap = ("z" * MAX_DEFERRED_REASON_CHARS) + f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS} characters]"
        with IdentityStore(cap_root) as store:
            store.defer(self.basic[0], [over_cap, over_cap])
        with IdentityStore(cap_root) as store:
            reloaded = store.deferred(self.basic[0])
            self.assertEqual(reloaded, [expected_over_cap])

        state_files = list((cap_root / "pact-harness" / "kimi-code" / "sessions").glob("*.json"))
        self.assertEqual(len(state_files), 1)
        raw = json.loads(state_files[0].read_text())
        raw["deferred"] = ["q" * MAX_DEFERRED_REASON_CHARS]
        state_files[0].write_text(json.dumps(raw))
        state_files[0].chmod(0o600)
        with IdentityStore(cap_root) as store:
            exact = store.deferred(self.basic[0])
            self.assertEqual(exact, ["q" * MAX_DEFERRED_REASON_CHARS])

        # Valid marked 8,000-char head (8,048 total chars) is accepted by _validate_state.
        valid_marked = ("q" * MAX_DEFERRED_REASON_CHARS) + f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS} characters]"
        raw["deferred"] = [valid_marked]
        state_files[0].write_text(json.dumps(raw))
        state_files[0].chmod(0o600)
        with IdentityStore(cap_root) as store:
            self.assertEqual(store.deferred(self.basic[0]), [valid_marked])

        for invalid_deferred in (
            ["q" * (MAX_DEFERRED_REASON_CHARS + 1)],
            [("q" * (MAX_DEFERRED_REASON_CHARS - 10)) + f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS} characters]"],
            [("q" * (MAX_DEFERRED_REASON_CHARS + 1)) + f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS + 1} characters]"],
            [("a" * MAX_DEFERRED_REASON_CHARS) + "\n[text truncated; showing first " + ("0" * 4295) + "8000 characters]"],
            [("a" * MAX_DEFERRED_REASON_CHARS) + "\n[text truncated; showing first " + ("０" * 4295) + "８０００ characters]"],
        ):
            with self.subTest(invalid_deferred=invalid_deferred[0][-60:]):
                raw["deferred"] = invalid_deferred
                state_files[0].write_text(json.dumps(raw))
                state_files[0].chmod(0o600)
                with self.assertRaises(IdentityError):
                    with IdentityStore(cap_root) as store:
                        store.deferred(self.basic[0])

    def test_deferred_refusal_whitespace_prefix_dedup_sanitization_and_marker(self) -> None:
        sub_root = self.root / "deferred-edge"
        sub_root.mkdir(mode=0o700)
        padded = "  " + ("a" * MAX_DEFERRED_REASON_CHARS) + "  "
        suffix_a = ("z" * MAX_DEFERRED_REASON_CHARS) + "a"
        suffix_b = ("z" * MAX_DEFERRED_REASON_CHARS) + "b"
        dirty = (
            "\x1b]0;window title\x07\x1b[31mok\x1b[0m"
            "\x00\x07\x1b\x7f\x80\x9f\u200b\u200e\u200f\u202a\u202e\u2060\u2066\u2069\ufeff"
            "\ud800\udfff\n\t👨\u200d👩\u200d👧 می\u200cخواهم \x1b]8;;https://example.test\x1b\\end\x1b]8;;\x1b\\"
        )
        marker = f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS} characters]"
        marked = ("m" * MAX_DEFERRED_REASON_CHARS) + marker

        with IdentityStore(sub_root) as store:
            store.defer(self.basic[0], [padded, suffix_a, suffix_b, dirty, marked])
        with IdentityStore(sub_root) as store:
            reloaded = store.deferred(self.basic[0])

        self.assertEqual(len(reloaded), 4)
        self.assertEqual(reloaded[0], "a" * MAX_DEFERRED_REASON_CHARS)
        self.assertEqual(reloaded[1], ("z" * MAX_DEFERRED_REASON_CHARS) + marker)
        self.assertEqual(reloaded[2], "ok\ufffd\ufffd\n\t👨\u200d👩\u200d👧 می\u200cخواهم end")
        self.assertNotIn("[31m", reloaded[2])
        self.assertNotIn("window title", reloaded[2])
        # Pre-marked 8,000-char decode refusal survives verbatim at 8,048 chars.
        self.assertEqual(reloaded[3], marked)
        self.assertEqual(len(reloaded[3]), MAX_DEFERRED_REASON_CHARS + len(marker))
        for item in reloaded:
            item.encode("utf-8")

    def test_deferred_refusal_dynamic_truncation_markers_for_ascii_emoji_and_tiny_budget(self) -> None:
        from pact_kimi.identity import _fit_deferred_item

        # 1. Unmarked 10,000 ASCII emits exact 8,000-char dynamic marker.
        ascii_root = self.root / "dynamic-ascii"
        ascii_root.mkdir(mode=0o700)
        with IdentityStore(ascii_root) as store:
            store.defer(self.basic[0], ["x" * 10000])
        with IdentityStore(ascii_root) as store:
            reloaded = store.deferred(self.basic[0])
        expected_marker = f"\n[text truncated; showing first {MAX_DEFERRED_REASON_CHARS} characters]"
        self.assertEqual(reloaded, [("x" * MAX_DEFERRED_REASON_CHARS) + expected_marker])

        # 2. Unmarked 8,000 astral emoji shrinks under 64 KiB JSON budget with accurate dynamic count.
        emoji_root = self.root / "dynamic-emoji"
        emoji_root.mkdir(mode=0o700)
        raw_emoji = "😀" * MAX_DEFERRED_REASON_CHARS
        with IdentityStore(emoji_root) as store:
            store.defer(self.basic[0], [raw_emoji])
        with IdentityStore(emoji_root) as store:
            reloaded_emoji = store.deferred(self.basic[0])
        self.assertEqual(len(reloaded_emoji), 1)
        head, sep, suffix = reloaded_emoji[0].partition("\n[text truncated; showing first ")
        self.assertEqual(sep, "\n[text truncated; showing first ")
        self.assertEqual(suffix, f"{len(head)} characters]")
        self.assertEqual(head, "😀" * len(head))
        self.assertLess(len(head), MAX_DEFERRED_REASON_CHARS)
        self.assertLessEqual(len(dumps(reloaded_emoji, maximum=MAX_STATE_BYTES)), MAX_DEFERRED_JSON_BYTES)

        # 3. Pre-marked 8,000 astral emoji strips prior 8000 marker and re-marks accurately without doubling.
        marked_emoji_root = self.root / "dynamic-marked-emoji"
        marked_emoji_root.mkdir(mode=0o700)
        with IdentityStore(marked_emoji_root) as store:
            store.defer(self.basic[0], [raw_emoji + expected_marker])
        with IdentityStore(marked_emoji_root) as store:
            reloaded_marked_emoji = store.deferred(self.basic[0])
        self.assertEqual(reloaded_marked_emoji, reloaded_emoji)
        self.assertEqual(reloaded_marked_emoji[0].count("[text truncated;"), 1)

        # 4. Artificially tiny byte budget falls back cleanly to bare head without marker,
        #    and never strips a mismatched literal hook-quoted marker during byte-budget shrink.
        tiny = _fit_deferred_item("hello world " * 10, 20)
        self.assertNotIn("[text truncated;", tiny)
        self.assertLessEqual(len(dumps([tiny], maximum=MAX_STATE_BYTES)), 20)

        mismatched_literal = "😀\n[text truncated; showing first 500 characters]"
        shrunk_literal = _fit_deferred_item(mismatched_literal, 45)
        self.assertTrue(shrunk_literal.startswith("😀\n[text truncated; showing"))
        self.assertGreater(len(shrunk_literal), 10)
        self.assertLessEqual(len(dumps([shrunk_literal], maximum=MAX_STATE_BYTES)), 45)

        # R8-S2 & R9-N1: Over-cap deferred refusal ending with a mismatched literal quoted marker trims at 8,000
        # (not 7,970); genuine upstream markers refresh accurately even when head ends with literal
        # UNTERMINATED_CONTROL_MARKER; real unterminated escapes before a marker still drop the remainder.
        r8_root = self.root / "r8-marker-parity"
        r8_root.mkdir(mode=0o700)
        quoted_over_cap = ("a" * 7970) + "\n[text truncated; showing first 500 characters]"
        lrm_8000 = ("\u200e" * 60) + ("x" * 7940) + expected_marker
        lrm_4000 = ("\u200e" * 5) + ("x" * 3995) + "\n[text truncated; showing first 4000 characters]"
        literal_unterm = "[unterminated control sequence dropped]"
        lit_fill = MAX_DEFERRED_REASON_CHARS - 10 - len(literal_unterm)
        lrm_literal_unterm = ("\u200e" * 10) + ("y" * lit_fill) + literal_unterm + expected_marker
        real_unterm_osc = ("z" * 10) + "\x1b]0;spoof" + "\n[text truncated; showing first 19 characters]"
        with IdentityStore(r8_root) as store:
            store.defer(
                self.basic[0],
                [quoted_over_cap, lrm_8000, lrm_4000, lrm_literal_unterm, real_unterm_osc],
            )
        with IdentityStore(r8_root) as store:
            r8_reloaded = store.deferred(self.basic[0])
        self.assertEqual(
            r8_reloaded,
            [
                quoted_over_cap[:MAX_DEFERRED_REASON_CHARS] + expected_marker,
                ("x" * 7940) + "\n[text truncated; showing first 7940 characters]",
                ("x" * 3995) + "\n[text truncated; showing first 3995 characters]",
                ("y" * lit_fill) + literal_unterm + "\n[text truncated; showing first 7990 characters]",
                ("z" * 10) + literal_unterm,
            ],
        )
        self.assertEqual(r8_reloaded[3].count("[text truncated;"), 1)
        self.assertNotIn("[text truncated;", r8_reloaded[4])

        # 5. Adversarial 4,301+ digit, leading-zero, and fullwidth Unicode-digit markers never crash
        #    int_max_str_digits and are bounded + canonicalized; short quoted markers stay verbatim.
        adv_root = self.root / "dynamic-adversarial-markers"
        adv_root.mkdir(mode=0o700)
        huge_digits_short = "x\n[text truncated; showing first " + ("9" * 4301) + " characters]"
        huge_digits_long = ("x" * 4000) + "\n[text truncated; showing first " + ("9" * 4301) + " characters]"
        leading_zero_forged = ("a" * MAX_DEFERRED_REASON_CHARS) + "\n[text truncated; showing first " + ("0" * 4295) + "8000 characters]"
        fullwidth_forged = ("b" * MAX_DEFERRED_REASON_CHARS) + "\n[text truncated; showing first " + ("０" * 4295) + "８０００ characters]"
        short_quoted = "Hook quoted error:\n[text truncated; showing first 500 characters]"

        with IdentityStore(adv_root) as store:
            store.defer(
                self.basic[0],
                [huge_digits_short, huge_digits_long, leading_zero_forged, fullwidth_forged, short_quoted],
            )
        with IdentityStore(adv_root) as store:
            adv_reloaded = store.deferred(self.basic[0])

        self.assertEqual(len(adv_reloaded), 5)
        self.assertEqual(adv_reloaded[0], huge_digits_short)
        self.assertEqual(adv_reloaded[1], huge_digits_long[:MAX_DEFERRED_REASON_CHARS] + expected_marker)
        self.assertEqual(adv_reloaded[2], ("a" * MAX_DEFERRED_REASON_CHARS) + expected_marker)
        self.assertEqual(adv_reloaded[3], ("b" * MAX_DEFERRED_REASON_CHARS) + expected_marker)
        self.assertEqual(adv_reloaded[4], short_quoted)

        # 6. Full G-63 escape-parser parity: unterminated OSC/CSI/DCS/bare ESC drop remainder with marker;
        #    terminated DCS/APC/PM/SOS drop escape payloads cleanly.
        esc_root = self.root / "g63-escapes"
        esc_root.mkdir(mode=0o700)
        marker_unterm = "[unterminated control sequence dropped]"
        escape_inputs = [
            "pre\x1b]0;spoofed title",
            "pre2\x1b[31",
            "\x1bP1$rpayload\x1b\\ok_dcs",
            "\x1b_apc_payload\x1b\\ok_apc",
            "\x1b^pm_payload\x1b\\ok_pm",
            "\x1bXsos_payload\x1b\\ok_sos",
            "tail\x1bP1$rpayload",
            "bare\x1b",
        ]
        with IdentityStore(esc_root) as store:
            store.defer(self.basic[0], escape_inputs)
        with IdentityStore(esc_root) as store:
            esc_reloaded = store.deferred(self.basic[0])
        self.assertEqual(
            esc_reloaded,
            [
                f"pre{marker_unterm}",
                f"pre2{marker_unterm}",
                "ok_dcs",
                "ok_apc",
                "ok_pm",
                "ok_sos",
                f"tail{marker_unterm}",
                f"bare{marker_unterm}",
            ],
        )
        joined = "\n".join(esc_reloaded)
        for leaked in ("]0;spoofed title", "[31", "P1$rpayload", "apc_payload", "pm_payload", "sos_payload", "\x1b"):
            self.assertNotIn(leaked, joined)

    def test_deferred_refusal_json_byte_budget_survives_escaped_ascii_unicode_emoji_and_full_agents(self) -> None:
        self.assertEqual(MAX_STATE_BYTES, 256 * 1024)
        self.assertEqual(MAX_DEFERRED_JSON_BYTES, 64 * 1024)

        # 1. 16x8,000 heavily JSON-escaped ASCII ('"', '\\', '\n') + 64 persisted agents
        #    + subsequent PreToolUse(Agent) resolve() + consume_deferred().
        ascii_root = self.root / "budget-ascii"
        ascii_root.mkdir(mode=0o700)
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        with IdentityStore(ascii_root) as store:
            self.assertEqual(store.resolve(start).actor["role"], "lead")
            for idx in range(64):
                spawn = copy.deepcopy(self.parallel[3])
                spawn["tool_call_id"] = f"call_agent_{idx:02d}"
                spawn["tool_input"] = {
                    "subagent_type": "pact-security-engineer",
                    "description": f"Run {idx}",
                    "prompt": f"PACT_BOARD_MEMBER=security-reviewer-{idx:02d}\nCheck {idx}",
                }
                result = copy.deepcopy(self.parallel[21])
                result["tool_call_id"] = spawn["tool_call_id"]
                result["tool_input"] = copy.deepcopy(spawn["tool_input"])
                result["tool_output"] = result["tool_output"].replace("agent-1", f"agent-{idx:02d}")
                self.assertIsNone(store.resolve(spawn).issue)
                self.assertIsNone(store.resolve(result).issue)

            escaped_reasons = [
                f"{idx:02d}" + ('"\\\n' * ((MAX_DEFERRED_REASON_CHARS - 2) // 3))
                for idx in range(16)
            ]
            store.defer(start, escaped_reasons)
            stored = store.deferred(start)
            self.assertGreaterEqual(len(stored), 1)
            self.assertLessEqual(len(dumps(stored, maximum=MAX_STATE_BYTES)), MAX_DEFERRED_JSON_BYTES)
            self.assertEqual(stored[-1], escaped_reasons[-1].strip()[:MAX_DEFERRED_REASON_CHARS])

            state_files = list((ascii_root / "pact-harness" / "kimi-code" / "sessions").glob("*.json"))
            self.assertEqual(len(state_files), 1)
            self.assertLessEqual(state_files[0].stat().st_size, MAX_STATE_BYTES)

            # Subsequent PreToolUse(Agent) resolve must succeed without hitting MAX_STATE_BYTES.
            next_spawn = copy.deepcopy(self.parallel[3])
            next_spawn["tool_call_id"] = "call_after_budget"
            next_spawn["tool_input"] = {
                "subagent_type": "pact-backend-coder",
                "description": "Spawn after deferred budget",
                "prompt": "PACT_BOARD_MEMBER=coder-1\nProceed",
            }
            decision = store.resolve(next_spawn)
            self.assertIsNone(decision.issue)
            self.assertEqual(decision.actor["role"], "lead")
            store.consume_deferred(start)
            self.assertEqual(store.deferred(start), [])

        # 2. 6x8,000 BMP Unicode (em-dash / CJK: 6x JSON expansion under ensure_ascii=True).
        bmp_root = self.root / "budget-bmp"
        bmp_root.mkdir(mode=0o700)
        bmp_reasons = [
            f"{idx:02d}" + (("—" if idx % 2 == 0 else "中") * (MAX_DEFERRED_REASON_CHARS - 2))
            for idx in range(6)
        ]
        with IdentityStore(bmp_root) as store:
            store.defer(self.basic[0], bmp_reasons)
            reloaded_bmp = store.deferred(self.basic[0])
        self.assertGreaterEqual(len(reloaded_bmp), 1)
        self.assertEqual(reloaded_bmp[-1], bmp_reasons[-1])
        self.assertLessEqual(len(dumps(reloaded_bmp, maximum=MAX_STATE_BYTES)), MAX_DEFERRED_JSON_BYTES)

        # 3. 3x8,000 emoji (🛡️: 2 code points per emoji, heavy JSON escaping).
        emoji_root = self.root / "budget-emoji"
        emoji_root.mkdir(mode=0o700)
        emoji_reasons = [f"{idx:02d}" + ("🛡️" * 4000) for idx in range(3)]
        with IdentityStore(emoji_root) as store:
            store.defer(self.basic[0], emoji_reasons)
            reloaded_emoji = store.deferred(self.basic[0])
        self.assertEqual(len(reloaded_emoji), 1)
        self.assertTrue(reloaded_emoji[0].startswith("02🛡️"))
        self.assertLessEqual(len(reloaded_emoji[0]), MAX_DEFERRED_REASON_CHARS)
        self.assertLessEqual(len(dumps(reloaded_emoji, maximum=MAX_STATE_BYTES)), MAX_DEFERRED_JSON_BYTES)
        reloaded_emoji[0].encode("utf-8")

    def test_pre_upgrade_oversized_deferred_state_is_trimmed_on_load_and_resolve(self) -> None:
        from pact_kimi.identity import _json_byte_length, _validate_state

        # 1. Valid pre-upgrade state file holding 16 legacy CJK entries (>90 KiB JSON > 64 KiB budget,
        #    total file < 256 KiB) is FIFO-trimmed on load/resolve without calling defer().
        legacy_root = self.root / "legacy-cjk-budget"
        legacy_root.mkdir(mode=0o700)
        start = copy.deepcopy(self.parallel[0])
        start["profile"] = "pact-orchestrator"
        with IdentityStore(legacy_root) as store:
            store.resolve(start)
        sessions = legacy_root / "pact-harness" / "kimi-code" / "sessions"
        state_files = list(sessions.glob("*.json"))
        self.assertEqual(len(state_files), 1)
        state_path = state_files[0]

        legacy_entries = [f"{idx:02d}:" + ("\u4e2d" * 1000) for idx in range(16)]
        self.assertGreater(_json_byte_length(legacy_entries), 90 * 1024)
        raw = json.loads(state_path.read_text())
        raw["deferred"] = legacy_entries
        raw_bytes = dumps(raw, maximum=MAX_STATE_BYTES)
        self.assertLessEqual(len(raw_bytes), MAX_STATE_BYTES)
        state_path.write_bytes(raw_bytes)
        state_path.chmod(0o600)

        spawn = copy.deepcopy(self.parallel[3])
        spawn["tool_call_id"] = "call_legacy_resolve_1"
        with IdentityStore(legacy_root) as store:
            decision = store.resolve(spawn)
            self.assertIsNone(decision.issue)
            self.assertEqual(decision.actor["role"], "lead")
            trimmed = store.deferred(start)

        self.assertGreaterEqual(len(trimmed), 1)
        self.assertLess(len(trimmed), len(legacy_entries))
        self.assertEqual(trimmed[-1], legacy_entries[-1])
        self.assertEqual(trimmed, legacy_entries[-len(trimmed) :])
        self.assertLessEqual(_json_byte_length(trimmed), MAX_DEFERRED_JSON_BYTES)

        persisted = json.loads(state_path.read_text())
        _validate_state(persisted)
        self.assertEqual(persisted["deferred"], trimmed)
        self.assertLessEqual(_json_byte_length(persisted["deferred"]), MAX_DEFERRED_JSON_BYTES)

        # 2. Single oversized pre-upgrade astral-emoji entry (6,000 chars <= 8,000, ~72 KiB JSON > 64 KiB)
        #    is shrunk via _fit_deferred_item with an accurate dynamic marker on load/resolve.
        emoji_legacy_root = self.root / "legacy-single-emoji-budget"
        emoji_legacy_root.mkdir(mode=0o700)
        with IdentityStore(emoji_legacy_root) as store:
            store.resolve(start)
        emoji_state_path = next((emoji_legacy_root / "pact-harness" / "kimi-code" / "sessions").glob("*.json"))
        oversized_single = "\U0001f600" * 6000
        self.assertGreater(_json_byte_length([oversized_single]), MAX_DEFERRED_JSON_BYTES)
        raw_single = json.loads(emoji_state_path.read_text())
        raw_single["deferred"] = [oversized_single]
        raw_single_bytes = dumps(raw_single, maximum=MAX_STATE_BYTES)
        self.assertLessEqual(len(raw_single_bytes), MAX_STATE_BYTES)
        emoji_state_path.write_bytes(raw_single_bytes)
        emoji_state_path.chmod(0o600)

        spawn_single = copy.deepcopy(self.parallel[3])
        spawn_single["tool_call_id"] = "call_legacy_resolve_2"
        with IdentityStore(emoji_legacy_root) as store:
            decision_single = store.resolve(spawn_single)
            self.assertIsNone(decision_single.issue)
            trimmed_single = store.deferred(start)

        self.assertEqual(len(trimmed_single), 1)
        self.assertLessEqual(_json_byte_length(trimmed_single), MAX_DEFERRED_JSON_BYTES)
        head, sep, tail = trimmed_single[0].partition("\n[text truncated; showing first ")
        self.assertEqual(sep, "\n[text truncated; showing first ")
        self.assertEqual(tail, f"{len(head)} characters]")
        self.assertEqual(head, "\U0001f600" * len(head))
        self.assertLess(len(head), 6000)

        persisted_single = json.loads(emoji_state_path.read_text())
        _validate_state(persisted_single)
        self.assertEqual(persisted_single["deferred"], trimmed_single)
        self.assertLessEqual(_json_byte_length(persisted_single["deferred"]), MAX_DEFERRED_JSON_BYTES)

    def test_control_only_deferred_refusals_fail_closed_while_blank_inputs_stay_ignored(self) -> None:
        from pact_kimi.identity import (
            _fit_deferred_item,
            _trim_deferred_to_budget,
            _valid_deferred_item,
        )
        from pact_kimi.render import DEFAULT_REFUSAL_REASON, format_truncation_marker

        zero_marker = format_truncation_marker(0)
        self.assertTrue(_valid_deferred_item(zero_marker))
        self.assertTrue(_valid_deferred_item(DEFAULT_REFUSAL_REASON))
        self.assertEqual(_fit_deferred_item(zero_marker, MAX_DEFERRED_JSON_BYTES), zero_marker)
        self.assertEqual(
            _fit_deferred_item(DEFAULT_REFUSAL_REASON, MAX_DEFERRED_JSON_BYTES),
            DEFAULT_REFUSAL_REASON,
        )
        self.assertEqual(
            _trim_deferred_to_budget([zero_marker, DEFAULT_REFUSAL_REASON]),
            [zero_marker, DEFAULT_REFUSAL_REASON],
        )

        # 1. Control-only truncated reason (as emitted when runtime/decode.py preserves \u200e/\u200f)
        #    persists format_truncation_marker(0) instead of being dropped.
        trunc_root = self.root / "r20-b1-control-trunc"
        trunc_root.mkdir(mode=0o700)
        lrm_4000_marker = ("\u200e" * 4000) + "\n[text truncated; showing first 4000 characters]"
        with IdentityStore(trunc_root) as store:
            store.defer(self.basic[0], [lrm_4000_marker])
        with IdentityStore(trunc_root) as store:
            self.assertEqual(store.deferred(self.basic[0]), [zero_marker])

        # 2. Bare \u200e\u200f and terminated ANSI \x1b[31m\x1b[0m persist DEFAULT_REFUSAL_REASON.
        bare_root = self.root / "r20-b1-control-bare"
        bare_root.mkdir(mode=0o700)
        with IdentityStore(bare_root) as store:
            store.defer(self.basic[0], ["\u200e\u200f", "\x1b[31m\x1b[0m"])
        with IdentityStore(bare_root) as store:
            self.assertEqual(store.deferred(self.basic[0]), [DEFAULT_REFUSAL_REASON])

        # 3. Genuinely empty or ASCII space/tab/newline inputs stay ignored, while C0/C1
        #    Unicode-whitespace controls stripped by G-63 fail closed to DEFAULT_REFUSAL_REASON.
        blank_root = self.root / "r20-b1-blank"
        blank_root.mkdir(mode=0o700)
        with IdentityStore(blank_root) as store:
            store.defer(self.basic[0], ["", "  \t\n "])
            self.assertEqual(store.deferred(self.basic[0]), [])

        for idx, ctrl_ws in enumerate(("\x1c\x1d\x1e\x1f", "\x85", "\x0b", "\x0c", "\r")):
            ctrl_ws_root = self.root / f"r21-n1-ctrl-ws-{idx}"
            ctrl_ws_root.mkdir(mode=0o700)
            with IdentityStore(ctrl_ws_root) as store:
                store.defer(self.basic[0], [ctrl_ws])
            with IdentityStore(ctrl_ws_root) as store:
                self.assertEqual(store.deferred(self.basic[0]), [DEFAULT_REFUSAL_REASON], repr(ctrl_ws))

        # 4. Pre-upgrade state file carrying raw ["\u200e\u200f"] loads cleanly without error.
        legacy_ctrl_root = self.root / "r20-b1-legacy-ctrl"
        legacy_ctrl_root.mkdir(mode=0o700)
        with IdentityStore(legacy_ctrl_root) as store:
            store.resolve(self.basic[0])
        legacy_state = next((legacy_ctrl_root / "pact-harness" / "kimi-code" / "sessions").glob("*.json"))
        raw = json.loads(legacy_state.read_text())
        raw["deferred"] = ["\u200e\u200f"]
        legacy_state.write_text(json.dumps(raw))
        legacy_state.chmod(0o600)
        with IdentityStore(legacy_ctrl_root) as store:
            self.assertEqual(store.deferred(self.basic[0]), ["\u200e\u200f"])

    def test_state_root_and_ancestor_symlinks_are_refused(self) -> None:
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        link = Path(self.temporary.name) / "linked-root"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises((IdentityError, OSError)):
            with IdentityStore(link):
                pass
        with self.store() as store:
            store.resolve(self.basic[0])
        sessions = self.root / "pact-harness" / "kimi-code" / "sessions"
        backup = sessions.with_name("sessions-backup")
        sessions.rename(backup)
        sessions.symlink_to(outside, target_is_directory=True)
        with self.assertRaises((IdentityError, OSError)):
            with self.store() as store:
                store.resolve(self.basic[0])

    def test_state_file_symlink_and_malformed_state_are_refused(self) -> None:
        with self.store() as store:
            store.resolve(self.basic[0])
        sessions = self.root / "pact-harness" / "kimi-code" / "sessions"
        state_files = list(sessions.glob("*.json"))
        self.assertEqual(len(state_files), 1)
        state = state_files[0]
        outside = Path(self.temporary.name) / "foreign.json"
        outside.write_text("{}")
        state.unlink()
        state.symlink_to(outside)
        with self.assertRaises((IdentityError, OSError)):
            with self.store() as store:
                store.resolve(self.basic[0])
        state.unlink()
        state.write_text("not json")
        state.chmod(0o600)
        with self.assertRaises(IdentityError):
            with self.store() as store:
                store.resolve(self.basic[0])

    def test_group_accessible_state_is_refused(self) -> None:
        self.root.chmod(0o755)
        with self.assertRaises(IdentityError):
            with self.store():
                pass


if __name__ == "__main__":
    unittest.main()
