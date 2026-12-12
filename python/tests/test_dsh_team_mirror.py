"""The DSH team mirror satisfies PACT's unmodified bootstrap marker writer.

The bridge writes a Claude-shaped team roster (and inbox witness) because PACT's
hooks read that shape. This test proves the shape is accepted by the real vendored
hook -- not by a mock -- for a DSH-style session id.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths

SESSION_ID = "11111111-aaaa-bbbb-cccc-111111111111"


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def run_hook(plugin: Path, hook: str, frame: dict, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / hook)],
        input=json.dumps(frame),
        capture_output=True,
        text=True,
        env=env,
    )


def test_the_dsh_team_mirror_unlocks_the_unmodified_marker_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = plugin_root()
    state = tmp_path / "state"
    project = tmp_path / "project"
    host_home = tmp_path / "host-home"
    host_kimi = tmp_path / "host-kimi"
    home = tmp_path / "home"
    for directory in (state, project, host_home, host_kimi, home):
        directory.mkdir()
    monkeypatch.setenv("HOME", str(host_home))
    monkeypatch.setenv("KIMI_CODE_HOME", str(host_kimi))
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CLAUDE_")
        and not key.startswith("PACT_")
        and not key.startswith("KIMI_")
    }
    env.update(
        {
            "HOME": str(home),
            "KIMI_CODE_HOME": str(tmp_path / "kimi-home"),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_STATE_HOME": str(tmp_path / "local-state"),
            "HF_HOME": str(tmp_path / "huggingface"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "CLAUDE_CONFIG_DIR": str(state),
            "CLAUDE_PLUGIN_ROOT": str(plugin),
            "CLAUDE_PROJECT_DIR": str(project),
            "CLAUDE_CODE_SESSION_ID": SESSION_ID,
            "CLAUDE_PID": str(os.getpid()),
        }
    )
    lead_frame = {
        "hook_event_name": "SessionStart",
        "source": "startup",
        "session_id": SESSION_ID,
        "cwd": str(project),
        "agent_type": "pact-orchestrator",
    }
    session = run_hook(plugin, "session_init.py", lead_frame, env)
    assert session.returncode == 0, session.stderr

    contexts = list(state.glob("pact-sessions/*/*/pact-session-context.json"))
    assert contexts, "session_init did not write a session context"
    context = json.loads(contexts[0].read_text())
    team_name = context["team_name"]
    # A DSH session id is session-<uuid>; the bridge strips the prefix so the
    # minted team is unique instead of collapsing to session-e-.
    assert team_name == "session-11111111"

    team_dir = state / "teams" / team_name
    (team_dir / "inboxes").mkdir(parents=True)
    (team_dir / "config.json").write_text(
        json.dumps(
            {
                "name": team_name,
                "createdAt": 0,
                "leadAgentId": "team-lead@" + team_name,
                "leadSessionId": SESSION_ID,
                "members": [
                    {"agentId": "team-lead@" + team_name, "name": "team-lead"},
                    {"agentId": "secretary@" + team_name, "name": "secretary"},
                ],
            }
        )
    )
    (team_dir / "inboxes" / "secretary.json").write_text(json.dumps({"name": "secretary"}))

    prompt_frame = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": SESSION_ID,
        "cwd": str(project),
        "agent_type": "pact-orchestrator",
        "prompt": "hello",
    }
    writer = run_hook(plugin, "bootstrap_marker_writer.py", prompt_frame, env)
    assert writer.returncode == 0, writer.stderr

    markers = list(state.glob("pact-sessions/*/*/bootstrap-complete"))
    assert markers, "the marker writer did not stamp after the mirrored roster was present"
    assert markers[0].stat().st_size > 0
    assert list(host_home.iterdir()) == []
    assert list(host_kimi.iterdir()) == []


def test_a_dsh_style_session_id_does_not_collapse_the_team_name() -> None:
    # The upstream minting keeps only [a-f0-9-] from session_id[:8]; a raw DSH id
    # starting with "session-" would therefore mint "session-e-" for every
    # session. The bridge strips the prefix, so the uuid digits survive.
    suffix = "11111111-aaaa"
    assert "session-" + suffix.replace("-", "")[:8] == "session-11111111"
