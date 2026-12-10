"""GitHub readiness: the doctor's warning-class availability row.

The row separates "GitHub/auth is temporarily broken" from "the ref genuinely
is not there". It is doctor-only, warning-class (never an error, never the tier
gate) and no bridge decision consults it -- forge itself stays untracked (G-58
remains OPEN and gated). These tests drive fake gh scripts through PACT_GH so
the real subprocess classifier runs with no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness import cli

AUTH_OK = """#!/bin/sh
case "$1" in
  auth) exit 0 ;;
  api) echo 5000; exit 0 ;;
esac
exit 0
"""

UNAUTHENTICATED = """#!/bin/sh
echo 'You are not logged in to any GitHub hosts. Run gh auth login to authenticate.' >&2
exit 1
"""

NETWORK_BEFORE_AUTH = """#!/bin/sh
echo 'dial tcp: lookup api.github.com: no such host' >&2
exit 1
"""

NETWORK_AFTER_AUTH = """#!/bin/sh
case "$1" in
  auth) exit 0 ;;
  api) echo 'dial tcp 140.82.118.5:443: connect: connection refused' >&2; exit 1 ;;
esac
exit 0
"""

SLOW = """#!/bin/sh
sleep 30
exit 0
"""


def isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Throwaway home/state so a doctor run never inherits the real one."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(tmp_path / "state"))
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


def write_gh(tmp_path: Path, name: str, body: str) -> Path:
    script = tmp_path / name
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)
    return script


def run_doctor(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    return code, json.loads(capsys.readouterr().out)


def github_warnings(payload: dict) -> list[str]:
    return [
        warning
        for warning in payload["warnings"]
        if warning.startswith("github readiness:")
    ]


def test_a_healthy_gh_is_ready_and_leaves_the_doctor_green(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_gh_ready: Path,
) -> None:
    isolate(tmp_path, monkeypatch)
    monkeypatch.setenv("PACT_GH", str(fake_gh_ready))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["tier"] == "T2"
    readiness = payload["github_readiness"]
    assert readiness["state"] == "ready"
    assert readiness["command"] == str(fake_gh_ready)
    assert "authenticated" in readiness["reason"]
    # ready is silent: a healthy GitHub must not make the doctor noisy.
    assert github_warnings(payload) == [], payload["warnings"]

    # The row is printed in text mode as well, not only in the JSON payload.
    assert cli.main(["doctor", "--adapter", "dsh"]) == 0
    output = capsys.readouterr().out
    assert "github       : ready (" in output, output


def test_an_unauthenticated_gh_warns_once_and_never_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-unauthenticated", UNAUTHENTICATED)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["tier"] == "T2"
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "not logged in" in readiness["reason"]
    assert github_warnings(payload) == [
        f"github readiness: unauthenticated -- {readiness['reason']}"
    ]


def test_a_network_failure_before_auth_is_unreachable_not_unauthenticated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-network", NETWORK_BEFORE_AUTH)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert readiness["state"] != "unauthenticated"
    assert "could not reach GitHub" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_post_auth_failure_is_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-post-auth", NETWORK_AFTER_AUTH)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert "after a successful auth check" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_missing_gh_is_unavailable_and_printed_in_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    monkeypatch.setenv("PACT_GH", str(tmp_path / "no-such-gh"))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["tier"] == "T2"
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unavailable"
    assert "not an executable on PATH" in readiness["reason"]
    assert len(github_warnings(payload)) == 1

    assert cli.main(["doctor", "--adapter", "dsh"]) == 0
    output = capsys.readouterr().out
    assert "github       : unavailable (" in output, output


def test_a_timeout_is_unreachable_not_an_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-slow", SLOW)
    monkeypatch.setenv("PACT_GH", str(script))
    monkeypatch.setattr(cli, "GITHUB_READINESS_TIMEOUT_SECONDS", 0.2)

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert "timed out after 0.2s" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


ANSI_UNAUTHENTICATED = """#!/bin/sh
printf '\\033[31mnot logged in; run gh auth login\\033[0m\\n' >&2
exit 1
"""


def test_probe_text_cannot_inject_terminal_controls_into_the_doctor_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The captured gh text becomes a user-visible doctor line: reuse the G-66
    # strip-then-bound primitive rather than trusting the subprocess output.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-ansi", ANSI_UNAUTHENTICATED)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "not logged in" in readiness["reason"]
    # The ESC byte must be stripped before the text reaches the row: check the
    # raw strings (json.dumps would escape it anyway and prove nothing).
    assert "\x1b" not in readiness["reason"]
    assert all("\x1b" not in warning for warning in github_warnings(payload))


def test_the_readiness_probe_runs_only_in_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolate(tmp_path, monkeypatch)
    calls: list[tuple] = []

    def spy(*args: object, **kwargs: object) -> dict[str, str]:
        calls.append((args, kwargs))
        return {"state": "ready", "command": "gh", "reason": "spy"}

    monkeypatch.setattr(cli, "_github_readiness", spy)
    cli.main(["capabilities", "--json"])
    capsys.readouterr()
    assert calls == [], "a non-doctor command consulted the GitHub probe"

    cli.main(["doctor", "--json"])
    capsys.readouterr()
    assert len(calls) == 1, calls


def test_no_bridge_decision_consults_the_readiness_row() -> None:
    root = Path(__file__).resolve().parents[2]
    bridge = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (root / "adapters" / "dsh").rglob("*.js")
    )
    assert "github_readiness" not in bridge
    assert "PACT_GH" not in bridge

    package = root / "python" / "src" / "pact_harness"
    consumers = [
        path.name
        for path in package.rglob("*.py")
        if path.name != "cli.py"
        and "_github_readiness" in path.read_text(encoding="utf-8")
    ]
    assert consumers == [], consumers
