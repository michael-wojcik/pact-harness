"""GitHub readiness: the doctor's warning-class availability row.

The row separates "GitHub/auth is temporarily broken" from "the ref genuinely
is not there". It is doctor-only, warning-class (never an error, never the tier
gate) and no bridge decision consults it -- forge itself stays untracked (G-58
remains OPEN and gated). These tests drive fake gh scripts through PACT_GH so
the real subprocess classifier runs with no network.

A failed auth probe is never trusted to name the network axis: gh auth status
itself needs the network, so the classifier re-probes reachability independently
before choosing and records the ambiguity when neither probe is decisive. The
witnesses below cover every pre-auth branch, plus a non-UTF-8 gh (no crash), an
unexecutable probe path (sanitized reason) and the production default path.
"""

from __future__ import annotations

import json
import subprocess
import types
from pathlib import Path

import pytest

from pact_harness import cli

#: Both probes fail with a client-side "no credentials" refusal.
UNAUTHENTICATED = """#!/bin/sh
echo 'You are not logged in to any GitHub hosts. Run gh auth login to authenticate.' >&2
exit 1
"""

#: Both probes fail with a network-class error (the auth text never names the
#: network axis in this script, so only the reachability re-probe can tell).
NETWORK_BEFORE_AUTH = """#!/bin/sh
echo 'dial tcp: lookup api.github.com: no such host' >&2
exit 1
"""

#: Auth passes, then the reachability call fails at the network layer.
NETWORK_AFTER_AUTH = """#!/bin/sh
case "$1" in
  auth) exit 0 ;;
  api) echo 'dial tcp 140.82.118.5:443: connect: connection refused' >&2; exit 1 ;;
esac
exit 0
"""

#: Auth fails with a credential-shaped message; the API still answers.
TOKEN_REJECTED_REACHABLE = """#!/bin/sh
case "$1" in
  auth) echo 'The token in keyring is invalid. To re-authenticate, run: gh auth refresh -h github.com' >&2; exit 1 ;;
  api)
    if [ "$2" = "--method" ] && [ "$3" = "GET" ] && [ "$4" = "/rate_limit" ] && [ "$5" = "--jq" ] && [ "$6" = ".rate.limit" ]; then
      echo 5000; exit 0
    fi
    echo "unexpected api argv: $*" >&2; exit 1 ;;
esac
exit 0
"""

#: Auth fails with text that misses every network marker while the host is
#: unreachable: the S1 repro. One probe cannot separate these axes.
AUTH_GENERIC_API_NETWORK = """#!/bin/sh
case "$1" in
  auth) echo 'The token in keyring is invalid.' >&2; exit 1 ;;
  api) echo 'Get "https://api.github.com/rate_limit": proxyconnect tcp: dial tcp 127.0.0.1:9: connect: connection refused' >&2; exit 1 ;;
esac
exit 0
"""

#: A proxy-shaped failure that is neither a network class nor an auth response.
PROXY_502 = """#!/bin/sh
echo 'HTTP 502: Bad Gateway (https://api.github.com/)' >&2
exit 1
"""

#: A bare proxy-origin 401: the status alone must not prove GitHub answered.
BARE_PROXY_401 = """#!/bin/sh
case "$1" in
  auth) echo 'The token in keyring is invalid.' >&2; exit 1 ;;
  api) echo 'HTTP 401: Unauthorized (http://proxy.internal:8080)' >&2; exit 1 ;;
esac
exit 0
"""

#: A GitHub 401 carrying BOTH corroborations (phrase + URL): witness 18.
GITHUB_401_BAD_CREDENTIALS = """#!/bin/sh
case "$1" in
  auth) echo 'The token in keyring is invalid.' >&2; exit 1 ;;
  api) echo 'HTTP 401: Bad credentials (https://api.github.com/rate_limit)' >&2; exit 1 ;;
esac
exit 0
"""

