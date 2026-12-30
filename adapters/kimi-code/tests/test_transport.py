from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from support import FakeWorker, evaluation_response, fixture_payloads, socket_safe_tmpdir_base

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


if __name__ == "__main__":
    unittest.main()
