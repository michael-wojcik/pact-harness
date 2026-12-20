"""The warm transport: parity with a cold process, and the fork hazards."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import warm
from pact_harness.runtime.launch import launch_hook
from pact_harness.runtime.registry import HookRegistry

pytestmark = pytest.mark.skipif(
    not warm.warm_supported(), reason="the warm transport requires os.fork"
)


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def package_env() -> dict[str, str]:
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


@pytest.fixture(scope="module")
def worker():
    root = plugin_root()
    directory = Path(tempfile.mkdtemp(dir="/tmp", prefix="pw-mod-"))
    handle = warm.spawn_worker(
        python=sys.executable,
        plugin_root=root,
        socket_path=directory / "worker.sock",
        base_env=package_env(),
    )
    try:
        yield handle
    finally:
        handle.stop()
        shutil.rmtree(directory, ignore_errors=True)


def edit_frame(tmp_path: Path) -> bytes:
    return (
        '{"session_id":"sess-warm","cwd":"%s","hook_event_name":"PreToolUse",'
        '"tool_name":"Edit","tool_input":{"file_path":"%s/a.py","old_string":"a","new_string":"b"},'
        '"agent_type":"pact-orchestrator","tool_use_id":"toolu_warm"}'
        % (tmp_path, tmp_path)
    ).encode("utf-8")


def hook_env(tmp_path: Path) -> dict[str, str]:
    env = package_env()
    state = tmp_path / "state"
    state.mkdir()
    env.update(
        {
            "CLAUDE_CONFIG_DIR": str(state),
            "CLAUDE_PLUGIN_ROOT": str(plugin_root()),
            "CLAUDE_PROJECT_DIR": str(tmp_path),
        }
    )
    return env


def test_worker_starts_and_accepts(worker) -> None:
    assert worker.process.poll() is None
    assert worker.socket_path.exists()


def test_warm_output_matches_cold_for_a_cheap_hook(worker, tmp_path: Path) -> None:
    registry = HookRegistry.from_plugin_root(plugin_root())
    registration = next(
        item for item in registry.registrations if item.hook == "worktree_guard"
    )
    stdin = edit_frame(tmp_path)
    env = hook_env(tmp_path)
    cold = launch_hook(registration.script, stdin, env=env, python=sys.executable, cwd=str(tmp_path))
    hot = worker.transport.run(registration.script, stdin, env=env, python=sys.executable, cwd=str(tmp_path))
    assert hot.exit == cold.exit
    assert hot.stdout == cold.stdout
    assert hot.stderr == cold.stderr


def test_warm_output_matches_cold_for_a_hook_with_rich_output(worker, tmp_path: Path) -> None:
    # bootstrap_gate emits a compound decision object, so equality here proves
    # the fork plumbing carries more than a one-line suppressOutput.
    registry = HookRegistry.from_plugin_root(plugin_root())
    registration = next(
        item for item in registry.registrations if item.hook == "bootstrap_gate"
    )
    stdin = edit_frame(tmp_path)
    env = hook_env(tmp_path)
    cold = launch_hook(registration.script, stdin, env=env, python=sys.executable, cwd=str(tmp_path))
    hot = worker.transport.run(registration.script, stdin, env=env, python=sys.executable, cwd=str(tmp_path))
    assert hot.exit == cold.exit
    assert hot.stdout == cold.stdout


def test_script_outside_the_plugin_root_is_refused(worker, tmp_path: Path) -> None:
    outside = tmp_path / "evil.py"
    outside.write_text("print('should not run')")
    result = worker.transport.run(outside, b"", env={}, python=sys.executable)
    assert result.launch_error is not None
    assert "outside the plugin root" in result.launch_error


def test_forked_child_captures_stdout(tmp_path: Path) -> None:
    script = tmp_path / "talky.py"
    script.write_text("print('{\"ok\": true}')")
    result = warm.run_forked(script, b"", env={})
    assert result["timed_out"] is False
    assert result["exit"] == 0
    assert result["stdout"].strip() == b'{"ok": true}'


def test_forked_child_receives_stdin(tmp_path: Path) -> None:
    script = tmp_path / "reader.py"
    script.write_text("import sys\nprint(sys.stdin.read().strip())\n")
    result = warm.run_forked(script, b"frame-bytes", env={})
    assert result["stdout"].strip() == b"frame-bytes"


def test_forked_child_reports_its_exit_code(tmp_path: Path) -> None:
    script = tmp_path / "refuse.py"
    script.write_text("import sys\nsys.stderr.write('nope')\nsys.exit(2)\n")
    result = warm.run_forked(script, b"", env={})
    assert result["exit"] == 2
    assert result["stderr"] == b"nope"


def test_forked_child_is_killed_on_timeout(tmp_path: Path) -> None:
    script = tmp_path / "sleepy.py"
    script.write_text("import time\ntime.sleep(30)\n")
    result = warm.run_forked(script, b"", env={}, timeout_s=0.5)
    assert result["timed_out"] is True
    assert result["exit"] is None


def test_forked_child_gets_the_requested_environment(tmp_path: Path) -> None:
    script = tmp_path / "env.py"
    script.write_text("import os\nprint(os.environ.get('CLAUDE_PROJECT_DIR', 'missing'))\n")
    result = warm.run_forked(script, b"", env={"CLAUDE_PROJECT_DIR": "/tmp/project"})
    assert result["stdout"].strip() == b"/tmp/project"


def dsh_event(tmp_path: Path) -> dict:
    return {
        "v": 1,
        "id": "evt_warm_eval",
        "kind": "tool.pre",
        "at": "2026-11-24T12:00:00Z",
        "adapter": "dsh",
        "session": {"id": "sess-warm-eval", "cwd": str(tmp_path), "project_dir": str(tmp_path)},
        "actor": {"role": "lead", "name": "lead", "type": "pact-orchestrator"},
        "tool": {
            "canonical": "Edit",
            "native": "edit",
            "input": {"file_path": str(tmp_path / "a.py")},
        },
    }


def test_worker_evaluates_an_event(worker, tmp_path: Path) -> None:
    response = worker.transport.evaluate(
        dsh_event(tmp_path), state_root=str(tmp_path / "state")
    )
    assert response["status"] == "ok", response
    envelope = response["envelope"]
    assert envelope["v"] == 1
    assert envelope["meta"]["adapter"] == "dsh"
    assert envelope["meta"]["event"] == "tool.pre"
    assert envelope["directives"]


def test_worker_reports_an_invalid_event(worker, tmp_path: Path) -> None:
    response = worker.transport.evaluate(
        {"v": 1, "id": "evt_bad", "kind": "not.a.kind"},
        state_root=str(tmp_path / "state"),
    )
    assert response["status"] == "error"
    assert "ContractError" in response["error"] or "kind" in response["error"]


def test_a_request_after_a_tree_change_is_refused(tmp_path: Path) -> None:
    from pact_harness.runtime.warm import _handle
    from pact_harness.runtime.worker_identity import identity_payload

    root = tmp_path / "tree"
    hooks = root / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    started = identity_payload(root)
    assert _handle({"type": "ping"}, root, started)["status"] == "ok"

    (hooks / "module.py").write_text("VALUE = 2\n", encoding="utf-8")
    response = _handle({"type": "ping"}, root, started)
    assert response["status"] == "stale-tree"
    assert response["started_digest"] != response["current_digest"]


def test_the_python_transport_reports_a_stale_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import socket
    import tempfile
    import threading
    import time

    from pact_harness.runtime import warm
    from pact_harness.runtime.warm import WarmTransport

    # A unix socket path has a tight length cap; pytest's tmp_path is too long.
    short_root = Path(tempfile.mkdtemp(dir="/tmp", prefix="pw-"))
    socket_path = short_root / "worker.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    server.listen(6)
    captured_requests: list[dict[str, object]] = []

    def serve() -> None:
        try:
            for idx in range(6):
                connection, _ = server.accept()
                raw = connection.recv(65536).split(b"\n", 1)[0]
                captured_requests.append(json.loads(raw.decode("utf-8")))
                if idx < 2:
                    payload: dict[str, object] = {
                        "type": "evaluate",
                        "status": "stale-tree",
                        "started_digest": "a" * 64,
                        "current_digest": "b" * 64,
                    }
                else:
                    payload = {"type": "evaluate", "status": "ok", "envelope": {"v": 1}}
                connection.sendall((json.dumps(payload) + "\n").encode("utf-8"))
                connection.close()
        finally:
            server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        transport = WarmTransport(socket_path)
        result = transport.run(tmp_path / "hook.py", b"", env={}, python="python3")
        assert result.launch_error is not None
        assert "outlived its plugin tree" in result.launch_error
        evaluation = transport.evaluate({"kind": "tool.pre"}, timeout_s=1)
        assert evaluation["status"] == "error"
        assert "outlived its plugin tree" in evaluation["error"]

        # R38-S1 / R39-S1 / R40-N1: WarmTransport.evaluate() forwards timeout_s on the wire when set,
        # omits it when None, and clamps oversized finite values (including huge arbitrary-precision ints)
        # to DEFAULT_EVALUATE_TIMEOUT_S without OverflowError.
        ev_with_timeout = transport.evaluate({"kind": "tool.pre"}, timeout_s=20.0)
        assert ev_with_timeout["status"] == "ok"
        ev_without_timeout = transport.evaluate({"kind": "tool.pre"}, timeout_s=None)
        assert ev_without_timeout["status"] == "ok"
        ev_clamped = transport.evaluate({"kind": "tool.pre"}, timeout_s=1e9)
        assert ev_clamped["status"] == "ok"
        ev_huge_int = transport.evaluate({"kind": "tool.pre"}, timeout_s=10**400)
        assert ev_huge_int["status"] == "ok"
        thread.join(timeout=5)
        assert len(captured_requests) == 6
        assert captured_requests[1]["timeout_s"] == 1.0
        assert captured_requests[2]["timeout_s"] == 20.0
        assert "timeout_s" not in captured_requests[3]
        assert captured_requests[4]["timeout_s"] == warm.DEFAULT_EVALUATE_TIMEOUT_S
        assert captured_requests[5]["timeout_s"] == warm.DEFAULT_EVALUATE_TIMEOUT_S

        # R39-S1 / R40-N1 client-side: non-positive (including -10**400), non-finite, bool, and
        # non-numeric timeout_s fail immediately without opening a socket or raising OverflowError.
        dead_transport = WarmTransport(short_root / "never-opened.sock")
        for bad_client_timeout in (
            0,
            0.0,
            -1.0,
            -(10**400),
            float("inf"),
            float("nan"),
            True,
            "abc",
        ):
            bad_res = dead_transport.evaluate({"kind": "tool.pre"}, timeout_s=bad_client_timeout)  # type: ignore[arg-type]
            assert bad_res == {
                "type": "evaluate",
                "status": "error",
                "error": "timeout_s must be a positive finite number",
            }, (bad_client_timeout, bad_res)

        # R39-S1 / R40-N1 server-side: _evaluate() rejects invalid timeout_s cleanly (no exception/fork)
        # and clamps oversized finite values (including 10**400) to DEFAULT_EVALUATE_TIMEOUT_S (120.0).
        for bad_server_timeout in (
            0,
            0.0,
            -1.0,
            -(10**400),
            float("inf"),
            float("nan"),
            "inf",
            True,
            "abc",
            {},
        ):
            srv_bad = warm._evaluate({"type": "evaluate", "timeout_s": bad_server_timeout}, tmp_path)
            assert srv_bad == {
                "type": "evaluate",
                "status": "error",
                "error": "timeout_s must be a positive finite number",
            }, (bad_server_timeout, srv_bad)

        seen_fork_timeouts: list[float] = []
        with monkeypatch.context() as mp_clamp:
            mp_clamp.setattr(
                warm,
                "_fork_call",
                lambda _fn, t: (seen_fork_timeouts.append(t), {"type": "evaluate", "status": "ok"})[1],
            )
            clamped_srv = warm._evaluate({"type": "evaluate", "timeout_s": 1e9}, tmp_path)
            clamped_huge_srv = warm._evaluate({"type": "evaluate", "timeout_s": 10**400}, tmp_path)
        assert clamped_srv["status"] == "ok"
        assert clamped_huge_srv["status"] == "ok"
        assert seen_fork_timeouts == [
            warm.DEFAULT_EVALUATE_TIMEOUT_S,
            warm.DEFAULT_EVALUATE_TIMEOUT_S,
        ]

        # R38-S1 worker enforcement: _evaluate() enforces transmitted timeout_s via _fork_call
        # instead of falling back to DEFAULT_EVALUATE_TIMEOUT_S (120.0).
        def _slow_eval(_req: object, _plugin_root: Path) -> dict[str, object]:
            time.sleep(5.0)
            return {"type": "evaluate", "status": "ok"}

        monkeypatch.setattr(warm, "_evaluate_now", _slow_eval)
        t0 = time.monotonic()
        timed_out = warm._evaluate({"type": "evaluate", "timeout_s": 0.15}, tmp_path)
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0, elapsed
        assert timed_out["status"] == "error", timed_out
        assert "exceeded 0.15s" in str(timed_out.get("error", "")), timed_out
    finally:
        thread.join(timeout=5)
        socket_path.unlink(missing_ok=True)
        short_root.rmdir()


def test_a_tree_move_during_import_refuses_to_serve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pact_harness.runtime import warm

    root = tmp_path / "tree"
    hooks = root / "hooks"
    (hooks / "shared").mkdir(parents=True)
    (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "shared" / "version.py").write_text('MARKER = "A"\\n', encoding="utf-8")

    def moving_import(hooks_dir: Path) -> int:
        (hooks_dir / "shared" / "version.py").write_text(
            'MARKER = "B"\\n', encoding="utf-8"
        )
        return 1

    monkeypatch.setattr(warm, "warm_import", moving_import)
    with pytest.raises(warm.WarmTransportError, match="changed while"):
        warm.serve(tmp_path / "worker.sock", root)


def test_a_pin_change_alone_is_refused(tmp_path: Path) -> None:
    from pact_harness.runtime.warm import _handle
    from pact_harness.runtime.worker_identity import identity_payload

    root = tmp_path / "tree"
    hooks = root / "hooks"
    (hooks / "shared").mkdir(parents=True)
    (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "shared" / "version.py").write_text('MARKER = "A"\\n', encoding="utf-8")

    started = dict(identity_payload(root))
    started["pin"] = {"pactVersion": "0.0.0", "commit": "0" * 40}
    response = _handle({"type": "ping"}, root, started)
    assert response["status"] == "stale-tree"
    assert response["current_pin"] != started["pin"]
    assert response["current_digest"] == started["digest"]


def test_r25_c_s4_refuses_group_world_writable_pact_harness_and_tightens_legacy_755(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R25-C-S4 / R26-S2 / R27-S2 / R27-S4: warm.serve refuses 0o022 and 0o7000 dirs, strips setgid on create, tightens legacy 0o755, and isolates sys.path/sys.modules."""
    import json
    import socket
    import stat
    import tempfile
    import threading
    import time

    from pact_harness.runtime import warm

    def _serve_and_ping(sock_path: Path, tree_root: Path) -> None:
        thread_errors: list[BaseException] = []

        def _run_serve() -> None:
            try:
                warm.serve(sock_path, tree_root, idle_timeout_s=0.4)
            except BaseException as exc:  # noqa: BLE001 -- surface any worker failure to test
                thread_errors.append(exc)

        t = threading.Thread(target=_run_serve, daemon=True)
        t.start()
        ping_reply: dict[str, object] | None = None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if thread_errors or not t.is_alive():
                break
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(1.0)
                    client.connect(str(sock_path))
                    client.sendall(b'{"type":"ping"}\n')
                    raw = client.recv(4096)
                if raw:
                    ping_reply = json.loads(raw.decode("utf-8").splitlines()[0])
                    break
            except OSError:
                time.sleep(0.02)

        t.join(timeout=10.0)
        assert not t.is_alive()
        assert thread_errors == []
        assert ping_reply is not None and ping_reply.get("status") == "ok"

    # R27-S4 (MIN-R27-01): Isolate sys.path and sys.modules["shared*"] around in-process
    # warm_import on synthetic temp plugin trees so subsequent test modules stay clean.
    monkeypatch.setattr(sys, "path", list(sys.path))
    saved_shared = {
        key: mod
        for key, mod in sys.modules.items()
        if key == "shared" or key.startswith("shared.")
    }
    try:
        with tempfile.TemporaryDirectory(prefix="warm-c25-", dir="/tmp") as short_raw:
            short_root = Path(short_raw)
            root = short_root / "tree"
            hooks = root / "hooks"
            (hooks / "shared").mkdir(parents=True)
            (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
            (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
            (hooks / "shared" / "version.py").write_text('MARKER = "A"\n', encoding="utf-8")

            import_calls = 0
            orig_warm_import = warm.warm_import

            def _counting_import(hooks_dir: Path) -> int:
                nonlocal import_calls
                import_calls += 1
                return orig_warm_import(hooks_dir)

            monkeypatch.setattr(warm, "warm_import", _counting_import)

            for bad_mode in (0o775, 0o777):
                ph = short_root / f"st-{oct(bad_mode)}" / "pact-harness"
                ph.mkdir(parents=True, mode=0o700)
                os.chmod(ph, bad_mode)
                try:
                    with pytest.raises(PermissionError, match="group/world-writable"):
                        warm.serve(ph / "w.sock", root, idle_timeout_s=0.2)
                    assert stat.S_IMODE(ph.stat().st_mode) == bad_mode
                    assert import_calls == 0
                finally:
                    os.chmod(ph, 0o700)

            # R27-S2: Pre-existing 0o2700 (setgid) and 0o1700 (sticky) pact-harness dirs
            # are refused BEFORE warm_import and without mutating their mode.
            for sp_mode, sp_match in ((0o2700, "special mode bits"), (0o1700, "sticky")):
                ph_sp = short_root / f"st-{oct(sp_mode)}" / "pact-harness"
                ph_sp.mkdir(parents=True, mode=0o700)
                os.chmod(ph_sp, sp_mode)
                try:
                    assert stat.S_IMODE(ph_sp.stat().st_mode) == sp_mode
                    with pytest.raises(PermissionError, match=sp_match):
                        warm.serve(ph_sp / "w.sock", root, idle_timeout_s=0.2)
                    assert stat.S_IMODE(ph_sp.stat().st_mode) == sp_mode
                    assert import_calls == 0
                finally:
                    os.chmod(ph_sp, 0o700)

            # Positive control 1: legacy user-owned 0o755 pact-harness dir tightens cleanly to 0o700,
            # binds the socket, serves a live ping probe, and exits cleanly with zero thread errors.
            ph_755 = short_root / "st-755" / "pact-harness"
            ph_755.mkdir(parents=True, mode=0o700)
            os.chmod(ph_755, 0o755)
            _serve_and_ping(ph_755 / "ok.sock", root)
            assert stat.S_IMODE(ph_755.stat().st_mode) == 0o700
            assert import_calls == 1

            # Positive control 2 (R27-S2): creating pact-harness/ fresh under a setgid (0o2700)
            # PACT_HOME strips the inherited setgid bit to exact 0o700.
            sgid_home = short_root / "sgid-home"
            sgid_home.mkdir(mode=0o700)
            os.chmod(sgid_home, 0o2700)
            try:
                assert stat.S_IMODE(sgid_home.stat().st_mode) == 0o2700
                sgid_ph = sgid_home / "pact-harness"
                _serve_and_ping(sgid_ph / "ok.sock", root)
                assert stat.S_IMODE(sgid_ph.stat().st_mode) == 0o700
                assert import_calls == 2
            finally:
                os.chmod(sgid_home, 0o700)

            # R28-S2: Legacy 0o755 dedicated pact-harness/ with stale user-owned 0o600 socket
            # tightens cleanly to 0o700 and serves; 0o666 socket, 0o775 dir, and custom 0o755 dir stay refused.
            leg_ph = short_root / "st-leg-755" / "pact-harness"
            leg_ph.mkdir(parents=True, mode=0o700)
            leg_sock = leg_ph / "stale.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s_leg:
                s_leg.bind(str(leg_sock))
            os.chmod(leg_sock, 0o600)
            os.chmod(leg_ph, 0o755)
            try:
                _serve_and_ping(leg_sock, root)
                assert stat.S_IMODE(leg_ph.stat().st_mode) == 0o700
                assert import_calls == 3
            finally:
                os.chmod(leg_ph, 0o700)

            for neg_name, neg_dir_name, neg_dir_mode, neg_sock_mode in (
                ("wide-sock-666", "pact-harness", 0o755, 0o666),
                ("dir-775-sock-600", "pact-harness", 0o775, 0o600),
                ("custom-dir-755", "custom-sock-dir", 0o755, 0o600),
            ):
                neg_dir = short_root / neg_name / neg_dir_name
                neg_dir.mkdir(parents=True, mode=0o700)
                neg_sock = neg_dir / "s.sock"
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s_neg:
                    s_neg.bind(str(neg_sock))
                os.chmod(neg_sock, neg_sock_mode)
                os.chmod(neg_dir, neg_dir_mode)
                try:
                    with pytest.raises(PermissionError, match="overly permissive"):
                        warm.serve(neg_sock, root, idle_timeout_s=0.2)
                    assert stat.S_IMODE(neg_dir.stat().st_mode) == neg_dir_mode
                    assert neg_sock.exists()
                    assert import_calls == 3
                finally:
                    os.chmod(neg_dir, 0o700)

            # R28-B2: spawn_worker validates parent BEFORE creating dirs (rejects .. without creating dirs,
            # and strips inherited setgid on fresh pact-harness/ under 0o2700 parent before spawning serve).
            dotdot_sock = short_root / "sub-dd" / ".." / "dotdot-created" / "worker.sock"
            with pytest.raises(PermissionError, match="dot segment"):
                warm.spawn_worker(
                    python=sys.executable,
                    plugin_root=root,
                    socket_path=dotdot_sock,
                    base_env=package_env(),
                )
            assert not (short_root / "sub-dd").exists()
            assert not (short_root / "dotdot-created").exists()

            sgid_spawn_home = short_root / "sgid-spawn"
            sgid_spawn_home.mkdir(mode=0o700)
            os.chmod(sgid_spawn_home, 0o2700)
            spawn_sock = sgid_spawn_home / "pact-harness" / "worker.sock"
            spawned_handle = None
            try:
                assert stat.S_IMODE(sgid_spawn_home.stat().st_mode) == 0o2700
                spawned_handle = warm.spawn_worker(
                    python=sys.executable,
                    plugin_root=root,
                    socket_path=spawn_sock,
                    base_env=package_env(),
                )
                assert stat.S_IMODE(spawn_sock.parent.stat().st_mode) == 0o700
                assert spawned_handle.process.poll() is None
            finally:
                if spawned_handle is not None:
                    spawned_handle.stop()
                os.chmod(sgid_spawn_home, 0o700)

            # R30-N3: raw string dot segments (/./, /.), trailing slash, empty, and NUL
            # are rejected BEFORE Path() strips them across _validate_or_prepare_socket_parent,
            # serve(), and spawn_worker() without creating any directories.
            r30_dot_base = short_root / "r30-dot"
            for bad_raw_sock in (
                f"{r30_dot_base}/./warm.sock",
                f"{r30_dot_base}/real/.",
                f"{r30_dot_base}/",
                f"{r30_dot_base}/w\x00.sock",
                "",
            ):
                with pytest.raises(PermissionError, match="relative dot segment"):
                    warm._validate_or_prepare_socket_parent(
                        bad_raw_sock, create_and_unlink=False
                    )
                with pytest.raises(PermissionError, match="relative dot segment"):
                    warm.serve(bad_raw_sock, root, idle_timeout_s=0.2)
                with pytest.raises(PermissionError, match="relative dot segment"):
                    warm.spawn_worker(
                        python=sys.executable,
                        plugin_root=root,
                        socket_path=bad_raw_sock,
                        base_env=package_env(),
                    )
            assert not r30_dot_base.exists()
    finally:
        for key in list(sys.modules):
            if key == "shared" or key.startswith("shared."):
                sys.modules.pop(key, None)
        sys.modules.update(saved_shared)


def test_r43_c_s1_stalled_client_does_not_wedge_warm_worker_or_delay_idle_exit() -> None:
    """R43-C-S1 / MIN-R44-02: Silent, slowloris, and stalled-reader clients hit monotonic I/O deadlines so queued pings succeed and idle exit fires cleanly."""
    import json
    import socket
    import subprocess
    import threading
    import time

    from pact_harness.runtime.worker_identity import identity_record_path

    assert warm.DEFAULT_CLIENT_IO_TIMEOUT_S > 0

    with tempfile.TemporaryDirectory(prefix="warm-r43-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = short_root / "tree"
        hooks = tree_root / "hooks"
        (hooks / "shared").mkdir(parents=True)
        (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
        (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
        big_hook = hooks / "big_reply.py"
        big_hook.write_text(
            "import sys\nsys.stdout.write('A' * (1024 * 1024))\n",
            encoding="utf-8",
        )

        def _spawn_idle_worker(sock_path: Path) -> subprocess.Popen[bytes]:
            sock_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "pact_harness",
                    "serve",
                    "--socket",
                    str(sock_path),
                    "--plugin-root",
                    str(tree_root),
                    "--idle-timeout",
                    "0.3",
                ],
                env=package_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            id_path = identity_record_path(sock_path)
            ready_deadline = time.monotonic() + 5.0
            try:
                while time.monotonic() < ready_deadline:
                    if proc.poll() is not None:
                        err = (
                            proc.stderr.read().decode("utf-8", errors="replace")
                            if proc.stderr
                            else ""
                        )
                        raise AssertionError(
                            f"warm worker exited prematurely ({proc.returncode}): {err}"
                        )
                    if sock_path.exists() and id_path.exists():
                        return proc
                    time.sleep(0.01)
                raise AssertionError(f"warm worker did not become ready at {sock_path}")
            except BaseException:
                _cleanup_worker(proc)
                raise

        def _cleanup_worker(proc: subprocess.Popen[bytes]) -> None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            if proc.stderr is not None:
                proc.stderr.close()

        # Scenarios 1 & 2: silent stalled client and slowloris 1-byte trickle client
        # with queued Client 2 ping + clean idle exit.
        for mode in ("silent", "slowloris"):
            sock_path = short_root / f"ph-{mode}" / "pact-harness" / "worker.sock"
            id_path = identity_record_path(sock_path)
            proc = _spawn_idle_worker(sock_path)
            stalled: socket.socket | None = None
            stop_trickle = threading.Event()
            trickle_dropped = threading.Event()
            trickle_thread: threading.Thread | None = None
            try:
                stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                stalled.settimeout(1.0)
                stalled.connect(str(sock_path))
                if mode == "slowloris":
                    stalled.sendall(b"{")

                    def _trickle(sock: socket.socket) -> None:
                        # Trickle faster than client_timeout_s (~0.15s) for up to 2.0s;
                        # only a true monotonic deadline cuts this off promptly.
                        for _ in range(50):
                            if stop_trickle.wait(0.04):
                                return
                            try:
                                sock.sendall(b" ")
                            except OSError:
                                trickle_dropped.set()
                                return

                    trickle_thread = threading.Thread(target=_trickle, args=(stalled,), daemon=True)
                    trickle_thread.start()

                # Let the worker accept Client 1 first so Client 2 genuinely queues behind it.
                time.sleep(0.03)

                t_ping = time.monotonic()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client2:
                    client2.settimeout(2.0)
                    client2.connect(str(sock_path))
                    client2.sendall(b'{"type":"ping"}\n')
                    raw = b""
                    while b"\n" not in raw:
                        chunk = client2.recv(4096)
                        if not chunk:
                            break
                        raw += chunk
                ping_elapsed = time.monotonic() - t_ping
                assert raw, f"{mode}: Client 2 received empty response"
                reply = json.loads(raw.split(b"\n", 1)[0].decode("utf-8"))
                assert reply.get("status") == "ok", (mode, reply)
                assert ping_elapsed < 1.0, (mode, ping_elapsed)

                # Worker must exit cleanly on idle even while Client 1's local fd stays open.
                t_idle = time.monotonic()
                rc = proc.wait(timeout=2.0)
                idle_elapsed = time.monotonic() - t_idle
                assert rc == 0, (mode, rc)
                assert idle_elapsed < 1.5, (mode, idle_elapsed)
                if mode == "slowloris":
                    assert trickle_dropped.wait(timeout=1.0), "slowloris stream was not severed by worker"
                assert not sock_path.exists(), (mode, sock_path)
                assert not id_path.exists(), (mode, id_path)
            finally:
                stop_trickle.set()
                if trickle_thread is not None:
                    trickle_thread.join(timeout=2.0)
                if stalled is not None:
                    stalled.close()
                _cleanup_worker(proc)

        # Scenario 3: lone silent stalled client (no Client 2) still permits clean idle exit.
        solo_sock = short_root / "ph-solo" / "pact-harness" / "worker.sock"
        solo_id = identity_record_path(solo_sock)
        solo_proc = _spawn_idle_worker(solo_sock)
        solo_stalled: socket.socket | None = None
        try:
            solo_stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            solo_stalled.settimeout(1.0)
            solo_stalled.connect(str(solo_sock))
            t_solo = time.monotonic()
            rc_solo = solo_proc.wait(timeout=2.0)
            solo_elapsed = time.monotonic() - t_solo
            assert rc_solo == 0, rc_solo
            assert solo_elapsed < 1.5, solo_elapsed
            assert not solo_sock.exists()
            assert not solo_id.exists()
        finally:
            if solo_stalled is not None:
                solo_stalled.close()
            _cleanup_worker(solo_proc)

        # Scenario 4 (MIN-R44-02): stalled response reader — Client 1 requests a
        # ~1.33 MiB base64-encoded script reply (>> Linux AF_UNIX SO_SNDBUF ~212 KiB)
        # and never calls recv(). The worker's write_deadline must sever the blocked
        # write promptly so Client 2's ping succeeds and idle shutdown still fires.
        wr_sock = short_root / "ph-write-stall" / "pact-harness" / "worker.sock"
        wr_id = identity_record_path(wr_sock)
        wr_proc = _spawn_idle_worker(wr_sock)
        stalled_reader: socket.socket | None = None
        try:
            stalled_reader = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stalled_reader.settimeout(1.0)
            stalled_reader.connect(str(wr_sock))
            req_bytes = (
                json.dumps(
                    {
                        "type": "script",
                        "script": str(big_hook),
                        "stdin": "",
                        "env": {},
                    }
                )
                + "\n"
            ).encode("utf-8")
            stalled_reader.sendall(req_bytes)

            # Give the worker a beat to accept Client 1, fork big_reply.py, and
            # enter the blocked send() loop before Client 2 queues behind it.
            time.sleep(0.05)

            t_wr_ping = time.monotonic()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client2:
                client2.settimeout(2.0)
                client2.connect(str(wr_sock))
                client2.sendall(b'{"type":"ping"}\n')
                wr_raw = b""
                while b"\n" not in wr_raw:
                    chunk = client2.recv(4096)
                    if not chunk:
                        break
                    wr_raw += chunk
            wr_ping_elapsed = time.monotonic() - t_wr_ping
            assert wr_raw, "stalled-reader: Client 2 received empty response"
            wr_reply = json.loads(wr_raw.split(b"\n", 1)[0].decode("utf-8"))
            assert wr_reply.get("status") == "ok", wr_reply
            assert wr_ping_elapsed < 1.5, wr_ping_elapsed

            # Worker must exit cleanly on idle even while Client 1 stays open.
            t_wr_idle = time.monotonic()
            rc_wr = wr_proc.wait(timeout=2.0)
            wr_idle_elapsed = time.monotonic() - t_wr_idle
            assert rc_wr == 0, rc_wr
            assert wr_idle_elapsed < 1.5, wr_idle_elapsed
            assert not wr_sock.exists()
            assert not wr_id.exists()

            # Non-vacuity proof: drain Client 1 AFTER worker exit and verify the
            # worker wrote a partial prefix into the kernel buffer and severed
            # mid-frame at write_deadline rather than writing the entire >1 MiB frame.
            partial_chunks: list[bytes] = []
            while True:
                chunk = stalled_reader.recv(65536)
                if not chunk:
                    break
                partial_chunks.append(chunk)
            partial = b"".join(partial_chunks)
            assert 0 < len(partial) < 1024 * 1024, len(partial)
            assert b"\n" not in partial
        finally:
            if stalled_reader is not None:
                stalled_reader.close()
            _cleanup_worker(wr_proc)


def test_r47_c_s2_git_discovery_across_filesystem_forwarded_per_request(
    tmp_path: Path,
) -> None:
    """R47-C-S2: GIT_DISCOVERY_ACROSS_FILESYSTEM is allowlisted, forwarded per-request through the warm worker, and cleared when omitted."""
    import json

    assert "GIT_DISCOVERY_ACROSS_FILESYSTEM" in warm.WARM_PER_REQUEST_ENV_KEYS
    assert "GIT_CEILING_DIRECTORIES" in warm.WARM_PER_REQUEST_ENV_KEYS

    with tempfile.TemporaryDirectory(prefix="warm-r47-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = short_root / "tree"
        hooks = tree_root / "hooks"
        (hooks / "shared").mkdir(parents=True)
        (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
        probe_script = hooks / "env_probe.py"
        probe_script.write_text(
            "import json, os, sys\n"
            "payload = {\n"
            '    "git_discovery": os.environ.get("GIT_DISCOVERY_ACROSS_FILESYSTEM"),\n'
            '    "git_ceiling": os.environ.get("GIT_CEILING_DIRECTORIES"),\n'
            '    "unlisted": os.environ.get("UNLISTED_PROBE"),\n'
            "}\n"
            'sys.stdout.write(json.dumps({"systemMessage": json.dumps(payload)}))\n',
            encoding="utf-8",
        )
        (hooks / "hooks.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Edit",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/env_probe.py"',
                                    }
                                ],
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )

        # Seed a stale value in the worker's own base_env to prove per-request clearing too.
        worker_env = package_env()
        worker_env["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "stale-worker"
        handle = warm.spawn_worker(
            python=sys.executable,
            plugin_root=tree_root,
            socket_path=short_root / "worker.sock",
            base_env=worker_env,
        )
        try:
            state_dir = tmp_path / "state"
            state_dir.mkdir()

            def _extract_probe(resp: dict) -> dict:
                assert resp["status"] == "ok", resp
                for directive in resp["envelope"]["directives"]:
                    text = directive.get("text")
                    if isinstance(text, str) and '"git_discovery"' in text:
                        return json.loads(text)
                raise AssertionError(f"probe directive missing from envelope: {resp!r}")

            # 1) Explicit per-request override forwards GIT_DISCOVERY_ACROSS_FILESYSTEM & GIT_CEILING_DIRECTORIES
            #    while stripping non-allowlisted UNLISTED_PROBE.
            resp_set = handle.transport.evaluate(
                dsh_event(tmp_path),
                state_root=str(state_dir),
                env_overrides={
                    "GIT_DISCOVERY_ACROSS_FILESYSTEM": "1",
                    "GIT_CEILING_DIRECTORIES": str(tmp_path),
                    "UNLISTED_PROBE": "must-not-forward",
                },
            )
            seen_set = _extract_probe(resp_set)
            assert seen_set == {
                "git_discovery": "1",
                "git_ceiling": str(tmp_path),
                "unlisted": None,
            }, seen_set

            # 2) Omitting GIT_DISCOVERY_ACROSS_FILESYSTEM in env_overrides clears the worker's stale value.
            resp_cleared = handle.transport.evaluate(
                dsh_event(tmp_path),
                state_root=str(state_dir),
                env_overrides={},
            )
            seen_cleared = _extract_probe(resp_cleared)
            assert seen_cleared == {
                "git_discovery": None,
                "git_ceiling": None,
                "unlisted": None,
            }, seen_cleared
        finally:
            handle.stop()


def test_r49_c_n1_serve_cleans_up_socket_fd_and_inode_on_post_bind_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R49-C-N1: warm.serve() rejects invalid idle_timeout_s pre-bind and cleans up socket fd + dead socket file if chmod/listen/bind fails."""
    import gc
    import socket

    with tempfile.TemporaryDirectory(prefix="warm-r49-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = short_root / "tree"
        hooks = tree_root / "hooks"
        (hooks / "shared").mkdir(parents=True)
        (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
        (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")

        monkeypatch.setattr(warm, "warm_import", lambda _hooks_dir: 0)

        # 1) Invalid idle_timeout_s values fail pre-bind with zero socket file or fd leak.
        bad_sock = short_root / "ph-bad-timeout" / "pact-harness" / "worker.sock"
        for bad_timeout in (-1.0, 0.0, float("nan"), float("inf"), 10**400):
            with pytest.raises(ValueError, match="idle_timeout_s"):
                warm.serve(bad_sock, tree_root, idle_timeout_s=bad_timeout)
            assert not bad_sock.exists(), bad_timeout
        gc.collect()

        # 2) Injected OSError in os.chmod after server.bind() closes fd and unlinks socket.
        chmod_sock = short_root / "ph-chmod" / "pact-harness" / "worker.sock"
        orig_chmod = os.chmod

        def _failing_chmod(path: os.PathLike[str] | str, mode: int, *args: object, **kwargs: object) -> None:
            if Path(path) == chmod_sock:
                raise OSError("injected chmod failure")
            orig_chmod(path, mode, *args, **kwargs)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_chmod:
            mp_chmod.setattr(warm.os, "chmod", _failing_chmod)
            with pytest.raises(OSError, match="injected chmod failure"):
                warm.serve(chmod_sock, tree_root, idle_timeout_s=0.3)
        assert not chmod_sock.exists()
        gc.collect()

        # 3) Injected OSError in server.listen after server.bind() + os.chmod() closes fd and unlinks socket.
        listen_sock = short_root / "ph-listen" / "pact-harness" / "worker.sock"
        real_socket_cls = socket.socket

        class _FailingListenSocket(real_socket_cls):
            def listen(self, *args: object, **kwargs: object) -> None:
                raise OSError("injected listen failure")

        with monkeypatch.context() as mp_listen:
            mp_listen.setattr(warm.socket, "socket", _FailingListenSocket)
            with pytest.raises(OSError, match="injected listen failure"):
                warm.serve(listen_sock, tree_root, idle_timeout_s=0.3)
        assert not listen_sock.exists()
        gc.collect()

        # 4) Injected OSError in server.bind closes socket fd cleanly without ResourceWarning.
        bind_sock = short_root / "ph-bind" / "pact-harness" / "worker.sock"

        class _FailingBindSocket(real_socket_cls):
            def bind(self, *args: object, **kwargs: object) -> None:
                raise OSError("injected bind failure")

        with monkeypatch.context() as mp_bind:
            mp_bind.setattr(warm.socket, "socket", _FailingBindSocket)
            with pytest.raises(OSError, match="injected bind failure"):
                warm.serve(bind_sock, tree_root, idle_timeout_s=0.3)
        assert not bind_sock.exists()
        gc.collect()

        # 5) R54-C-S3: _default_state_root() uses Cluster B SSOT strict HOME / tilde expansion.
        explicit_abs = short_root / "explicit-pact-home"
        valid_home = short_root / "valid-home"
        valid_home.mkdir()
        with monkeypatch.context() as mp_sr:
            mp_sr.setenv("HOME", "")
            mp_sr.setenv("PACT_HOME", str(explicit_abs))
            assert warm._default_state_root() == explicit_abs

            mp_sr.setenv("HOME", str(valid_home))
            mp_sr.setenv("PACT_HOME", "~//tmp/escape")
            assert warm._default_state_root() == valid_home / "tmp" / "escape"

            mp_sr.setenv("PACT_HOME", "~nonexistent_user_xyz/pact")
            with pytest.raises(warm.WarmTransportError):
                warm._default_state_root()

            mp_sr.delenv("PACT_HOME", raising=False)
            for bad_home in ("", "   ", " /tmp/evil", "relative-home"):
                mp_sr.setenv("HOME", bad_home)
                with pytest.raises(warm.WarmTransportError):
                    warm._default_state_root()

            mp_sr.setenv("HOME", str(valid_home))
            assert warm._default_state_root() == valid_home / ".pact"

        # 6) R55-C-N1: _is_cwd_or_home() uses resolve_safe_home() so relative HOME="<subdir>"
        #    does NOT misclassify cwd / subdir as $HOME and permits 0o755 -> 0o700 tightening.
        rel_cwd = short_root / "rel-home-cwd"
        rel_sub = rel_cwd / "pact-harness"
        rel_sub.mkdir(parents=True)
        rel_sub.chmod(0o755)
        with monkeypatch.context() as mp_rel_home:
            mp_rel_home.chdir(rel_cwd)
            mp_rel_home.setenv("HOME", "pact-harness")
            assert warm._is_cwd_or_home(rel_sub) is False
            assert warm._is_cwd_or_home(Path("/")) is True
            warm._validate_or_prepare_socket_parent(
                rel_sub / "worker.sock", create_and_unlink=True
            )
            assert (rel_sub.stat().st_mode & 0o777) == 0o700