#: A 401 corroborated by the GitHub URL ALONE: isolates the URL half of the
#: "auth phrase, or 401/403 corroborated by a GitHub URL" rule (S1-W).
GITHUB_401_URL_ONLY = """#!/bin/sh
case "$1" in
  auth) echo 'The token in keyring is invalid.' >&2; exit 1 ;;
  api) echo 'HTTP 401: Unauthorized (https://api.github.com/rate_limit)' >&2; exit 1 ;;
esac
exit 0
"""

#: An auth failure carrying ONLY the phrase: no status, no URL, so deleting the
#: phrase branch must red this witness (S1-W).
AUTH_PHRASE_ONLY = """#!/bin/sh
echo 'Bad credentials: the token has expired' >&2
exit 1
"""

#: The auth probe passes; used by the N1-W mapping witnesses with a patched
#: reachability helper, so the reachability probe here is never called.
AUTH_PASS_MINIMAL = """#!/bin/sh
exit 0
"""

#: The argv the readiness probes issue, pinned so the fake boundary also
#: catches an endpoint/flag drift.
EXPECTED_GH_PROBE_ARGV = [
    ["auth", "status"],
    ["api", "--method", "GET", "/rate_limit", "--jq", ".rate.limit"],
]


class FakeGhRunner:
    """Deterministic gh subprocess boundary for the post-auth timeout witness.

    F1: a cold gh exec can take ~0.28 s, longer than the patched 0.2 s timeout,
    so a real subprocess can time out in the auth probe before the post-auth
    wait is reached. This runner models process start separately from that
    wait: the auth probe returns as an already-started successful process, and
    only the reachability call either overruns the timeout budget
    (_ScriptedTimeout) or answers promptly. No wall clock is consulted, so the
    witness cannot flake under load.
    """

    def __init__(self, reachability: str, *, startup_seconds: float = 0.28) -> None:
        assert reachability in {"timeout", "ready"}
        self.reachability = reachability
        self.startup_seconds = startup_seconds
        self.calls: list[tuple[list[str], float | None]] = []
        self.timed_out_calls: list[list[str]] = []

    def run(
        self, argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        args = list(argv)
        timeout = kwargs.get("timeout")
        assert isinstance(timeout, (int, float)) or timeout is None
        self.calls.append((args, timeout))
        if args[1:] == EXPECTED_GH_PROBE_ARGV[0]:
            # Process start is modeled outside the post-auth wait budget and
            # deliberately takes longer than the patched 0.2 s threshold.
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args[1:] == EXPECTED_GH_PROBE_ARGV[1]:
            if self.reachability == "timeout":
                self.timed_out_calls.append(args)
                raise subprocess.TimeoutExpired(args, timeout)
            return subprocess.CompletedProcess(args, 0, stdout="5000\n", stderr="")
        raise AssertionError(f"unexpected gh argv: {args!r}")


def inject_gh_runner(
    monkeypatch: pytest.MonkeyPatch, runner: FakeGhRunner
) -> None:
    """Replace only cli's subprocess view with the scripted boundary.

    The real _github_probe -> _github_reachability -> _github_readiness path,
    including its subprocess.TimeoutExpired handling and message formatting,
    stays under test; the rest of the process keeps the stdlib module.
    """
    monkeypatch.setattr(
        cli,
        "subprocess",
        types.SimpleNamespace(
            run=runner.run, TimeoutExpired=subprocess.TimeoutExpired
        ),
    )

#: Auth passes, then the reachability call fails ambiguously (proxy 502).
POST_AUTH_AMBIGUOUS = """#!/bin/sh
case "$1" in
  auth) exit 0 ;;
  api) echo 'HTTP 502: Bad Gateway (https://api.github.com/rate_limit)' >&2; exit 1 ;;
esac
exit 0
"""

#: Records every probe argv and validates it: an endpoint or flag drift fails.
ARGV_LOGGER = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_GH_ARGV_LOG"
case "$1" in
  auth)
    [ "$2" = "status" ] && exit 0
    echo "unexpected auth argv: $*" >&2; exit 1 ;;
  api)
    if [ "$2" = "--method" ] && [ "$3" = "GET" ] && [ "$4" = "/rate_limit" ] && [ "$5" = "--jq" ] && [ "$6" = ".rate.limit" ]; then
      echo 5000; exit 0
    fi
    echo "unexpected api argv: $*" >&2; exit 1 ;;
