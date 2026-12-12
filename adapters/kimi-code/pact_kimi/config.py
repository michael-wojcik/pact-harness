from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


class ConfigError(ValueError):
    pass


HOST_TIMEOUT_S = 20.0
HOST_MARGIN_S = 1.0


@dataclass(frozen=True, slots=True)
class HostConfig:
    python: str
    plugin_root: Path
    state_root: Path
    socket_path: Path
    mode: str
    timeout_s: float
    start_timeout_s: float
    main_agent: str | None = None
    max_input_bytes: int = 1024 * 1024
    max_response_bytes: int = 8 * 1024 * 1024

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "HostConfig":
        values = os.environ if env is None else env
        python = values.get("PACT_PYTHON") or sys.executable
        if not python:
            raise ConfigError("PACT_PYTHON is unavailable")
        plugin_root = _absolute_directory(values.get("PACT_PLUGIN_ROOT"), "PACT_PLUGIN_ROOT")
        state_root = _absolute_path(values.get("PACT_HOME"), "PACT_HOME")
        socket_text = values.get("PACT_KIMI_SOCKET")
        socket_path = (
            _absolute_path(socket_text, "PACT_KIMI_SOCKET")
            if socket_text
            else state_root / "pact-harness" / "kimi-code-worker.sock"
        )
        try:
            relative_socket = socket_path.relative_to(state_root)
        except ValueError as exc:
            raise ConfigError("PACT_KIMI_SOCKET must be contained by PACT_HOME") from exc
        if ".." in relative_socket.parts:
            raise ConfigError("PACT_KIMI_SOCKET must not contain parent components")
        try:
            socket_path.resolve(strict=False).relative_to(state_root.resolve(strict=False))
        except ValueError as exc:
            raise ConfigError("PACT_KIMI_SOCKET canonically escapes PACT_HOME") from exc
        if len(os.fsencode(socket_path)) >= 100:
            raise ConfigError("PACT_KIMI_SOCKET is too long for a Unix socket")
        mode = values.get("PACT_KIMI_MODE", "shadow")
        if mode not in {"shadow", "enforce"}:
            raise ConfigError("PACT_KIMI_MODE must be shadow or enforce")
        timeout_s = _number(values.get("PACT_KIMI_TIMEOUT_S"), 15.0, "PACT_KIMI_TIMEOUT_S")
        start_timeout_s = _number(
            values.get("PACT_KIMI_START_TIMEOUT_S"),
            min(10.0, timeout_s),
            "PACT_KIMI_START_TIMEOUT_S",
        )
        if start_timeout_s > timeout_s:
            raise ConfigError("PACT_KIMI_START_TIMEOUT_S exceeds PACT_KIMI_TIMEOUT_S")
        main_agent = values.get("PACT_KIMI_MAIN_AGENT") or None
        if main_agent is not None and not isinstance(main_agent, str):
            raise ConfigError("PACT_KIMI_MAIN_AGENT must be a string")
        if main_agent not in {None, "pact-orchestrator", "pact-harness:pact-orchestrator"}:
            raise ConfigError("PACT_KIMI_MAIN_AGENT must be pact-orchestrator when set")
        return cls(
            python=python,
            plugin_root=plugin_root,
            state_root=state_root,
            socket_path=socket_path,
            mode=mode,
            timeout_s=timeout_s,
            start_timeout_s=start_timeout_s,
            main_agent=main_agent,
        )


def _absolute_path(value: str | None, name: str) -> Path:
    if not value:
        raise ConfigError(f"{name} is required")
    path = Path(value)
    if not path.is_absolute():
        raise ConfigError(f"{name} must be absolute")
    return path


def _absolute_directory(value: str | None, name: str) -> Path:
    path = _absolute_path(value, name)
    if not path.is_dir():
        raise ConfigError(f"{name} is not a readable directory")
    return path


def _number(value: str | None, default: float, name: str) -> float:
    try:
        number = default if value is None else float(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be numeric") from exc
    if not 0.1 <= number <= HOST_TIMEOUT_S - HOST_MARGIN_S:
        raise ConfigError(f"{name} must leave at least {HOST_MARGIN_S:g}s before the 20s host timeout")
    return number


def scrubbed_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    values = dict(os.environ if env is None else env)
    values.pop("KIMI_CODE_SESSION_ID", None)
    values.pop("KIMI_CODE_WORKSPACE_ID", None)
    values["PACT_ADAPTER"] = "kimi-code"
    values["PYTHONDONTWRITEBYTECODE"] = "1"
    values["PYTHONUNBUFFERED"] = "1"
    return values
