"""Forge readiness: the doctor's record-reading, warning-class availability row.

The record is written by the DSH bridge from ctx.forge.readiness at lead
activation. This row reports what that record says and nothing else: no
doctor-side shell probe, no error, no tier input, and never a green row from an
absent, corrupt, garbled or stale record. Consumer-side states stay distinct
from provider states (a missing forge bundle is not "GitHub is down").
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pact_harness import cli


def _write_ready_activation(state: Path) -> None:
    """Stand in for the ready lead record a live DSH session writes.

    Readiness fails closed without the mounted board's activation evidence;
    these forge-row tests isolate a fresh state root for reasons unrelated to
    task-tool readiness.
    """
    from pact_harness.adapters.dsh import DshAdapter

    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "dsh-activation.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": {
                    "capturedAt": "2026-12-02T00:00:00Z",
                    "scope": "agent",
                    "names": list(DshAdapter.required_agent_tools),
                },
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        ),
        encoding="utf-8",
    )


def isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    state = tmp_path / "state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    for marker in (
        "PACT_TEST_MEMORY_DIR",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PLUGIN_ROOT",
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
    ):
        monkeypatch.delenv(marker, raising=False)
    # The forge row must be the only availability signal under test.
    monkeypatch.setattr(
        cli,
        "_github_readiness",
        lambda *args, **kwargs: {"state": "ready", "command": "gh", "reason": "test"},
    )
    _write_ready_activation(state)
    return state


def record(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "schemaVersion": 1,
        "kind": "forge-readiness",
        "source": "dsh-bridge",
        "checkedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "service": {"mounted": True, "pluginVersion": "0.2.2-rc.5"},
        "repository": {
            "forge": "github",
            "host": "github.com",
            "owner": "michael-wojcik",
            "name": "pact-harness",
        },
        "repositorySource": "git-config",
        "status": "ready",
        "message": None,
        "detail": None,
    }
    base.update(overrides)
    return base


def write_record(state: Path, payload: dict[str, object]) -> None:
    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "forge-readiness.json").write_text(json.dumps(payload), encoding="utf-8")


def write_raw_record(state: Path, text: str) -> None:
    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "forge-readiness.json").write_text(text, encoding="utf-8")


def run_doctor(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    return code, json.loads(capsys.readouterr().out)


def forge_warnings(payload: dict) -> list[str]:
    return [
        warning for warning in payload["warnings"] if warning.startswith("forge readiness:")
    ]


def interpreters() -> list[str]:
    """The active interpreter plus 3.12 when it exists (CI/bundled app runtime)."""
    found = [sys.executable]
    candidate = shutil.which("python3.12")
    if candidate and candidate not in found:
        found.append(candidate)
    return found


def run_text_doctor(state: Path, python: str | None = None) -> subprocess.CompletedProcess:
    """A real text-mode doctor process: a bad record must not crash the print."""
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(state.parent / "home"),
            "PACT_HOME": str(state),
            "DSH_HOME": str(state.parent / "dsh"),
            "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]),
        }
    )
    for marker in ("CLAUDE_CONFIG_DIR", "PACT_ADAPTER", "DSH_SESSION_ID", "PACT_GH"):
        env.pop(marker, None)
    return subprocess.run(
        [python or sys.executable, "-m", "pact_harness", "doctor", "--adapter", "dsh"],
        env=env,
        capture_output=True,
    )


def test_a_ready_record_is_green_and_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record())

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    forge = payload["forge_readiness"]
    assert forge["status"] == "ready"
    assert forge["display"].startswith("ready (github.com/michael-wojcik/pact-harness, checked ")
    assert forge["ageSeconds"] is not None
    assert forge_warnings(payload) == []

    assert cli.main(["doctor", "--adapter", "dsh"]) == 0
    output = capsys.readouterr().out
    assert "forge        : ready (github.com/michael-wojcik/pact-harness, checked " in output


def test_an_absent_record_is_not_reported_and_never_green(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert payload["errors"] == []
    assert forge["status"] == "not-reported"
    assert forge["display"] == "not reported (no bridge record)"
    assert "ready" not in forge["display"]
    assert forge_warnings(payload) == []


@pytest.mark.parametrize("status", ["unauthenticated", "unavailable"])
def test_a_not_ready_provider_state_warns_exactly_once(
    status: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(status=status, message="token is not valid here"))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert forge["status"] == status
    assert "token is not valid here" in forge["display"]
    warnings = forge_warnings(payload)
    assert len(warnings) == 1, warnings
    assert warnings[0].startswith(f"forge readiness: {status} -- ")


def test_not_applicable_is_informational_with_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(
        state,
        record(
            status="not-applicable",
            service={"mounted": False, "pluginVersion": None},
            repository=None,
            repositorySource=None,
            detail="forge-service-absent",
        ),
    )
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "not-applicable"
    assert forge["display"] == "not applicable (forge-service-absent)"
    assert forge_warnings(payload) == []


def test_an_unknown_state_warns_once_and_never_greens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(status="unknown", detail="probe-error", message="boom"))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert forge["display"] == "unknown (boom)"
    assert len(forge_warnings(payload)) == 1


def test_a_corrupt_record_is_unknown_and_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_raw_record(state, "{not json")

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert forge["display"] == "unknown (record unreadable)"
    assert len(forge_warnings(payload)) == 1


def test_a_garbled_ready_record_can_never_render_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(repository=None))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert "ready (" not in forge["display"]
    assert len(forge_warnings(payload)) == 1


@pytest.mark.parametrize(
    "status,extra",
    [
        ("ready", {}),
        (
            "not-applicable",
            {
                "service": {"mounted": False, "pluginVersion": None},
                "repository": None,
                "repositorySource": None,
                "detail": "forge-service-absent",
            },
        ),
        ("unknown", {"detail": "probe-error", "message": "boom"}),
    ],
)
def test_staleness_applies_to_every_state_except_absent(
    status: str,
    extra: dict[str, object],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state = isolate(tmp_path, monkeypatch)
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat().replace("+00:00", "Z")
    write_record(state, record(status=status, checkedAt=old, **extra))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "stale", (status, forge)
    assert forge["display"].startswith("stale (checked ")
    assert f"last state {status}" in forge["display"]
    assert len(forge_warnings(payload)) == 1
    assert forge_warnings(payload)[0].startswith("forge readiness: stale -- ")


def test_hostile_message_text_is_sanitized_at_display_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    hostile = "\x1b[31mred\x1b[0m\x1b]0;title\x07 " + "x" * 600
    write_record(state, record(status="unauthenticated", message=hostile))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert "\x1b" not in forge["display"]
    assert "\x07" not in forge["display"]
    assert forge["display"].count("\n") == 0
    assert len(forge["display"]) < 600


def test_a_hostile_status_owner_and_detail_never_reach_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    control = chr(27)
    bell = chr(7)
    write_record(
        state,
        record(
            status=control + "[31mready" + bell,
            detail="before" + control + "]0;x" + bell + "after",
            session={"id": control + "[31msess" + bell, "cwd": "/work/repo"},
            repository={
                "forge": "github",
                "host": "github.com",
                "owner": control + "[31mowner" + bell,
                "name": "n",
            },
        ),
    )

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    blob = json.dumps(forge) + json.dumps(payload["warnings"])
    assert chr(27) not in blob
    assert chr(7) not in blob

    # od-clean: a real text doctor emits no ESC/BEL bytes at all.
    process = run_text_doctor(state)
    assert process.returncode == 0, process.stderr[-500:]
    assert b"\x1b" not in process.stdout
    assert b"\x07" not in process.stdout
    assert b"Traceback" not in process.stderr


def test_a_lone_surrogate_renders_instead_of_crashing_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    # json.dumps escapes the lone surrogate as \ud83d; json.loads restores it.
    write_record(state, record(status="unauthenticated", message=chr(0xD83D)))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    forge = payload["forge_readiness"]
    assert forge["status"] == "unauthenticated"
    for value in (forge["display"], forge["message"] or ""):
        assert all(not (0xD800 <= ord(char) <= 0xDFFF) for char in value)

    process = run_text_doctor(state)
    assert process.returncode == 0, process.stderr[-500:]
    assert b"Traceback" not in process.stderr
    decoded = process.stdout.decode("utf-8")
    assert "forge        :" in decoded


def test_foreign_markers_render_unknown_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(kind="something-else"))
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert "ready (" not in forge["display"]
    assert len(forge_warnings(payload)) == 1


def test_a_provider_state_without_a_mounted_service_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(status="unauthenticated", service={"mounted": False}))
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert "mounted service" in forge["reason"]
    assert len(forge_warnings(payload)) == 1


def test_a_future_checked_at_is_untrusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    write_record(state, record(checkedAt=future))
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert "future" in forge["reason"]
    assert forge_warnings(payload) == ["forge readiness: unknown -- " + forge["reason"]]


def test_the_doctor_row_carries_session_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(session={"id": "sess-abc", "cwd": "/work/repo"}))
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["session"] == {"id": "sess-abc", "cwd": "/work/repo"}
    assert forge["display"].endswith("; session sess-abc @ /work/repo")
    assert forge_warnings(payload) == []


def run_json_doctor_process(state: Path, timeout: float = 15) -> subprocess.CompletedProcess:
    """A real JSON-mode doctor process with a hard timeout (FIFO regression)."""
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(state.parent / "home"),
            "PACT_HOME": str(state),
            "DSH_HOME": str(state.parent / "dsh"),
            "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]),
        }
    )
    for marker in ("CLAUDE_CONFIG_DIR", "PACT_ADAPTER", "DSH_SESSION_ID", "PACT_GH"):
        env.pop(marker, None)
    return subprocess.run(
        [sys.executable, "-m", "pact_harness", "doctor", "--adapter", "dsh", "--json"],
        env=env,
        capture_output=True,
        timeout=timeout,
    )


@pytest.mark.parametrize(
    "kind,expected_reasons",
    [
        ("fifo", ("regular file",)),
        ("directory", ("regular file",)),
        ("socket", ("regular file", "unreadable")),
    ],
)
def test_non_regular_record_paths_render_unknown_without_hanging(
    kind: str,
    expected_reasons: tuple[str, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N1: an agent-writable path swapped for a FIFO/dir/socket must not block.

    The old is_file()-then-open gate could pass on a regular file and then open
    the FIFO forever, and the old assertion accepted "not reported" - which the
    broken path also produced. The witness is now unconditional: unknown, the
    type-guard reason, exactly one forge warning, exit 0, and a hard child
    timeout so a regression is red instead of a hung suite.
    """
    import shutil
    import socket as socket_module
    import tempfile

    state = isolate(tmp_path, monkeypatch)
    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "forge-readiness.json"
    bound_socket = None
    short_root = None
    try:
        if kind == "fifo":
            os.mkfifo(target)
        elif kind == "directory":
            target.mkdir()
        else:
            # A unix socket path has a tight length cap; bind in /tmp and expose
            # it at the long record path through a symlink, which is also the
            # realistic agent-writable shape.
            short_root = Path(tempfile.mkdtemp(dir="/tmp", prefix="forge-sock-"))
            short_socket = short_root / "record.sock"
            bound_socket = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM)
            bound_socket.bind(str(short_socket))
            target.symlink_to(short_socket)

        try:
            process = run_json_doctor_process(state, timeout=15)
        except subprocess.TimeoutExpired:
            pytest.fail(f"the doctor blocked opening a {kind} record")
        assert process.returncode == 0, process.stderr[-500:]
        payload = json.loads(process.stdout)
        forge = payload["forge_readiness"]
        assert forge["status"] == "unknown", forge
        assert any(reason in forge["reason"] for reason in expected_reasons), forge
        warnings = [w for w in payload["warnings"] if w.startswith("forge readiness:")]
        assert len(warnings) == 1, warnings
        assert b"Traceback" not in process.stderr
    finally:
        if bound_socket is not None:
            bound_socket.close()
        try:
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()
        except OSError:
            pass
        if short_root is not None:
            shutil.rmtree(short_root, ignore_errors=True)


