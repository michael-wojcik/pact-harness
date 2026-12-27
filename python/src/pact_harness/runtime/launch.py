"""Run one hook as a child process.

Hooks are invoked exactly as Claude Code invokes them: a fresh interpreter, the
frame on stdin, the decision on stdout or in the exit code. Running them in
process would be faster and wrong, because a hook calls sys.exit, reads stdin
directly, and holds module-level state that assumes one frame per process.

Latency is the accepted cost. On the machine this harness was specified on, a
representative hook ran in 0.31 s and the slowest measured in 0.63 s.
"""

from __future__ import annotations

import math
import os
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Maximum allowed per-hook timeout in seconds (must stay >= vendored hooks.json max 600s).
MAX_HOOK_TIMEOUT_S = 3600.0


def validate_hook_timeout(raw: Any) -> float | None:
    """Validate optional hook ``timeout_s`` in ``(0, MAX_HOOK_TIMEOUT_S]`` (SSOT across launch/registry/warm)."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(
            f"invalid timeout_s: expected positive finite number <= {MAX_HOOK_TIMEOUT_S:g}s"
        )
    try:
        value = float(raw)
    except OverflowError as exc:
        raise ValueError(
            f"invalid timeout_s: expected positive finite number <= {MAX_HOOK_TIMEOUT_S:g}s"
        ) from exc
    if not math.isfinite(value) or value <= 0 or value > MAX_HOOK_TIMEOUT_S:
        raise ValueError(
            f"invalid timeout_s: expected positive finite number <= {MAX_HOOK_TIMEOUT_S:g}s"
        )
    return value


def _check_launch_text(
    value: object,
    *,
    field: str,
    allow_pathlike: bool = False,
    allow_bytes: bool = False,
) -> None:
    """Validate one launch text/path parameter for type and embedded NUL bytes.

    Raw values are never interpolated into error messages so secret environment
    values cannot leak into diagnostics.
    """
    raw: object = value
    if allow_pathlike and isinstance(value, os.PathLike):
        try:
            raw = os.fspath(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid {field}: {exc}") from exc
    if isinstance(raw, str):
        if "\x00" in raw:
            raise ValueError(f"embedded null byte in {field}")
        return
    if allow_bytes and isinstance(raw, bytes):
        if b"\x00" in raw:
            raise ValueError(f"embedded null byte in {field}")
        return
    expected = "str or PathLike" if allow_pathlike else "str"
    raise ValueError(f"invalid {field}: expected {expected}, got {type(value).__name__}")


def validate_launch_inputs(
    script: Any,
    *,
    env: Any,
    cwd: Any = None,
    python: Any = None,
) -> None:
    """Validate hook launch inputs consistently across cold and forked transports.

    Checks ``script``, ``cwd`` (when not ``None``), ``env`` (mapping keys and
    values), and ``python`` (when not ``None``) in deterministic order so Python
    3.12+ cold ``subprocess.run`` and ``warm.run_forked`` report identical
    ``ValueError`` messages without leaking raw environment values.
    """
    _check_launch_text(script, field="script", allow_pathlike=True, allow_bytes=True)
    if cwd is not None:
        _check_launch_text(cwd, field="cwd", allow_pathlike=True, allow_bytes=True)
    if not isinstance(env, Mapping):
        raise ValueError(f"invalid env: expected Mapping, got {type(env).__name__}")
    for key, val in env.items():
        _check_launch_text(key, field="env key", allow_pathlike=False, allow_bytes=False)
        _check_launch_text(val, field="env value", allow_pathlike=False, allow_bytes=False)
    if python is not None:
        _check_launch_text(python, field="python", allow_pathlike=True, allow_bytes=True)


def hook_name_for(script: Any) -> str:
    """Return the hook stem for ``Path``, ``str``, ``bytes``, or ``PathLike`` scripts."""
    try:
        raw = os.fspath(script)
    except (TypeError, ValueError):
        return str(script)
    if isinstance(raw, (str, bytes)):
        return Path(os.fsdecode(raw)).stem
    return str(script)


@dataclass(frozen=True, slots=True)
class HookResult:
    """The complete outcome of one hook process."""

    hook: str
    script: Path
    exit: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    timed_out: bool = False
    launch_error: str | None = None

    @property
    def stdout_text(self) -> str:
        """stdout decoded for diagnostics."""
        return self.stdout.decode("utf-8", errors="replace")

    @property
    def stderr_text(self) -> str:
        """stderr decoded for diagnostics."""
        return self.stderr.decode("utf-8", errors="replace")


def launch_hook(
    script: Path,
    stdin: bytes,
    *,
    env: Mapping[str, str],
    python: str = "python3",
    timeout_s: float | None = None,
    cwd: str | None = None,
) -> HookResult:
    """Execute one hook and capture everything it produced."""
    started = time.monotonic()
    hook_name = hook_name_for(script)
    try:
        validate_launch_inputs(script, env=env, cwd=cwd, python=python)
        effective_timeout = validate_hook_timeout(timeout_s)
        script_fs = os.fspath(script)
        python_fs = os.fspath(python)
        cwd_fs = os.fspath(cwd) if cwd is not None else None
        cwd_arg = cwd_fs if cwd_fs else None
        completed = subprocess.run(
            [python_fs, script_fs],
            input=stdin,
            capture_output=True,
            env=dict(env),
            cwd=cwd_arg,
            timeout=effective_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return HookResult(
            hook=hook_name,
            script=script,
            exit=None,
            stdout=exc.stdout or b"",
            stderr=exc.stderr or b"",
            duration_ms=elapsed,
            timed_out=True,
        )
    except (OSError, ValueError) as exc:
        # Match warm.run_forked() parity: pre-launch validation and subprocess.run
        # raise ValueError on embedded NUL bytes or invalid launch types, which
        # must surface as launch_error rather than escaping unhandled.
        elapsed = int((time.monotonic() - started) * 1000)
        return HookResult(
            hook=hook_name,
            script=script,
            exit=None,
            stdout=b"",
            stderr=b"",
            duration_ms=elapsed,
            launch_error=str(exc).strip() or "hook launch failed",
        )
    elapsed = int((time.monotonic() - started) * 1000)
    return HookResult(
        hook=hook_name,
        script=script,
        exit=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_ms=elapsed,
    )
