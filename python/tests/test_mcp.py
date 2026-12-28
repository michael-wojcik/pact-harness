"""The MCP adapter: protocol handling, tools, and the honest advisory claim."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.mcp.server import McpServer
from pact_harness.mcp.tools import TOOL_DEFINITIONS, ToolOptions, call_tool


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    env = {"PACT_PLUGIN_ROOT": os.environ["PACT_PLUGIN_ROOT"]} if os.environ.get("PACT_PLUGIN_ROOT") else {}
    candidate = paths.resolve_plugin_root(env=env, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


@pytest.fixture()
def options(tmp_path: Path) -> ToolOptions:
    return ToolOptions(adapter_id="mcp", plugin_root=plugin_root(), state_root=tmp_path / "state")


@pytest.fixture()
def server(options: ToolOptions) -> McpServer:
    return McpServer(options=options)


def test_initialize_returns_the_default_version(server: McpServer) -> None:
    response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert response["id"] == 1
    result = response["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["serverInfo"]["name"] == "pact-harness"
    assert "tools" in result["capabilities"]
    assert "advisory" in result["instructions"]


def test_initialize_echoes_a_supported_version(server: McpServer) -> None:
    response = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    )
    assert response["result"]["protocolVersion"] == "2025-06-18"


def test_initialize_falls_back_on_an_unknown_version(server: McpServer) -> None:
    response = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}
    )
    assert response["result"]["protocolVersion"] == "2024-11-05"


def test_notifications_get_no_response(server: McpServer) -> None:
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/something-else"}) is None


def test_ping(server: McpServer) -> None:
    assert server.handle({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}


def test_tools_are_listed_with_schemas(server: McpServer) -> None:
    response = server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = response["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "pact_event",
        "pact_gate",
        "pact_journal_append",
        "pact_journal_read",
        "pact_memory_save",
        "pact_memory_search",
        "pact_memory_status",
        "pact_status",
        "pact_team_create",
        "pact_team_get",
        "pact_member_add",
        "pact_member_remove",
        "pact_task_create",
        "pact_task_update",
        "pact_task_list",
        "pact_task_get",
        "pact_message_send",
        "pact_message_list",
        "pact_message_ack",
    }
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
    assert TOOL_DEFINITIONS == tools
    assert len(tools) == 19


def test_status_reports_t0_and_the_registry(
    server: McpServer, pin, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    response = server.handle(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "pact_status", "arguments": {}}}
    )
    result = response["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert payload["adapter"] == "mcp"
    assert payload["tier"] == "T0"
    assert payload["advisory"] is True
    assert payload["hook_registry"]["registrations"] == 35
    assert payload["pact"]["version"] == pin.pact_version

    # Direct ToolOptions alias normalization in mcp/tools.py (S2):
    # "agy" -> "antigravity" (T2, non-advisory) and "generic" -> "mcp" (T0, advisory),
    # including state_root resolution when state_root=None.
    from pact_harness.mcp import tools as mcp_tools

    monkeypatch.setenv("PACT_HOME", str(server.options.state_root))
    observed_adapters: list[str | None] = []
    real_resolve_state_root = mcp_tools.resolve_state_root

    def _spy_state_root(*, adapter: str | None, **kwargs):
        observed_adapters.append(adapter)
        return real_resolve_state_root(adapter=adapter, **kwargs)

    monkeypatch.setattr(mcp_tools, "resolve_state_root", _spy_state_root)

    agy_res = call_tool(
        "pact_status",
        {},
        ToolOptions(adapter_id="agy", plugin_root=server.options.plugin_root, state_root=None),
    )
    assert agy_res["isError"] is False
    agy_payload = json.loads(agy_res["content"][0]["text"])
    assert agy_payload["adapter"] == "antigravity"
    assert agy_payload["tier"] == "T2"
    assert agy_payload["advisory"] is False

    generic_res = call_tool(
        "pact_status",
        {},
        ToolOptions(adapter_id="generic", plugin_root=server.options.plugin_root, state_root=None),
    )
    assert generic_res["isError"] is False
    generic_payload = json.loads(generic_res["content"][0]["text"])
    assert generic_payload["adapter"] == "mcp"
    assert generic_payload["tier"] == "T0"
    assert generic_payload["advisory"] is True
    assert observed_adapters == ["antigravity", "mcp"]

    # Cold-S1/S2: direct hermetic coverage for _memory, _journal, _config, and _evaluate_event
    # with state_root=None and both adapter_id="agy" and adapter_id=None (defaulting to "mcp").
    none_res = call_tool(
        "pact_status",
        {},
        ToolOptions(adapter_id=None, plugin_root=server.options.plugin_root, state_root=None),  # type: ignore[arg-type]
    )
    assert none_res["isError"] is False
    none_payload = json.loads(none_res["content"][0]["text"])
    assert none_payload["adapter"] == "mcp"
    assert none_payload["tier"] == "T0"

    observed_adapters.clear()
    observed_config: list[str] = []
    observed_get_adapter: list[str] = []
    real_config_for = mcp_tools.config_for
    real_get_adapter = mcp_tools.get_adapter

    def _spy_config_for(*args, **kwargs):
        observed_config.append(kwargs["adapter_id"])
        return real_config_for(*args, **kwargs)

    def _spy_get_adapter(adapter_id: str):
        observed_get_adapter.append(adapter_id)
        return real_get_adapter(adapter_id)

    monkeypatch.setattr(mcp_tools, "config_for", _spy_config_for)
    monkeypatch.setattr(mcp_tools, "get_adapter", _spy_get_adapter)

    gate_cwd = tmp_path / "gate-cwd"
    gate_cwd.mkdir()
    for raw_adapter, expected, expected_banner in (
        ("agy", "antigravity", mcp_tools._NATIVE_HOOKS_GATE_BANNER),
        (None, "mcp", mcp_tools._ADVISORY_GATE_BANNER),
    ):
        opts = ToolOptions(adapter_id=raw_adapter, plugin_root=server.options.plugin_root, state_root=None)  # type: ignore[arg-type]
        _ = mcp_tools._memory(opts)
        _ = mcp_tools._journal(opts)
        cfg = mcp_tools._config(opts)
        assert cfg.adapter_id == expected
        gate_res = call_tool(
            "pact_gate",
            {
                "tool": {"canonical": "Read", "native": "read_file", "input": {"Path": str(gate_cwd / "x")}},
                "session": {"id": "sess-s2", "cwd": str(gate_cwd)},
            },
            opts,
        )
        assert gate_res["isError"] is False
        assert expected_banner in gate_res["content"][0]["text"]
    assert observed_adapters == ["antigravity", "antigravity", "mcp", "mcp"]
    assert observed_config == ["antigravity", "antigravity", "mcp", "mcp"]
    assert observed_get_adapter == ["antigravity", "antigravity", "mcp", "mcp"]

    # Cold-r3-N1: McpServer(adapter_id="agy") matches "antigravity" initialize + tools/list identically.
    agy_server = McpServer(
        options=ToolOptions(
            adapter_id="agy",
            plugin_root=server.options.plugin_root,
            state_root=server.options.state_root,
        )
    )
    ag_server = McpServer(
        options=ToolOptions(
            adapter_id="antigravity",
            plugin_root=server.options.plugin_root,
            state_root=server.options.state_root,
        )
    )
    agy_init = agy_server.handle({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}})
    ag_init = ag_server.handle({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}})
    assert agy_init == ag_init
    assert "native platform hooks enforce active PACT gates" in agy_init["result"]["instructions"]
    agy_list = agy_server.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
    ag_list = ag_server.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
    assert agy_list == ag_list
    assert len(agy_list["result"]["tools"]) == 19
    by_name = {tool["name"]: tool["description"] for tool in agy_list["result"]["tools"]}
    assert "native platform hooks" in by_name["pact_gate"]
    assert "native platform hooks" in by_name["pact_event"]

    # Cold-r4-N1: non-str/non-None adapter_id fails closed with TypeError (never defaults to "mcp").
    bad_opts = ToolOptions(adapter_id=123, plugin_root=server.options.plugin_root, state_root=None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="adapter_id must be a str or None"):
        mcp_tools._normalized_adapter_id(bad_opts)
    bad_res = call_tool("pact_status", {}, bad_opts)
    assert bad_res["isError"] is True
    assert "TypeError" in bad_res["content"][0]["text"]


def test_event_evaluates_a_real_frame(server: McpServer) -> None:
    event = {
        "v": 1,
        "id": "evt_mcp_test",
        "kind": "tool.pre",
        "at": "2026-11-24T12:00:00Z",
        "adapter": "mcp",
        "session": {"id": "sess-mcp", "cwd": str(Path.cwd())},
        "actor": {"role": "unknown"},
        "tool": {"canonical": "Read", "native": "read", "input": {"file_path": "/tmp/x"}},
    }
    response = server.handle(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "pact_event", "arguments": {"event": event}}}
    )
    result = response["result"]
    assert result["isError"] is False
    envelope = json.loads(result["content"][0]["text"])
    assert envelope["v"] == 1
    assert envelope["meta"]["adapter"] == "mcp"
    assert envelope["directives"]


def test_gate_refuses_a_force_push_and_says_it_is_advisory(server: McpServer) -> None:
    root = paths.find_harness_root()
    response = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "pact_gate",
                "arguments": {
                    "tool": {"canonical": "Bash", "native": "bash", "input": {"command": "git push --force origin main"}},
                    "session": {"id": "sess-mcp", "cwd": str(root)},
                },
            },
        }
    )
    text = response["result"]["content"][0]["text"]
    assert text.startswith("DENY (merge_guard_pre)")
    assert "Advisory only" in text


def test_an_unknown_tool_is_an_error_result(server: McpServer) -> None:
    response = server.handle(
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
    )
    assert response["result"]["isError"] is True
    assert "unknown tool" in response["result"]["content"][0]["text"]


def test_invalid_params_are_a_protocol_error(server: McpServer) -> None:
    response = server.handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": "nope"})
    assert response["error"]["code"] == -32602


def test_an_unknown_method_is_a_protocol_error(server: McpServer) -> None:
    response = server.handle({"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
    assert response["error"]["code"] == -32601


def test_the_serve_loop_answers_requests_and_survives_bad_input(server: McpServer) -> None:
    source = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                "{not json",
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            ]
        )
        + "\n"
    )
    sink = io.StringIO()
    assert server.serve(source, sink) == 0
    lines = [json.loads(line) for line in sink.getvalue().splitlines()]
    assert len(lines) == 3
    assert lines[0]["result"]["serverInfo"]["name"] == "pact-harness"
    assert lines[1]["error"]["code"] == -32700
    assert len(lines[2]["result"]["tools"]) == 19


def test_the_server_runs_as_a_process(tmp_path: Path) -> None:
    root = plugin_root()
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pact_harness",
            "mcp",
            "serve",
            "--plugin-root",
            str(root),
            "--state-root",
            str(tmp_path / "state"),
        ],
        input="\n".join(json.dumps(message) for message in messages) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    responses = [json.loads(line) for line in completed.stdout.splitlines()]
    assert responses[0]["result"]["protocolVersion"] == "2024-11-05"
    assert len(responses[1]["result"]["tools"]) == 19