esac
exit 1
"""

#: gh refuses to make any request without credentials (real gh 2.106.1 wording).
NO_CREDENTIALS = """#!/bin/sh
printf 'To get started with GitHub CLI, please run:  gh auth login\nAlternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token.\n' >&2
exit 1
"""

#: A gh that emits a non-UTF-8 byte on stderr (S2).
NON_UTF8 = """#!/bin/sh
printf '\\377' >&2
exit 1
"""

SLOW = """#!/bin/sh
sleep 30
exit 0
"""

ANSI_UNAUTHENTICATED = """#!/bin/sh
printf '\\033[31mYou are not logged in to any GitHub hosts. Run gh auth login to authenticate.\\033[0m\\n' >&2
exit 1
"""


def _write_ready_activation(state: Path) -> None:
    """Stand in for the ready lead record a live DSH session writes.

    Readiness fails closed without the mounted board's activation evidence;
    these GitHub-row tests isolate a fresh state root for reasons unrelated to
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


def isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Throwaway home/state so a doctor run never inherits the real one."""
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    state = tmp_path / "state"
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
    _write_ready_activation(state)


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
    # gh refused client-side: the credentials are absent, reachability untested.
    assert "reachability was not tested" in readiness["reason"]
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
    assert "could not be reached" in readiness["reason"]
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


def test_probe_text_cannot_inject_terminal_controls_into_the_doctor_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The captured gh text becomes a user-visible doctor line, and the OSError
    # path is user-visible too: reuse the G-66 strip-then-bound primitive rather
    # than trusting subprocess output or an exception string.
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


def test_an_auth_failure_with_a_reachable_api_is_unauthenticated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The auth probe's wording alone is not evidence: the API answering is what
    # makes "unauthenticated" honest even though the token was rejected.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-reachable-auth-fail", TOKEN_REJECTED_REACHABLE)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "GitHub is reachable" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_an_auth_failure_with_an_unreachable_host_is_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The S1 repro: the auth probe's text misses every network marker, so only
    # the independent reachability probe can say the host is down. The old
    # classifier called this unauthenticated and sent people to re-auth.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-generic-auth-network", AUTH_GENERIC_API_NETWORK)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert readiness["state"] != "unauthenticated"
    assert "could not be reached" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_failure_that_is_neither_network_nor_auth_is_unreachable_and_ambiguous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The reviewer's proxy-502 repro: unreachable with the captured text, and the
    # ambiguity is recorded rather than guessed away.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-proxy-502", PROXY_502)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert "ambiguous" in readiness["reason"]
    assert "502" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_bare_proxy_origin_401_is_not_evidence_github_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The status alone can be the proxy's own 401: without a GitHub auth phrase
    # or a GitHub URL it must stay ambiguous -> unreachable, never unauthenticated.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-bare-proxy-401", BARE_PROXY_401)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert readiness["state"] != "unauthenticated"
    assert "ambiguous" in readiness["reason"]
    assert "401" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_github_401_with_an_auth_phrase_is_unauthenticated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The corroborated form (GitHub's own "Bad credentials") still proves the API
    # answered, so the row keeps the actionable unauthenticated state.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-github-401", GITHUB_401_BAD_CREDENTIALS)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "GitHub is reachable" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_github_401_with_only_a_github_url_is_unauthenticated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S1-W isolation: URL-only corroboration. Deleting the status+URL branch of
    # the classifier must red this witness (no auth phrase is present).
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-url-only-401", GITHUB_401_URL_ONLY)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "GitHub is reachable" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_github_401_with_only_an_auth_phrase_is_unauthenticated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S1-W isolation: phrase-only corroboration. Deleting the auth-phrase branch
    # must red this witness (there is no 401 status and no GitHub URL).
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-phrase-only", AUTH_PHRASE_ONLY)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "GitHub is reachable" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_post_auth_timeout_is_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S2 + F1: auth passes and only the post-auth reachability call overruns
    # the patched 0.2 s budget. The scripted boundary models cold process start
    # separately, so the result no longer depends on whether a real cold gh
    # exec finishes before the 0.2 s wall-clock threshold.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-post-auth-boundary", "#!/bin/sh\nexit 1\n")
    monkeypatch.setenv("PACT_GH", str(script))
    monkeypatch.setattr(cli, "GITHUB_READINESS_TIMEOUT_SECONDS", 0.2)
    runner = FakeGhRunner("timeout")
    assert runner.startup_seconds > 0.2
    inject_gh_runner(monkeypatch, runner)

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert readiness["reason"] == (
        "gh api failed after a successful auth check: "
        "gh api timed out after 0.2s"
    )
    assert "after a successful auth check" in readiness["reason"]
    assert "timed out after 0.2s" in readiness["reason"]
    assert github_warnings(payload) == [
        f"github readiness: unreachable -- {readiness['reason']}"
    ]
    # Timeout is reached only in the post-auth wait; the real probes ran both
    # calls with the patched production timeout and the pinned argv.
    assert [args[0] for args, _ in runner.calls] == [str(script), str(script)]
    assert [args[1:] for args, _ in runner.calls] == EXPECTED_GH_PROBE_ARGV
    assert [timeout for _, timeout in runner.calls] == [0.2, 0.2]
    assert runner.timed_out_calls == [runner.calls[1][0]]


def test_a_post_auth_success_is_ready_without_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Fast-success control for the same scripted boundary: when the post-auth
    # reachability call answers within the budget, the timeout branch is not
    # taken and the warning-class row stays silent.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-post-auth-success", "#!/bin/sh\nexit 1\n")
    monkeypatch.setenv("PACT_GH", str(script))
    monkeypatch.setattr(cli, "GITHUB_READINESS_TIMEOUT_SECONDS", 0.2)
    runner = FakeGhRunner("ready")
    inject_gh_runner(monkeypatch, runner)

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "ready"
    assert readiness["reason"] == (
        "gh is authenticated and GitHub answered (rate limit 5000)"
    )
    assert github_warnings(payload) == []
    assert [args[0] for args, _ in runner.calls] == [str(script), str(script)]
    assert [args[1:] for args, _ in runner.calls] == EXPECTED_GH_PROBE_ARGV
    assert [timeout for _, timeout in runner.calls] == [0.2, 0.2]
    assert runner.timed_out_calls == []


def test_a_post_auth_ambiguous_failure_is_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S2: the post-auth ambiguous branch had no witness either.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-post-auth-ambiguous", POST_AUTH_AMBIGUOUS)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert "after a successful auth check" in readiness["reason"]
    assert "neither network nor proven auth" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_the_probe_calls_the_pinned_auth_and_reachability_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S2: the fake records and validates argv, so an endpoint or flag drift is a
    # red test rather than a silently passing readiness row.
    isolate(tmp_path, monkeypatch)
    log = tmp_path / "argv.log"
    script = write_gh(tmp_path, "gh-argv", ARGV_LOGGER)
    monkeypatch.setenv("PACT_GH", str(script))
    monkeypatch.setenv("FAKE_GH_ARGV_LOG", str(log))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["github_readiness"]["state"] == "ready"
    calls = [line.split() for line in log.read_text(encoding="utf-8").splitlines()]
    assert calls == [
        ["auth", "status"],
        ["api", "--method", "GET", "/rate_limit", "--jq", ".rate.limit"],
    ], calls


def test_a_reachability_probe_exec_failure_is_unavailable(tmp_path: Path) -> None:
    # N1: the same cannot-execute failure must not say "unreachable" on one probe
    # and "unavailable" on the other.
    script = write_gh(tmp_path, "gh-bad-exec", "not a program\n")
    verdict, text = cli._github_reachability(str(script), 5.0)
    assert verdict == "unavailable"
    assert "could not be executed" in text


def _patch_reachability_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the reachability helper into its cannot-execute verdict."""

    def patched(_resolved: str, _timeout: float) -> tuple[str, str]:
        return "unavailable", "patched: gh api could not be executed"

    monkeypatch.setattr(cli, "_github_reachability", patched)


