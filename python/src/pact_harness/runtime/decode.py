"""Decode a hook process into directives.

The shapes below are the complete set the vendored modules emit, measured from
all 28 of them rather than guessed:

  {"suppressOutput": true}
  {"hookSpecificOutput": {"hookEventName": X}}
  {"hookSpecificOutput": {"hookEventName": X, "permissionDecision": "deny" | "ask" | "defer",
                          "permissionDecisionReason": ...}}
  {"hookSpecificOutput": {"hookEventName": X, "additionalContext": ...}}
  {"systemMessage": ...}
  {"decision": "block", "reason": ...}            (Stop and SubagentStop only)
  {"custom_instructions": ...}                     (PreCompact only)
  exit 2 with stderr only

Two rules are load-bearing.

A hook that exits 2 always yields a refusal. Upstream contains a documented
disagreement about which channel survives exit 2 -- one module says stdout is
ignored and stderr is read, another says the opposite was measured -- so the
decoder accepts either and the adapter renders both.

An unknown permissionDecision is fatal rather than treatable as allow. A value
the decoder does not understand is a value whose refusal semantics are unknown,
and silently allowing it is the one failure direction a security gate must not
take.

A hook that exits non-zero other than 2 (a refusal), or times out, yields a
hook_error whose message carries the tail of that hook's stderr. That tail is
UNTRUSTED model-visible text: ANSI escape sequences and control characters other
than newline and tab are stripped first, with no ESC or C0/C1 control character
reaching the diagnostic; the 2,000-character bound is then applied to the
SANITIZED text (the budget measures surviving diagnostic text, not raw escape
bytes); the retained tail is labelled `[untrusted hook stderr]`; and a cut is
marked. The exit code alone does not say why a gate failed; the child's own
stderr usually does, and when a child is killed for exceeding its timeout that
tail is the only evidence left.

The tail rides the directive message ONLY. `DecodedHook.problem` stays the bare
outcome sentence, because engine.evaluate() substring-matches `problem` to
classify a gate skip -- diagnostic text in that field could fake a skip. The
launch branch is the one transport-supplied path: `problem` is the fixed
sentence "hook launch failed" and the transport text rides the message.

Two channel policies, one sanitizer mechanism. STREAM-derived text (stderr) is
strip -> tail-bound -> labelled `[untrusted hook stderr]`; the G-62 path is
kept byte-identical by G-66. PAYLOAD-derived text -- `permissionDecisionReason`,
top-level `reason`, `additionalContext`, `systemMessage`,
`custom_instructions` and `launch_error` -- is strip -> head-bound, with no
untrusted label: it is the gate's own instruction (channel authorship is trusted;
content provenance is not). Bounds are POLICY, per channel; a cut is marked with
`[text truncated; showing first N characters]` so over-bound text is never
silently shortened. A payload string that sanitizes to empty is ABSENT and each
site keeps its existing fallback. Content distrust (prompt injection, homoglyphs)
remains: the sanitizer removes controls, not meaning.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from ..contract import Directive

EXIT_REFUSED = 2

#: How many trailing characters of a crashed hook's stderr a diagnostic may keep.
#: Hook stderr is untrusted and unbounded; the diagnostic must stay bounded too.
STDERR_TAIL_CHARS = 2000

#: Prepended to a stderr tail that had to be cut, so truncation is never silent.
#: Derived from the budget so the figure it prints cannot disagree with the cut.
STDERR_TRUNCATION_MARKER = f"[stderr truncated; showing last {STDERR_TAIL_CHARS} characters]"

#: Labels the retained stderr tail as untrusted, model-visible text.
STDERR_UNTRUSTED_MARKER = "[untrusted hook stderr]"

#: G-66 payload channel policy bounds. These are POLICY bounds backed by the
#: PREPARE measurements (legitimate deny 2,135 chars; context 2,211 chars), not
#: measured maxima: a TEST-phase capture above a policy bound raises that bound
#: with the measurement recorded instead of silently truncating legitimate text.
DENY_REASON_MAX_CHARS = 4000  # deny + ask share; measured legitimate max 2,135
BLOCK_REASON_MAX_CHARS = 4000  # POLICY-ONLY: no refusing-stop corpus frame yet
CONTEXT_MAX_CHARS = 8000  # measured 2,211; a multi-source join that grows
SYSTEM_MESSAGE_MAX_CHARS = 2000  # measured 734
COMPACT_INSTRUCTIONS_MAX_CHARS = 2000  # measured 150
LAUNCH_ERROR_MAX_CHARS = 2000  # transport-generated text

#: Head-preserving cut marker for payload-derived text; the bound is supplied by
#: the site so the printed figure cannot disagree with the cut.
DIRECTIVE_TRUNCATION_MARKER = "[text truncated; showing first {bound} characters]"

#: ANSI/terminal escape sequences stripped before the bound. CSI and OSC
#: sequences are removed, as are ESC + Fe two-character forms (final byte
#: 0x40-0x5F). This is NOT a full DCS/OSC parser: a TERMINATED OSC/DCS payload
#: can leave benign residue once its introducer/terminator are stripped
#: (registered under G-63). The guarantee stays: no ESC byte and no C0/C1
#: control character reaches the diagnostic.
_ANSI_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])?"
)

#: Control characters that must not reach model-visible text. Newline and tab
#: survive (they carry a traceback's structure); CR and every other C0/C1
#: control are stripped.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

_KNOWN_DECISIONS = frozenset({"deny", "ask", "defer"})


@dataclass(frozen=True, slots=True)
class PayloadSite:
    """One payload-derived directive channel and its policy bound."""

    channel: str
    source: str
    directive_kind: str
    bound: int


#: G-66: the reviewed inventory of payload channels that reach model-visible
#: directives. The boundary-assertion test AST-scans this module and requires
#: every extraction site to be manifested here; a new channel must enter this
#: tuple (and the policy table) in the same change.
PAYLOAD_EXTRACTION_SITES: tuple[PayloadSite, ...] = (
    PayloadSite(
        "permissionDecisionReason", "hookSpecificOutput", "deny|ask|notify", DENY_REASON_MAX_CHARS
    ),
    PayloadSite("reason", "top-level", "block", BLOCK_REASON_MAX_CHARS),
    PayloadSite("additionalContext", "hookSpecificOutput|top-level", "inject", CONTEXT_MAX_CHARS),
    PayloadSite("systemMessage", "top-level", "notify", SYSTEM_MESSAGE_MAX_CHARS),
    PayloadSite(
        "custom_instructions", "top-level", "compact_instructions", COMPACT_INSTRUCTIONS_MAX_CHARS
    ),
    PayloadSite("launch_error", "transport", "hook_error", LAUNCH_ERROR_MAX_CHARS),
)


@dataclass(frozen=True, slots=True)
class DecodedHook:
    """Directives plus the parsed payload, for diagnostics.

    ``problem`` is deliberately the BARE outcome sentence ("hook exited 1",
    "hook timed out", ...), never the enriched diagnostic: engine.evaluate()
    substring-matches it to classify a gate skip, so a traceback quoting that
    phrase must not be able to move it. The stderr tail belongs to the
    hook_error directive's message.
    """

    directives: tuple[Directive, ...]
    payload: dict[str, Any] | None = None
    problem: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """A JSON-shaped view for conformance output."""
        return {
            "directives": [directive.to_dict() for directive in self.directives],
            "payload": self.payload,
            "problem": self.problem,
        }


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").strip()


def _string(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _strip_format_controls(text: str) -> str:
    """Strip terminal escapes and control characters from model-visible text.

    ANSI sequences (which can move the cursor, rewrite lines or set the title)
    and C0/C1 control characters are removed; newline and tab survive because
    they carry structure (a traceback's lines, indented code in a gate message).

    This is not a complete terminal emulator: a malformed or unterminated escape
    can leave benign printable residue (e.g. the payload of an unterminated OSC).
    That is an accepted limit -- the guarantee is that no ESC byte and no C0/C1
    control character reaches the diagnostic. Unicode category-Cf characters are
    not stripped here; the targeted bidi/zero-width set is G-63's scope.

    Both channel policies call this one primitive: the stream path (labelled,
    tail-bound) and the payload path (unlabelled, head-bound).
    """
    return _CONTROL_CHARS.sub("", _ANSI_ESCAPE.sub("", text))


def sanitize_stream_text(text: str) -> str:
    """The labelled, sanitized tail of already-decoded stderr, or empty.

    A crashed hook's stderr is where the reason lives -- a traceback, an import
    error, a gate's own message. It is also unbounded and untrusted, so only the
    tail is carried and a cut is marked rather than silent. The tail is kept,
    not the head: an interpreter prints the useful part last.

    Order matters: sanitize first, then bound. The 2,000-character budget
    therefore measures the diagnostic text a reader actually sees, not raw
    escape bytes -- a large escape-only payload collapses to nothing rather than
    crowding out the useful line. The budget is one module constant and the
    truncation marker is derived from it, so the printed figure cannot disagree
    with the cut. Text that sanitizes to empty yields no tail at all: callers
    emit the bare message instead of an empty labelled block. The G-62 witnesses
    pin this output byte-for-byte.
    """
    stripped = _strip_format_controls(text)
    if not stripped:
        return ""
    if len(stripped) <= STDERR_TAIL_CHARS:
        body = stripped
    else:
        body = f"{STDERR_TRUNCATION_MARKER}\n{stripped[-STDERR_TAIL_CHARS:]}"
    return f"{STDERR_UNTRUSTED_MARKER}\n{body}"


def sanitize_directive_text(text: str, *, bound: int) -> str:
    """Strip then head-bound payload-supplied directive text; no untrusted label.

    Payload text is the gate's own instruction (channel authorship is trusted;
    content provenance is not), so it keeps its instructional voice rather than
    being labelled untrusted. Sanitize first, then measure, then cut: the budget
    measures surviving text, and an over-bound value keeps its head plus a
    marker naming the bound -- never a silent shortening. Empty-after-strip is
    the caller's "absent" signal.
    """
    stripped = _strip_format_controls(text)
    if not stripped:
        return ""
    if len(stripped) <= bound:
        return stripped
    return f"{stripped[:bound]}\n{DIRECTIVE_TRUNCATION_MARKER.format(bound=bound)}"


def _directive_text(value: Any, *, bound: int) -> str | None:
    """One payload-supplied directive text, or None when absent/empty-after-strip."""
    text = _string(value)
    if text is None:
        return None
    sanitized = sanitize_directive_text(text, bound=bound)
    return sanitized or None


def _first_text(*values: Any) -> Any:
    """The first non-blank value; the additionalContext dual-source fallback."""
    for value in values:
        if _string(value) is not None:
            return value
    return None


def _parse(stdout: bytes) -> tuple[dict[str, Any] | None, bool]:
    """Return (payload, parsed). parsed is False only for malformed JSON."""
    text = _text(stdout)
    if not text:
        return None, True
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None, False
    if not isinstance(parsed, dict):
        return None, False
    return parsed, True


def decode_hook_output(
    *,
    hook: str,
    exit_code: int | None,
    stdout: bytes,
    stderr: bytes,
    timed_out: bool = False,
    launch_error: str | None = None,
    inject_target: str = "step",
) -> DecodedHook:
    """Translate one hook process into directives."""
    stderr_text = _text(stderr)

    if launch_error:
        problem = "hook launch failed"
        launch_text = _directive_text(launch_error, bound=LAUNCH_ERROR_MAX_CHARS)
        message = f"{problem}: {launch_text}" if launch_text else problem
        return DecodedHook(
            directives=(
                Directive.hook_error(hook, stage="launch", message=message, fatal=True),
            ),
            problem=problem,
        )
    if timed_out:
        problem = "hook timed out"
        tail = sanitize_stream_text(stderr_text)
        # A timed-out child has no exit code; its last stderr is the only clue.
        diagnostic = f"{problem}: {tail}" if tail else problem
        return DecodedHook(
            directives=(Directive.hook_error(hook, stage="exit", message=diagnostic),),
            problem=problem,
        )
    if exit_code not in (0, EXIT_REFUSED):
        problem = f"hook exited {exit_code!r}"
        tail = sanitize_stream_text(stderr_text)
        # The exit code alone is not a diagnosis; the child's own stderr is.
        diagnostic = f"{problem}: {tail}" if tail else problem
        return DecodedHook(
            directives=(Directive.hook_error(hook, stage="exit", message=diagnostic),),
            problem=problem,
        )

    payload, parsed_ok = _parse(stdout)

    if not parsed_ok:
        if exit_code == EXIT_REFUSED:
            return DecodedHook(
                directives=(
                    Directive.deny(
                        sanitize_stream_text(stderr_text) or "hook refused without a reason",
                        rule=hook,
                    ),
                ),
                problem="malformed stdout on a refusing hook",
            )
        message = "hook stdout was not a JSON object"
        return DecodedHook(
            directives=(Directive.hook_error(hook, stage="decode", message=message),),
            problem=message,
        )

    if payload is None:
        if exit_code == EXIT_REFUSED:
            return DecodedHook(
                directives=(
                    Directive.deny(
                        sanitize_stream_text(stderr_text) or "hook refused without a reason",
                        rule=hook,
                    ),
                ),
            )
        return DecodedHook(directives=(Directive.silent(),))

    hook_specific = payload.get("hookSpecificOutput")
    specific = hook_specific if isinstance(hook_specific, dict) else {}

    decision = specific.get("permissionDecision")
    payload_reason = _directive_text(
        specific.get("permissionDecisionReason"), bound=DENY_REASON_MAX_CHARS
    )
    # A refusal reason is model-visible: a stderr-derived reason gets the stream
    # policy (sanitize -> tail bound -> label); a payload-supplied reason gets
    # the payload policy (sanitize -> head bound, no label).
    reason = payload_reason or sanitize_stream_text(stderr_text) or None
    directives: list[Directive] = []
    problem: str | None = None

    if decision is not None and decision not in _KNOWN_DECISIONS:
        message = f"unknown permissionDecision {decision!r}"
        directives.append(Directive.hook_error(hook, stage="decode", message=message, fatal=True))
        problem = message
    elif decision == "deny":
        directives.append(
            Directive.deny(reason or "PACT gate denied the call", rule=hook)
        )
    elif decision == "ask":
        directives.append(Directive.ask(reason))
    elif decision == "defer":
        directives.append(Directive.allow())
        if reason:
            directives.append(Directive.notify(reason, gate=hook))

    top_decision = payload.get("decision")
    if top_decision == "block":
        directives.append(
            Directive.block(
                _directive_text(payload.get("reason"), bound=BLOCK_REASON_MAX_CHARS)
                or "PACT refused the turn end",
                gate=hook,
            )
        )
    elif top_decision is not None and not problem:
        message = f"unknown decision {top_decision!r}"
        directives.append(Directive.hook_error(hook, stage="decode", message=message, fatal=True))
        problem = message

    context = _directive_text(
        _first_text(
            specific.get("additionalContext"), payload.get("additionalContext")
        ),
        bound=CONTEXT_MAX_CHARS,
    )
    if context:
        directives.append(
            Directive.inject(context, target=inject_target, source=hook, gate=hook)
        )

    system_message = _directive_text(
        payload.get("systemMessage"), bound=SYSTEM_MESSAGE_MAX_CHARS
    )
    if system_message:
        directives.append(Directive.notify(system_message, gate=hook))

    instructions = _directive_text(
        payload.get("custom_instructions"), bound=COMPACT_INSTRUCTIONS_MAX_CHARS
    )
    if instructions:
        directives.append(Directive.compact_instructions(instructions))

    if exit_code == EXIT_REFUSED and not any(
        directive.kind in ("deny", "ask") for directive in directives
    ):
        directives.append(Directive.deny(reason or "hook refused without a reason", rule=hook))

    if not directives:
        directives.append(Directive.silent())

    return DecodedHook(directives=tuple(directives), payload=payload, problem=problem)
