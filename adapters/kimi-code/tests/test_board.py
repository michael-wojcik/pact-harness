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

from support import PLUGIN_ROOT, FakeWorker, evaluation_response, fixture_payloads


class BoardDrainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        root.chmod(0o700)
        self.state = root / "state"
        self.state.mkdir(mode=0o700)
        self.vendor = root / "vendor"
        self.vendor.mkdir()
        self.socket = self.state / "worker.sock"
        self.source = root / "board-source"
        package = self.source / "pact_harness" / "mcp"
        package.mkdir(parents=True)
        (self.source / "pact_harness" / "__init__.py").write_text("")
        (package / "__init__.py").write_text("")
        self.board = package / "board.py"
        self.entrypoint = PLUGIN_ROOT / "hooks" / "pact_kimi_hook.py"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def env(self, timeout: str = "5") -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PACT_PYTHON": sys.executable,
                "PACT_PLUGIN_ROOT": str(self.vendor),
                "PACT_HOME": str(self.state),
                "PACT_KIMI_SOCKET": str(self.socket),
                "PACT_KIMI_MODE": "enforce",
                "PACT_KIMI_MAIN_AGENT": "pact-orchestrator",
                "PACT_KIMI_TIMEOUT_S": timeout,
                "PACT_KIMI_START_TIMEOUT_S": timeout,
                "PYTHONPATH": str(self.source),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        return env

    def run_hook(self, payload: dict, *, timeout: str = "5") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-P", "-S", str(self.entrypoint)],
            input=json.dumps(payload).encode(),
            capture_output=True,
            env=self.env(timeout),
            timeout=30,
            check=False,
        )

    def write_board(self, body: str) -> None:
        self.board.write_text(
            "class BoardError(ValueError):\n"
            "    def __init__(self,code,message):\n"
            "        super().__init__(message); self.code=code\n"
            + body
        )

    def test_drain_injects_complete_messages_then_acks(self) -> None:
        message = {
            "id": "message-1",
            "from": "secretary",
            "message": "summary",
            "text": "inbox body",
            "payload": {"kind": "handoff"},
            "task_id": "task-1",
            "timestamp": "2026-12-12T03:00:00Z",
        }
        self.write_board(
            "import json, os\n"
            "receipt=os.path.join(os.environ['PACT_HOME'],'board-receipt.jsonl')\n"
            "def record(value):\n"
            "    with open(receipt,'a') as out: out.write(json.dumps(value)+'\\n')\n"
            "def drain_session(root,project,session,profile,limit=100,member_name=None):\n"
            "    record({'drain':[str(root),project,session,profile,member_name]})\n"
            "    if os.path.exists(os.path.join(os.environ['PACT_HOME'],'acked')): return []\n"
            f"    return {{'messages': [{message!r}]}}\n"
            "def acknowledge_session(root,project,session,profile,message_ids,member_name=None):\n"
            "    record({'ack':message_ids})\n"
            "    open(os.path.join(os.environ['PACT_HOME'],'acked'),'w').close()\n"
        )
        start = fixture_payloads("basic.jsonl")[0]
        response = evaluation_response(event="session.start")
        with FakeWorker(self.socket, response=response):
            result = self.run_hook(start)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        context = output["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(json.loads(context), message)
        receipt = [json.loads(line) for line in (self.state / "board-receipt.jsonl").read_text().splitlines()]
        self.assertEqual(receipt[0]["drain"][2:], [start["session_id"], "pact-orchestrator", "team-lead"])
        self.assertEqual(receipt[1], {"ack": ["message-1"]})

    def test_null_payload_is_normalized_and_member_name_is_forwarded(self) -> None:
        message = {
            "id": "message-null",
            "from": "secretary",
            "message": "null payload",
            "text": "null payload",
            "payload": None,
            "task_id": None,
            "timestamp": "2026-12-12T03:00:00Z",
        }
        self.write_board(
            "def drain_session(*args,**kwargs):\n"
            f"    return {{'messages': [{message!r}]}}\n"
            "def acknowledge_session(*args,**kwargs):\n"
            "    return {'acknowledged': kwargs.get('message_ids', args[4] if len(args)>4 else [])}\n"
        )
        start = fixture_payloads("basic.jsonl")[0]
        with FakeWorker(self.socket, response=evaluation_response(event="session.start")):
            result = self.run_hook(start)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(context["payload"], {})

    def test_board_lock_is_killed_at_the_shared_deadline(self) -> None:
        self.write_board(
            "import time\n"
            "def drain_session(*args,**kwargs):\n"
            "    time.sleep(2)\n"
            "def acknowledge_session(*args,**kwargs):\n"
            "    return {}\n"
        )
        start = fixture_payloads("basic.jsonl")[0]
        prompt = fixture_payloads("basic.jsonl")[1]
        started = time.monotonic()
        with FakeWorker(self.socket, response=evaluation_response(event="session.start")):
            self.run_hook(start, timeout="0.2")
        with FakeWorker(self.socket, response=evaluation_response(event="prompt.submit")):
            result = self.run_hook(prompt, timeout="0.2")
        self.assertLess(time.monotonic() - started, 6.0)
        self.assertEqual(result.returncode, 2)
        self.assertIn("deadline", result.stderr.decode())

    def test_missing_board_or_binding_is_an_empty_inbox(self) -> None:
        for code in ("state_not_found", "hook_binding_not_found"):
            with self.subTest(code=code):
                self.write_board(
                    "class BoardError(ValueError):\n"
                    "    def __init__(self,code,message):\n"
                    "        super().__init__(message); self.code=code\n"
                    "def drain_session(*args,**kwargs):\n"
                    f"    raise BoardError({code!r},'missing')\n"
                )
                start = fixture_payloads("basic.jsonl")[0]
                with FakeWorker(self.socket, response=evaluation_response(event="session.start")):
                    result = self.run_hook(start)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("additionalContext", result.stdout.decode())

    def test_drain_failure_denies_prompt_without_ack(self) -> None:
        self.write_board(
            "def drain_session(*args,**kwargs):\n"
            "    raise RuntimeError('board unavailable')\n"
            "def acknowledge_session(*args,**kwargs):\n"
            "    raise AssertionError('must not ack')\n"
        )
        start = fixture_payloads("basic.jsonl")[0]
        with FakeWorker(self.socket, response=evaluation_response(event="session.start")):
            started = self.run_hook(start)
        self.assertEqual(started.returncode, 0, started.stderr)
        prompt = fixture_payloads("basic.jsonl")[1]
        response = evaluation_response(event="prompt.submit")
        with FakeWorker(self.socket, response=response):
            result = self.run_hook(prompt)
        self.assertEqual(result.returncode, 2)
        self.assertIn("board unavailable", result.stderr.decode())
        self.assertFalse((self.state / "board-receipt.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
