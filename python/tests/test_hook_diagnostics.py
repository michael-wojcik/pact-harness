"""A failing hook must be diagnosable: its stderr reaches the runtime diagnostic.

The bug this binds: a hook child that exits non-zero used to surrender only the
exit code ("hook exited 1"), so a post-hoc failure such as the observed
`session_init` exit 1 was unrecoverable -- the traceback that explains it was
captured by the launcher and then discarded by the decoder. A diagnostic that
does not survive the decode boundary is not a diagnostic.

The split is load-bearing, not cosmetic. `DecodedHook.problem` stays the bare
outcome sentence ("hook exited 1" / "hook timed out"), while the stderr tail
rides the hook_error directive's message. engine.evaluate() substring-matches
`problem` for "no file_path" to classify a gate skip (engine.py:229-233), so a
traceback that merely quotes that phrase must not be able to fake a skip.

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
    STDERR_UNTRUSTED_MARKER,
    UNTERMINATED_CONTROL_MARKER,
    _strip_format_controls,
    decode_hook_output,
    sanitize_directive_text,
    sanitize_stream_text,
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


def _registration(script: Path, timeout_s: float | None = None) -> HookRegistration:
    return HookRegistration(
        event="SessionStart",
        group_index=0,
        command_index=0,
        matcher=None,
        script=script,
        hook="session_init",
        timeout_s=timeout_s,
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

    # The classifier input stays bare; the diagnosis rides the directive.
    assert run.decoded.problem == "hook exited 1"

    message = run.decoded.directives[0].message or ""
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

    assert run.result.exit == 1
    assert run.decoded.problem == "hook exited 1"

    message = run.decoded.directives[0].message or ""

    # Only the tail survives, the head does not.
    assert "TAILMARK-END" in message
    assert "HEADMARK" not in message
    assert STDERR_TRUNCATION_MARKER in message
    assert message.count("A") <= STDERR_TAIL_CHARS

    budget = (
        len(_EXIT_PREFIX)
        + len(STDERR_UNTRUSTED_MARKER)
        + 1
        + len(STDERR_TRUNCATION_MARKER)
        + 1
        + STDERR_TAIL_CHARS
    )
    assert len(message) <= budget

    # LITERAL pin, independent of STDERR_TAIL_CHARS: an implementation that
    # keeps the constant at 2000 but slices a different amount cannot pass this.
    # The structure is '<problem>: [untrusted hook stderr]\n[truncation
    # marker]\n<body>'; parse explicitly so the body is unambiguous.
    _prefix, labelled = message.split(f"{STDERR_UNTRUSTED_MARKER}\n", 1)
    marker_line, body_text = labelled.split("\n", 1)
    assert STDERR_TRUNCATION_MARKER in marker_line
    assert len(body_text) == 2000
    assert body_text.endswith("TAILMARK-END")
    assert "last 2000" in message


def test_surfaced_stderr_is_sanitized_and_labelled() -> None:
    decoded = decode_hook_output(
        hook="session_init",
        exit_code=1,
        stdout=b"",
        stderr=b"\x1b[31mred error\x1b[0m\r\n\twrapped\tline\nplain\n",
    )

    # The bare problem sentence is untouched; the diagnostic is sanitized.
    assert decoded.problem == "hook exited 1"
    message = decoded.directives[0].message or ""
    assert "\x1b" not in message
    assert "\r" not in message
    assert "red error" in message
    assert "\t" in message
    assert "\n" in message
    assert STDERR_UNTRUSTED_MARKER in message

    # The bound applies to the SANITIZED text (escape bytes are not carried).
    oversized = decode_hook_output(
        hook="session_init",
        exit_code=1,
        stdout=b"",
        stderr=b"\x1b[31m" + b"A" * 5000 + b"\x1b[0m",
    )
    big = oversized.directives[0].message or ""
    assert oversized.problem == "hook exited 1"
    assert big.count("A") <= STDERR_TAIL_CHARS
    budget = (
        len(_EXIT_PREFIX)
        + len(STDERR_UNTRUSTED_MARKER)
        + 1
        + len(STDERR_TRUNCATION_MARKER)
        + 1
        + STDERR_TAIL_CHARS
    )
    assert len(big) <= budget
    assert STDERR_UNTRUSTED_MARKER in big


def test_exit_two_refusal_reason_from_stderr_is_sanitized_and_labelled() -> None:
    decoded = decode_hook_output(
        hook="dispatch_gate",
        exit_code=2,
        stdout=b"",
        stderr=b"\x1b[31mblocked\r by gate\x1b[0m",
    )

    assert decoded.directives[0].kind == "deny"
    reason = decoded.directives[0].reason or ""
    assert reason.startswith(STDERR_UNTRUSTED_MARKER)
    assert "blocked" in reason
    assert "by gate" in reason
    assert "\x1b" not in reason
    assert "\r" not in reason

    # The same sanitize-then-bound budget applies to a refusal reason.
    oversized = decode_hook_output(
        hook="dispatch_gate",
        exit_code=2,
        stdout=b"",
        stderr=b"A" * 5000,
    )
    big = oversized.directives[0].reason or ""
    assert big.startswith(STDERR_UNTRUSTED_MARKER)
    assert big.count("A") <= STDERR_TAIL_CHARS
    budget = (
        len(STDERR_UNTRUSTED_MARKER)
        + 1
        + len(STDERR_TRUNCATION_MARKER)
        + 1
        + STDERR_TAIL_CHARS
    )
    assert len(big) <= budget


def test_exit_zero_deny_without_reason_uses_sanitized_stderr() -> None:
    payload = (
        b'{"hookSpecificOutput": {"hookEventName": "PreToolUse", '
        b'"permissionDecision": "deny"}}'
    )
    decoded = decode_hook_output(
        hook="dispatch_gate",
        exit_code=0,
        stdout=payload,
        stderr=b"\x1b[1mnope\r\n\x1b[0m",
    )

    assert decoded.directives[0].kind == "deny"
    reason = decoded.directives[0].reason or ""
    assert reason.startswith(STDERR_UNTRUSTED_MARKER)
    assert "nope" in reason
    assert "\x1b" not in reason
    assert "\r" not in reason


def test_clean_stderr_refusal_reason_stays_clean() -> None:
    decoded = decode_hook_output(
        hook="dispatch_gate",
        exit_code=2,
        stdout=b"",
        stderr=b"secret detected",
    )

    reason = decoded.directives[0].reason or ""
    assert reason == f"{STDERR_UNTRUSTED_MARKER}\nsecret detected"


def test_traceback_before_escape_padding_survives_sanitize_then_bound() -> None:
    # The useful line comes FIRST and escape padding follows. Under
    # sanitize-then-bound the padding vanishes and the traceback is retained; a
    # bound-then-sanitize implementation would keep only escape bytes, sanitize
    # them to nothing and lose the diagnostic entirely.
    stderr = (
        b"Traceback (most recent call last):\n"
        b"RuntimeError: real-error-xyz\n"
        + b"\x1b[0m" * 3000
    )
    decoded = decode_hook_output(
        hook="session_init",
        exit_code=1,
        stdout=b"",
        stderr=stderr,
    )

    assert decoded.problem == "hook exited 1"
    message = decoded.directives[0].message or ""
    assert "RuntimeError: real-error-xyz" in message
    assert "\x1b" not in message
    assert STDERR_UNTRUSTED_MARKER in message
    # The sanitized text is short, so nothing was cut: the absence is asserted,
    # not tolerated.
    assert STDERR_TRUNCATION_MARKER not in message


def test_problem_stays_bare_while_the_diagnostic_carries_the_tail() -> None:
    # The gate-skip classifier's only input is `problem` (engine.py:229-233);
    # a traceback quoting the classifier's phrase must not poison it.
    poisoned = "KeyError: 'no file_path'"

    crashed = decode_hook_output(
        hook="worktree_guard",
        exit_code=1,
        stdout=b"",
        stderr=poisoned.encode("utf-8"),
    )
    assert crashed.problem == "hook exited 1"
    assert "no file_path" not in crashed.problem
    assert poisoned in (crashed.directives[0].message or "")

    timed_out = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=poisoned.encode("utf-8"),
        timed_out=True,
    )
    assert timed_out.problem == "hook timed out"
    assert "no file_path" not in timed_out.problem
    assert poisoned in (timed_out.directives[0].message or "")


def test_a_real_timed_out_child_carries_its_stderr_tail(tmp_path: Path) -> None:
    # End-to-end through the launcher: the child writes a marker, flushes, then
    # sleeps past timeout_s, so subprocess.TimeoutExpired hands back partial
    # stderr and the decoder must carry it. Contract: timed_out is True,
    # problem stays BARE, the tail rides the directive message.
    script = tmp_path / "sleepy_hook.py"
    script.write_text(
        "import sys\n"
        "import time\n"
        "sys.stderr.write('TimeoutError: frame-slept-1b2\\n')\n"
        "sys.stderr.flush()\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )

    # Ten-second margin: a loaded host must still complete startup + the
    # write+flush handshake before the timeout can kill the child, or the
    # partial stderr would be empty and the test would flake.
    run = run_hook(
        _registration(script, timeout_s=10.0),
        b"{}",
        env=_ENV,
        python=sys.executable,
    )

    assert run.result.timed_out is True
    assert run.decoded.problem == "hook timed out"
    message = run.decoded.directives[0].message or ""
    assert "TimeoutError: frame-slept-1b2" in message


def test_timeout_carries_the_stderr_tail_under_the_same_bound() -> None:
    # This proves the decode_hook_output seam (a synthetic timed-out decode),
    # not a real timed-out child: the launcher's partial-stderr capture is its
    # own path (launch.py TimeoutExpired -> HookResult.stderr).
    tailed = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"TimeoutError: frame-broke-9d2",
        timed_out=True,
    )
    message = tailed.directives[0].message or ""
    assert tailed.problem == "hook timed out"
    assert message.startswith(f"hook timed out: {STDERR_UNTRUSTED_MARKER}")
    assert message.endswith("TimeoutError: frame-broke-9d2")
    assert tailed.directives[0].kind == "hook_error"

    oversized = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"HEADMARK" + b"A" * 5000 + b"TAILMARK-END",
        timed_out=True,
    )
    big = oversized.directives[0].message or ""
    assert oversized.problem == "hook timed out"
    assert "TAILMARK-END" in big
    assert "HEADMARK" not in big
    assert STDERR_TRUNCATION_MARKER in big
    budget = (
        len("hook timed out: ")
        + len(STDERR_UNTRUSTED_MARKER)
        + 1
        + len(STDERR_TRUNCATION_MARKER)
        + 1
        + STDERR_TAIL_CHARS
    )
    assert len(big) <= budget

    bare = decode_hook_output(
        hook="session_init",
        exit_code=None,
        stdout=b"",
        stderr=b"",
        timed_out=True,
    )
    assert bare.problem == "hook timed out"
    assert bare.directives[0].message == "hook timed out"


def test_stream_text_output_is_pinned_byte_for_byte() -> None:
    """G-66's function split keeps the G-62 stream path byte-identical."""
    assert sanitize_stream_text(
        "\x1b[31mred\x1b[0m\r\n\twrapped\tline\nplain"
    ) == STDERR_UNTRUSTED_MARKER + "\n" + "red\n\twrapped\tline\nplain"

    oversized = "\x1b[31m" + "A" * 5000 + "\x1b[0m"
    out = sanitize_stream_text(oversized)
    head = STDERR_UNTRUSTED_MARKER + "\n" + STDERR_TRUNCATION_MARKER + "\n"
    assert out.startswith(head)
    assert out[len(head):] == "A" * STDERR_TAIL_CHARS


