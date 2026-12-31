from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from support import FakeWorker, PLUGIN_ROOT, evaluation_response, fixture_payloads, socket_safe_tmpdir_base

from pact_kimi.config import HostConfig, scrubbed_env
from pact_kimi.events import normalize
from pact_kimi.jsonutil import JsonError
from pact_kimi.render import failure_result
from pact_kimi.transport import TransportError, WorkerClient, validate_evaluation_response


class TransportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(
            dir=socket_safe_tmpdir_base("state/pact-harness/kimi-code-worker.sock")
        )
        root = Path(self.temporary.name)
        root.chmod(0o700)
        self.state = root / "state"
        self.state.mkdir(mode=0o700)
        self.plugin = root / "plugin"
        self.plugin.mkdir()
        self.socket = self.state / "pact-harness" / "worker.sock"
        self.socket.parent.mkdir(mode=0o700)
        self.event = normalize(fixture_payloads("basic.jsonl")[3], now="2026-12-12T01:00:00Z")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def config(self, timeout: float = 1.0) -> HostConfig:
        return HostConfig(
            python="python3",
            plugin_root=self.plugin,
            state_root=self.state,
            socket_path=self.socket,
            mode="enforce",
            timeout_s=timeout,
            start_timeout_s=min(1.0, timeout),
        )

    def test_real_socket_roundtrip_and_identity(self) -> None:
        with FakeWorker(self.socket) as worker:
            response = WorkerClient(self.config()).evaluate(self.event)
            self.assertEqual(response["status"], "ok")
            evaluate = [request for request in worker.requests if request["type"] == "evaluate"]
            self.assertEqual(len(evaluate), 1)
            self.assertEqual(evaluate[0]["adapter"], "kimi-code")
            self.assertEqual(evaluate[0]["event"]["raw"]["tool_call_id"], "call_m3_1")
            self.assertEqual(evaluate[0]["state_root"], str(self.state))

    def test_malformed_json_and_duplicate_keys_are_rejected(self) -> None:
        for raw in (b"not-json\n", b'{"type":"evaluate","type":"evaluate"}\n', b'{}\n{}\n'):
            with self.subTest(raw=raw), FakeWorker(self.socket, evaluate_bytes=raw):
                with self.assertRaises(TransportError):
                    WorkerClient(self.config()).evaluate(self.event)

    def test_worker_error_is_not_retried(self) -> None:
        response = {"type": "evaluate", "status": "error", "error": "worker crashed"}
        with FakeWorker(self.socket, response=response) as worker:
            with self.assertRaisesRegex(TransportError, "worker crashed"):
                WorkerClient(self.config()).evaluate(self.event)
            evaluations = [request for request in worker.requests if request["type"] == "evaluate"]
            self.assertEqual(len(evaluations), 1)

    def test_timeout_is_bounded(self) -> None:
        with FakeWorker(self.socket, evaluate_delay=0.5):
            started = time.monotonic()
            with self.assertRaises(TransportError):
                WorkerClient(self.config(timeout=0.2)).evaluate(self.event)
            self.assertLess(time.monotonic() - started, 0.45)

    def test_cold_start_shares_the_evaluation_deadline(self) -> None:
        source = Path(self.temporary.name) / "slow-worker-source"
        package = source / "pact_harness"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "__main__.py").write_text(
            "import time\n"
            "time.sleep(0.4)\n"
        )
        config = HostConfig(
            python=sys.executable,
            plugin_root=self.plugin,
            state_root=self.state,
            socket_path=self.socket,
            mode="enforce",
            timeout_s=0.2,
            start_timeout_s=0.2,
        )
        with patch.dict(os.environ, {"PYTHONPATH": str(source)}, clear=False):
            started = time.monotonic()
            with self.assertRaises(TransportError):
                WorkerClient(config).evaluate(self.event)
            self.assertLess(time.monotonic() - started, 0.5)

    def test_host_budget_always_keeps_margin(self) -> None:
        from pact_kimi.config import ConfigError

        with self.assertRaisesRegex(ConfigError, "PACT_KIMI_TIMEOUT_S must leave at least"):
            HostConfig.from_env(
                {
                    "PACT_PYTHON": sys.executable,
                    "PACT_PLUGIN_ROOT": str(self.plugin),
                    "PACT_HOME": str(self.state),
                    "PACT_KIMI_TIMEOUT_S": "20",
                }
            )

    def test_trickled_response_cannot_outlive_deadline(self) -> None:
        with FakeWorker(self.socket, trickle_s=0.01):
            started = time.monotonic()
            with self.assertRaises(TransportError):
                WorkerClient(self.config(timeout=0.1)).evaluate(self.event)
            self.assertLess(time.monotonic() - started, 0.3)

    def test_rewrite_event_applicability_is_enforced(self) -> None:
        response = evaluation_response(host=[{"kind": "update_tool_output", "output": "wrong"}])
        with FakeWorker(self.socket, response=response):
            with self.assertRaisesRegex(TransportError, "only valid"):
                WorkerClient(self.config()).evaluate(self.event)

    def test_socket_symlink_is_refused(self) -> None:
        self.socket.unlink(missing_ok=True)
        target = self.state / "foreign.sock"
        target.touch()
        self.socket.symlink_to(target)
        with self.assertRaises((TransportError, OSError)):
            WorkerClient(self.config()).evaluate(self.event)

    def test_environment_scrubbing(self) -> None:
        env = {
            "KIMI_CODE_SESSION_ID": "outer",
            "KIMI_CODE_WORKSPACE_ID": "outer-workspace",
            "PATH": "/bin",
        }
        clean = scrubbed_env(env)
        self.assertNotIn("KIMI_CODE_SESSION_ID", clean)
        self.assertNotIn("KIMI_CODE_WORKSPACE_ID", clean)
        self.assertEqual(env["KIMI_CODE_SESSION_ID"], "outer")
        self.assertEqual(clean["PACT_ADAPTER"], "kimi-code")

    def test_spawned_worker_environment_is_scrubbed(self) -> None:
        source = Path(self.temporary.name) / "worker-source"
        package = source / "pact_harness"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "__main__.py").write_text(
            "import json, os, socket, sys\n"
            "args=sys.argv\n"
            "path=args[args.index('--socket')+1]\n"
            "with open(os.path.join(os.environ['PACT_HOME'], 'worker-env.json'), 'w') as out:\n"
            "    json.dump(dict(os.environ), out)\n"
            "server=socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            "server.bind(path)\n"
            "os.chmod(path, 0o600)\n"
            "server.listen(2)\n"
            "for _ in range(2):\n"
            "    connection,_=server.accept()\n"
            "    with connection:\n"
            "        connection.recv(65536)\n"
            "        connection.sendall(b'{\"type\":\"ping\",\"status\":\"ok\",\"digest\":\"test\",\"pin\":{}}\\n')\n"
            "server.close()\n"
            "os.unlink(path)\n"
        )
        config = HostConfig(
            python=sys.executable,
            plugin_root=self.plugin,
            state_root=self.state,
            socket_path=self.socket,
            mode="shadow",
            timeout_s=2,
            start_timeout_s=2,
        )
        inherited = {
            "PYTHONPATH": str(source),
            "KIMI_CODE_SESSION_ID": "outer-session",
            "KIMI_CODE_WORKSPACE_ID": "outer-workspace",
        }
        with patch.dict(os.environ, inherited, clear=False):
            health = WorkerClient(config).health()
        self.assertEqual(health["status"], "ok")
        receipt = json.loads((self.state / "worker-env.json").read_text())
        self.assertNotIn("KIMI_CODE_SESSION_ID", receipt)
        self.assertNotIn("KIMI_CODE_WORKSPACE_ID", receipt)
        self.assertEqual(receipt["PACT_HOME"], str(self.state))
        self.assertEqual(receipt["CLAUDE_CONFIG_DIR"], str(self.state))

    def test_socket_must_be_contained_by_state_root(self) -> None:
        from pact_kimi.config import ConfigError

        with self.assertRaises(ConfigError):
            HostConfig.from_env(
                {
                    "PACT_PYTHON": sys.executable,
                    "PACT_PLUGIN_ROOT": str(self.plugin),
                    "PACT_HOME": str(self.state),
                    "PACT_KIMI_SOCKET": str(Path(self.temporary.name) / "outside.sock"),
                }
            )
        outside = Path(self.temporary.name) / "outside"
        with self.assertRaises(ConfigError):
            HostConfig.from_env(
                {
                    "PACT_PYTHON": sys.executable,
                    "PACT_PLUGIN_ROOT": str(self.plugin),
                    "PACT_HOME": str(self.state),
                    "PACT_KIMI_SOCKET": str(self.state / ".." / "outside" / "worker.sock"),
                }
            )
        self.assertFalse(outside.exists())

    def test_validate_evaluation_response_protocol_and_error_code(self) -> None:
        valid = evaluation_response()
        valid["protocol"] = {"envelopeVersions": [1, 2], "directives": ["turn_stop"]}
        validated = validate_evaluation_response(valid)
        self.assertEqual(validated["protocol"], valid["protocol"])

        with self.assertRaisesRegex(
            TransportError,
            r"envelope_capability_required.*envelope v2 requires capability",
        ):
            validate_evaluation_response(
                {
                    "type": "evaluate",
                    "status": "error",
                    "code": "envelope_capability_required",
                    "error": "envelope v2 requires capability 'turn_stop'",
                }
            )

        bad_protocols = (
            "not-an-object",
            {"envelopeVersions": [1]},
            {"envelopeVersions": [1], "directives": [], "extra": 1},
            {"envelopeVersions": [], "directives": ["turn_stop"]},
            {"envelopeVersions": [True], "directives": ["turn_stop"]},
            {"envelopeVersions": [0], "directives": ["turn_stop"]},
            {"envelopeVersions": ["1"], "directives": ["turn_stop"]},
            {"envelopeVersions": [1], "directives": "turn_stop"},
            {"envelopeVersions": [1], "directives": [""]},
        )
        for bad in bad_protocols:
            with self.subTest(bad_protocol=bad):
                payload = evaluation_response()
                payload["protocol"] = bad
                with self.assertRaises((TransportError, JsonError)):
                    validate_evaluation_response(payload)

        for bad_code in (123, "", None):
            with self.subTest(bad_code=bad_code):
                with self.assertRaises(JsonError):
                    validate_evaluation_response(
                        {
                            "type": "evaluate",
                            "status": "error",
                            "code": bad_code,
                            "error": "worker crashed",
                        }
                    )

    def test_worker_client_protocol_and_capability_error_roundtrip(self) -> None:
        native_pre = fixture_payloads("basic.jsonl")[3]
        ok_response = evaluation_response()
        ok_response["protocol"] = {"envelopeVersions": [1, 2], "directives": ["turn_stop"]}
        with FakeWorker(self.socket, response=ok_response) as worker:
            response = WorkerClient(self.config()).evaluate(self.event)
            self.assertEqual(response["status"], "ok")
            self.assertEqual(response["protocol"], ok_response["protocol"])
            evaluations = [request for request in worker.requests if request["type"] == "evaluate"]
            self.assertEqual(len(evaluations), 1)

        cap_error = {
            "type": "evaluate",
            "status": "error",
            "code": "envelope_capability_required",
            "error": "envelope v2 requires capability 'turn_stop'",
        }
        with FakeWorker(self.socket, response=cap_error) as worker:
            with self.assertRaisesRegex(
                TransportError,
                r"envelope_capability_required.*envelope v2 requires capability",
            ) as ctx:
                WorkerClient(self.config()).evaluate(self.event)
            evaluations = [request for request in worker.requests if request["type"] == "evaluate"]
            self.assertEqual(len(evaluations), 1)

        enforced = failure_result(native_pre, mode="enforce", reason=str(ctx.exception))
        self.assertEqual(enforced.exit_code, 2)
        self.assertIn("envelope_capability_required", enforced.stderr or "")
        shadow = failure_result(native_pre, mode="shadow", reason=str(ctx.exception))
        self.assertEqual(shadow.exit_code, 0)
        self.assertIn("envelope_capability_required", (shadow.output or {}).get("systemMessage", ""))

    def test_socket_safe_tmpdir_base_enforces_under_100_byte_socket_cap(self) -> None:
        short_parent = "/private/tmp" if sys.platform == "darwin" else "/tmp"
        with tempfile.TemporaryDirectory(dir=short_parent if os.path.isdir(short_parent) else None) as tmp:
            base_root = Path(tmp)
            cases = (
                (78, "s/w.sock", "pk-wfg-"),
                (58, "state/pact-harness/kimi-code-worker.sock", "tmp"),
            )
            for target_len, subpath, prefix in cases:
                with self.subTest(target_len=target_len, subpath=subpath, prefix=prefix):
                    pad = target_len - len(os.fsencode(str(base_root))) - 1
                    self.assertGreater(pad, 0)
                    long_tmp = base_root / ("d" * pad)
                    long_tmp.mkdir(mode=0o700, exist_ok=True)
                    self.assertEqual(len(os.fsencode(str(long_tmp))), target_len)
                    overlong_sock = os.path.join(str(long_tmp), f"{prefix}XXXXXXXX", subpath)
                    self.assertGreaterEqual(len(os.fsencode(overlong_sock)), 100)
                    with patch("support.tempfile.gettempdir", return_value=str(long_tmp)):
                        chosen = socket_safe_tmpdir_base(subpath, prefix=prefix)
                    self.assertIsNotNone(chosen)
                    derived_sock = os.path.join(str(chosen), f"{prefix}XXXXXXXX", subpath)
                    self.assertLess(len(os.fsencode(derived_sock)), 100)

    def test_live_worker_protocol_and_envelope_capability_required_roundtrip(self) -> None:
        repo_root = PLUGIN_ROOT.parents[1]
        plugin_root = repo_root / "vendor" / "pact-plugin" / "pact-plugin"
        python_src = repo_root / "python" / "src"
        entrypoint = PLUGIN_ROOT / "hooks" / "pact_kimi_hook.py"
        self.assertTrue((plugin_root / "hooks" / "wait_filler_gate.py").is_file())
        self.assertTrue(entrypoint.is_file())

        with tempfile.TemporaryDirectory(
            prefix="pk-cap-",
            dir=socket_safe_tmpdir_base("s/w.sock", prefix="pk-cap-"),
        ) as tmp:
            root = Path(tmp)
            root.chmod(0o700)
            state = root / "s"
            state.mkdir(mode=0o700)
            state.chmod(0o700)
            work = root / "w"
            work.mkdir(mode=0o700)
            sock = state / "w.sock"
            stderr_log = root / "worker.stderr.log"
            transcript = root / "transcript.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "turn-cap-1",
                        "message": {"role": "user", "content": "check status"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            session_id = "session_451ca365-499c-4cc3-924d-862209213d3a"

            env = {
                key: val
                for key, val in os.environ.items()
                if not key.startswith(("PACT_", "CLAUDE_", "DSH_", "ANTIGRAVITY_"))
            }
            env.update(
                {
                    "HOME": str(root),
                    "PACT_PYTHON": sys.executable,
                    "PACT_PLUGIN_ROOT": str(plugin_root),
                    "PACT_HOME": str(state),
                    "CLAUDE_CONFIG_DIR": str(state),
                    "PACT_KIMI_SOCKET": str(sock),
                    "PACT_KIMI_MODE": "enforce",
                    "PACT_KIMI_MAIN_AGENT": "pact-orchestrator",
                    "PACT_KIMI_TIMEOUT_S": "15",
                    "PACT_KIMI_START_TIMEOUT_S": "10",
                    "PYTHONPATH": str(python_src),
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            )

            with stderr_log.open("wb") as stderr_file:
                worker = subprocess.Popen(
                    [
                        sys.executable,
                        "-P",
                        "-S",
                        "-m",
                        "pact_harness",
                        "serve",
                        "--socket",
                        str(sock),
                        "--plugin-root",
                        str(plugin_root),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    env=env,
                )
            try:
                def read_worker_stderr() -> str:
                    return stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""

                deadline = time.monotonic() + 10.0
                while not sock.exists():
                    rc = worker.poll()
                    if rc is not None:
                        self.fail(
                            f"real pact_harness serve exited prematurely (rc={rc}): {read_worker_stderr()}"
                        )
                    if time.monotonic() >= deadline:
                        self.fail(f"timed out waiting for warm worker socket: {read_worker_stderr()}")
                    time.sleep(0.05)

                def run_hook(payload: dict, *, mode: str = "enforce") -> subprocess.CompletedProcess[bytes]:
                    call_env = dict(env)
                    call_env["PACT_KIMI_MODE"] = mode
                    return subprocess.run(
                        [sys.executable, "-P", "-S", str(entrypoint)],
                        input=json.dumps(payload).encode("utf-8"),
                        capture_output=True,
                        env=call_env,
                        timeout=20,
                        check=False,
                    )

                start = run_hook(
                    {
                        "hook_event_name": "SessionStart",
                        "session_id": session_id,
                        "cwd": str(work),
                        "profile": "pact-orchestrator",
                    }
                )
                self.assertEqual(start.returncode, 0, start.stderr.decode("utf-8", errors="replace"))

                ctx_path = state / "pact-sessions" / "w" / session_id / "pact-session-context.json"
                self.assertTrue(ctx_path.is_file(), ctx_path)
                team_name = json.loads(ctx_path.read_text(encoding="utf-8"))["team_name"]
                team_dir = state / "teams" / team_name
                team_dir.mkdir(parents=True, exist_ok=True)
                (team_dir / "config.json").write_text(
                    json.dumps(
                        {
                            "name": team_name,
                            "leadSessionId": session_id,
                            "leadAgentId": "team-lead",
                            "members": [
                                {"name": "team-lead", "agentId": "team-lead", "agentType": "pact-orchestrator"},
                                {
                                    "name": "backend-coder",
                                    "agentId": "coder-1",
                                    "agentType": "pact-backend-coder",
                                    "isActive": True,
                                },
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                (state / "tasks" / team_name).mkdir(parents=True, exist_ok=True)

                live_cfg = HostConfig(
                    python=sys.executable,
                    plugin_root=plugin_root,
                    state_root=state,
                    socket_path=sock,
                    mode="enforce",
                    timeout_s=15.0,
                    start_timeout_s=10.0,
                )
                client = WorkerClient(live_cfg)

                # 1. Normal allowed evaluation over live socket carries the worker's protocol banner.
                ok_native = {
                    "hook_event_name": "PreToolUse",
                    "session_id": session_id,
                    "cwd": str(work),
                    "transcript_path": str(transcript),
                    "tool_name": "Bash",
                    "tool_call_id": "call_ok_1",
                    "tool_input": {"command": "ls"},
                }
                ok_resp = client.evaluate(normalize(ok_native, actor={"role": "lead"}))
                self.assertEqual(ok_resp["status"], "ok")
                self.assertIn("protocol", ok_resp)
                self.assertEqual(ok_resp["protocol"]["envelopeVersions"], [1, 2])
                self.assertIn("turn_stop", ok_resp["protocol"]["directives"])
                self.assertFalse(
                    any(d["kind"] == "deny" for d in ok_resp["envelope"]["directives"])
                )

                # 2. First filler denial in this turn records prior=1 (still envelope v1 ok).
                filler_1 = {
                    "hook_event_name": "PreToolUse",
                    "session_id": session_id,
                    "cwd": str(work),
                    "transcript_path": str(transcript),
                    "tool_name": "Bash",
                    "tool_call_id": "call_sleep_cap_1",
                    "tool_input": {"command": "sleep 5"},
                }
                first_resp = client.evaluate(normalize(filler_1, actor={"role": "lead"}))
                self.assertEqual(first_resp["status"], "ok")
                self.assertIn("protocol", first_resp)
                self.assertTrue(
                    any(d["kind"] == "deny" for d in first_resp["envelope"]["directives"])
                )

                # 3. Second filler denial in the same turn triggers real wait_filler_gate END-R
                #    (continue: false -> Directive.turn_stop -> envelope v2), so the live worker
                #    returns envelope_capability_required and WorkerClient raises TransportError.
                filler_2 = {
                    "hook_event_name": "PreToolUse",
                    "session_id": session_id,
                    "cwd": str(work),
                    "transcript_path": str(transcript),
                    "tool_name": "Bash",
                    "tool_call_id": "call_sleep_cap_2",
                    "tool_input": {"command": "sleep 5"},
                }
                with self.assertRaisesRegex(
                    TransportError,
                    r"envelope_capability_required.*turn_stop",
                ) as ctx:
                    client.evaluate(normalize(filler_2, actor={"role": "lead"}))
                self.assertNotIsInstance(ctx.exception, JsonError)

                # 4. End-to-end pact_kimi_hook.py rendering against the same live worker:
                #    enforce exits 2 with envelope_capability_required; shadow exits 0 with systemMessage.
                enforced = run_hook(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": session_id,
                        "cwd": str(work),
                        "transcript_path": str(transcript),
                        "tool_name": "Bash",
                        "tool_call_id": "call_sleep_cap_3",
                        "tool_input": {"command": "sleep 5"},
                    },
                    mode="enforce",
                )
                self.assertEqual(enforced.returncode, 2, enforced.stderr.decode("utf-8", errors="replace"))
                enforced_stderr = enforced.stderr.decode("utf-8", errors="replace")
                enforced_out = json.loads(enforced.stdout)
                self.assertIn("envelope_capability_required", enforced_stderr)
                self.assertIn(
                    "envelope_capability_required",
                    enforced_out["hookSpecificOutput"]["permissionDecisionReason"],
                )

                shadow = run_hook(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": session_id,
                        "cwd": str(work),
                        "transcript_path": str(transcript),
                        "tool_name": "Bash",
                        "tool_call_id": "call_sleep_cap_4",
                        "tool_input": {"command": "sleep 5"},
                    },
                    mode="shadow",
                )
                self.assertEqual(shadow.returncode, 0, shadow.stderr.decode("utf-8", errors="replace"))
                shadow_out = json.loads(shadow.stdout)
                self.assertIn("envelope_capability_required", shadow_out["systemMessage"])
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