def test_an_oversized_record_is_refused_without_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    huge = record()
    huge["padding"] = "x" * (70 * 1024)
    write_record(state, huge)
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert "read cap" in forge["reason"]
    assert len(forge_warnings(payload)) == 1


def test_hostile_detail_and_repository_are_sanitized_everywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    hostile_owner = chr(27) + "[31mowner" + chr(7)
    hostile_detail = "before" + chr(27) + "]0;x" + chr(7) + "after"
    write_record(
        state,
        record(
            status="unauthenticated",
            message="plain",
            detail=hostile_detail,
            repository={
                "forge": "github",
                "host": "github.com",
                "owner": hostile_owner,
                "name": "pact-harness",
            },
        ),
    )

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    blob = json.dumps(forge)
    assert chr(27) not in blob
    assert chr(7) not in blob
    assert forge["repository"]["owner"] == "owner"
    assert forge["detail"] == "beforeafter"
    assert "owner" in forge["display"]
    warnings = forge_warnings(payload)
    assert len(warnings) == 1
    assert chr(27) not in warnings[0]
    assert chr(7) not in warnings[0]


def test_an_overflowing_checked_at_is_unknown_and_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """New-1: astimezone on a year-1 local time overflows; both modes must exit 0."""
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(checkedAt="0001-01-01T00:00:00+00:01"))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0, payload["errors"]
    assert forge["status"] == "unknown"
    assert len(forge_warnings(payload)) == 1

    for python in interpreters():
        process = run_text_doctor(state, python)
        assert process.returncode == 0, (python, process.stderr[-400:])
        assert b"Traceback" not in process.stderr
        assert process.stdout.decode("utf-8")