def test_the_shared_primitive_is_used_by_both_channel_policies() -> None:
    assert _strip_format_controls("a\x1b[31mb\x1b[0m\r\x07c") == "abc"
    assert _strip_format_controls("x\ny\tz") == "x\ny\tz"
    assert sanitize_directive_text("\x1b[1mgo\x1b[0m", bound=10) == "go"
    assert sanitize_directive_text("x\x1b[31my", bound=1) == (
        "x\n" + "[text truncated; showing first 1 characters]"
    )


def test_the_scanner_drops_terminated_control_sequences() -> None:
    """G-63: terminated CSI/OSC/DCS are dropped whole, with no residue."""
    text = (
        "\x1b]0;title\x07"
        "\x1bP1;2;3qpayload\x1b\\"
        "\x1b[31mred\x1b[0m"
        "\x1bBplain"
    )
    assert _strip_format_controls(text) == "redplain"


def test_the_scanner_drops_unterminated_sequences_with_one_marker() -> None:
    """G-63: an unterminated sequence drops the remainder and marks the cut once."""
    for text in (
        "before\x1b]0;title",
        "before\x1bPpayload",
        "before\x1b[31",
        "before\x1b",
    ):
        stripped = _strip_format_controls(text)
        assert stripped.count(UNTERMINATED_CONTROL_MARKER) == 1, text
        assert stripped.startswith("before" + UNTERMINATED_CONTROL_MARKER), stripped


