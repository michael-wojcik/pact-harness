from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from support import PLUGIN_ROOT, FakeWorker, evaluation_response, fixture_payloads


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
            timeout=5,
            check=False,
        )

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
        self.assertLess(elapsed, 0.65)
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_malformed_native_input_denies_and_shadow_observes(self) -> None:
        enforced = self.run_hook(b"not-json")
        self.assertEqual(enforced.returncode, 2)
        self.assertIn("deny", enforced.stdout.decode())
        shadow = self.run_hook(b"not-json", mode="shadow")
        self.assertEqual(shadow.returncode, 0)
        self.assertIn("shadow", shadow.stdout.decode())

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

    def test_path_containment_failure_denies(self) -> None:
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        self.state.rename(outside)
        self.state.symlink_to(outside, target_is_directory=True)
        result = self.run_hook(fixture_payloads("basic.jsonl")[3])
        self.assertEqual(result.returncode, 2)
        self.assertIn("deny", result.stdout.decode())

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
