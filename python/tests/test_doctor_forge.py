"""Forge readiness: the doctor's record-reading, warning-class availability row.

The record is written by the DSH bridge from ctx.forge.readiness at lead
activation. This row reports what that record says and nothing else: no
doctor-side shell probe, no error, no tier input, and never a green row from an
absent, corrupt, garbled or stale record. Consumer-side states stay distinct
from provider states (a missing forge bundle is not "GitHub is down").
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pact_harness import cli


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


def test_a_stale_record_is_never_ready_and_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = isolate(tmp_path, monkeypatch)
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat().replace("+00:00", "Z")
    write_record(state, record(checkedAt=old))

    code, payload = run_doctor(capsys)
    forge = payload["forge_readiness"]
    assert code == 0
    assert forge["status"] == "stale"
    assert forge["display"].startswith("stale (checked ")
    assert "last state ready" in forge["display"]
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