def test_a_deeply_nested_record_is_unknown_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """New-2: ~10k nested arrays raise RecursionError on 3.12, not 3.14."""
    state = isolate(tmp_path, monkeypatch)
    nested = (
        '{"schemaVersion": 1, "kind": "forge-readiness", "source": "dsh-bridge", '
        '"checkedAt": "2026-12-12T00:00:00Z", "padding": '
        + "[" * 10000
        + "]" * 10000
        + "}"
    )
    write_raw_record(state, nested)

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0, payload["errors"]
    assert forge["status"] == "unknown"
    assert len(forge_warnings(payload)) == 1

    for python in interpreters():
        process = run_text_doctor(state, python)
        assert process.returncode == 0, (python, process.stderr[-400:])
        assert b"Traceback" not in process.stderr


def test_schema_version_must_be_the_integer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(state, record(schemaVersion=True))
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "unknown"
    assert len(forge_warnings(payload)) == 1


def test_display_fields_are_bound_including_the_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    write_record(
        state,
        record(
            status="not-applicable",
            detail="detail-" + "x" * 600,
            message="message-" + "y" * 600,
        ),
    )
    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert len(forge["detail"]) <= 240
    assert forge["detail"].endswith("[truncated]")
    assert len(forge["message"]) <= 240
    assert forge["message"].endswith("[truncated]")


def test_non_dsh_adapters_omit_the_forge_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    cli.main(["doctor", "--json", "--adapter", "claude-code"])
    payload = json.loads(capsys.readouterr().out)
    assert "forge_readiness" not in payload


def test_the_forge_row_is_not_read_by_any_bridge_decision_or_tool() -> None:
    root = Path(__file__).resolve().parents[2]
    product_files = [
        path
        for path in (root / "adapters" / "dsh").rglob("*.js")
        if "test" not in path.parts
    ]
    writers = [
        path.relative_to(root).as_posix()
        for path in product_files
        if "forge-readiness.json" in path.read_text(encoding="utf-8")
        or "recordForgeReadinessWhenReady" in path.read_text(encoding="utf-8")
    ]
    assert sorted(writers) == ["adapters/dsh/index.js", "adapters/dsh/lib/forge_readiness.js"]
    assert "pact_forge_status" not in "".join(
        path.read_text(encoding="utf-8") for path in product_files
    )

    package = root / "python" / "src" / "pact_harness"
    consumers = [
        path.name
        for path in package.rglob("*.py")
        if path.name != "cli.py" and "_forge_readiness" in path.read_text(encoding="utf-8")
    ]
    assert consumers == [], consumers
