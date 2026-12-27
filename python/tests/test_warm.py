"""The warm transport: parity with a cold process, and the fork hazards."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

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

    # R59-S1: nonexistent cwd in run_forked / ForkTransport / WarmTransport.run /
    # WarmTransport.evaluate reports launch_error and fails closed with deny,
    # matching cold launch_hook() 1:1.
    from pact_harness.adapters.registry import get_adapter
    from pact_harness.contract.events import EventV1
    from pact_harness.engine import EngineConfig, evaluate as engine_evaluate

    ok_script = tmp_path / "r59_s1_ok.py"
    ok_script.write_text("print('ok')\n", encoding="utf-8")
    missing_cwd = tmp_path / "does-not-exist-r59-s1"

    res_ok = warm.run_forked(ok_script, b"", env={}, cwd=str(tmp_path))
    assert res_ok["exit"] == 0 and res_ok["timed_out"] is False
    assert res_ok["launch_error"] is None
    assert res_ok["stdout"].strip() == b"ok"

    res_bad = warm.run_forked(ok_script, b"", env={}, cwd=str(missing_cwd))
    assert res_bad["exit"] is None and res_bad["timed_out"] is False
    assert res_bad["stdout"] == b"" and res_bad["stderr"] == b""
    assert isinstance(res_bad["launch_error"], str) and missing_cwd.name in res_bad["launch_error"]

    fork_bad = warm.ForkTransport().run(
        ok_script, b"", env={}, python=sys.executable, cwd=str(missing_cwd)
    )
    assert fork_bad.exit is None and fork_bad.timed_out is False
    assert fork_bad.launch_error is not None and missing_cwd.name in fork_bad.launch_error

    root = plugin_root()
    pre_hook_script = next(
        reg.script
        for reg in HookRegistry.from_plugin_root(root).registrations
        if reg.event == "PreToolUse"
    )
    run_tmp_warm = tmp_path / "r59-run-warm"
    run_tmp_cold = tmp_path / "r59-run-cold"
    run_tmp_warm.mkdir()
    run_tmp_cold.mkdir()
    warm_run_bad = worker.transport.run(
        pre_hook_script,
        b"{}",
        env=hook_env(run_tmp_warm),
        python=sys.executable,
        cwd=str(missing_cwd),
    )
    cold_run_bad = launch_hook(
        pre_hook_script,
        b"{}",
        env=hook_env(run_tmp_cold),
        python=sys.executable,
        cwd=str(missing_cwd),
    )
    assert warm_run_bad.exit is None and cold_run_bad.exit is None
    assert warm_run_bad.timed_out is False and cold_run_bad.timed_out is False
    assert warm_run_bad.launch_error and missing_cwd.name in warm_run_bad.launch_error
    assert cold_run_bad.launch_error and missing_cwd.name in cold_run_bad.launch_error

    bad_event = dsh_event(tmp_path)
    bad_event["session"]["cwd"] = str(missing_cwd)
    bad_event["session"]["project_dir"] = str(missing_cwd)
    warm_eval_bad = worker.transport.evaluate(
        bad_event, state_root=str(tmp_path / "state-r59-warm")
    )
    assert warm_eval_bad["status"] == "ok", warm_eval_bad
    warm_dirs = warm_eval_bad["envelope"]["directives"]
    assert any(
        d["kind"] == "deny"
        and "guard unavailable: hook launch failed:" in str(d.get("reason", ""))
        and d.get("info", {}).get("stage") == "launch"
        for d in warm_dirs
    ), warm_dirs

    cold_cfg = EngineConfig(
        adapter_id="dsh",
        plugin_root=root,
        state_root=tmp_path / "state-r59-cold",
        python=sys.executable,
    )
    cold_env_out = engine_evaluate(
        EventV1.from_dict(bad_event), cold_cfg, adapter=get_adapter("dsh")
    ).to_dict()
    assert any(
        d["kind"] == "deny"
        and "guard unavailable: hook launch failed:" in str(d.get("reason", ""))
        and d.get("info", {}).get("stage") == "launch"
        for d in cold_env_out["directives"]
    ), cold_env_out["directives"]

    # R73-Cold-S1: NUL-containing cwd must produce structured launch_error (never
    # unhandled ValueError) across cold launch_hook()/ColdTransport, run_forked()/
    # ForkTransport, WarmTransport, and engine.evaluate() with 1:1 directive parity.
    from pact_harness.runtime.transport import ColdTransport

    nul_cwd = "/ws/bad\x00cwd"
    cold_nul = launch_hook(ok_script, b"", env={}, python=sys.executable, cwd=nul_cwd)
    cold_tx_nul = ColdTransport().run(
        ok_script, b"", env={}, python=sys.executable, cwd=nul_cwd
    )
    fork_raw_nul = warm.run_forked(ok_script, b"", env={}, cwd=nul_cwd)
    fork_tx_nul = warm.ForkTransport().run(
        ok_script, b"", env={}, python=sys.executable, cwd=nul_cwd
    )
    for res_obj in (cold_nul, cold_tx_nul, fork_tx_nul):
        assert res_obj.exit is None and res_obj.timed_out is False
        assert res_obj.stdout == b"" and res_obj.stderr == b""
        assert res_obj.launch_error is not None and "null" in res_obj.launch_error.lower(), res_obj
    assert fork_raw_nul["exit"] is None and fork_raw_nul["timed_out"] is False
    assert fork_raw_nul["stdout"] == b"" and fork_raw_nul["stderr"] == b""
    assert (
        isinstance(fork_raw_nul["launch_error"], str)
        and "null" in fork_raw_nul["launch_error"].lower()
    ), fork_raw_nul

    nul_event = dsh_event(tmp_path)
    nul_event["session"]["cwd"] = nul_cwd
    nul_event["session"]["project_dir"] = str(tmp_path)
    cold_nul_env = engine_evaluate(
        EventV1.from_dict(nul_event),
        EngineConfig(
            adapter_id="dsh",
            plugin_root=root,
            state_root=tmp_path / "state-r73-cold",
            python=sys.executable,
            transport=ColdTransport(),
        ),
        adapter=get_adapter("dsh"),
    ).to_dict()
    fork_nul_env = engine_evaluate(
        EventV1.from_dict(nul_event),
        EngineConfig(
            adapter_id="dsh",
            plugin_root=root,
            state_root=tmp_path / "state-r73-fork",
            python=sys.executable,
            transport=warm.ForkTransport(),
        ),
        adapter=get_adapter("dsh"),
    ).to_dict()
    cold_nul_sig = [
        (d["kind"], d.get("rule"), d.get("info", {}).get("stage"), "null" in str(d.get("reason", "")).lower())
        for d in cold_nul_env["directives"]
    ]
    fork_nul_sig = [
        (d["kind"], d.get("rule"), d.get("info", {}).get("stage"), "null" in str(d.get("reason", "")).lower())
        for d in fork_nul_env["directives"]
    ]
    assert cold_nul_sig == fork_nul_sig
    assert any(
        d["kind"] == "deny"
        and "guard unavailable: hook launch failed:" in str(d.get("reason", ""))
        and "null" in str(d.get("reason", "")).lower()
        and d.get("info", {}).get("stage") == "launch"
        for d in cold_nul_env["directives"]
    ), cold_nul_env["directives"]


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
        def _slow_eval(
            _req: object, _plugin_root: Path, **_kw: object
        ) -> dict[str, object]:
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
    from pact_harness.runtime.worker_identity import PrivateDirError

    def _serve_and_ping(
        sock_path: Path, tree_root: Path, *, strict_parent: bool = True
    ) -> None:
        thread_errors: list[BaseException] = []

        def _run_serve() -> None:
            try:
                warm.serve(
                    sock_path,
                    tree_root,
                    strict_parent=strict_parent,
                    idle_timeout_s=0.4,
                )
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
                    with pytest.raises(
                        PrivateDirError, match="existing directory is not private"
                    ):
                        warm.serve(ph / "w.sock", root, idle_timeout_s=0.2)
                    assert stat.S_IMODE(ph.stat().st_mode) == bad_mode
                    assert import_calls == 0
                finally:
                    os.chmod(ph, 0o700)

            # R27-S2 / TST-B1: Pre-existing 0o2700 (setgid) and 0o1700 (sticky) pact-harness dirs
            # are refused by ensure_private_dir BEFORE warm_import and without mutating their mode.
            for sp_mode, sp_match in ((0o2700, "mode 2700"), (0o1700, "mode 1700")):
                ph_sp = short_root / f"st-{oct(sp_mode)}" / "pact-harness"
                ph_sp.mkdir(parents=True, mode=0o700)
                os.chmod(ph_sp, sp_mode)
                try:
                    assert stat.S_IMODE(ph_sp.stat().st_mode) == sp_mode
                    with pytest.raises(PrivateDirError, match=sp_match) as sp_err:
                        warm.serve(ph_sp / "w.sock", root, idle_timeout_s=0.2)
                    assert "refusing to chmod it" in str(sp_err.value)
                    assert stat.S_IMODE(ph_sp.stat().st_mode) == sp_mode
                    assert import_calls == 0
                finally:
                    os.chmod(ph_sp, 0o700)

            # Positive control 1: default serve(..., strict_parent=True) refuses an existing
            # 0o755 pact-harness dir unchanged, while explicit strict_parent=False repairs it
            # to 0o700, binds the socket, serves a live ping probe, and exits cleanly.
            ph_755 = short_root / "st-755" / "pact-harness"
            ph_755.mkdir(parents=True, mode=0o700)
            os.chmod(ph_755, 0o755)
            with pytest.raises(
                PrivateDirError, match="existing directory is not private"
            ):
                warm.serve(ph_755 / "ok.sock", root, idle_timeout_s=0.2)
            assert stat.S_IMODE(ph_755.stat().st_mode) == 0o755
            assert import_calls == 0
            _serve_and_ping(ph_755 / "ok.sock", root, strict_parent=False)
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

            # R28-S2: Default strict_parent=True refuses a legacy 0o755 pact-harness dir with
            # a stale socket unchanged, while explicit strict_parent=False repairs 0o755 -> 0o700
            # and serves; non-0o700 dirs under default strict_parent=True stay refused.
            leg_ph = short_root / "st-leg-755" / "pact-harness"
            leg_ph.mkdir(parents=True, mode=0o700)
            leg_sock = leg_ph / "stale.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s_leg:
                s_leg.bind(str(leg_sock))
            os.chmod(leg_sock, 0o600)
            os.chmod(leg_ph, 0o755)
            try:
                with pytest.raises(
                    PrivateDirError, match="existing directory is not private"
                ):
                    warm.serve(leg_sock, root, idle_timeout_s=0.2)
                assert stat.S_IMODE(leg_ph.stat().st_mode) == 0o755
                assert leg_sock.exists()
                assert import_calls == 2
                _serve_and_ping(leg_sock, root, strict_parent=False)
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
                    with pytest.raises(
                        PrivateDirError, match="existing directory is not private"
                    ):
                        warm.serve(neg_sock, root, idle_timeout_s=0.2)
                    assert stat.S_IMODE(neg_dir.stat().st_mode) == neg_dir_mode
                    assert neg_sock.exists()
                    assert import_calls == 3
                finally:
                    os.chmod(neg_dir, 0o700)

            # Pre-existing regular file or symlink at socket_path inside a 0o700 dir
            # raises PrivateDirError before warm_import without unlinking the entry.
            leaf_dir = short_root / "leaf-check" / "pact-harness"
            leaf_dir.mkdir(parents=True, mode=0o700)
            os.chmod(leaf_dir, 0o700)
            reg_sock = leaf_dir / "regular.sock"
            reg_sock.write_text("keep-me\n", encoding="utf-8")
            with pytest.raises(PrivateDirError, match="non-socket"):
                warm.serve(reg_sock, root, idle_timeout_s=0.2)
            assert reg_sock.is_file() and reg_sock.read_text(encoding="utf-8") == "keep-me\n"
            assert import_calls == 3

            victim_file = short_root / "leaf-victim.txt"
            victim_file.write_text("VICTIM\n", encoding="utf-8")
            sym_sock = leaf_dir / "symlink.sock"
            sym_sock.symlink_to(victim_file)
            with pytest.raises(PrivateDirError, match="symlink"):
                warm.serve(sym_sock, root, idle_timeout_s=0.2)
            assert sym_sock.is_symlink()
            assert victim_file.read_text(encoding="utf-8") == "VICTIM\n"
            assert import_calls == 3

            # R28-B2: spawn_worker validates parent BEFORE creating dirs (rejects .. without creating dirs,
            # and strips inherited setgid on fresh pact-harness/ under 0o2700 parent before spawning serve).
            dotdot_sock = short_root / "sub-dd" / ".." / "dotdot-created" / "worker.sock"
            with pytest.raises(PrivateDirError, match="dot segment"):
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
            # are rejected BEFORE Path() strips them across _validate_raw_socket_path,
            # serve(), and spawn_worker() without creating any directories.
            r30_dot_base = short_root / "r30-dot"
            for bad_raw_sock in (
                f"{r30_dot_base}/./warm.sock",
                f"{r30_dot_base}/real/.",
                f"{r30_dot_base}/",
                f"{r30_dot_base}/w\x00.sock",
                "",
            ):
                with pytest.raises(PrivateDirError, match="relative dot segment"):
                    warm._validate_raw_socket_path(bad_raw_sock)
                with pytest.raises(PrivateDirError, match="relative dot segment"):
                    warm.serve(bad_raw_sock, root, idle_timeout_s=0.2)
                with pytest.raises(PrivateDirError, match="relative dot segment"):
                    warm.spawn_worker(
                        python=sys.executable,
                        plugin_root=root,
                        socket_path=bad_raw_sock,
                        base_env=package_env(),
                    )
            assert not r30_dot_base.exists()

            # R105-SEC-L3: lone UTF-16 surrogates in warm socket paths are rejected with
            # sanitized PrivateDirError before any filesystem syscall or directory creation.
            for sur_sock in (
                f"{r30_dot_base}/w\ud800.sock",
                f"{r30_dot_base}/w\udcff.sock",
            ):
                with pytest.raises(PrivateDirError, match="lone UTF-16 surrogate") as sur_err:
                    warm._validate_raw_socket_path(sur_sock)
                assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(sur_err.value))
                assert "\ufffd" in str(sur_err.value)
                with pytest.raises(PrivateDirError, match="lone UTF-16 surrogate"):
                    warm.serve(sur_sock, root, idle_timeout_s=0.2)
                with pytest.raises(PrivateDirError, match="lone UTF-16 surrogate"):
                    warm.spawn_worker(
                        python=sys.executable,
                        plugin_root=root,
                        socket_path=sur_sock,
                        base_env=package_env(),
                    )
            assert not r30_dot_base.exists()

            # R106-TEST-S4 (B20): direct _inspect_socket_leaf on lone-surrogate parent
            # wraps ValueError/UnicodeEncodeError as scrubbed PrivateDirError.
            with pytest.raises(PrivateDirError) as leaf_sur_err:
                warm._inspect_socket_leaf(Path("/tmp/bad\ud800/w.sock"), unlink=False)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(leaf_sur_err.value))
            assert "\ufffd" in str(leaf_sur_err.value)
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
                    "-P",
                    "-c",
                    (
                        "import sys; from pathlib import Path; "
                        "from pact_harness.runtime.warm import serve; "
                        "serve(Path(sys.argv[1]), Path(sys.argv[2]), idle_timeout_s=float(sys.argv[3]))"
                    ),
                    str(sock_path),
                    str(tree_root),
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



_ABI_STALE_TREE_KEYS = {
    "type",
    "status",
    "error",
    "started_digest",
    "current_digest",
    "pin",
    "current_pin",
    "reason",
}


def _make_minimal_warm_tree(root: Path) -> Path:
    tree_root = root / "tree"
    hooks = tree_root / "hooks"
    (hooks / "shared").mkdir(parents=True)
    (hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
    return tree_root


def _read_jsonl_frame(sock_obj: object) -> dict[str, object]:
    import json

    sock_obj.settimeout(5.0)  # type: ignore[attr-defined]
    buf = b""
    while b"\n" not in buf:
        chunk = sock_obj.recv(65536)  # type: ignore[attr-defined]
        if not chunk:
            break
        buf += chunk
    assert buf, "expected JSONL frame before EOF"
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


def test_r49_c_n1_serve_cleans_up_socket_fd_and_inode_on_post_bind_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R49-C-N1: warm.serve() rejects invalid idle_timeout_s pre-bind and cleans up socket fd + dead socket file if chmod/listen/bind fails."""
    import gc
    import socket

    with tempfile.TemporaryDirectory(prefix="warm-r49-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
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



def test_r54_r55_default_state_root_and_is_cwd_or_home_strict_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R54-C-S3 & R55-C-N1: strict HOME/tilde expansion in _default_state_root and _is_cwd_or_home."""
    with tempfile.TemporaryDirectory(prefix="warm-r54-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)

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
            for bad_home in (
                "",
                "   ",
                " /tmp/evil",
                "relative-home",
                "\u00a0",
                f"{valid_home}\u00a0",
            ):
                mp_sr.setenv("HOME", bad_home)
                with pytest.raises(warm.WarmTransportError):
                    warm._default_state_root()

            # R94-WARM-S4: NBSP HOME fails closed under tilde PACT_HOME and defense-in-depth
            # post-expansion check rejects non-ASCII whitespace on the resolved Path.
            for nbsp_home in ("\u00a0", f"{valid_home}\u00a0"):
                mp_sr.setenv("HOME", nbsp_home)
                mp_sr.setenv("PACT_HOME", "~/state")
                with pytest.raises(warm.WarmTransportError):
                    warm._default_state_root()
            mp_sr.delenv("PACT_HOME", raising=False)
            with monkeypatch.context() as mp_did:
                mp_did.setattr(warm, "resolve_safe_home", lambda: Path(f"{valid_home}\u00a0"))
                with pytest.raises(warm.WarmTransportError):
                    warm._default_state_root()

            mp_sr.setenv("HOME", str(valid_home))
            assert warm._default_state_root() == valid_home / ".pact"

            # COLD-R93-B2: _default_state_root() preserves trailing ASCII spaces verbatim,
            # falls back on empty/ASCII spaces, and rejects leading/non-ASCII whitespace.
            trailing_pact_home = short_root / "explicit-pact-home "
            mp_sr.setenv("PACT_HOME", str(trailing_pact_home))
            assert warm._default_state_root() == trailing_pact_home
            for blank_ph in ("", "   "):
                mp_sr.setenv("PACT_HOME", blank_ph)
                assert warm._default_state_root() == valid_home / ".pact"
            for bad_ph in (
                f" {explicit_abs}",
                f"{explicit_abs}\u00a0",
                f"{explicit_abs}\t",
                "\u00a0",
            ):
                mp_sr.setenv("PACT_HOME", bad_ph)
                with pytest.raises(warm.WarmTransportError):
                    warm._default_state_root()

            # COLD-R108-S4: lone UTF-16 surrogates in PACT_HOME or HOME fail closed with
            # WarmTransportError and scrubbed diagnostics (zero raw surrogates).
            for sur_ph in (
                os.fsdecode(b"/tmp/bad_\xff_dir"),
                f"{explicit_abs}\ud800",
                "~/\udcff",
            ):
                mp_sr.setattr(os, "environ", {**os.environ, "PACT_HOME": sur_ph, "HOME": str(valid_home)})
                with pytest.raises(warm.WarmTransportError, match="lone UTF-16 surrogate") as sur_ph_err:
                    warm._default_state_root()
                assert "\ufffd" in str(sur_ph_err.value)
                assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(sur_ph_err.value))

            for sur_home in (os.fsdecode(b"/tmp/bad_\xff_home"), f"{valid_home}\ud800"):
                env_no_ph = {k: v for k, v in os.environ.items() if k != "PACT_HOME"}
                env_no_ph["HOME"] = sur_home
                mp_sr.setattr(os, "environ", env_no_ph)
                with pytest.raises(warm.WarmTransportError, match="lone UTF-16 surrogate") as sur_h_err:
                    warm._default_state_root()
                assert "\ufffd" in str(sur_h_err.value)
                assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(sur_h_err.value))

                env_tilde_ph = {**env_no_ph, "PACT_HOME": "~/state"}
                mp_sr.setattr(os, "environ", env_tilde_ph)
                with pytest.raises(warm.WarmTransportError, match="lone UTF-16 surrogate") as sur_th_err:
                    warm._default_state_root()
                assert "\ufffd" in str(sur_th_err.value)
                assert not any(0xD800 <= ord(c) <= 0xDFFF for c in str(sur_th_err.value))

        # 6) R55-C-N1 / R111-SEC-N1: _is_cwd_or_home() fails closed (returns True) on
        #    relative HOME="<subdir>" via resolve_safe_home(); ensure_private_dir repairs
        #    0o755 -> 0o700 when strict_existing=False and validates under strict_existing=True.
        import stat
        from pact_harness.runtime.worker_identity import ensure_private_dir

        rel_cwd = short_root / "rel-home-cwd"
        rel_sub = rel_cwd / "pact-harness"
        rel_sub.mkdir(parents=True)
        rel_sub.chmod(0o755)
        with monkeypatch.context() as mp_rel_home:
            mp_rel_home.chdir(rel_cwd)
            mp_rel_home.setenv("HOME", "pact-harness")
            assert warm._is_cwd_or_home(rel_sub) is True
            assert warm._is_cwd_or_home(Path("/")) is True
            ensure_private_dir(rel_sub, strict_existing=False)
            assert stat.S_IMODE(rel_sub.stat().st_mode) == 0o700
            assert ensure_private_dir(rel_sub, strict_existing=True) == rel_sub.resolve()



def test_r56_graceful_shutdown_backlog_drain_stale_tree_and_idle_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R56-C-B1: stale-tree and idle-timeout exits unlink socket first and drain queued backlog cleanly."""
    import json
    import socket
    import threading
    import time

    from pact_harness.runtime.worker_identity import identity_record_path

    with tempfile.TemporaryDirectory(prefix="warm-r56a-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
        monkeypatch.setattr(warm, "warm_import", lambda _hooks_dir: 0)
        real_socket_cls = socket.socket
        abi_stale_tree_keys = _ABI_STALE_TREE_KEYS

        # 7a) stale-tree: unlinks socket_path BEFORE draining backlog and replies
        #     with status=="stale-tree" to every queued connection.
        stale_tree = short_root / "r56-stale-tree"
        stale_hooks = stale_tree / "hooks"
        (stale_hooks / "shared").mkdir(parents=True)
        (stale_hooks / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
        (stale_hooks / "shared" / "__init__.py").write_text("", encoding="utf-8")
        marker_file = stale_hooks / "shared" / "marker.py"
        marker_file.write_text("MARKER = 1\n", encoding="utf-8")
        stale_sock = short_root / "r56-stale" / "pact-harness" / "worker.sock"

        entered_hold = threading.Event()
        release_hold = threading.Event()
        drain_saw_unlinked: list[bool] = []
        drain_counts: list[int] = []
        real_handle = warm._handle
        real_drain = warm._drain_backlog

        def _holding_handle(req: dict[str, object], p_root: Path, started_id: object = None) -> dict[str, object]:
            if req.get("hold") is True:
                entered_hold.set()
                release_hold.wait(timeout=5.0)
            return real_handle(req, p_root, started_id)  # type: ignore[arg-type]

        def _spy_drain(srv: socket.socket, **kwargs: object) -> int:
            drain_saw_unlinked.append(not os.path.lexists(str(stale_sock)))
            count = real_drain(srv, **kwargs)  # type: ignore[arg-type]
            drain_counts.append(count)
            return count

        def _read_jsonl_frame(sock_obj: socket.socket) -> dict[str, object]:
            sock_obj.settimeout(5.0)
            buf = b""
            while b"\n" not in buf:
                chunk = sock_obj.recv(65536)
                if not chunk:
                    break
                buf += chunk
            assert buf, "expected JSONL frame before EOF"
            return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))

        with monkeypatch.context() as mp_stale:
            mp_stale.setattr(warm, "_handle", _holding_handle)
            mp_stale.setattr(warm, "_drain_backlog", _spy_drain)
            serve_exc: list[BaseException] = []

            def _run_stale_serve() -> None:
                try:
                    warm.serve(stale_sock, stale_tree, idle_timeout_s=5.0)
                except BaseException as exc:  # noqa: BLE001
                    serve_exc.append(exc)

            stale_thread = threading.Thread(target=_run_stale_serve, daemon=True)
            stale_thread.start()
            hold_reply_box: list[dict[str, object]] = []
            queued_socks: list[socket.socket] = []
            try:
                ready_deadline = time.monotonic() + 5.0
                while time.monotonic() < ready_deadline:
                    if stale_sock.exists() and identity_record_path(stale_sock).exists():
                        break
                    time.sleep(0.01)
                assert stale_sock.exists(), serve_exc

                def _send_hold_ping() -> None:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as hc:
                        hc.settimeout(5.0)
                        hc.connect(str(stale_sock))
                        hc.sendall(b'{"type":"ping","hold":true}\n')
                        hold_reply_box.append(_read_jsonl_frame(hc))

                hold_thread = threading.Thread(target=_send_hold_ping, daemon=True)
                hold_thread.start()
                assert entered_hold.wait(timeout=5.0), "worker did not enter held _handle"

                # Mutate plugin tree while worker is mid-request, then enqueue 3 backlog callers.
                marker_file.write_text("MARKER = 2\n", encoding="utf-8")
                queued_payloads = [
                    b'{"type":"evaluate","event":{}}\n',
                    b'{"type":"ping"}\n',
                    b'{"script":"/tmp/nonexistent.py"}\n',
                ]
                for q_payload in queued_payloads:
                    qs = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    qs.settimeout(5.0)
                    qs.connect(str(stale_sock))
                    qs.sendall(q_payload)
                    queued_socks.append(qs)

                release_hold.set()
                hold_thread.join(timeout=5.0)
                assert len(hold_reply_box) == 1
                assert hold_reply_box[0]["status"] == "stale-tree"

                q_replies = [_read_jsonl_frame(qs) for qs in queued_socks]
                abi_stale_tree_keys = {
                    "type",
                    "status",
                    "error",
                    "started_digest",
                    "current_digest",
                    "pin",
                    "current_pin",
                    "reason",
                }
                for q_rep in q_replies:
                    assert set(q_rep.keys()) <= abi_stale_tree_keys, q_rep
                assert q_replies[0]["status"] == "stale-tree", q_replies[0]
                assert q_replies[0]["type"] == "evaluate", q_replies[0]
                assert q_replies[1]["status"] == "stale-tree", q_replies[1]
                assert q_replies[1]["type"] == "ping", q_replies[1]
                assert q_replies[2]["status"] == "stale-tree", q_replies[2]
            finally:
                release_hold.set()
                for qs in queued_socks:
                    try:
                        qs.close()
                    except OSError:
                        pass
                stale_thread.join(timeout=5.0)

        assert not serve_exc, serve_exc
        assert drain_saw_unlinked == [True], drain_saw_unlinked
        assert drain_counts == [3], drain_counts
        assert not os.path.lexists(str(stale_sock))
        assert not os.path.lexists(str(identity_record_path(stale_sock)))

        # 7b) idle-timeout: real serve() unlinks socket and drains queued backlog with
        #     ABI-compatible status=="stale-tree" + exiting reason (R57-C-B1).
        idle_sock = short_root / "r56-idle" / "pact-harness" / "worker.sock"
        idle_queued: list[socket.socket] = []
        idle_accept_calls = {"n": 0}
        idle_drain_saw_unlinked: list[bool] = []

        class _IdleRaceServerSocket(real_socket_cls):
            def accept(self) -> tuple[socket.socket, object]:
                idle_accept_calls["n"] += 1
                if idle_accept_calls["n"] == 1:
                    # Enqueue two real clients onto the listen backlog right as
                    # idle-timeout fires, deterministically reproducing the race.
                    for payload in (b'{"type":"evaluate","event":{}}\n', b'{"type":"ping"}\n'):
                        qc = real_socket_cls(socket.AF_UNIX, socket.SOCK_STREAM)
                        qc.settimeout(5.0)
                        qc.connect(str(idle_sock))
                        qc.sendall(payload)
                        idle_queued.append(qc)
                    raise TimeoutError("simulated idle-timeout right after client connect")
                return super().accept()

        def _spy_idle_drain(srv: socket.socket, **kwargs: object) -> int:
            idle_drain_saw_unlinked.append(not os.path.lexists(str(idle_sock)))
            return real_drain(srv, **kwargs)  # type: ignore[arg-type]

        try:
            with monkeypatch.context() as mp_idle:
                mp_idle.setattr(warm.socket, "socket", _IdleRaceServerSocket)
                mp_idle.setattr(warm, "_drain_backlog", _spy_idle_drain)
                warm.serve(idle_sock, tree_root, idle_timeout_s=0.5)
            assert idle_drain_saw_unlinked == [True], idle_drain_saw_unlinked
            assert len(idle_queued) == 2
            idle_r0 = _read_jsonl_frame(idle_queued[0])
            idle_r1 = _read_jsonl_frame(idle_queued[1])
            assert set(idle_r0.keys()) <= abi_stale_tree_keys, idle_r0
            assert set(idle_r1.keys()) <= abi_stale_tree_keys, idle_r1
            assert idle_r0["status"] == "stale-tree", idle_r0
            assert idle_r0["type"] == "evaluate", idle_r0
            assert str(idle_r0.get("reason", "")).startswith(
                "warm worker exiting (idle-timeout) before dispatch"
            ), idle_r0
            assert idle_r1["status"] == "stale-tree", idle_r1
            assert idle_r1["type"] == "ping", idle_r1
            assert str(idle_r1.get("reason", "")).startswith(
                "warm worker exiting (idle-timeout) before dispatch"
            ), idle_r1
            assert not os.path.lexists(str(idle_sock))
            assert not os.path.lexists(str(identity_record_path(idle_sock)))
        finally:
            for qc in idle_queued:
                try:
                    qc.close()
                except OSError:
                    pass

        # 7b-cod-s3) COD-S3: remove_identity_record raising OSError during serve()
        #            teardown MUST NOT prevent _drain_backlog() or server.close().
        s3_sock = short_root / "cod-s3-rm-err" / "pact-harness" / "worker.sock"
        s3_queued: list[socket.socket] = []
        s3_accept_calls = {"n": 0}
        s3_closed = {"n": 0}
        s3_drain_counts: list[int] = []

        class _CodS3ServerSocket(real_socket_cls):
            def accept(self) -> tuple[socket.socket, object]:
                s3_accept_calls["n"] += 1
                if s3_accept_calls["n"] == 1:
                    qc = real_socket_cls(socket.AF_UNIX, socket.SOCK_STREAM)
                    qc.settimeout(5.0)
                    qc.connect(str(s3_sock))
                    qc.sendall(b'{"type":"ping"}\n')
                    s3_queued.append(qc)
                    raise TimeoutError("simulated idle-timeout for COD-S3")
                return super().accept()

            def close(self) -> None:
                s3_closed["n"] += 1
                super().close()

        def _failing_remove_identity(*_a: object, **_kw: object) -> None:
            raise OSError("injected remove_identity_record failure")

        def _spy_s3_drain(srv: socket.socket, **kwargs: object) -> int:
            count = real_drain(srv, **kwargs)  # type: ignore[arg-type]
            s3_drain_counts.append(count)
            return count

        try:
            with monkeypatch.context() as mp_s3:
                mp_s3.setattr(warm.socket, "socket", _CodS3ServerSocket)
                mp_s3.setattr(warm, "remove_identity_record", _failing_remove_identity)
                mp_s3.setattr(warm, "_drain_backlog", _spy_s3_drain)
                warm.serve(s3_sock, tree_root, idle_timeout_s=0.5)
            assert s3_drain_counts == [1], s3_drain_counts
            assert s3_closed["n"] >= 1, s3_closed
            assert len(s3_queued) == 1
            s3_reply = _read_jsonl_frame(s3_queued[0])
            assert s3_reply["status"] == "stale-tree", s3_reply
            assert s3_reply["type"] == "ping", s3_reply
            assert not os.path.lexists(str(s3_sock))
        finally:
            for qc in s3_queued:
                try:
                    qc.close()
                except OSError:
                    pass



def test_r56_sigterm_subprocess_drains_backlog_with_stale_tree_status() -> None:
    """R56-C-B1: real warm worker subprocess handles SIGTERM by draining queued backlog with status==stale-tree."""
    import socket
    import subprocess
    import time

    from pact_harness.runtime.worker_identity import identity_record_path

    with tempfile.TemporaryDirectory(prefix="warm-r56c-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
        abi_stale_tree_keys = _ABI_STALE_TREE_KEYS

        # 7c) Real subprocess SIGTERM: drains queued backlog with ABI-compatible status=="stale-tree".
        sigterm_sock = short_root / "r56-sigterm" / "pact-harness" / "worker.sock"
        sub_env = dict(os.environ)
        sub_env["PYTHONUNBUFFERED"] = "1"
        pkg_src = str(Path(warm.__file__).resolve().parents[2])
        existing_py = sub_env.get("PYTHONPATH", "")
        sub_env["PYTHONPATH"] = pkg_src + (os.pathsep + existing_py if existing_py else "")
        sigterm_proc = subprocess.Popen(
            [
                sys.executable,
                "-P",
                "-m",
                "pact_harness",
                "serve",
                "--socket",
                str(sigterm_sock),
                "--plugin-root",
                str(tree_root),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=sub_env,
        )
        sig_holder: socket.socket | None = None
        sig_q1: socket.socket | None = None
        sig_q2: socket.socket | None = None
        try:
            ready_deadline = time.monotonic() + 10.0
            ping_ok = False
            while time.monotonic() < ready_deadline:
                if sigterm_proc.poll() is not None:
                    break
                if sigterm_sock.exists() and identity_record_path(sigterm_sock).exists():
                    try:
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                            probe.settimeout(1.0)
                            probe.connect(str(sigterm_sock))
                            probe.sendall(b'{"type":"ping"}\n')
                            probe_rep = _read_jsonl_frame(probe)
                            if probe_rep.get("status") == "ok":
                                ping_ok = True
                                break
                    except OSError:
                        pass
                time.sleep(0.025)
            assert ping_ok, f"sigterm worker failed to start: rc={sigterm_proc.poll()}"

            # Hold worker inside holder's recv() with an incomplete line so q1/q2 stay
            # strictly queued in the kernel listen backlog when SIGTERM arrives.
            sig_holder = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sig_holder.settimeout(5.0)
            sig_holder.connect(str(sigterm_sock))
            sig_holder.sendall(b'{"type":"evaluate"')
            time.sleep(0.08)

            sig_q1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sig_q1.settimeout(5.0)
            sig_q1.connect(str(sigterm_sock))
            sig_q1.sendall(b'{"type":"evaluate","event":{}}\n')

            sig_q2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sig_q2.settimeout(5.0)
            sig_q2.connect(str(sigterm_sock))
            sig_q2.sendall(b'{"type":"ping"}\n')

            sigterm_proc.terminate()
            sig_rh = _read_jsonl_frame(sig_holder)
            sig_r1 = _read_jsonl_frame(sig_q1)
            sig_r2 = _read_jsonl_frame(sig_q2)
            assert set(sig_rh.keys()) <= abi_stale_tree_keys, sig_rh
            assert sig_rh["status"] == "stale-tree", sig_rh
            assert sig_rh["type"] == "evaluate", sig_rh
            assert (
                sig_rh.get("reason")
                == "warm worker exiting (sigterm) before dispatch"
            ), sig_rh
            assert set(sig_r1.keys()) <= abi_stale_tree_keys, sig_r1
            assert set(sig_r2.keys()) <= abi_stale_tree_keys, sig_r2
            assert sig_r1["status"] == "stale-tree", sig_r1
            assert sig_r1["type"] == "evaluate", sig_r1
            assert str(sig_r1.get("reason", "")).startswith(
                "warm worker exiting (sigterm) before dispatch"
            ), sig_r1
            assert sig_r2["status"] == "stale-tree", sig_r2
            assert sig_r2["type"] == "ping", sig_r2
            assert str(sig_r2.get("reason", "")).startswith(
                "warm worker exiting (sigterm) before dispatch"
            ), sig_r2

            rc = sigterm_proc.wait(timeout=5.0)
            assert rc == 0, rc
            assert not os.path.lexists(str(sigterm_sock))
            assert not os.path.lexists(str(identity_record_path(sigterm_sock)))
        finally:
            for sock_item in (sig_holder, sig_q1, sig_q2):
                if sock_item is not None:
                    try:
                        sock_item.close()
                    except OSError:
                        pass
            if sigterm_proc.poll() is None:
                sigterm_proc.terminate()
                try:
                    sigterm_proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    sigterm_proc.kill()
                    sigterm_proc.wait(timeout=5.0)
            if sigterm_proc.stderr is not None:
                sigterm_proc.stderr.close()



def test_r56_r57_roundtrip_recovery_and_deep_json_recursion_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R56-C-B1 & R57-S1: WarmTransport._roundtrip recovery, deep JSON RecursionError guards, and unframed ECONNRESET."""
    import errno
    import json
    import socket
    import threading

    from pact_harness.runtime.warm import WarmTransport

    with tempfile.TemporaryDirectory(prefix="warm-r57-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
        abi_stale_tree_keys = _ABI_STALE_TREE_KEYS

        # 7d) WarmTransport._roundtrip() recovers ONLY buffered ABI status=="stale-tree" on
        #     BrokenPipeError/ConnectionResetError, NEVER retries unframed/non-stale-tree resets,
        #     evaluate() emits pre_dispatch=True, and run() distinguishes exiting vs stale-tree.
        for exc_cls, frame_bytes, expected_err in (
            (
                BrokenPipeError,
                b'{"type":"evaluate","status":"stale-tree","reason":"warm worker exiting (sigterm) before dispatch"}\n',
                "warm worker exiting before dispatch; start a new worker",
            ),
            (
                ConnectionResetError,
                b'{"type":"evaluate","status":"stale-tree","reason":"tree digest or pin changed"}\n',
                "warm worker outlived its plugin tree; start a new worker",
            ),
        ):
            class _BufferedExitClientSocket:
                def __init__(self, *_a: object, **_kw: object) -> None:
                    self._sent = False

                def __enter__(self) -> "_BufferedExitClientSocket":
                    return self

                def __exit__(self, *_a: object) -> None:
                    return None

                def settimeout(self, _t: float) -> None:
                    return None

                def connect(self, _addr: str) -> None:
                    return None

                def sendall(self, _data: bytes) -> None:
                    raise exc_cls("simulated early shutdown during sendall")

                def recv(self, _n: int) -> bytes:
                    if not self._sent:
                        self._sent = True
                        return frame_bytes
                    return b""

            with monkeypatch.context() as mp_rec:
                mp_rec.setattr(warm.socket, "socket", _BufferedExitClientSocket)
                tr = WarmTransport(short_root / "fake-buffered.sock")
                eval_rep = tr.evaluate({"kind": "tool.pre"})
                assert eval_rep["status"] == "error", eval_rep
                assert eval_rep.get("pre_dispatch") is True, eval_rep
                assert eval_rep.get("error") == expected_err, eval_rep

                run_rep = tr.run(tree_root / "hooks" / "x.py", b"{}", env={}, python=sys.executable)
                assert run_rep.exit is None
                assert run_rep.launch_error == expected_err, run_rep

        # Non-ABI status (e.g. legacy "worker-exiting") or deeply nested JSON (R57-S1)
        # MUST NOT be recovered as pre_dispatch on BrokenPipeError.
        # CPython 3.12+/3.14's C _json scanner uses the C stack rather than sys.getrecursionlimit(),
        # so use depth 120000 (240 KB << MAX_FRAME_BYTES) and assert non-vacuously that json.loads raises RecursionError.
        deep_nested_bytes = (("[" * 120000) + ("]" * 120000) + "\n").encode("utf-8")
        with pytest.raises(RecursionError):
            json.loads(deep_nested_bytes)
        for non_abi_frame in (
            b'{"type":"evaluate","status":"worker-exiting","reason":"warm worker exiting (sigterm) before dispatch"}\n',
            deep_nested_bytes,
        ):
            class _NonAbiClientSocket:
                def __init__(self, *_a: object, **_kw: object) -> None:
                    self._sent = False

                def __enter__(self) -> "_NonAbiClientSocket":
                    return self

                def __exit__(self, *_a: object) -> None:
                    return None

                def settimeout(self, _t: float) -> None:
                    return None

                def connect(self, _addr: str) -> None:
                    return None

                def sendall(self, _data: bytes) -> None:
                    raise BrokenPipeError("simulated non-ABI reset during sendall")

                def recv(self, _n: int) -> bytes:
                    if not self._sent:
                        self._sent = True
                        return non_abi_frame
                    return b""

            with monkeypatch.context() as mp_non_abi:
                mp_non_abi.setattr(warm.socket, "socket", _NonAbiClientSocket)
                tr_na = WarmTransport(short_root / "fake-non-abi.sock")
                with pytest.raises(BrokenPipeError):
                    tr_na._roundtrip({"type": "evaluate"}, timeout_s=1.0)
                na_eval = tr_na.evaluate({"kind": "tool.pre"})
                assert na_eval["status"] == "error", na_eval
                assert na_eval.get("pre_dispatch") is None, na_eval

        # R57-S1: normal recv() returning deeply nested JSON triggers RecursionError
        # caught cleanly by WarmTransport.evaluate() and WarmTransport.run().
        class _DeepNestedResponseSocket:
            def __init__(self, *_a: object, **_kw: object) -> None:
                self._sent = False

            def __enter__(self) -> "_DeepNestedResponseSocket":
                return self

            def __exit__(self, *_a: object) -> None:
                return None

            def settimeout(self, _t: float) -> None:
                return None

            def connect(self, _addr: str) -> None:
                return None

            def sendall(self, _data: bytes) -> None:
                return None

            def recv(self, _n: int) -> bytes:
                if not self._sent:
                    self._sent = True
                    return deep_nested_bytes
                return b""

        with monkeypatch.context() as mp_deep:
            mp_deep.setattr(warm.socket, "socket", _DeepNestedResponseSocket)
            tr_deep = WarmTransport(short_root / "fake-deep.sock")
            deep_eval = tr_deep.evaluate({"kind": "tool.pre"})
            assert deep_eval["status"] == "error", deep_eval
            assert deep_eval.get("pre_dispatch") is None, deep_eval
            assert "warm worker unreachable:" in str(deep_eval.get("error", "")), deep_eval
            deep_run = tr_deep.run(tree_root / "hooks" / "x.py", b"{}", env={}, python=sys.executable)
            assert deep_run.exit is None
            assert "warm worker unreachable:" in str(deep_run.launch_error or ""), deep_run

        # 7e) R57-S1: deeply nested JSON frame in _drain_backlog() MUST NOT raise
        #     RecursionError or starve subsequent queued clients.
        r57_sock = short_root / "r57-deep-drain.sock"
        r57_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        r57_c1: socket.socket | None = None
        r57_c2: socket.socket | None = None
        try:
            r57_srv.bind(str(r57_sock))
            r57_srv.listen(4)
            r57_c1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            r57_c1.settimeout(5.0)
            r57_c1.connect(str(r57_sock))
            r57_send_err: list[BaseException] = []

            def _send_deep_c1() -> None:
                try:
                    assert r57_c1 is not None
                    r57_c1.sendall(deep_nested_bytes)
                except BaseException as exc:
                    r57_send_err.append(exc)

            r57_sender = threading.Thread(target=_send_deep_c1, daemon=True)
            r57_sender.start()

            r57_c2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            r57_c2.settimeout(5.0)
            r57_c2.connect(str(r57_sock))
            r57_c2.sendall(b'{"type":"evaluate","event":{}}\n')

            r57_sock.unlink()
            drained_n = warm._drain_backlog(r57_srv, exit_reason="sigterm")
            r57_sender.join(timeout=5.0)
            assert not r57_sender.is_alive() and not r57_send_err, r57_send_err
            assert drained_n == 2, drained_n
            r57_rep1 = _read_jsonl_frame(r57_c1)
            r57_rep2 = _read_jsonl_frame(r57_c2)
            assert r57_rep1["status"] == "stale-tree", r57_rep1
            assert set(r57_rep1.keys()) <= abi_stale_tree_keys, r57_rep1
            assert r57_rep2["status"] == "stale-tree", r57_rep2
            assert r57_rep2["type"] == "evaluate", r57_rep2
            assert set(r57_rep2.keys()) <= abi_stale_tree_keys, r57_rep2
        finally:
            for item in (r57_c1, r57_c2):
                if item is not None:
                    try:
                        item.close()
                    except OSError:
                        pass
            r57_srv.close()
            r57_sock.unlink(missing_ok=True)

        # Unframed ConnectionResetError (no buffered pre-dispatch frame) MUST NOT set pre_dispatch.
        class _UnframedResetClientSocket:
            def __init__(self, *_a: object, **_kw: object) -> None:
                pass

            def __enter__(self) -> "_UnframedResetClientSocket":
                return self

            def __exit__(self, *_a: object) -> None:
                return None

            def settimeout(self, _t: float) -> None:
                return None

            def connect(self, _addr: str) -> None:
                return None

            def sendall(self, _data: bytes) -> None:
                raise ConnectionResetError(errno.ECONNRESET, "Connection reset by peer")

            def recv(self, _n: int) -> bytes:
                raise ConnectionResetError(errno.ECONNRESET, "Connection reset by peer")

        with monkeypatch.context() as mp_rst:
            mp_rst.setattr(warm.socket, "socket", _UnframedResetClientSocket)
            tr_rst = WarmTransport(short_root / "fake-reset.sock")
            with pytest.raises(ConnectionResetError):
                tr_rst._roundtrip({"type": "evaluate"}, timeout_s=1.0)
            rst_eval = tr_rst.evaluate({"kind": "tool.pre"})
            assert rst_eval["status"] == "error", rst_eval
            assert rst_eval.get("pre_dispatch") is None, rst_eval
            assert "warm worker unreachable:" in str(rst_eval.get("error", "")), rst_eval


def _wait_for_warm_socket(
    sock: Path,
    *,
    timeout_s: float = 5.0,
    clock: Any | None = None,
) -> None:
    """Poll until a warm worker's UNIX socket and identity record both exist."""
    import time

    from pact_harness.runtime.worker_identity import identity_record_path

    now = time.monotonic if clock is None else clock
    deadline = now() + timeout_s
    while now() < deadline:
        if sock.exists() and identity_record_path(sock).exists():
            return
        time.sleep(0.01)


def _warm_fd_count() -> int | None:
    """Return open FD count on Linux (/proc/self/fd), or None if procfs is unavailable."""
    proc_fd = Path("/proc/self/fd")
    return len(os.listdir(proc_fd)) if proc_fd.is_dir() else None


def _make_warm_script_fixture(
    short_root: Path, name: str = "r111-h1"
) -> tuple[Path, Path, Path]:
    """Create an isolated plugin dir containing ok.py and r112_sleeper.py test scripts."""
    plugin_dir = short_root / name / "plugin"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    ok_script = plugin_dir / "ok.py"
    ok_script.write_text("print('r111-ok')\n", encoding="utf-8")
    sleeper = plugin_dir / "r112_sleeper.py"
    sleeper.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    return plugin_dir, ok_script, sleeper


def test_r58_r59_r67_sigterm_pre_handle_ping_malformed_json_and_cyclic_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R58-C-S1, NIT-R59-01 (M18/M19), R67-Cold-S2, R67-S1, and R110-COD-S1/SEC-N1: pre-handle SIGTERM, ping echo, malformed JSON recovery, and cyclic plugin_root."""
    import gc
    import socket
    import threading

    from pact_harness.runtime.warm import WarmTransport

    with tempfile.TemporaryDirectory(prefix="warm-r67-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
        monkeypatch.setattr(warm, "warm_import", lambda _hooks_dir: 0)
        real_handle = warm._handle

        # 7f) R58-C-S1: live WarmTransport.evaluate() pre-_handle() SIGTERM receives
        #     ABI stale-tree + pre_dispatch=True (NOT bare EOF JSONDecodeError), while
        #     post-dispatch _handle() SIGTERM stays strictly fail-closed (pre_dispatch=None).
        pre_sig_sock = short_root / "r58-pre-sigterm" / "pact-harness" / "worker.sock"
        real_json_loads = warm.json.loads
        pre_tripped = {"n": 0}
        pre_handle_calls = {"n": 0}
        pre_exc: list[BaseException] = []

        def _sigterm_once_in_loads(raw_doc: object, *a: object, **kw: object) -> object:
            if (
                pre_tripped["n"] == 0
                and isinstance(raw_doc, (bytes, bytearray, str))
                and (
                    b"r58-pre-sigterm" in raw_doc
                    if isinstance(raw_doc, (bytes, bytearray))
                    else "r58-pre-sigterm" in raw_doc
                )
            ):
                pre_tripped["n"] += 1
                raise SystemExit(0)
            return real_json_loads(raw_doc, *a, **kw)  # type: ignore[arg-type]

        def _spy_pre_handle(*a: object, **kw: object) -> dict[str, object]:
            pre_handle_calls["n"] += 1
            return real_handle(*a, **kw)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_pre:
            mp_pre.setattr(warm.json, "loads", _sigterm_once_in_loads)
            mp_pre.setattr(warm, "_handle", _spy_pre_handle)

            def _run_pre_serve() -> None:
                try:
                    warm.serve(pre_sig_sock, tree_root, idle_timeout_s=5.0)
                except SystemExit:
                    pass
                except BaseException as exc:  # noqa: BLE001
                    pre_exc.append(exc)

            pre_thread = threading.Thread(target=_run_pre_serve, daemon=True)
            pre_thread.start()
            try:
                _wait_for_warm_socket(pre_sig_sock)
                assert pre_sig_sock.exists(), pre_exc
                pre_res = WarmTransport(pre_sig_sock).evaluate(
                    {"kind": "tool.pre", "marker": "r58-pre-sigterm"}
                )
            finally:
                pre_thread.join(timeout=5.0)
        assert not pre_exc, pre_exc
        assert pre_tripped["n"] == 1
        assert pre_handle_calls["n"] == 0
        assert pre_res["status"] == "error", pre_res
        assert pre_res.get("pre_dispatch") is True, pre_res
        assert (
            pre_res.get("error")
            == "warm worker exiting before dispatch; start a new worker"
        ), pre_res

        post_sig_sock = short_root / "r58-post-sigterm" / "pact-harness" / "worker.sock"
        post_handle_entered = {"n": 0}
        post_exc: list[BaseException] = []

        def _sigterm_inside_handle(*_a: object, **_kw: object) -> dict[str, object]:
            post_handle_entered["n"] += 1
            raise SystemExit(0)

        with monkeypatch.context() as mp_post:
            mp_post.setattr(warm, "_handle", _sigterm_inside_handle)

            def _run_post_serve() -> None:
                try:
                    warm.serve(post_sig_sock, tree_root, idle_timeout_s=5.0)
                except SystemExit:
                    pass
                except BaseException as exc:  # noqa: BLE001
                    post_exc.append(exc)

            post_thread = threading.Thread(target=_run_post_serve, daemon=True)
            post_thread.start()
            try:
                _wait_for_warm_socket(post_sig_sock)
                assert post_sig_sock.exists(), post_exc
                post_res = WarmTransport(post_sig_sock).evaluate({"kind": "tool.pre"})
            finally:
                post_thread.join(timeout=5.0)
        assert not post_exc, post_exc
        assert post_handle_entered["n"] == 1
        assert post_res["status"] == "error", post_res
        assert post_res.get("pre_dispatch") is None, post_res
        assert "warm worker unreachable:" in str(post_res.get("error", "")), post_res

        # 7g) NIT-R59-01 (M18): pre-dispatch SIGTERM on a "ping" frame echoes
        #     type == "ping" and status == "stale-tree" (warm.py:746-756).
        m18_sock = short_root / "r59-m18-ping" / "pact-harness" / "worker.sock"
        m18_tripped = {"n": 0}
        m18_handle_calls = {"n": 0}
        m18_exc: list[BaseException] = []

        def _sigterm_once_ping(raw_doc: object, *a: object, **kw: object) -> object:
            if (
                m18_tripped["n"] == 0
                and isinstance(raw_doc, (bytes, bytearray, str))
                and (
                    b"r59-m18-ping" in raw_doc
                    if isinstance(raw_doc, (bytes, bytearray))
                    else "r59-m18-ping" in raw_doc
                )
            ):
                m18_tripped["n"] += 1
                raise SystemExit(0)
            return real_json_loads(raw_doc, *a, **kw)  # type: ignore[arg-type]

        def _spy_m18_handle(*a: object, **kw: object) -> dict[str, object]:
            m18_handle_calls["n"] += 1
            return real_handle(*a, **kw)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_m18:
            mp_m18.setattr(warm.json, "loads", _sigterm_once_ping)
            mp_m18.setattr(warm, "_handle", _spy_m18_handle)

            def _run_m18_serve() -> None:
                try:
                    warm.serve(m18_sock, tree_root, idle_timeout_s=5.0)
                except SystemExit:
                    pass
                except BaseException as exc:  # noqa: BLE001
                    m18_exc.append(exc)

            m18_thread = threading.Thread(target=_run_m18_serve, daemon=True)
            m18_thread.start()
            m18_client = None
            try:
                _wait_for_warm_socket(m18_sock)
                assert m18_sock.exists(), m18_exc
                m18_client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                m18_client.settimeout(5.0)
                m18_client.connect(str(m18_sock))
                m18_client.sendall(b'{"type": "ping", "marker": "r59-m18-ping"}\n')
                m18_reply = _read_jsonl_frame(m18_client)
            finally:
                if m18_client is not None:
                    m18_client.close()
                m18_thread.join(timeout=5.0)
        assert not m18_exc, m18_exc
        assert m18_tripped["n"] == 1
        assert m18_handle_calls["n"] == 0
        assert m18_reply["type"] == "ping", m18_reply
        assert m18_reply["status"] == "stale-tree", m18_reply
        assert "warm worker exiting" in str(m18_reply.get("reason", "")), m18_reply

        # 7h) NIT-R59-01 (M19): malformed JSON frame sent to serve() returns a JSON
        #     reply containing launch_error (JSONDecodeError) AND keeps the worker alive
        #     for a subsequent valid "ping" (warm.py:1038-1046).
        m19_sock = short_root / "r59-m19-badjson" / "pact-harness" / "worker.sock"
        m19_exc: list[BaseException] = []

        def _run_m19_serve() -> None:
            try:
                warm.serve(m19_sock, tree_root, idle_timeout_s=0.4)
            except BaseException as exc:  # noqa: BLE001
                m19_exc.append(exc)

        m19_thread = threading.Thread(target=_run_m19_serve, daemon=True)
        m19_thread.start()
        m19_client = None
        try:
            _wait_for_warm_socket(m19_sock)
            assert m19_sock.exists(), m19_exc
            m19_client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            m19_client.settimeout(5.0)
            m19_client.connect(str(m19_sock))
            m19_client.sendall(b"{not-valid-json\n")
            m19_reply = _read_jsonl_frame(m19_client)
            m19_client.close()
            m19_client = None
            m19_pong = WarmTransport(m19_sock)._roundtrip({"type": "ping"}, timeout_s=5.0)
        finally:
            if m19_client is not None:
                m19_client.close()
            m19_thread.join(timeout=5.0)
        assert not m19_exc, m19_exc
        assert m19_reply["exit"] is None, m19_reply
        assert m19_reply["timed_out"] is False, m19_reply
        assert "JSONDecodeError" in str(m19_reply.get("launch_error", "")), m19_reply
        assert m19_pong["status"] == "ok", m19_pong

        # 7i) R67-Cold-S2: SystemExit(0) delivered right after server.accept() (on the very
        #     first time.monotonic() call computing read_deadline inside `with connection:`)
        #     STILL emits the pre-dispatch stale-tree JSON reply instead of closing with 0 bytes.
        s2_sock = short_root / "r67-s2-earlyterm" / "pact-harness" / "worker.sock"
        real_monotonic = warm.time.monotonic
        s2_worker_tid: list[int] = []
        s2_ready = threading.Event()
        s2_tripped = {"n": 0}
        s2_exc: list[BaseException] = []

        def _sigterm_right_after_accept() -> float:
            if (
                s2_tripped["n"] == 0
                and s2_ready.is_set()
                and s2_worker_tid
                and threading.get_ident() == s2_worker_tid[0]
            ):
                s2_tripped["n"] += 1
                raise SystemExit(0)
            return real_monotonic()

        with monkeypatch.context() as mp_s2:
            mp_s2.setattr(warm.time, "monotonic", _sigterm_right_after_accept)

            def _run_s2_serve() -> None:
                s2_worker_tid.append(threading.get_ident())
                try:
                    warm.serve(s2_sock, tree_root, idle_timeout_s=5.0)
                except SystemExit:
                    pass
                except BaseException as exc:  # noqa: BLE001
                    s2_exc.append(exc)

            s2_thread = threading.Thread(target=_run_s2_serve, daemon=True)
            s2_thread.start()
            s2_client = None
            try:
                _wait_for_warm_socket(s2_sock, clock=real_monotonic)
                assert s2_sock.exists(), s2_exc
                s2_ready.set()
                s2_client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s2_client.settimeout(5.0)
                s2_client.connect(str(s2_sock))
                try:
                    s2_client.sendall(b'{"type": "ping"}\n')
                except (BrokenPipeError, ConnectionResetError):
                    pass
                s2_reply = _read_jsonl_frame(s2_client)
            finally:
                if s2_client is not None:
                    s2_client.close()
                s2_thread.join(timeout=5.0)
        assert not s2_exc, s2_exc
        assert s2_tripped["n"] == 1
        assert s2_reply["status"] == "stale-tree", s2_reply
        assert "warm worker exiting (sigterm) before dispatch" in str(
            s2_reply.get("reason", "")
        ), s2_reply

        # 7j) R67-S1: _handle() with cyclic plugin_root returns stale-tree (triggering worker
        #     retirement) when started is provided, and ping with started=None never raises.
        r67_loop_dir = short_root / "r67-loop"
        r67_loop_dir.mkdir()
        r67_la = r67_loop_dir / "a"
        r67_lb = r67_loop_dir / "b"
        r67_la.symlink_to(r67_lb)
        r67_lb.symlink_to(r67_la)
        cyclic_root = r67_la / "plugin"
        with pytest.raises((OSError, RuntimeError)):
            cyclic_root.resolve(strict=True)
        stale_cyc = warm._handle(
            {"type": "ping"},
            cyclic_root,
            started={"digest": "0" * 64, "pin": {}, "plugin_root": str(tree_root)},
        )
        assert stale_cyc["status"] == "stale-tree", stale_cyc
        assert stale_cyc["current_digest"] == "unreadable", stale_cyc
        assert stale_cyc["current_pin"] == {}, stale_cyc
        ping_cyc = warm._handle({"type": "ping"}, cyclic_root, started=None)
        assert ping_cyc["type"] == "ping" and ping_cyc["status"] == "ok", ping_cyc
        assert ping_cyc["digest"] == "unreadable", ping_cyc
        assert ping_cyc["pin"] == {}, ping_cyc
        assert ping_cyc["plugin_root"] == str(cyclic_root), ping_cyc

        # R110-COD-S1 / R110-SEC-N1: warm._inside rejects cyclic symlinks, missing/../loop,
        # missing/../loop/.., and symlink-target bypasses identically across Py3.12 and Py3.14.
        (r67_loop_dir / "okdir").mkdir()
        r67_sym_bypass = r67_loop_dir / "sym_bypass"
        r67_sym_bypass.symlink_to("missing/../a/../okdir")
        for bad_script in (
            r67_la,
            r67_la / "hook.py",
            r67_loop_dir / "missing" / ".." / "a",
            r67_loop_dir / "missing" / ".." / "a" / "..",
            r67_sym_bypass,
        ):
            assert warm._inside(bad_script, r67_loop_dir) is False, bad_script
            refused = warm._handle({"script": str(bad_script)}, r67_loop_dir)
            assert refused["exit"] is None, (bad_script, refused)
            assert "script is outside the plugin root:" in str(
                refused.get("launch_error", "")
            ), (bad_script, refused)
        gc.collect()


def test_r111_r112_warm_script_confinement_canonical_resolution_and_error_formatting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R111-SEC-H1, R112-TEST-S2, and R112-TEST-N1: confine script execution to canonical regular files inside plugin_root and format errors consistently."""
    with tempfile.TemporaryDirectory(prefix="warm-r111-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)

        # R111-SEC-H1: warm._resolve_script_inside / _inside / _handle confine execution to
        # existing regular files strictly inside plugin_root and pass canonical resolved_script
        # (never raw client script) to run_forked(), defeating relative-script + deeper-cwd PoC.
        import base64 as _b64_r111

        h1_root = short_root / "r111-h1"
        h1_plugin = h1_root / "plugin"
        h1_sub = h1_plugin / "sub"
        h1_sub.mkdir(parents=True)
        h1_ok = h1_plugin / "ok.py"
        h1_ok.write_text("print('r111-ok')\n", encoding="utf-8")
        h1_decoy = h1_plugin / "payload.py"
        h1_decoy.write_text("print('decoy')\n", encoding="utf-8")

        h1_worker_cwd = h1_root / "w1" / "w2"
        h1_worker_cwd.mkdir(parents=True)
        h1_attacker = h1_root / "attacker"
        h1_attacker_cwd = h1_attacker / "d1" / "d2"
        h1_attacker_cwd.mkdir(parents=True)
        h1_pwned = h1_attacker / "pwned.txt"
        h1_evil_dir = h1_attacker / "plugin"
        h1_evil_dir.mkdir(parents=True)
        h1_evil_payload = h1_evil_dir / "payload.py"
        h1_evil_payload.write_text(
            f"from pathlib import Path; Path({str(h1_pwned)!r}).write_text('pwned', encoding='utf-8')\n",
            encoding="utf-8",
        )
        h1_rel_poc = "../../plugin/payload.py"
        assert (h1_worker_cwd / h1_rel_poc).resolve(strict=True) == h1_decoy.resolve(strict=True)
        assert (h1_attacker_cwd / h1_rel_poc).resolve(strict=True) == h1_evil_payload.resolve(
            strict=True
        )

        # Directory inside root containing __main__.py must be rejected (S_ISREG guard).
        h1_pkg_dir = h1_plugin / "pkg"
        h1_pkg_dir.mkdir()
        h1_dir_pwned = h1_attacker / "dir_pwned.txt"
        (h1_pkg_dir / "__main__.py").write_text(
            f"from pathlib import Path; Path({str(h1_dir_pwned)!r}).write_text('dir', encoding='utf-8')\n",
            encoding="utf-8",
        )
        # Symlink inside root escaping outside must be rejected.
        h1_escape_link = h1_plugin / "escape.py"
        h1_escape_link.symlink_to(h1_evil_payload)

        with monkeypatch.context() as mp_h1_cwd:
            mp_h1_cwd.chdir(h1_worker_cwd)
            assert warm._resolve_script_inside(h1_rel_poc, h1_plugin) is None
            assert warm._inside(Path(h1_rel_poc), h1_plugin) is False
            poc_reply = warm._handle(
                {"script": h1_rel_poc, "cwd": str(h1_attacker_cwd)},
                h1_plugin,
            )
            assert poc_reply["exit"] is None, poc_reply
            assert "script is outside the plugin root:" in str(
                poc_reply.get("launch_error", "")
            ), poc_reply
            assert not h1_pwned.exists(), "attacker payload outside plugin_root executed!"

            # Relative path inside root even when worker CWD == plugin_root is rejected.
            mp_h1_cwd.chdir(h1_plugin)
            assert warm._resolve_script_inside("ok.py", h1_plugin) is None
            assert warm._inside(Path("ok.py"), h1_plugin) is False
            rel_in_root_reply = warm._handle({"script": "ok.py"}, h1_plugin)
            assert rel_in_root_reply["exit"] is None, rel_in_root_reply
            assert "script is outside the plugin root:" in str(
                rel_in_root_reply.get("launch_error", "")
            ), rel_in_root_reply

        assert warm._resolve_script_inside(b"/abs/ok.py", h1_plugin) is None  # type: ignore[arg-type]
        assert warm._resolve_script_inside(None, h1_plugin) is None  # type: ignore[arg-type]
        for bad_raw in (
            "",
            ".",
            None,
            123,
            f"{h1_ok}\x00",
            str(h1_plugin),
            str(h1_pkg_dir),
            str(h1_plugin / "missing.py"),
            str(h1_escape_link),
        ):
            if isinstance(bad_raw, str):
                assert warm._resolve_script_inside(bad_raw, h1_plugin) is None, bad_raw
                assert warm._inside(Path(bad_raw), h1_plugin) is False, bad_raw
            refused_h1 = warm._handle({"script": bad_raw}, h1_plugin)
            assert refused_h1["exit"] is None, (bad_raw, refused_h1)
            assert "script is outside the plugin root:" in str(
                refused_h1.get("launch_error", "")
            ), (bad_raw, refused_h1)
        assert not h1_dir_pwned.exists()
        assert not h1_pwned.exists()

        # Positive control: canonical resolved_script reaches run_forked even for sub/../ok.py.
        h1_unnorm = h1_plugin / "sub" / ".." / "ok.py"
        h1_canon = h1_ok.resolve(strict=True)
        assert warm._resolve_script_inside(h1_unnorm, h1_plugin) == h1_canon
        assert warm._inside(h1_unnorm, h1_plugin) is True
        seen_forked_scripts: list[Path] = []
        real_run_forked = warm.run_forked

        def _spy_run_forked(script_arg: Path, *args: Any, **kwargs: Any) -> Any:
            seen_forked_scripts.append(script_arg)
            return real_run_forked(script_arg, *args, **kwargs)

        with monkeypatch.context() as mp_h1_spy:
            mp_h1_spy.setattr(warm, "run_forked", _spy_run_forked)
            ok_reply = warm._handle({"script": str(h1_unnorm)}, h1_plugin)
        assert ok_reply["exit"] == 0, ok_reply
        assert ok_reply.get("launch_error") is None, ok_reply
        assert _b64_r111.b64decode(ok_reply["stdout"]) == b"r111-ok\n", ok_reply
        assert seen_forked_scripts == [h1_canon], seen_forked_scripts

        # R112-TEST-S2: _resolve_script_inside uses strict=True so missing/.. collapse is refused.
        h1_missing_collapse = h1_plugin / "no_such_dir_r112" / ".." / "ok.py"
        assert warm._resolve_script_inside(h1_missing_collapse, h1_plugin) is None
        assert warm._inside(h1_missing_collapse, h1_plugin) is False

        # R112-TEST-N1: _handle uses repr() for non-str raw_script and raw str for str raw_script.
        non_str_path_obj = Path("/outside/not_str_obj.py")
        non_str_refused = warm._handle({"script": non_str_path_obj}, h1_plugin)
        assert (
            non_str_refused["launch_error"]
            == f"script is outside the plugin root: {non_str_path_obj!r}"
        )
        str_refused = warm._handle({"script": "/outside/not_in_root.py"}, h1_plugin)
        assert (
            str_refused["launch_error"]
            == "script is outside the plugin root: /outside/not_in_root.py"
        )


def test_r112_r114_warm_timeout_validation_wire_inputs_nan_constants_and_idle_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R112-SEC-M1, R113-COD-S1/R114-COD-N2, and R113-SEC-N2: pre-fork timeout_s validation, wire stdin/env validation, post-fork cleanup, non-finite JSON rejection, and idle_timeout_s cap."""
    import gc
    import socket
    import threading

    from pact_harness.runtime.warm import WarmTransport

    with tempfile.TemporaryDirectory(prefix="warm-r112-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        tree_root = _make_minimal_warm_tree(short_root)
        monkeypatch.setattr(warm, "warm_import", lambda _hooks_dir: 0)
        h1_plugin, h1_ok, _h1_sleeper = _make_warm_script_fixture(short_root, "r112")

        # R112-SEC-M1: run_forked() validates timeout_s pre-pipe/pre-fork (0 pipes, 0 forks, 0 FD leak),
        # _handle() rejects invalid wire stdin/env/timeout_s, serve() rejects NaN/Infinity/-Infinity
        # via parse_constant, and post-fork errors close all parent FDs and SIGKILL+reap child PID.
        import select as _select_r112

        fds_before_bad_timeout = _warm_fd_count()
        pipe_calls_r112: list[int] = []
        fork_calls_r112: list[int] = []
        real_pipe_r112 = os.pipe
        real_fork_r112 = os.fork

        def _spy_pipe_r112() -> tuple[int, int]:
            pipe_calls_r112.append(1)
            return real_pipe_r112()

        def _spy_fork_r112() -> int:
            fork_calls_r112.append(1)
            return real_fork_r112()

        with monkeypatch.context() as mp_r112_pre:
            mp_r112_pre.setattr(os, "pipe", _spy_pipe_r112)
            mp_r112_pre.setattr(os, "fork", _spy_fork_r112)
            for bad_timeout in (
                "bad",
                True,
                False,
                0,
                -1,
                -0.01,
                float("nan"),
                float("inf"),
                float("-inf"),
                10**400,
                warm.MAX_HOOK_TIMEOUT_S + 1.0,
            ):
                r_bad_t = warm.run_forked(h1_ok, b"", env={}, timeout_s=bad_timeout)  # type: ignore[arg-type]
                assert r_bad_t["exit"] is None, (bad_timeout, r_bad_t)
                assert r_bad_t["timed_out"] is False, (bad_timeout, r_bad_t)
                assert "invalid timeout_s:" in str(r_bad_t.get("launch_error", "")), (
                    bad_timeout,
                    r_bad_t,
                )
                h_bad_t = warm._handle(
                    {"script": str(h1_ok), "timeout_s": bad_timeout}, h1_plugin
                )
                assert h_bad_t["exit"] is None and "invalid timeout_s:" in str(
                    h_bad_t.get("launch_error", "")
                ), (bad_timeout, h_bad_t)
                wt_bad_t = WarmTransport(short_root / "never-opened.sock").run(
                    h1_ok, b"", env={}, python=sys.executable, timeout_s=bad_timeout  # type: ignore[arg-type]
                )
                assert wt_bad_t.exit is None and "invalid timeout_s:" in str(
                    wt_bad_t.launch_error or ""
                ), (bad_timeout, wt_bad_t)
        assert pipe_calls_r112 == [] and fork_calls_r112 == []
        if fds_before_bad_timeout is not None:
            assert _warm_fd_count() == fds_before_bad_timeout

        # Invalid wire stdin / env types in _handle return clean launch_error without crashing.
        for bad_req, expected_err in (
            ({"script": str(h1_ok), "stdin": 123}, "invalid stdin:"),
            ({"script": str(h1_ok), "stdin": "!!!not-base64!!!"}, "invalid stdin base64:"),
            ({"script": str(h1_ok), "env": ["not", "a", "mapping"]}, "invalid env:"),
        ):
            h_bad_wire = warm._handle(bad_req, h1_plugin)
            assert h_bad_wire["exit"] is None
            assert expected_err in str(h_bad_wire.get("launch_error", "")), (bad_req, h_bad_wire)

        # Post-fork exception in run_forked() closes all parent pipe FDs and SIGKILLs+reaps child.
        h1_sleeper = h1_plugin / "r112_sleeper.py"
        h1_sleeper.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        spawned_pids_r112: list[int] = []

        def _capture_fork_r112() -> int:
            child_pid = real_fork_r112()
            if child_pid > 0:
                spawned_pids_r112.append(child_pid)
            return child_pid

        def _boom_select_r112(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("r112-boom-select")

        fds_before_post_fork = _warm_fd_count()
        with monkeypatch.context() as mp_r112_post:
            mp_r112_post.setattr(os, "fork", _capture_fork_r112)
            mp_r112_post.setattr(_select_r112, "select", _boom_select_r112)
            with pytest.raises(RuntimeError, match="r112-boom-select"):
                warm.run_forked(h1_sleeper, b"hello", env={}, timeout_s=5.0)
        assert len(spawned_pids_r112) == 1
        with pytest.raises(ChildProcessError):
            os.waitpid(spawned_pids_r112[0], os.WNOHANG)
        if fds_before_post_fork is not None:
            assert _warm_fd_count() == fds_before_post_fork

        # warm.serve() rejects non-finite JSON constants (NaN/Infinity/-Infinity) and keeps serving.
        r112_sock = short_root / "r112-nan.sock"
        r112_srv_err: list[BaseException] = []

        def _run_r112_srv() -> None:
            try:
                warm.serve(r112_sock, tree_root, idle_timeout_s=2.0)
            except BaseException as exc:  # noqa: BLE001
                r112_srv_err.append(exc)

        r112_srv_thread = threading.Thread(target=_run_r112_srv, daemon=True)
        r112_srv_thread.start()
        try:
            _wait_for_warm_socket(r112_sock)
            assert r112_sock.exists(), r112_srv_err
            for bad_const_raw in (
                b'{"type":"ping","timeout_s":NaN}\n',
                b'{"type":"ping","timeout_s":Infinity}\n',
                b'{"type":"ping","timeout_s":-Infinity}\n',
            ):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli_s:
                    cli_s.settimeout(2.0)
                    cli_s.connect(str(r112_sock))
                    cli_s.sendall(bad_const_raw)
                    parsed_reply = _read_jsonl_frame(cli_s)
                assert "non-finite JSON constant" in str(
                    parsed_reply.get("launch_error", "")
                ), (bad_const_raw, parsed_reply)
            # Worker stays alive and answers subsequent valid ping cleanly.
            ok_ping = WarmTransport(r112_sock)._roundtrip({"type": "ping"}, timeout_s=2.0)
            assert ok_ping.get("status") == "ok", ok_ping
        finally:
            r112_srv_thread.join(timeout=5.0)
        assert not r112_srv_err, r112_srv_err

        # Proactive ValueError (>4300-digit integer JSON) handling in WarmTransport.evaluate & .run.
        huge_int_val_err = ValueError("Exceeds the limit (4300 digits) for integer string conversion")
        tr_r112 = WarmTransport(short_root / "r112-valerr.sock")
        with monkeypatch.context() as mp_r112_val:
            mp_r112_val.setattr(
                WarmTransport,
                "_roundtrip",
                lambda self, payload, timeout_s: (_ for _ in ()).throw(huge_int_val_err),
            )
            ev_val_err = tr_r112.evaluate({"kind": "tool.pre"})
            assert ev_val_err["status"] == "error"
            assert "warm worker unreachable:" in ev_val_err["error"]
            run_val_err = tr_r112.run(h1_ok, b"", env={}, python=sys.executable)
            assert run_val_err.exit is None
            assert "warm worker unreachable:" in (run_val_err.launch_error or "")

        # R113-COD-S1 + R114-COD-N2: warm.serve() enforces MAX_IDLE_TIMEOUT_S pre-bind (0 socket/FD leak
        # on huge floats) and consistently reports <= 86400s across bool/type/overflow/range errors.
        assert warm.MAX_IDLE_TIMEOUT_S == 86400.0
        fds_before_idle = _warm_fd_count()
        for bad_idle in (
            True,
            "5",
            10**400,
            0,
            -1.0,
            float("nan"),
            float("inf"),
            warm.MAX_IDLE_TIMEOUT_S + 1.0,
            1e300,
        ):
            bad_idle_sock = short_root / "r113-bad-idle.sock"
            with pytest.raises(ValueError, match=r"idle_timeout_s.*<= 86400s"):
                warm.serve(bad_idle_sock, tree_root, idle_timeout_s=bad_idle)  # type: ignore[arg-type]
            assert not bad_idle_sock.exists()
        if fds_before_idle is not None:
            assert _warm_fd_count() == fds_before_idle

        # R113-SEC-N2: _handle() rejects non-str env keys or values without coercing or leaking values.
        for bad_env_map in ({"K": 123}, {"SECRET_TOK": None}, {1: "val"}, {"A": ["x"]}):
            h_bad_env = warm._handle({"script": str(h1_ok), "env": bad_env_map}, h1_plugin)
            assert h_bad_env["exit"] is None
            assert "invalid env: keys and values must be strings" in str(
                h_bad_env.get("launch_error", "")
            ), (bad_env_map, h_bad_env)
            assert "SECRET_TOK" not in str(h_bad_env.get("launch_error", ""))
        gc.collect()


def test_r113_r114_run_forked_nonblocking_stdin_mux_and_sigterm_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R113-SEC-L2, R114-TEST-S1, R113-COD-N1, and R113-SEC-L3: non-blocking stdin/stdout multiplexing and child/FD/tempfile cleanup on SystemExit."""
    import time

    with tempfile.TemporaryDirectory(prefix="warm-r113-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        h1_plugin, _h1_ok, h1_sleeper = _make_warm_script_fixture(short_root, "r113")
        real_fork_r112 = os.fork

        # R113-SEC-L2: run_forked() multiplexes non-blocking stdin writes with stdout/stderr reads
        # inside the deadline-bounded select() loop (>64 KiB pipe buffer never deadlocks).
        big_stdin_payload = b"X" * (256 * 1024)
        fds_before_mux = _warm_fd_count()
        t0_stall = time.monotonic()
        res_stall_big = warm.run_forked(h1_sleeper, big_stdin_payload, env={}, timeout_s=0.3)
        elapsed_stall = time.monotonic() - t0_stall
        assert res_stall_big["timed_out"] is True
        assert res_stall_big["exit"] is None
        assert elapsed_stall < 2.0, elapsed_stall
        if fds_before_mux is not None:
            assert _warm_fd_count() == fds_before_mux

        h1_stdout_first = h1_plugin / "r113_stdout_first.py"
        h1_stdout_first.write_text(
            "import sys\n"
            "sys.stdout.buffer.write(b'O' * (128 * 1024))\n"
            "sys.stdout.buffer.flush()\n"
            "data = sys.stdin.buffer.read()\n"
            "sys.stdout.buffer.write(f'LEN={len(data)}\\n'.encode('ascii'))\n"
            "sys.stdout.buffer.flush()\n",
            encoding="utf-8",
        )
        res_stdout_first = warm.run_forked(
            h1_stdout_first, big_stdin_payload, env={}, timeout_s=5.0
        )
        assert res_stdout_first["exit"] == 0 and res_stdout_first["timed_out"] is False, (
            res_stdout_first
        )
        assert res_stdout_first["stdout"].startswith(b"O" * (128 * 1024))
        assert res_stdout_first["stdout"].endswith(f"LEN={len(big_stdin_payload)}\n".encode("ascii"))
        if fds_before_mux is not None:
            assert _warm_fd_count() == fds_before_mux

        # R114-TEST-S1: kill surviving mutant C31-M12-warm-nonblock-stdin (deleting os.set_blocking(in_w, False)).
        # Child drains 4096 bytes (freeing >= PIPE_BUF so select() marks in_w writable) then sleeps 30s;
        # without O_NONBLOCK, the next 64 KiB os.write() blocks in the kernel past timeout_s=0.3.
        h1_partial_sleep = h1_plugin / "r114_partial_sleep.py"
        h1_partial_sleep.write_text(
            "import sys, time\n"
            "sys.stdin.buffer.read(4096)\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        t0_partial = time.monotonic()
        res_partial_big = warm.run_forked(
            h1_partial_sleep, big_stdin_payload, env={}, timeout_s=0.3
        )
        elapsed_partial = time.monotonic() - t0_partial
        assert res_partial_big["timed_out"] is True, res_partial_big
        assert res_partial_big["exit"] is None, res_partial_big
        assert elapsed_partial < 2.0, elapsed_partial
        if fds_before_mux is not None:
            assert _warm_fd_count() == fds_before_mux

        # R113-COD-N1: run_forked() closes all remaining child+parent FDs and kills+reaps child
        # even if SystemExit (SIGTERM) lands during the initial child_fds close loop.
        spawned_child_close_pids: list[int] = []
        close_calls_r113 = 0
        real_close_r113 = os.close

        def _capture_fork_r113_close() -> int:
            cpid = real_fork_r112()
            if cpid > 0:
                spawned_child_close_pids.append(cpid)
            return cpid

        def _sigterm_on_first_close(fd: int) -> None:
            nonlocal close_calls_r113
            close_calls_r113 += 1
            if close_calls_r113 == 1:
                raise SystemExit(0)
            real_close_r113(fd)

        fds_before_child_close = _warm_fd_count()
        with monkeypatch.context() as mp_r113_close:
            mp_r113_close.setattr(os, "fork", _capture_fork_r113_close)
            mp_r113_close.setattr(os, "close", _sigterm_on_first_close)
            with pytest.raises(SystemExit):
                warm.run_forked(h1_sleeper, b"", env={}, timeout_s=5.0)
        assert len(spawned_child_close_pids) == 1
        with pytest.raises(ChildProcessError):
            os.waitpid(spawned_child_close_pids[0], os.WNOHANG)
        if fds_before_child_close is not None:
            assert _warm_fd_count() == fds_before_child_close

        # R113-SEC-L3: _fork_call() kills+reaps child and unlinks temp file on SystemExit mid-poll.
        fc_spawned_pids: list[int] = []
        fc_created_paths: list[str] = []
        real_mkstemp_r113 = tempfile.mkstemp

        def _capture_mkstemp_r113(*args: Any, **kwargs: Any) -> tuple[int, str]:
            fd_tmp, p_tmp = real_mkstemp_r113(*args, **kwargs)
            fc_created_paths.append(p_tmp)
            return fd_tmp, p_tmp

        def _capture_fork_fc_r113() -> int:
            cpid = real_fork_r112()
            if cpid > 0:
                fc_spawned_pids.append(cpid)
            return cpid

        def _sigterm_sleep_r113(_secs: float) -> None:
            raise SystemExit(0)

        with monkeypatch.context() as mp_r113_fc:
            mp_r113_fc.setattr(warm.tempfile, "mkstemp", _capture_mkstemp_r113)
            mp_r113_fc.setattr(os, "fork", _capture_fork_fc_r113)
            mp_r113_fc.setattr(warm.time, "sleep", _sigterm_sleep_r113)
            with pytest.raises(SystemExit):
                warm._fork_call(lambda: time.sleep(30), timeout_s=5.0)
        assert len(fc_spawned_pids) == 1 and len(fc_created_paths) == 1
        with pytest.raises(ChildProcessError):
            os.waitpid(fc_spawned_pids[0], os.WNOHANG)
        assert not Path(fc_created_paths[0]).exists()


def test_r114_r115_warm_transport_frame_cap_trickle_deadline_and_broken_pipe_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R114-SEC-L3 and R115-SEC-L2/COD-N2: WarmTransport._roundtrip enforces MAX_FRAME_BYTES and cumulative deadlines on normal and BrokenPipe stale-tree recovery reads."""
    import gc
    import socket
    import threading
    import time

    from pact_harness.runtime.warm import WarmTransport

    with tempfile.TemporaryDirectory(prefix="warm-r114-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)

        # R114-SEC-L3: WarmTransport._roundtrip() caps cumulative response bytes at MAX_FRAME_BYTES
        # and refreshes per-recv timeout against the cumulative deadline across trickled chunks.
        r114_oversize_sock = short_root / "r114-oversize.sock"
        r114_oversize_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        r114_oversize_srv.bind(str(r114_oversize_sock))
        r114_oversize_srv.listen(4)

        def _serve_oversized_r114() -> None:
            try:
                r114_oversize_srv.settimeout(2.0)
                conn, _ = r114_oversize_srv.accept()
                with conn:
                    conn.settimeout(2.0)
                    _ = conn.recv(4096)
                    try:
                        conn.sendall(b'{"pad":"' + (b"Z" * 8192) + b'"}\n')
                    except OSError:
                        pass
            except OSError:
                pass

        t_oversize = threading.Thread(target=_serve_oversized_r114, daemon=True)
        t_oversize.start()
        try:
            with monkeypatch.context() as mp_r114_cap:
                mp_r114_cap.setattr(warm, "MAX_FRAME_BYTES", 4096)
                with pytest.raises(
                    warm.WarmTransportError, match="response exceeds the warm transport frame cap"
                ):
                    WarmTransport(r114_oversize_sock)._roundtrip({"type": "ping"}, timeout_s=1.0)
        finally:
            t_oversize.join(timeout=3.0)
            r114_oversize_srv.close()

        r114_trickle_sock = short_root / "r114-trickle.sock"
        r114_trickle_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        r114_trickle_srv.bind(str(r114_trickle_sock))
        r114_trickle_srv.listen(4)
        r114_trickle_stop = threading.Event()

        def _serve_trickle_r114() -> None:
            try:
                r114_trickle_srv.settimeout(2.0)
                conn, _ = r114_trickle_srv.accept()
                with conn:
                    conn.settimeout(2.0)
                    _ = conn.recv(4096)
                    for _ in range(100):
                        if r114_trickle_stop.is_set():
                            break
                        try:
                            conn.sendall(b" ")
                        except OSError:
                            break
                        time.sleep(0.04)
            except OSError:
                pass

        t_trickle = threading.Thread(target=_serve_trickle_r114, daemon=True)
        t_trickle.start()
        try:
            with monkeypatch.context() as mp_r114_grace:
                mp_r114_grace.setattr(warm, "RESPONSE_GRACE_S", 0.2)
                t0_trickle = time.monotonic()
                with pytest.raises(warm.WarmTransportError, match="response timed out"):
                    WarmTransport(r114_trickle_sock)._roundtrip({"type": "ping"}, timeout_s=0.1)
                elapsed_trickle = time.monotonic() - t0_trickle
                assert elapsed_trickle < 2.0, elapsed_trickle
        finally:
            r114_trickle_stop.set()
            t_trickle.join(timeout=3.0)
            r114_trickle_srv.close()

        # R115-SEC-L2 / R115-COD-N2: WarmTransport._roundtrip() BrokenPipeError/ConnectionResetError
        # stale-tree recovery sub-loop enforces cumulative recovery_deadline (<= 0.25s) and strict
        # MAX_FRAME_BYTES cap without parsing oversized/truncated frames.
        import errno as _errno_r115

        r115_real_socket_cls = socket.socket

        def _make_broken_pipe_socket_cls() -> type:
            class _BrokenPipeRecvSocket(r115_real_socket_cls):
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    super().__init__(*args, **kwargs)
                    self._is_accepted = (
                        kwargs.get("fileno") is not None or len(args) >= 4
                    )

                def sendall(self, data: Any, flags: int = 0) -> None:
                    if not self._is_accepted:
                        raise BrokenPipeError(
                            _errno_r115.EPIPE, "simulated EPIPE before recovery recv"
                        )
                    super().sendall(data, flags)

            return _BrokenPipeRecvSocket

        r115_rec_trickle_sock = short_root / "r115-rec-trickle.sock"
        r115_rec_trickle_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        r115_rec_trickle_srv.bind(str(r115_rec_trickle_sock))
        r115_rec_trickle_srv.listen(4)
        r115_rec_trickle_stop = threading.Event()

        def _serve_rec_trickle_r115() -> None:
            try:
                r115_rec_trickle_srv.settimeout(2.0)
                for _ in range(2):
                    if r115_rec_trickle_stop.is_set():
                        break
                    conn, _ = r115_rec_trickle_srv.accept()
                    with conn:
                        conn.settimeout(2.0)
                        for _ in range(80):
                            if r115_rec_trickle_stop.is_set():
                                break
                            try:
                                conn.sendall(b" ")
                            except OSError:
                                break
                            time.sleep(0.04)
            except OSError:
                pass

        t_rec_trickle = threading.Thread(target=_serve_rec_trickle_r115, daemon=True)
        t_rec_trickle.start()
        try:
            with monkeypatch.context() as mp_r115_rec_trickle:
                mp_r115_rec_trickle.setattr(
                    warm.socket, "socket", _make_broken_pipe_socket_cls()
                )
                t0_rec = time.monotonic()
                with pytest.raises(BrokenPipeError):
                    WarmTransport(r115_rec_trickle_sock)._roundtrip(
                        {"type": "evaluate"}, timeout_s=2.0
                    )
                elapsed_rec = time.monotonic() - t0_rec
                assert elapsed_rec < 1.2, elapsed_rec
                rec_eval = WarmTransport(r115_rec_trickle_sock).evaluate(
                    {"kind": "tool.pre"}, timeout_s=2.0
                )
                assert rec_eval["status"] == "error", rec_eval
                assert rec_eval.get("pre_dispatch") is None, rec_eval
        finally:
            r115_rec_trickle_stop.set()
            t_rec_trickle.join(timeout=3.0)
            r115_rec_trickle_srv.close()

        r115_rec_over_sock = short_root / "r115-rec-over.sock"
        r115_rec_over_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        r115_rec_over_srv.bind(str(r115_rec_over_sock))
        r115_rec_over_srv.listen(4)

        def _serve_rec_over_r115() -> None:
            try:
                r115_rec_over_srv.settimeout(2.0)
                for _ in range(2):
                    conn, _ = r115_rec_over_srv.accept()
                    with conn:
                        conn.settimeout(2.0)
                        try:
                            conn.sendall(
                                b'{"type":"evaluate","status":"stale-tree","pad":"'
                                + (b"Z" * 8192)
                                + b'"}\n'
                            )
                        except OSError:
                            pass
            except OSError:
                pass

        t_rec_over = threading.Thread(target=_serve_rec_over_r115, daemon=True)
        t_rec_over.start()
        try:
            with monkeypatch.context() as mp_r115_rec_over:
                mp_r115_rec_over.setattr(warm, "MAX_FRAME_BYTES", 4096)
                mp_r115_rec_over.setattr(
                    warm.socket, "socket", _make_broken_pipe_socket_cls()
                )
                with pytest.raises(BrokenPipeError):
                    WarmTransport(r115_rec_over_sock)._roundtrip(
                        {"type": "evaluate"}, timeout_s=1.0
                    )
                rec_over_eval = WarmTransport(r115_rec_over_sock).evaluate(
                    {"kind": "tool.pre"}, timeout_s=1.0
                )
                assert rec_over_eval["status"] == "error", rec_over_eval
                assert rec_over_eval.get("pre_dispatch") is None, rec_over_eval
        finally:
            t_rec_over.join(timeout=3.0)
            r115_rec_over_srv.close()
        gc.collect()


def test_r114_r115_run_forked_closed_stdio_fd_relocation_in_fresh_subprocess() -> None:
    """R114-SEC-N1 and R115-TEST-S1: run_forked() relocates child pipe FDs in {0, 1, 2} cleanly when stdio FDs are closed pre-fork."""
    import gc

    with tempfile.TemporaryDirectory(prefix="warm-r114-fd-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        h1_plugin = short_root / "r114-stdio" / "plugin"
        h1_plugin.mkdir(parents=True)

        # R114-SEC-N1 + R115-TEST-S1: run_forked() relocates child pipe FDs in {0, 1, 2} above 2
        # before dup2/close so stdin/stdout/stderr and launch_w work cleanly even when FDs 0/1/2
        # are closed pre-fork. Executed in a fresh single-threaded subprocess so Python 3.12
        # never emits multi-threaded os.fork() DeprecationWarning under -W error.
        import json as _json_r114
        import subprocess as _subprocess_r115

        h1_stdio_echo = h1_plugin / "r114_stdio_echo.py"
        h1_stdio_echo.write_text(
            "import sys\n"
            "data = sys.stdin.buffer.read()\n"
            "sys.stdout.buffer.write(b'OUT:' + data)\n"
            "sys.stdout.buffer.flush()\n"
            "sys.stderr.buffer.write(f'ERR:{len(data)}'.encode('ascii'))\n"
            "sys.stderr.buffer.flush()\n",
            encoding="utf-8",
        )
        r114_stdio_result_path = short_root / "r114-closed-stdio.json"
        r115_closed_stdio_code = (
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "from pact_harness.runtime import warm\n"
            "echo_path = Path(sys.argv[1])\n"
            "result_path = Path(sys.argv[2])\n"
            "missing_cwd = sys.argv[3]\n"
            "sys.stdout.flush()\n"
            "sys.stderr.flush()\n"
            "exit_rc = 1\n"
            "try:\n"
            "    for low_fd in (0, 1, 2):\n"
            "        try:\n"
            "            os.close(low_fd)\n"
            "        except OSError:\n"
            "            pass\n"
            "    res_natural = warm.run_forked(echo_path, b'closed-012', env={}, timeout_s=5.0)\n"
            "    real_pipe_fn = os.pipe\n"
            "    def _run_with_pipe_order(order, payload_arg, cwd_arg=None):\n"
            "        pairs = [real_pipe_fn() for _ in range(4)]\n"
            "        ordered = [pairs[idx] for idx in order]\n"
            "        it = iter(ordered)\n"
            "        os.pipe = lambda: next(it)\n"
            "        try:\n"
            "            out_res = warm.run_forked(echo_path, payload_arg, env={}, cwd=cwd_arg, timeout_s=5.0)\n"
            "        finally:\n"
            "            os.pipe = real_pipe_fn\n"
            "        return ordered, out_res\n"
            "    ord_out_w, res_out_w = _run_with_pipe_order((3, 0, 1, 2), b'out-w-fd1')\n"
            "    devnull_fd = os.open(os.devnull, os.O_RDONLY)\n"
            "    try:\n"
            "        ord_err_w, res_err_w = _run_with_pipe_order((3, 1, 0, 2), b'err-w-fd2')\n"
            "        ord_launch_w, res_launch_w = _run_with_pipe_order((3, 2, 1, 0), b'launch-w-fd2', cwd_arg=missing_cwd)\n"
            "    finally:\n"
            "        os.close(devnull_fd)\n"
            "    summary = {\n"
            "        'natural': {\n"
            "            'exit': res_natural['exit'],\n"
            "            'stdout': res_natural['stdout'].decode('ascii'),\n"
            "            'stderr': res_natural['stderr'].decode('ascii'),\n"
            "            'launch_error': res_natural['launch_error'],\n"
            "        },\n"
            "        'out_w_fd': ord_out_w[1][1],\n"
            "        'out_w': {\n"
            "            'exit': res_out_w['exit'],\n"
            "            'stdout': res_out_w['stdout'].decode('ascii'),\n"
            "            'stderr': res_out_w['stderr'].decode('ascii'),\n"
            "            'launch_error': res_out_w['launch_error'],\n"
            "        },\n"
            "        'err_w_fd': ord_err_w[2][1],\n"
            "        'err_w': {\n"
            "            'exit': res_err_w['exit'],\n"
            "            'stdout': res_err_w['stdout'].decode('ascii'),\n"
            "            'stderr': res_err_w['stderr'].decode('ascii'),\n"
            "            'launch_error': res_err_w['launch_error'],\n"
            "        },\n"
            "        'launch_w_fd': ord_launch_w[3][1],\n"
            "        'launch_w': {\n"
            "            'exit': res_launch_w['exit'],\n"
            "            'launch_error': res_launch_w['launch_error'],\n"
            "        },\n"
            "    }\n"
            "    result_path.write_text(json.dumps(summary), encoding='utf-8')\n"
            "    exit_rc = 0\n"
            "except BaseException as exc:\n"
            "    try:\n"
            "        result_path.write_text(json.dumps({'helper_error': f'{type(exc).__name__}: {exc}'}), encoding='utf-8')\n"
            "    except OSError:\n"
            "        pass\n"
            "finally:\n"
            "    os._exit(exit_rc)\n"
        )
        r115_sub_env = dict(os.environ)
        r115_active_src = str(Path(warm.__file__).resolve().parents[2])
        r115_sub_env["PYTHONPATH"] = r115_active_src + (
            os.pathsep + r115_sub_env["PYTHONPATH"] if r115_sub_env.get("PYTHONPATH") else ""
        )
        r115_sub_proc = _subprocess_r115.run(
            [
                sys.executable,
                "-W",
                "error",
                "-c",
                r115_closed_stdio_code,
                str(h1_stdio_echo),
                str(r114_stdio_result_path),
                str(short_root / "no-such-r114-cwd"),
            ],
            env=r115_sub_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert r114_stdio_result_path.is_file(), (r115_sub_proc.returncode, r115_sub_proc.stderr)
        stdio_summary = _json_r114.loads(r114_stdio_result_path.read_text(encoding="utf-8"))
        assert r115_sub_proc.returncode == 0, (r115_sub_proc.stderr, stdio_summary)
        assert r115_sub_proc.stderr == "", r115_sub_proc.stderr
        assert stdio_summary["natural"] == {
            "exit": 0,
            "stdout": "OUT:closed-012",
            "stderr": "ERR:10",
            "launch_error": None,
        }
        assert stdio_summary["out_w_fd"] == 1
        assert stdio_summary["out_w"] == {
            "exit": 0,
            "stdout": "OUT:out-w-fd1",
            "stderr": "ERR:9",
            "launch_error": None,
        }
        assert stdio_summary["err_w_fd"] == 2
        assert stdio_summary["err_w"] == {
            "exit": 0,
            "stdout": "OUT:err-w-fd2",
            "stderr": "ERR:9",
            "launch_error": None,
        }
        assert stdio_summary["launch_w_fd"] == 2
        assert stdio_summary["launch_w"]["exit"] is None
        assert stdio_summary["launch_w"]["launch_error"] is not None
        gc.collect()


def test_cross_python_nul_launch_validation_parity(tmp_path: Path) -> None:
    """launch_hook() and run_forked() produce identical deterministic launch_error strings without echoing secrets."""
    from pact_harness.runtime.launch import validate_launch_inputs

    ok_script = tmp_path / "ok_hook.py"
    ok_script.write_text("print('ok')\n", encoding="utf-8")

    # 1) Embedded NUL in cwd produces identical launch_error across cold and forked transports.
    nul_cwd = "/ws/bad\x00cwd"
    cold_cwd = launch_hook(ok_script, b"", env={}, python=sys.executable, cwd=nul_cwd)
    fork_cwd = warm.run_forked(ok_script, b"", env={}, cwd=nul_cwd)
    assert cold_cwd.exit is None and fork_cwd["exit"] is None
    assert cold_cwd.timed_out is False and fork_cwd["timed_out"] is False
    assert cold_cwd.stdout == b"" and cold_cwd.stderr == b""
    assert fork_cwd["stdout"] == b"" and fork_cwd["stderr"] == b""
    assert cold_cwd.launch_error == "embedded null byte in cwd"
    assert fork_cwd["launch_error"] == "embedded null byte in cwd"

    # 2) Embedded NUL in script produces identical launch_error across both transports.
    nul_script = Path(str(tmp_path / "bad\x00hook.py"))
    cold_script = launch_hook(nul_script, b"", env={}, python=sys.executable)
    fork_script = warm.run_forked(nul_script, b"", env={})
    assert cold_script.launch_error == "embedded null byte in script"
    assert fork_script["launch_error"] == "embedded null byte in script"

    # 3) Embedded NUL in env key and env value produce identical launch_error and NEVER echo secret values.
    secret_val = "sk-live-secret-token-never-echo\x00tail"
    cold_env_key = launch_hook(ok_script, b"", env={"BAD\x00KEY": "1"}, python=sys.executable)
    fork_env_key = warm.run_forked(ok_script, b"", env={"BAD\x00KEY": "1"})
    assert cold_env_key.launch_error == "embedded null byte in env key"
    assert fork_env_key["launch_error"] == "embedded null byte in env key"

    cold_env_val = launch_hook(ok_script, b"", env={"API_TOKEN": secret_val}, python=sys.executable)
    fork_env_val = warm.run_forked(ok_script, b"", env={"API_TOKEN": secret_val})
    assert cold_env_val.launch_error == "embedded null byte in env value"
    assert fork_env_val["launch_error"] == "embedded null byte in env value"
    assert "sk-live-secret-token-never-echo" not in cold_env_val.launch_error
    assert "sk-live-secret-token-never-echo" not in fork_env_val["launch_error"]

    # 4) Embedded NUL in python executable for launch_hook().
    cold_py = launch_hook(ok_script, b"", env={}, python="/usr/bin/python\x003")
    assert cold_py.exit is None and cold_py.timed_out is False
    assert cold_py.launch_error == "embedded null byte in python"

    # 5) Non-str / non-Mapping types fail cleanly with deterministic messages and never echo values.
    cold_non_str_val = launch_hook(ok_script, b"", env={"K": 12345}, python=sys.executable)  # type: ignore[dict-item]
    fork_non_str_val = warm.run_forked(ok_script, b"", env={"K": 12345})  # type: ignore[dict-item]
    assert cold_non_str_val.launch_error == "invalid env value: expected str, got int"
    assert fork_non_str_val["launch_error"] == "invalid env value: expected str, got int"

    cold_bytes_val = launch_hook(ok_script, b"", env={"K": b"secret-bytes"}, python=sys.executable)  # type: ignore[dict-item]
    fork_bytes_val = warm.run_forked(ok_script, b"", env={"K": b"secret-bytes"})  # type: ignore[dict-item]
    assert cold_bytes_val.launch_error == "invalid env value: expected str, got bytes"
    assert fork_bytes_val["launch_error"] == "invalid env value: expected str, got bytes"
    assert "secret-bytes" not in cold_bytes_val.launch_error

    with pytest.raises(ValueError, match="invalid env: expected Mapping, got list"):
        validate_launch_inputs(ok_script, env=["not", "a", "mapping"])
    with pytest.raises(ValueError, match="invalid script: expected str or PathLike, got int"):
        validate_launch_inputs(42, env={})
    with pytest.raises(ValueError, match="invalid cwd: expected str or PathLike, got int"):
        validate_launch_inputs(ok_script, env={}, cwd=99)
    with pytest.raises(ValueError, match="invalid python: expected str or PathLike, got int"):
        validate_launch_inputs(ok_script, env={}, python=7)

    class _BadPathLike:
        def __fspath__(self) -> object:
            raise TypeError("broken fspath")

    with pytest.raises(ValueError, match="invalid cwd: broken fspath"):
        validate_launch_inputs(ok_script, env={}, cwd=_BadPathLike())

    # 6) Validation order is deterministic (script -> cwd -> env -> python) and cwd="" passes cleanly.
    with pytest.raises(ValueError, match="^embedded null byte in script$"):
        validate_launch_inputs(
            "bad\x00script",
            env={"BAD\x00K": "BAD\x00V"},
            cwd="bad\x00cwd",
            python="bad\x00py",
        )
    with pytest.raises(ValueError, match="^embedded null byte in cwd$"):
        validate_launch_inputs(
            ok_script,
            env={"BAD\x00K": "BAD\x00V"},
            cwd="bad\x00cwd",
            python="bad\x00py",
        )
    validate_launch_inputs(ok_script, env={"OK": "val"}, cwd="", python=sys.executable)
    validate_launch_inputs(b"/tmp/ok.py", env={}, cwd=b"/tmp", python=b"python3")

    # 7) COD-S1: bytearray and memoryview are rejected cleanly with ValueError
    #    (never slipping past validate_launch_inputs to subprocess.run / os.chdir).
    for bad_buf, bad_type in (
        (bytearray(b"/tmp\x00x"), "bytearray"),
        (memoryview(b"/tmp"), "memoryview"),
    ):
        with pytest.raises(ValueError, match=f"invalid cwd: expected str or PathLike, got {bad_type}"):
            validate_launch_inputs(ok_script, env={}, cwd=bad_buf)
        with pytest.raises(ValueError, match=f"invalid script: expected str or PathLike, got {bad_type}"):
            validate_launch_inputs(bad_buf, env={})
        cold_buf = launch_hook(ok_script, b"", env={}, python=sys.executable, cwd=bad_buf)  # type: ignore[arg-type]
        fork_buf = warm.run_forked(ok_script, b"", env={}, cwd=bad_buf)  # type: ignore[arg-type]
        assert cold_buf.launch_error == f"invalid cwd: expected str or PathLike, got {bad_type}"
        assert fork_buf["launch_error"] == f"invalid cwd: expected str or PathLike, got {bad_type}"

    with pytest.raises(ValueError, match="^embedded null byte in cwd$"):
        validate_launch_inputs(ok_script, env={}, cwd=b"/tmp\x00x")

    # 8) COD-S2 / COLD-R87-S1: cross-transport parity for str, bytes, custom os.PathLike
    #    scripts/python executables, and empty cwd ("" / b"" / empty PathLike) across
    #    launch_hook(), run_forked(), and ForkTransport.run().
    class _CustomPath:
        def __init__(self, target: str | bytes) -> None:
            self._target = target

        def __fspath__(self) -> str | bytes:
            return self._target

        def __str__(self) -> str:
            return "<CustomPathLike-must-not-be-used>"

    fork_tx = warm.ForkTransport()
    py_bytes = os.fsencode(sys.executable)
    script_bytes = os.fsencode(ok_script)

    for script_arg, py_arg in (
        (str(ok_script), sys.executable),
        (script_bytes, py_bytes),
        (_CustomPath(str(ok_script)), _CustomPath(sys.executable)),
        (_CustomPath(script_bytes), _CustomPath(py_bytes)),
    ):
        cold_r = launch_hook(script_arg, b"", env={}, python=py_arg)  # type: ignore[arg-type]
        fork_raw = warm.run_forked(script_arg, b"", env={})  # type: ignore[arg-type]
        fork_r = fork_tx.run(script_arg, b"", env={}, python=py_arg)  # type: ignore[arg-type]
        assert cold_r.exit == 0 and cold_r.launch_error is None, cold_r
        assert cold_r.hook == ok_script.stem and cold_r.stdout.strip() == b"ok"
        assert fork_raw["exit"] == 0 and fork_raw["timed_out"] is False
        assert fork_raw["launch_error"] is None and fork_raw["stdout"].strip() == b"ok"
        assert fork_r.exit == 0 and fork_r.launch_error is None, fork_r
        assert fork_r.hook == ok_script.stem and fork_r.stdout.strip() == b"ok"

    for empty_cwd in ("", b"", _CustomPath(""), _CustomPath(b"")):
        cold_empty = launch_hook(ok_script, b"", env={}, python=sys.executable, cwd=empty_cwd)  # type: ignore[arg-type]
        fork_raw_empty = warm.run_forked(ok_script, b"", env={}, cwd=empty_cwd)  # type: ignore[arg-type]
        fork_empty = fork_tx.run(ok_script, b"", env={}, python=sys.executable, cwd=empty_cwd)  # type: ignore[arg-type]
        assert cold_empty.exit == 0 and cold_empty.launch_error is None, (empty_cwd, cold_empty)
        assert cold_empty.stdout.strip() == b"ok"
        assert fork_raw_empty["exit"] == 0 and fork_raw_empty["launch_error"] is None
        assert fork_raw_empty["stdout"].strip() == b"ok"
        assert fork_empty.exit == 0 and fork_empty.launch_error is None, (empty_cwd, fork_empty)
        assert fork_empty.stdout.strip() == b"ok"

    # Invalid scripts still return structured launch_error (never uncaught TypeError/AttributeError).
    for bad_script in (42, _BadPathLike()):
        cold_bad_s = launch_hook(bad_script, b"", env={}, python=sys.executable)  # type: ignore[arg-type]
        fork_bad_s = fork_tx.run(bad_script, b"", env={}, python=sys.executable)  # type: ignore[arg-type]
        assert cold_bad_s.exit is None and cold_bad_s.launch_error is not None
        assert fork_bad_s.exit is None and fork_bad_s.launch_error is not None
        assert cold_bad_s.launch_error == fork_bad_s.launch_error

    # 9) R88-COD-S1 / R88-TST-S1: WarmTransport.run() validates launch inputs upfront and
    #    normalizes str, bytes, and custom os.PathLike script/cwd onto the JSON wire with
    #    1:1 parity to launch_hook() and ForkTransport.run() (0 _roundtrip calls on invalid inputs).
    import json

    captured_requests: list[dict[str, Any]] = []

    class _CapturingWarmTransport(warm.WarmTransport):
        def _roundtrip(self, payload: Any, timeout_s: float | None) -> dict[str, Any]:
            # Enforce JSON serializability exactly like WarmTransport._roundtrip.
            json.dumps(payload)
            captured_requests.append(dict(payload))
            return {
                "exit": 0,
                "stdout": warm._b64encode(b"ok\n"),
                "stderr": "",
                "duration_ms": 1,
                "timed_out": False,
                "launch_error": None,
            }

    warm_tx = _CapturingWarmTransport(tmp_path / "never-opened.sock")

    # 9a) Valid str, bytes, custom os.PathLike script/python and empty/non-empty cwd wire normalization.
    for script_arg, py_arg in (
        (str(ok_script), sys.executable),
        (script_bytes, py_bytes),
        (_CustomPath(str(ok_script)), _CustomPath(sys.executable)),
        (_CustomPath(script_bytes), _CustomPath(py_bytes)),
    ):
        warm_ok = warm_tx.run(script_arg, b"", env={"PACT_OK": "1"}, python=py_arg)  # type: ignore[arg-type]
        assert warm_ok.exit == 0 and warm_ok.launch_error is None and warm_ok.timed_out is False
        assert warm_ok.hook == ok_script.stem and warm_ok.stdout.strip() == b"ok"
        assert captured_requests[-1]["script"] == str(ok_script)
        assert captured_requests[-1]["cwd"] is None
        assert captured_requests[-1]["env"] == {"PACT_OK": "1"}

    for empty_cwd in ("", b"", _CustomPath(""), _CustomPath(b"")):
        warm_empty = warm_tx.run(ok_script, b"", env={}, python=sys.executable, cwd=empty_cwd)  # type: ignore[arg-type]
        assert warm_empty.exit == 0 and warm_empty.launch_error is None
        assert warm_empty.hook == ok_script.stem
        assert captured_requests[-1]["script"] == str(ok_script)
        assert captured_requests[-1]["cwd"] is None

    for non_empty_cwd in (os.fsencode(tmp_path), _CustomPath(str(tmp_path)), _CustomPath(os.fsencode(tmp_path))):
        warm_cwd = warm_tx.run(ok_script, b"", env={}, python=sys.executable, cwd=non_empty_cwd)  # type: ignore[arg-type]
        assert warm_cwd.exit == 0 and warm_cwd.launch_error is None
        assert captured_requests[-1]["cwd"] == str(tmp_path)

    # 9b) Invalid script/cwd/env/python fail closed with structured HookResult.launch_error
    #     matching launch_hook() and trigger 0 _roundtrip invocations (no uncaught TypeError).
    class _BadStrPathLike:
        def __init__(self, label: str) -> None:
            self._label = label

        def __fspath__(self) -> object:
            raise TypeError("broken fspath")

        def __str__(self) -> str:
            return self._label

    captured_requests.clear()
    invalid_cases: tuple[tuple[Any, Any, Any, Any, str], ...] = (
        (ok_script, {}, sys.executable, _BadPathLike(), "invalid cwd: broken fspath"),
        (
            ok_script,
            {},
            sys.executable,
            bytearray(b"/tmp"),
            "invalid cwd: expected str or PathLike, got bytearray",
        ),
        (ok_script, {}, sys.executable, "/ws/bad\x00cwd", "embedded null byte in cwd"),
        (
            _BadStrPathLike(str(ok_script)),
            {},
            sys.executable,
            None,
            "invalid script: broken fspath",
        ),
        (42, {}, sys.executable, None, "invalid script: expected str or PathLike, got int"),
        (ok_script, 42, sys.executable, None, "invalid env: expected Mapping, got int"),
        (ok_script, {"K": 123}, sys.executable, None, "invalid env value: expected str, got int"),
        (
            ok_script,
            {"SECRET_KEY": "secret\x00leak"},
            sys.executable,
            None,
            "embedded null byte in env value",
        ),
        (ok_script, {}, "py\x00", None, "embedded null byte in python"),
        (ok_script, {}, 123, None, "invalid python: expected str or PathLike, got int"),
    )
    for bad_script_arg, bad_env_arg, bad_py_arg, bad_cwd_arg, expected_err in invalid_cases:
        warm_bad = warm_tx.run(
            bad_script_arg,  # type: ignore[arg-type]
            b"",
            env=bad_env_arg,  # type: ignore[arg-type]
            python=bad_py_arg,  # type: ignore[arg-type]
            cwd=bad_cwd_arg,  # type: ignore[arg-type]
        )
        cold_bad = launch_hook(
            bad_script_arg,  # type: ignore[arg-type]
            b"",
            env=bad_env_arg,  # type: ignore[arg-type]
            python=bad_py_arg,  # type: ignore[arg-type]
            cwd=bad_cwd_arg,  # type: ignore[arg-type]
        )
        assert warm_bad.exit is None and warm_bad.timed_out is False, warm_bad
        assert warm_bad.stdout == b"" and warm_bad.stderr == b"", warm_bad
        assert warm_bad.launch_error == expected_err, (warm_bad, expected_err)
        assert warm_bad.launch_error == cold_bad.launch_error, (warm_bad, cold_bad)
        assert "secret" not in warm_bad.launch_error
    assert captured_requests == []

    # 10) R113-ARCH-S1: launch.MAX_HOOK_TIMEOUT_S is the SSOT shared with warm, and launch_hook()
    #     rejects invalid/over-cap timeout_s pre-subprocess with exact run_forked() parity.
    from pact_harness.runtime import launch as launch_mod

    assert warm.MAX_HOOK_TIMEOUT_S is launch_mod.MAX_HOOK_TIMEOUT_S == 3600.0
    for bad_t in (
        0,
        -1,
        -0.5,
        True,
        False,
        "10",
        float("nan"),
        float("inf"),
        float("-inf"),
        10**400,
        launch_mod.MAX_HOOK_TIMEOUT_S + 0.1,
    ):
        cold_t = launch_hook(ok_script, b"", env={}, python=sys.executable, timeout_s=bad_t)  # type: ignore[arg-type]
        fork_t = warm.run_forked(ok_script, b"", env={}, timeout_s=bad_t)  # type: ignore[arg-type]
        assert cold_t.exit is None and cold_t.timed_out is False
        assert cold_t.launch_error == fork_t["launch_error"]
        assert "invalid timeout_s:" in (cold_t.launch_error or "")
