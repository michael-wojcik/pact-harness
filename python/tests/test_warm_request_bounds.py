"""Bounded request I/O for the serial warm worker (same-user availability)."""

from __future__ import annotations

import json
import os
import select
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import warm

pytestmark = pytest.mark.skipif(
    not warm.warm_supported(), reason="the warm transport requires os.fork"
)


def _plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def _package_env() -> dict[str, str]:
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


@pytest.fixture(scope="module")
def worker():
    # Short private path: a macOS TMPDIR can exceed the AF_UNIX sun_path cap.
    directory = Path(tempfile.mkdtemp(prefix="pwarm-", dir="/tmp"))
    handle = warm.spawn_worker(
        python=sys.executable,
        plugin_root=_plugin_root(),
        socket_path=directory / "worker.sock",
        base_env=_package_env(),
    )
    try:
        yield handle
    finally:
        handle.stop()
        shutil.rmtree(directory, ignore_errors=True)


def _read_response(peer: socket.socket) -> dict:
    peer.settimeout(10.0)
    chunks: list[bytes] = []
    while True:
        chunk = peer.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
        if b"\n" in chunk:
            break
    response = json.loads(b"".join(chunks).split(b"\n", 1)[0])
    assert isinstance(response, dict)
    return response


def _assert_worker_still_serves(worker: warm.WarmWorkerProcess) -> None:
    assert worker.process.poll() is None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(5.0)
        peer.connect(str(worker.socket_path))
        peer.sendall(b'{"type":"ping"}\n')
        response = _read_response(peer)
    assert response["type"] == "ping"
    assert response["status"] == "ok"


def test_partial_frame_times_out_and_worker_recovers(worker) -> None:
    timeout = warm.REQUEST_IO_TIMEOUT_S
    assert 0 < timeout <= 5.0
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(5.0)
        peer.connect(str(worker.socket_path))
        started = time.monotonic()
        peer.sendall(b'{"type":"ping"')  # incomplete: no newline, no close
        response = _read_response(peer)
        elapsed = time.monotonic() - started
    assert elapsed < timeout + 1.5
    assert response.get("status") != "ok"
    assert "timed out" in response.get("launch_error", "")
    _assert_worker_still_serves(worker)


def test_trickled_frame_is_bounded_by_total_deadline(worker) -> None:
    timeout = warm.REQUEST_IO_TIMEOUT_S
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(5.0)
        peer.connect(str(worker.socket_path))
        started = time.monotonic()
        # Each write is inside an idle timeout, so only a total deadline on
        # the frame releases the worker; an idle-only bound holds ~4.8s here.
        peer.sendall(b'{"type":"ping"')
        for _ in range(5):
            ready, _, _ = select.select([peer], [], [], 0.7)
            if ready:
                break
            peer.sendall(b" ")
        response = _read_response(peer)
        elapsed = time.monotonic() - started
    assert elapsed < timeout + 1.0
    assert response.get("status") != "ok"
    assert "timed out" in response.get("launch_error", "")
    _assert_worker_still_serves(worker)


def test_oversized_valid_json_without_newline_is_rejected_before_dispatch(worker) -> None:
    prefix = b'{"type":"ping","padding":"'
    suffix = b"\x22}"
    # A complete, valid ping document just over the cap, with no newline.
    frame = prefix + b"x" * (warm.MAX_FRAME_BYTES + 1 - len(prefix) - len(suffix)) + suffix
    assert len(frame) == warm.MAX_FRAME_BYTES + 1
    json.loads(frame)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(15.0)
        peer.connect(str(worker.socket_path))
        try:
            peer.sendall(frame)
        except OSError:
            # The worker rejects and closes as soon as the cap is crossed, so
            # a large sender can observe EPIPE before it has written every byte.
            pass
        response = _read_response(peer)
    assert response.get("status") != "ok"
    assert "frame cap" in response.get("launch_error", "")
    _assert_worker_still_serves(worker)
