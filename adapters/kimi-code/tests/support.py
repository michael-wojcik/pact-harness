from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

FIXTURES = PLUGIN_ROOT / "fixtures"


def fixture_records(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (FIXTURES / name).read_text().splitlines()]


def fixture_payloads(name: str) -> list[dict[str, Any]]:
    return [record["payload"] if "payload" in record else record for record in fixture_records(name)]


def envelope(directives: list[dict[str, Any]] | None = None, event: str = "tool.pre") -> dict[str, Any]:
    return {
        "v": 1,
        "directives": directives if directives is not None else [{"kind": "silent"}],
        "meta": {
            "hook": "test",
            "event": event,
            "adapter": "kimi-code",
            "tier": "T3",
        },
    }


def evaluation_response(
    directives: list[dict[str, Any]] | None = None,
    host: list[dict[str, Any]] | None = None,
    event: str = "tool.pre",
) -> dict[str, Any]:
    response = {"type": "evaluate", "status": "ok", "envelope": envelope(directives, event)}
    if host is not None:
        response["host"] = {"directives": host}
    return response


def socket_safe_tmpdir_base(subpath: str, prefix: str = "tmp") -> str | None:
    # Match HostConfig.from_env()'s strict `< 100`-byte os.fsencode(socket_path) cap.
    max_socket_bytes = 99

    def fits(base: str) -> bool:
        try:
            raw = os.path.join(os.path.abspath(base), f"{prefix}XXXXXXXX", subpath)
            resolved = os.path.join(os.path.realpath(base), f"{prefix}XXXXXXXX", subpath)
        except OSError:
            return False
        return max(len(os.fsencode(raw)), len(os.fsencode(resolved))) <= max_socket_bytes

    if fits(tempfile.gettempdir()):
        return None
    candidates = ("/private/tmp", "/tmp") if sys.platform == "darwin" else ("/tmp", "/private/tmp")
    for base in candidates:
        if os.path.isdir(base) and os.access(base, os.W_OK | os.X_OK) and fits(base):
            return base
    return None


class FakeWorker:
    def __init__(
        self,
        socket_path: Path,
        response: Any = None,
        *,
        evaluate_bytes: bytes | None = None,
        evaluate_delay: float = 0.0,
        trickle_s: float = 0.0,
    ):
        self.socket_path = socket_path
        self.response = response if response is not None else evaluation_response()
        self.evaluate_bytes = evaluate_bytes
        self.evaluate_delay = evaluate_delay
        self.trickle_s = trickle_s
        self.requests: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(socket_path))
        os.chmod(socket_path, 0o600)
        self._server.listen(8)
        self._server.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with connection:
                data = b""
                while b"\n" not in data and len(data) < 1024 * 1024:
                    chunk = connection.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                try:
                    request = json.loads(data.split(b"\n", 1)[0])
                except (ValueError, IndexError):
                    continue
                self.requests.append(request)
                if request.get("type") == "ping":
                    payload = {"type": "ping", "status": "ok", "digest": "test", "pin": {}}
                    connection.sendall(json.dumps(payload).encode() + b"\n")
                    continue
                if self.evaluate_delay:
                    time.sleep(self.evaluate_delay)
                try:
                    payload = self.evaluate_bytes if self.evaluate_bytes is not None else json.dumps(self.response).encode() + b"\n"
                    if self.trickle_s:
                        for byte in payload:
                            connection.sendall(bytes([byte]))
                            time.sleep(self.trickle_s)
                    else:
                        connection.sendall(payload)
                except BrokenPipeError:
                    pass

    def close(self) -> None:
        self._stop.set()
        self._server.close()
        self._thread.join(timeout=2)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass

    def __enter__(self) -> "FakeWorker":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