def test_a_reachability_unavailable_on_the_auth_fail_branch_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # N1-W: deleting this mapping branch used to leave the suite green. The auth
    # probe fails, then the (patched) reachability verdict is "unavailable": the
    # row must say unavailable, not fall through to unreachable.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-auth-fail-for-unavailable", AUTH_PHRASE_ONLY)
    monkeypatch.setenv("PACT_GH", str(script))
    _patch_reachability_unavailable(monkeypatch)

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unavailable"
    assert "could not be executed" in readiness["reason"]
    assert github_warnings(payload) == [
        f"github readiness: unavailable -- {readiness['reason']}"
    ]


def test_a_reachability_unavailable_on_the_auth_pass_branch_reports_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # N1-W: the auth probe passes, then the (patched) reachability verdict is
    # "unavailable": the row must still say unavailable.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-auth-pass-for-unavailable", AUTH_PASS_MINIMAL)
    monkeypatch.setenv("PACT_GH", str(script))
    _patch_reachability_unavailable(monkeypatch)

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unavailable"
    assert "could not be executed" in readiness["reason"]
    assert github_warnings(payload) == [
        f"github readiness: unavailable -- {readiness['reason']}"
    ]


def test_missing_credentials_is_unauthenticated_and_records_unverified_reachability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # gh's client-side refusal decides the auth axis (no credentials at all);
    # reachability was never tested, and the reason says so instead of guessing.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-no-credentials", NO_CREDENTIALS)
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unauthenticated"
    assert "reachability was not tested" in readiness["reason"]
    assert "gh auth login" in readiness["reason"]
    assert len(github_warnings(payload)) == 1


