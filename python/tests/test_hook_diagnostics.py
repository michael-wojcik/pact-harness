"""A failing hook must be diagnosable: its stderr reaches the runtime diagnostic.

The bug this binds: a hook child that exits non-zero used to surrender only the
exit code ("hook exited 1"), so a post-hoc failure such as the observed
`session_init` exit 1 was unrecoverable -- the traceback that explains it was
captured by the launcher and then discarded by the decoder. A diagnostic that
does not survive the decode boundary is not a diagnostic.

The bound is load-bearing too: hook stderr is untrusted and unbounded, so only
its tail may be carried, and the emitted diagnostic must stay inside a stated
character budget.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pact_harness.contract import EventV1, SessionRef
from pact_harness.engine import fold
from pact_harness.runtime.abi import run_hook
from pact_harness.runtime.decode import (
    STDERR_TAIL_CHARS,
    STDERR_TRUNCATION_MARKER,
    decode_hook_output,
)
from pact_harness.runtime.registry import HookRegistration

#: A child interpreter needs almost nothing; only PATH/HOME are kept so a
#: platform python still starts without inheriting the session's hook env.
_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "HOME": os.environ.get("HOME", "/tmp"),
}

#: What the decoder emits before the stderr tail: `f"hook exited {code!r}"`.
_EXIT_PREFIX = "hook exited 1: "


def _registration(script: Path) -> HookRegistration:
    return HookRegistration(
        event="SessionStart",
        group_index=0,
        command_index=0,
        matcher=None,
        script=script,
        hook="session_init",
        timeout_s=None,
        async_=False,
    )


def _run_hook(tmp_path: Path, body: str):
    """Write a real hook script, run it as a real child, decode its result."""
    script = tmp_path / "hook_under_test.py"
    script.write_text(body, encoding="utf-8")
    return run_hook(_registration(script), b"{}", env=_ENV, python=sys.executable)


def _event() -> EventV1:
    return EventV1(
        id="evt-1",
        kind="agent.start",
        at="2026-12-08T00:00:00Z",
        adapter="test",
        session=SessionRef(id="sess-1", cwd="/tmp"),
    )


def test_traceback_from_a_failing_hook_reaches_the_diagnostic(tmp_path: Path) -> None:
    run = _run_hook(tmp_path, "raise RuntimeError('frame-broke-7c1')\n")

    assert run.result.exit == 1
    assert run.decoded.directives[0].kind == "hook_error"
    assert run.decoded.directives[0].stage == "exit"

    message = run.decoded.problem or ""
    assert "Traceback (most recent call last)" in message
    assert "RuntimeError: frame-broke-7c1" in message
    assert message != "hook exited 1"

    # The engine's own surface must carry it -- a host only ever sees the fold.
    folded = fold((run,), _event())
    assert folded[0].kind == "notify"
    assert "frame-broke-7c1" in (folded[0].text or "")


def test_clean_hook_stderr_adds_no_diagnostic_noise(tmp_path: Path) -> None:
    run = _run_hook(tmp_path, "import sys\nsys.stderr.write('harmless note\\n')\n")

    assert run.result.exit == 0
    assert run.result.stderr != b""
    assert run.decoded.problem is None
    assert [directive.kind for directive in run.decoded.directives] == ["silent"]


def test_oversized_stderr_is_truncated_to_the_bound(tmp_path: Path) -> None:
    body = (
        "import sys\n"
        "sys.stderr.write('HEADMARK' + 'A' * 5000 + 'TAILMARK-END')\n"
        "raise SystemExit(1)\n"
    )
    run = _run_hook(tmp_path, body)

    message = run.decoded.problem or ""
    assert run.result.exit == 1

    # Only the tail survives, the head does not.
    assert "TAILMARK-END" in message
    assert "HEADMARK" not in message
    assert STDERR_TRUNCATION_MARKER in message
    assert message.count("A") <= STDERR_TAIL_CHARS

    budget = len(_EXIT_PREFIX) + len(STDERR_TRUNCATION_MARKER) + 1 + STDERR_TAIL_CHARS
    assert len(message) <= budget
    assert run.decoded.directives[0].message == message


def test_timeout_carries_the_stderr_tail_under_the_same_bound() -> None:
    # A timed-out child has no exit code; its last stderr is the only clue.
    tailed = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"TimeoutError: frame-broke-9d2",
        timed_out=True,
    )
    message = tailed.problem or ""
    assert message == "hook timed out: TimeoutError: frame-broke-9d2"
    assert tailed.directives[0].kind == "hook_error"
    assert tailed.directives[0].message == message

    oversized = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"HEADMARK" + b"A" * 5000 + b"TAILMARK-END",
        timed_out=True,
    )
    big = oversized.problem or ""
    assert "TAILMARK-END" in big
    assert "HEADMARK" not in big
    assert STDERR_TRUNCATION_MARKER in big
    budget = len("hook timed out: ") + len(STDERR_TRUNCATION_MARKER) + 1 + STDERR_TAIL_CHARS
    assert len(big) <= budget

    bare = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"",
        timed_out=True,
    )
    assert bare.problem == "hook timed out"