def test_the_scanner_strips_the_targeted_bidi_and_zero_width_set() -> None:
    """G-63: the targeted set is stripped; it is a set, not all category Cf."""
    targeted = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u2060\ufeff"
    dirty = "docs/\u202erepo\u2066x\u2069\u200bword\u2060\ufeffpath"
    stripped = _strip_format_controls(dirty)
    assert stripped == "docs/repoxwordpath"
    assert not (set(stripped) & set(targeted))


def test_the_scanner_preserves_zwnj_and_zwj() -> None:
    """G-63: ZWNJ/ZWJ are preserved for shaping and emoji sequences."""
    text = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645 \U0001f469\u200d\U0001f4bb"
    assert _strip_format_controls(text) == text


def test_the_scanner_keeps_structure_and_the_guarantee() -> None:
    traceback_text = (
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1\n'
        "\tboom\n"
    )
    assert _strip_format_controls(traceback_text) == traceback_text

    fixtures = (
        "\x1b]0;title\x07a\x1bPp\x1b\\b\x1b[31mc\x1b[0m",
        "x\u202ey\u200bz",
        "plain text",
    )
    targeted = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u2060\ufeff"
    for fixture in fixtures:
        out = _strip_format_controls(fixture)
        assert "\x1b" not in out
        assert not any(
            0x00 <= ord(char) < 0x20 and char not in "\n\t" for char in out
        )
        assert not any(0x7F <= ord(char) <= 0x9F for char in out)
        assert not (set(out) & set(targeted))


def test_escape_only_padding_does_not_crowd_out_the_stream_bound() -> None:
    """G-63: strip happens before the bound, so escapes never consume it."""
    padding = "\x1b[31m" * 1000 + "tail"
    assert sanitize_stream_text(padding) == STDERR_UNTRUSTED_MARKER + "\n" + "tail"


