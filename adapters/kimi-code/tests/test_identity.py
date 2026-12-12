from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from support import fixture_payloads

from pact_kimi.identity import IdentityError, IdentityStore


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
