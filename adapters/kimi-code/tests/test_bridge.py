from __future__ import annotations

import fcntl
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from support import PLUGIN_ROOT, FakeWorker, evaluation_response, fixture_payloads

from pact_kimi.bridge import _evaluate
from pact_kimi.config import HostConfig
from pact_kimi.identity import IdentityStore
from pact_kimi.render import render_success


class BridgeProcessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        root.chmod(0o700)
        self.state = root / "state"
        self.state.mkdir(mode=0o700)
        self.vendor = root / "vendor"
        self.vendor.mkdir()
        self.socket = self.state / "pact-harness" / "worker.sock"
        self.socket.parent.mkdir(mode=0o700)
        self.entrypoint = PLUGIN_ROOT / "hooks" / "pact_kimi_hook.py"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def env(self, mode: str = "enforce", timeout: str = "1") -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PACT_PYTHON": sys.executable,
                "PACT_PLUGIN_ROOT": str(self.vendor),
                "PACT_HOME": str(self.state),
                "PACT_KIMI_SOCKET": str(self.socket),
                "PACT_KIMI_MODE": mode,
                "PACT_KIMI_TIMEOUT_S": timeout,
                "PACT_KIMI_START_TIMEOUT_S": timeout,
                "KIMI_CODE_SESSION_ID": "inherited-session",
                "KIMI_CODE_WORKSPACE_ID": "inherited-workspace",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        return env

    def run_hook(self, payload: dict | bytes, *, mode: str = "enforce", timeout: str = "1") -> subprocess.CompletedProcess[bytes]:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return subprocess.run(
            [sys.executable, "-P", "-S", str(self.entrypoint)],
            input=data,
            capture_output=True,
            env=self.env(mode, timeout),
            timeout=30,
            check=False,
        )

    def run_enforce_series(self, payloads: list[dict]) -> list[dict]:
        evaluated = []
        pythonpath = str(PLUGIN_ROOT.parents[1] / "python" / "src")
        with patch.dict(os.environ, {"PYTHONPATH": pythonpath}):
            for native in payloads:
                native = {**native, "cwd": str(self.temporary.name)}
                with self.subTest(event=native["hook_event_name"], call_id=native.get("tool_call_id")):
                    event_name = native["hook_event_name"]
                    event_kind = {
                        "SessionStart": "session.start",
                        "SessionEnd": "session.end",
                        "PreToolUse": "tool.pre",
                        "PostToolUse": "tool.post",
                        "Stop": "turn.stop",
                        "SubagentStart": "agent.start",
                        "SubagentStop": "agent.stop",
                    }[event_name]
                    if event_name == "PreToolUse" and native["tool_name"] == "Agent":
                        event_kind = "agent.spawn.pre"
                    response = evaluation_response(event=event_kind)
                    with FakeWorker(self.socket, response=response) as worker:
                        completed = self.run_hook(native)
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    self.assertNotIn(b"PACT identity refusal", completed.stderr)
                    evaluated.extend(request["event"] for request in worker.requests if request["type"] == "evaluate")
        return evaluated

    def test_rewrite_end_to_end(self) -> None:
        replacement = {"command": "printf rewritten", "timeout": 1000}
        response = evaluation_response(host=[{"kind": "update_input", "input": replacement}], event="tool.pre")
        pre = fixture_payloads("basic.jsonl")[3]
        with FakeWorker(self.socket, response=response) as worker:
            result = self.run_hook(pre)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output["hookSpecificOutput"]["updatedInput"], replacement)
        evaluate = [request for request in worker.requests if request["type"] == "evaluate"][0]
        self.assertEqual(evaluate["event"]["raw"], pre)
        self.assertEqual(evaluate["event"]["tool"]["call_id"], "call_m3_1")

    def test_worker_error_and_malformed_response_deny(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        for response, raw in (({"type": "evaluate", "status": "error", "error": "boom"}, None), (None, b"bad-json\n")):
            with self.subTest(response=response, raw=raw), FakeWorker(self.socket, response=response, evaluate_bytes=raw):
                result = self.run_hook(pre)
            self.assertEqual(result.returncode, 2, result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_timeout_denies_before_host_deadline(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        with FakeWorker(self.socket, evaluate_delay=0.8):
            started = time.monotonic()
            result = self.run_hook(pre, timeout="0.2")
            elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertLess(elapsed, 4.0)
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_malformed_native_input_denies_and_shadow_observes(self) -> None:
        enforced = self.run_hook(b"not-json")
        self.assertEqual(enforced.returncode, 2)
        self.assertIn("deny", enforced.stdout.decode())
        shadow = self.run_hook(b"not-json", mode="shadow")
        self.assertEqual(shadow.returncode, 0)
        self.assertIn("shadow", shadow.stdout.decode())

    def test_surrogate_errors_emit_explicit_denial_without_traceback(self) -> None:
        native = br'{"hook_event_name":"PreToolUse","session_id":"s","cwd":"/tmp","tool_call_id":"c","tool_name":"Bash","tool_input":{},"\ud800":1,"\ud800":2}'
        malformed = self.run_hook(native)
        self.assertEqual(malformed.returncode, 2)
        self.assertNotIn("Traceback", malformed.stderr.decode())
        self.assertIn("deny", malformed.stdout.decode())
        response = b'{"type":"evaluate","status":"error","error":"\\ud800"}\n'
        with FakeWorker(self.socket, evaluate_bytes=response):
            worker = self.run_hook(fixture_payloads("basic.jsonl")[3])
        self.assertEqual(worker.returncode, 2)
        self.assertNotIn("Traceback", worker.stderr.decode())
        self.assertIn("deny", worker.stdout.decode())

    def test_identity_lock_respects_the_shared_deadline(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        with IdentityStore(self.state) as store:
            store.resolve(pre)
        locks = list((self.state / "pact-harness" / "kimi-code" / "sessions").glob("*.lock"))
        self.assertEqual(len(locks), 1)
        descriptor = os.open(locks[0], os.O_RDWR)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            started = time.monotonic()
            result = self.run_hook(pre, timeout="0.2")
            elapsed = time.monotonic() - started
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
        self.assertEqual(result.returncode, 2)
        self.assertLess(elapsed, 5.0)
        self.assertNotIn("Traceback", result.stderr.decode())

    def test_failed_emission_preserves_deferred_refusal(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        config = HostConfig(
            python=sys.executable,
            plugin_root=self.vendor,
            state_root=self.state,
            socket_path=self.socket,
            mode="enforce",
            timeout_s=1,
            start_timeout_s=1,
        )
        with IdentityStore(self.state) as store:
            store.defer(pre, ["must deny"])

        class BrokenStream:
            buffer = None

            def write(self, data):
                raise OSError("simulated native write failure")

            def flush(self):
                pass

        with FakeWorker(self.socket):
            from unittest.mock import patch

            broken = BrokenStream()
            broken.buffer = broken
            with patch("pact_kimi.bridge.sys.stdout", broken):
                result = _evaluate(config, pre, time.monotonic() + 1)
        self.assertEqual(result, 2)
        with IdentityStore(self.state) as store:
            self.assertTrue(store.deferred(pre))

    def test_malformed_native_and_worker_types_never_traceback(self) -> None:
        start = fixture_payloads("basic.jsonl")[0]
        start["profile"] = []
        native = self.run_hook(start)
        self.assertEqual(native.returncode, 2)
        self.assertNotIn("Traceback", native.stderr.decode())
        self.assertEqual(json.loads(native.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        response = evaluation_response()
        response["envelope"]["meta"]["tier"] = []
        with FakeWorker(self.socket, response=response):
            worker = self.run_hook(fixture_payloads("basic.jsonl")[3])
        self.assertEqual(worker.returncode, 2)
        self.assertNotIn("Traceback", worker.stderr.decode())
        self.assertEqual(json.loads(worker.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_overflow_numbers_are_rejected_on_both_boundaries(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        native = self.run_hook(json.dumps(pre).replace("10000", "1e999").encode())
        self.assertEqual(native.returncode, 2)
        self.assertNotIn("Infinity", native.stdout.decode())
        response = evaluation_response(host=[{"kind": "update_input", "input": {"command": "printf unsafe", "timeout": 1000}}])
        overflow = json.dumps(response).replace('"timeout": 1000', '"timeout": 1e999').encode() + b"\n"
        with FakeWorker(self.socket, evaluate_bytes=overflow):
            worker = self.run_hook(pre)
        self.assertEqual(worker.returncode, 2)
        self.assertNotIn("Traceback", worker.stderr.decode())
        self.assertNotIn("Infinity", worker.stdout.decode())

    def test_oversized_native_input_denies(self) -> None:
        result = self.run_hook(b" " * (1024 * 1024 + 1))
        self.assertEqual(result.returncode, 2)
        self.assertIn("deny", result.stdout.decode())

    def test_missing_worker_is_explicit_in_both_modes(self) -> None:
        pre = fixture_payloads("basic.jsonl")[3]
        enforced = self.run_hook(pre, timeout="0.2")
        self.assertEqual(enforced.returncode, 2)
        shadow = self.run_hook(pre, mode="shadow", timeout="0.2")
        self.assertEqual(shadow.returncode, 0)
        self.assertIn("host failure", shadow.stdout.decode())

    def test_every_minimal_directive_reaches_pre_tool_without_key_errors(self) -> None:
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
        pre = fixture_payloads("basic.jsonl")[3]
        for mode in ("shadow", "enforce"):
            for directive in directives:
                with self.subTest(mode=mode, kind=directive["kind"]), FakeWorker(self.socket, response=evaluation_response([directive])):
                    result = self.run_hook(pre, mode=mode)
                self.assertNotIn("KeyError", result.stderr.decode())
                self.assertNotIn("host failure", result.stderr.decode())
                expected = 2 if mode == "enforce" and directive["kind"] in {"deny", "cancel"} else 0
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_post_tool_refusals_defer_to_successful_pre_tool_denial(self) -> None:
        post = fixture_payloads("basic.jsonl")[4]
        pre = fixture_payloads("basic.jsonl")[3]
        response = evaluation_response([{"kind": "deny", "reason": "post refusal"}], event="tool.post")
        with FakeWorker(self.socket, response=response):
            observed = self.run_hook(post)
        self.assertEqual(observed.returncode, 0)
        with IdentityStore(self.state) as store:
            self.assertTrue(store.deferred(post))
        with FakeWorker(self.socket):
            blocked = self.run_hook(pre)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("post refusal", blocked.stderr.decode())
        with IdentityStore(self.state) as store:
            self.assertEqual(store.deferred(pre), [])

    def test_post_tool_failure_refusal_defers(self) -> None:
        failure = fixture_payloads("parallel-subagents.jsonl")[13]
        pre = fixture_payloads("basic.jsonl")[3]
        pre["session_id"] = failure["session_id"]
        pre["cwd"] = failure["cwd"]
        response = evaluation_response([{"kind": "deny", "reason": "failure refusal"}], event="tool.fail")
        with FakeWorker(self.socket, response=response):
            observed = self.run_hook(failure)
        self.assertEqual(observed.returncode, 0)
        with IdentityStore(self.state) as store:
            self.assertTrue(store.deferred(failure))
        with FakeWorker(self.socket):
            blocked = self.run_hook(pre)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("failure refusal", blocked.stderr.decode())

    def test_observation_failures_are_deferred_and_consumed_after_denial(self) -> None:
        post = fixture_payloads("basic.jsonl")[4]
        pre = fixture_payloads("basic.jsonl")[3]
        failure = {"type": "evaluate", "status": "error", "error": "worker crashed"}
        with FakeWorker(self.socket, response=failure):
            observed = self.run_hook(post)
        self.assertEqual(observed.returncode, 0)
        with IdentityStore(self.state) as store:
            self.assertTrue(store.deferred(post))
        with FakeWorker(self.socket):
            blocked = self.run_hook(pre)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("worker crashed", blocked.stderr.decode())
        with IdentityStore(self.state) as store:
            self.assertEqual(store.deferred(pre), [])

    def test_subagent_stop_failure_is_deferred(self) -> None:
        stopped = fixture_payloads("parallel-subagents.jsonl")[17]
        pre = fixture_payloads("basic.jsonl")[3]
        pre["session_id"] = stopped["session_id"]
        pre["cwd"] = stopped["cwd"]
        failure = {"type": "evaluate", "status": "error", "error": "stop worker failed"}
        with FakeWorker(self.socket, response=failure):
            observed = self.run_hook(stopped)
        self.assertEqual(observed.returncode, 0)
        with IdentityStore(self.state) as store:
            self.assertTrue(store.deferred(stopped))
        with FakeWorker(self.socket):
            blocked = self.run_hook(pre)
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("stop worker failed", blocked.stderr.decode())

    def test_path_containment_failure_denies(self) -> None:
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        self.state.rename(outside)
        self.state.symlink_to(outside, target_is_directory=True)
        result = self.run_hook(fixture_payloads("basic.jsonl")[3])
        self.assertEqual(result.returncode, 2)
        self.assertIn("deny", result.stdout.decode())

    def test_literal_bootstrap_directives_resolve_to_shipped_commands(self) -> None:
        hooks = PLUGIN_ROOT / "hooks"
        sys.path.insert(0, str(hooks))
        try:
            import bootstrap_gate
            import bootstrap_prompt_gate
            import pin_marker_writer
            import session_init
        finally:
            sys.path.remove(str(hooks))

        stdout = io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                bootstrap_prompt_gate._emit_load_failure_advisory("test", RuntimeError("test"))
        load_failure = json.loads(stdout.getvalue())["hookSpecificOutput"]["additionalContext"]
        surfaces = {
            "session_start_source": (hooks / "session_init.py").read_text(encoding="utf-8"),
            "session_start_fallback": session_init._build_safety_net_context(None, "lead"),
            "prompt_gate_source": (hooks / "bootstrap_prompt_gate.py").read_text(encoding="utf-8"),
            "prompt_gate": bootstrap_prompt_gate._BOOTSTRAP_INSTRUCTION_TEMPLATE.format(session_dir_hint=""),
            "prompt_load_failure": load_failure,
            "agent_denial": bootstrap_gate._DENY_REASON,
        }
        manifest = json.loads((PLUGIN_ROOT / "kimi.plugin.json").read_text(encoding="utf-8"))
        for surface, text in surfaces.items():
            with self.subTest(surface=surface):
                skills = re.findall(r'Skill\("([^"]+)"\)', text)
                self.assertTrue(skills)
                for skill in skills:
                    namespace, separator, command = skill.partition(":")
                    self.assertTrue(separator)
                    self.assertEqual(namespace, manifest["name"])
                    self.assertEqual(command, "bootstrap")
        for command in ("pin-memory", "prune-memory"):
            for namespace in (manifest["name"], "PACT"):
                with self.subTest(skill_gate=command, namespace=namespace):
                    frame = {"tool_input": {"skill": f"{namespace}:{command}"}}
                    self.assertEqual(pin_marker_writer._confirm_pin_command(frame), ("skill", f"PACT:{command}"))

    def test_literal_bootstrap_then_secretary_spawn_maps_legacy_name(self) -> None:
        start = fixture_payloads("basic.jsonl")[0]
        legacy = 'Invoke Skill("PACT:bootstrap") immediately.'
        response = evaluation_response([{"kind": "inject", "text": legacy, "target": "step", "source": "pact"}])
        rendered = render_success(start, response, mode="enforce")
        context = rendered.output["hookSpecificOutput"]["additionalContext"]
        skill = re.search(r'Skill\("([^"]+)"\)', context).group(1)
        skill_call = dict(fixture_payloads("basic.jsonl")[3])
        skill_call["tool_name"] = "Skill"
        skill_call["tool_input"] = {"skill": skill}
        with FakeWorker(self.socket):
            loaded = self.run_hook(skill_call)
        self.assertEqual(loaded.returncode, 0, loaded.stderr)

        secretary = dict(fixture_payloads("parallel-subagents.jsonl")[3])
        secretary["tool_input"] = {
            "subagent_type": "pact-secretary",
            "description": "Spawn session secretary",
            "prompt": "PACT_BOARD_MEMBER=secretary\nDeliver the session briefing.",
        }
        with FakeWorker(self.socket, response=evaluation_response(event="agent.spawn.pre")) as worker:
            accepted = self.run_hook(secretary)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        evaluate = [request for request in worker.requests if request["type"] == "evaluate"][0]
        self.assertEqual(evaluate["event"]["payload"]["name"], "secretary")
        self.assertNotIn("name", evaluate["event"]["raw"]["tool_input"])
        self.assertNotIn("name", secretary["tool_input"])

    def literal_provider(self):
        target = {"tag": "test", "number": 1, "base": "base", "head": "head", "files": []}
        with patch.dict(os.environ, {"PACT_ACP_ROOT": self.temporary.name, "PACT_ACP_TARGET": json.dumps(target)}):
            spec = importlib.util.spec_from_file_location(
                "literal_acp_provider_test",
                PLUGIN_ROOT / "fixtures" / "literal-acp" / "provider.py",
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module

    def test_literal_handoff_closing_satisfies_vendor_gate(self) -> None:
        module = self.literal_provider()
        hooks = PLUGIN_ROOT / "hooks"
        sys.path.insert(0, str(hooks))
        try:
            import validate_handoff
        finally:
            sys.path.remove(str(hooks))
        valid, _missing, lossless = validate_handoff.validate_handoff(module.handoff_text("architect"))
        self.assertTrue(valid)
        self.assertEqual(lossless, [])

    def test_literal_provider_rejects_native_bash_failure_shape(self) -> None:
        module = self.literal_provider()
        native_error = "Wall time: 0.1 seconds\n<system>ERROR: Tool execution failed.</system>\nAF_UNIX path too long"
        self.assertTrue(module.tool_failure("Bash", native_error))
        diff_text = "+source: <system>ERROR: Tool execution failed.</system> and Command failed with exit code: 1"
        self.assertFalse(module.tool_failure("Bash", diff_text))
        module.TARGET["allow_test_failures"] = True
        self.assertFalse(module.tool_failure("Bash", native_error))

    def test_literal_driver_rejects_recorded_failure_despite_success_response(self) -> None:
        root = Path(self.temporary.name) / "acp"
        (root / "target").mkdir(parents=True)
        (root / "artifacts").mkdir()
        fake = root / "fake-kimi"
        fake.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, pathlib, sys\n"
            "for line in sys.stdin:\n"
            "    request = json.loads(line)\n"
            "    method = request.get('method')\n"
            "    if method == 'initialize':\n"
            "        result = {}\n"
            "    elif method == 'session/new':\n"
            "        result = {'sessionId': 'session_fake'}\n"
            "    elif method == 'session/prompt':\n"
            "        failure = {'hook_event_name': 'PostToolUseFailure', 'tool_name': 'Bash'}\n"
            "        path = pathlib.Path.cwd().parent / 'artifacts' / 'hooks.jsonl'\n"
            "        path.write_text(json.dumps(failure) + '\\n')\n"
            "        result = {'stopReason': 'end_turn'}\n"
            "    elif method == 'session/close':\n"
            "        result = {}\n"
            "    else:\n"
            "        continue\n"
            "    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        env = self.env()
        env.update({
            "PACT_ACP_ROOT": str(root),
            "PACT_ACP_TARGET": json.dumps({"number": 1}),
            "PACT_ACP_KIMI": str(fake),
        })
        result = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "fixtures" / "literal-acp" / "driver.py")],
            capture_output=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(b"Unexpected PostToolUseFailure: 1", result.stderr)

    def test_enforce_from_start_preserves_four_serial_specialist_bindings(self) -> None:
        parallel = fixture_payloads("parallel-subagents.jsonl")
        basic = fixture_payloads("basic.jsonl")
        start = dict(parallel[0])
        start["profile"] = "pact-orchestrator"
        frames = []
        expected_members = {}
        for index, member in enumerate(("secretary", "architect", "backend-coder", "test-engineer")):
            agent_name = f"pact-{member}"
            agent_id = f"agent-{index}"
            spawn = json.loads(json.dumps(parallel[3]))
            spawn["tool_call_id"] = f"call_spawn_{index}"
            spawn["tool_input"] = {
                "subagent_type": agent_name,
                "description": f"Spawn {member}",
                "prompt": f"PACT_BOARD_MEMBER={member}\nReview {member}",
            }
            started = json.loads(json.dumps(parallel[5]))
            started["agent_name"] = agent_name
            started["prompt"] = spawn["tool_input"]["prompt"]
            stopped = json.loads(json.dumps(parallel[17]))
            stopped["agent_name"] = agent_name
            turn_stop = json.loads(json.dumps(parallel[18]))
            turn_stop["transcript_path"] = turn_stop["transcript_path"].replace("agent-1", agent_id)
            result = json.loads(json.dumps(parallel[21]))
            result["tool_call_id"] = spawn["tool_call_id"]
            result["tool_input"] = dict(spawn["tool_input"])
            result["tool_output"] = result["tool_output"].replace("agent-1", agent_id).replace(
                "actual_subagent_type: explore", f"actual_subagent_type: {agent_name}"
            )
            registration = dict(basic[3])
            registration.update(
                session_id=spawn["session_id"],
                cwd=spawn["cwd"],
                tool_call_id=f"call_registration_{index}",
                tool_name="Skill",
                tool_input={"skill": "pact-harness:pact-team-registration"},
            )
            registration_post = dict(registration)
            registration_post["hook_event_name"] = "PostToolUse"
            registration_post["tool_output"] = "registered"
            lead_tool = dict(basic[3])
            lead_tool.update(
                session_id=spawn["session_id"],
                cwd=spawn["cwd"],
                tool_call_id=f"call_lead_{index}",
            )
            lifecycle = [spawn, registration, started, registration_post, turn_stop, stopped, result]
            if index == 1:
                lifecycle = [spawn, registration, registration_post, result, started, turn_stop, stopped]
            elif index == 2:
                lifecycle = [spawn, registration, registration_post, turn_stop, stopped, started, result]
            elif index == 3:
                lifecycle = [spawn, registration, started, registration_post, result, stopped, turn_stop, started]
            frames.extend(lifecycle)
            frames.append(lead_tool)
            expected_members[f"call_registration_{index}"] = (agent_name, spawn["tool_call_id"])
            expected_members[f"call_lead_{index}"] = (None, None)
        end = dict(start)
        end["hook_event_name"] = "SessionEnd"

        evaluated = self.run_enforce_series([start, *frames, end, start])

        for event in evaluated:
            call_id = event["raw"].get("tool_call_id")
            if call_id not in expected_members:
                continue
            expected_name, parent_call_id = expected_members[call_id]
            self.assertEqual(event["actor"].get("name"), expected_name)
            self.assertEqual(event["actor"]["role"], "teammate" if expected_name else "lead")
            self.assertEqual(event["tool"].get("parent_call_id"), parent_call_id)
        self.assertEqual(len([event for event in evaluated if event["raw"].get("tool_name") == "Skill"]), 8)

    def test_enforce_late_previous_generation_frames_preserve_next_specialist(self) -> None:
        parallel = fixture_payloads("parallel-subagents.jsonl")
        basic = fixture_payloads("basic.jsonl")
        for index, late_event in enumerate(("SubagentStart", "SubagentStop", "Stop")):
            with self.subTest(late_event=late_event):
                self.state = Path(self.temporary.name) / f"s{index}"
                self.state.mkdir(mode=0o700)
                self.socket = self.state / "p" / "w"
                self.socket.parent.mkdir(mode=0o700)
                start = dict(parallel[0])
                start["profile"] = "pact-orchestrator"
                frames = {}
                for generation, member in (("a", "architect"), ("b", "backend-coder")):
                    agent_name = f"pact-{member}"
                    agent_id = "agent-0" if generation == "a" else "agent-1"
                    spawn = json.loads(json.dumps(parallel[3]))
                    spawn["tool_call_id"] = f"call_{generation}"
                    spawn["tool_input"] = {
                        "subagent_type": agent_name,
                        "description": f"Spawn {member}",
                        "prompt": f"PACT_BOARD_MEMBER={member}\nReview {member}",
                    }
                    started = json.loads(json.dumps(parallel[5]))
                    started["agent_name"] = agent_name
                    started["prompt"] = spawn["tool_input"]["prompt"]
                    stopped = json.loads(json.dumps(parallel[17]))
                    stopped["agent_name"] = agent_name
                    turn_stop = json.loads(json.dumps(parallel[18]))
                    turn_stop["transcript_path"] = turn_stop["transcript_path"].replace("agent-1", agent_id)
                    result = json.loads(json.dumps(parallel[21]))
                    result["tool_call_id"] = spawn["tool_call_id"]
                    result["tool_input"] = dict(spawn["tool_input"])
                    result["tool_output"] = result["tool_output"].replace("agent-1", agent_id).replace(
                        "actual_subagent_type: explore", f"actual_subagent_type: {agent_name}"
                    )
                    registration = dict(basic[3])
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
                lead_tool = dict(basic[3])
                lead_tool.update(
                    session_id=start["session_id"],
                    cwd=start["cwd"],
                    tool_call_id="call_lead_after_b",
                )
                payloads = [
                    start,
                    frames["a"]["spawn"],
                    frames["a"]["SubagentStart"],
                    frames["a"]["result"],
                    frames["b"]["spawn"],
                    frames["a"][late_event],
                    frames["b"]["registration"],
                    frames["b"]["SubagentStart"],
                    frames["b"]["Stop"],
                    frames["b"]["SubagentStop"],
                    frames["b"]["result"],
                    lead_tool,
                ]
                evaluated = self.run_enforce_series(payloads)
                self.assertEqual(len(evaluated), len(payloads))
                late = evaluated[5]
                self.assertEqual(late["actor"]["name"], "pact-architect")
                self.assertEqual(late["payload"]["parent_call_id"], "call_a")
                registration = evaluated[6]
                self.assertEqual(registration["actor"]["name"], "pact-backend-coder")
                self.assertEqual(registration["tool"]["parent_call_id"], "call_b")
                self.assertEqual(evaluated[-2]["actor"]["role"], "lead")
                self.assertEqual(evaluated[-1]["actor"]["role"], "lead")

    def test_health_protocol(self) -> None:
        with FakeWorker(self.socket):
            result = subprocess.run(
                [sys.executable, "-P", "-S", str(self.entrypoint), "--health"],
                capture_output=True,
                env=self.env(),
                timeout=3,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        health = json.loads(result.stdout)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["worker"]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