def test_a_non_utf8_gh_output_does_not_crash_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S2: strict decoding used to raise UnicodeDecodeError out of the doctor, a
    # hard error where the row promises warning-class.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-non-utf8", NON_UTF8)
    monkeypatch.setenv("PACT_GH", str(script))

    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    payload = json.loads(captured.out)
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unreachable"
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err
    assert len(github_warnings(payload)) == 1


def test_an_unexecutable_probe_path_is_sanitized_and_reported_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # N1: an executable file that cannot exec feeds str(exc) into the reason; the
    # path carries an ESC byte here, and the reason must not.
    isolate(tmp_path, monkeypatch)
    script = write_gh(tmp_path, "gh-\x1b[31mbad", "not a program\n")
    monkeypatch.setenv("PACT_GH", str(script))

    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    readiness = payload["github_readiness"]
    assert readiness["state"] == "unavailable"
    assert "could not be executed" in readiness["reason"]
    assert "\x1b" not in readiness["reason"]


def test_the_default_command_path_is_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # N2: the production default branch (PACT_GH unset or blank -> "gh") was
    # hidden by the suite-wide autouse pin; witness it explicitly.
    isolate(tmp_path, monkeypatch)
    monkeypatch.delenv("PACT_GH", raising=False)
    seen: list[str] = []

    def spy(command: str = "gh", **_kwargs: object) -> dict[str, str]:
        seen.append(command)
        return {"state": "ready", "command": command, "reason": "spy default"}

    monkeypatch.setattr(cli, "_github_readiness", spy)
    cli.main(["doctor", "--json"])
    capsys.readouterr()
    assert seen == ["gh"]

    monkeypatch.setenv("PACT_GH", "   ")
    cli.main(["doctor", "--json"])
    capsys.readouterr()
    assert seen == ["gh", "gh"]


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


def test_the_bridge_never_names_the_readiness_key_or_env_override() -> None:
    """A two-literal grep, stated for what it is.

    It proves the bridge sources never name the readiness payload key or the
    PACT_GH override, and that no other Python module references the probe. It
    does not prove that no bridge decision *consults* the row -- it proves there
    is no textual path to it at all, which is the check a grep can make.
    """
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
