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
unchanged for the 11 pinned G-62 witnesses by G-66. PAYLOAD-derived text -- `permissionDecisionReason`,
top-level `reason`, `additionalContext`, `systemMessage`,
`custom_instructions` and `launch_error` -- is strip -> head-bound, with no
untrusted label: it is the gate's own instruction (channel authorship is trusted;
content provenance is not). Bounds are POLICY, per channel; a cut is marked with
`[text truncated; showing first N characters]` so over-bound text is never
silently shortened. A payload string that sanitizes to empty is ABSENT and each
site keeps its existing fallback. Content distrust (prompt injection, homoglyphs)
remains: the sanitizer removes controls, not meaning.

An unknown permissionDecision or top-level decision value is reported with a
FIXED sentence ("unknown permissionDecision" / "unknown decision"): the payload
value is never interpolated into `problem` or into the model-visible message.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from ..contract import TURN_STOP_REASON_MAX_CHARS, Directive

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
#: PREPARE measurements (legitimate deny 2,135 chars at v4.9.9, 4,806 chars at
#: v4.9.12 wait_filler_gate Tier-3 lead; single-advisory context 2,211 chars at
#: v4.9.9, 4,159-4,174 chars at v4.9.12 task_lifecycle_gate _wait_arm_advisory),
#: not measured maxima: a TEST-phase capture above a policy bound raises that
#: bound with the measurement recorded instead of silently truncating legitimate
#: text.
DENY_REASON_MAX_CHARS = 8000  # deny + ask share; measured legitimate max 4,806 (v4.9.12 wait_filler_gate Tier-3 lead; was 2,135 at v4.9.9)
BLOCK_REASON_MAX_CHARS = 4000  # POLICY-ONLY: no refusing-stop corpus frame yet
CONTEXT_MAX_CHARS = 8000  # measured single-advisory max 4,159-4,174 (v4.9.12 task_lifecycle_gate _wait_arm_advisory; was 2,211 at v4.9.9); multi-task E3 completion fan-out (>=2 unblocked tasks, ~8,320+ chars) intentionally hits the 8,000-char policy ceiling cleanly with the G-66 truncation marker
SYSTEM_MESSAGE_MAX_CHARS = 2000  # measured 734
COMPACT_INSTRUCTIONS_MAX_CHARS = 2000  # measured 150
LAUNCH_ERROR_MAX_CHARS = 2000  # transport-generated text
#: The only payload token that requests a turn stop is the JSON literal
#: `false` (5 characters). Any other value -- true, 0, "false", missing -- is
#: not a stop request; the bound records the admissible token width.
TURN_STOP_FLAG_BOUND_CHARS = 5

#: Adapter-supplied text used when a stop request carries no usable reason.
#: It is clearly generated, never quoted as hook text.
TURN_STOP_MISSING_REASON = "(no stopReason supplied)"

#: Head-preserving cut marker for payload-derived text; the bound is supplied by
#: the site so the printed figure cannot disagree with the cut.
DIRECTIVE_TRUNCATION_MARKER = "[text truncated; showing first {bound} characters]"

#: The marker appended when an escape sequence is unterminated at end-of-text.
#: Dropping the remainder is the terminal-state-machine reading (the rest of the
#: stream is inside the control string); the marker is part of the sanitized
#: text so a reader knows text was dropped, and the channel bound applies after.
UNTERMINATED_CONTROL_MARKER = "[unterminated control sequence dropped]"

#: G-63 targeted bidi/zero-width set (NOT all category Cf). ZWNJ U+200C and ZWJ
#: U+200D are deliberately preserved: they are required for correct Arabic/Indic
#: shaping and emoji sequences. All other category-Cf characters survive; that
#: is the recorded residual, not a "safe text" guarantee.
_TARGETED_FORMAT_CONTROLS = frozenset(
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u2060\ufeff"
)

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
    PayloadSite("continue", "top-level", "turn_stop", TURN_STOP_FLAG_BOUND_CHARS),
    PayloadSite("stopReason", "top-level", "turn_stop", TURN_STOP_REASON_MAX_CHARS),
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


def _consume_csi(text: str, start: int) -> int | None:
    """Consume a CSI body after ESC[; return the index after it, or None if unterminated."""
    index = start
    length = len(text)
    while index < length and 0x20 <= ord(text[index]) <= 0x3F:
        index += 1
    if index < length and 0x40 <= ord(text[index]) <= 0x7E:
        return index + 1
    return None


def _consume_to_terminator(text: str, start: int, *, bel_terminates: bool) -> int | None:
    """Consume an OSC/DCS payload; return the index after BEL/ST, or None if unterminated."""
    index = start
    length = len(text)
    while index < length:
        char = text[index]
        if bel_terminates and char == "\x07":
            return index + 1
        if char == "\x1b" and index + 1 < length and text[index + 1] == "\\":
            return index + 2
        index += 1
    return None


_LONE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def scrub_surrogates(text: str) -> str:
    """Replace lone UTF-16 surrogates (``U+D800..U+DFFF``) with ``U+FFFD``.

    Valid Unicode scalar values pass through unchanged; every lone surrogate
    code unit is replaced with the Unicode replacement character so downstream
    UTF-8 serialization and stdout writes can never fail with
    ``UnicodeEncodeError``.
    """
    return _LONE_SURROGATE_RE.sub("\ufffd", text)


def _strip_format_controls(text: str) -> str:
    """Strip terminal escapes, C0/C1 controls, lone surrogates and the targeted format set.

    Single-pass state machine over TEXT/ESC/CSI/OSC/DCS. Terminated CSI, OSC
    (BEL or ST) and DCS/SOS/PM/APC (ST) sequences are dropped whole; an
    UNTERMINATED sequence drops the remainder and appends
    UNTERMINATED_CONTROL_MARKER once, because the rest of the stream is inside
    the control string. Newline and tab survive because they carry structure.
    Lone UTF-16 surrogates (``U+D800..U+DFFF``) are replaced with ``U+FFFD`` so
    sanitized directive text is always valid UTF-8.

    Guarantee: no ESC byte, no C0 control except newline/tab, no C1 control,
    no lone UTF-16 surrogate, and none of the targeted bidi/zero-width set
    reaches model-visible text. Not a guarantee of "safe text": homoglyphs,
    combining marks and all other category-Cf characters survive (the recorded
    G-63 residual). ZWNJ U+200C and ZWJ U+200D are deliberately preserved for
    shaping and emoji sequences.

    Both channel policies call this one primitive: the stream path (labelled,
    tail-bound) and the payload path (unlabelled, head-bound).
    """
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        code = ord(char)
        if char == "\x1b":
            if index + 1 >= length:
                out.append(UNTERMINATED_CONTROL_MARKER)
                break
            introducer = text[index + 1]
            if introducer == "[":
                next_index = _consume_csi(text, index + 2)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    break
                index = next_index
                continue
            if introducer == "]":
                next_index = _consume_to_terminator(text, index + 2, bel_terminates=True)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    break
                index = next_index
                continue
            if introducer in "PX^_":
                next_index = _consume_to_terminator(text, index + 2, bel_terminates=False)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    break
                index = next_index
                continue
            # ESC + any other byte (other Fe included) is dropped as two bytes.
            index += 2
            continue
        if char in ("\n", "\t"):
            out.append(char)
            index += 1
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            index += 1
            continue
        if 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
            index += 1
            continue
        if char in _TARGETED_FORMAT_CONTROLS:
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


#: Public alias for cross-package callers (ARC-S2).
strip_format_controls = _strip_format_controls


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


def _turn_stop_flag(value: Any, *, bound: int) -> bool:
    """Whether a top-level `continue` value requests a turn stop (A02).

    Identity with the bool singleton `False`: Python's `0 == False` and
    `"false"`-style strings are not stop requests. `bound` names the policy
    token width recorded in PAYLOAD_EXTRACTION_SITES.
    """
    if bound != TURN_STOP_FLAG_BOUND_CHARS:
        raise ValueError("turn-stop flag bound must record the `false` token width")
    return value is False


def _turn_stop_reason(value: Any, *, bound: int) -> str | None:
    """Sanitize and head-bound a hook-supplied stopReason inside `bound`.

    The generic payload helper appends its truncation marker AFTER the head
    budget. The turn_stop wire contract caps the whole stop_reason at `bound`,
    so the head budget is trimmed until head plus marker fits inside it; the
    marker names the trimmed budget, which is what was actually shown. Returns
    None when the value is missing, not a string, or empty after sanitization
    so the caller can substitute the fixed adapter text.
    """
    text = _string(value)
    if text is None:
        return None
    head = bound
    while head > 0 and head + 1 + len(DIRECTIVE_TRUNCATION_MARKER.format(bound=head)) > bound:
        head -= 1
    if head <= 0:
        return None
    return sanitize_directive_text(text, bound=head) or None


def _parse(stdout: bytes) -> tuple[dict[str, Any] | None, bool]:
    """Return (payload, parsed). parsed is False only for malformed JSON."""
    text = _text(stdout)
    if not text:
        return None, True
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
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

    # Cold-S1 (PR #39 review): a JSON-valid non-string value (a list/dict) is
    # unhashable, so membership would raise TypeError out of the decoder. A
    # non-string is simply an unknown decision and takes the fixed sentence.
    if decision is not None and not (
        isinstance(decision, str) and decision in _KNOWN_DECISIONS
    ):
        # B1 (PR #39 review): the payload value is NEVER interpolated here.
        # `problem` must stay a fixed outcome sentence (engine.evaluate()
        # substring-matches it to classify a gate skip) and the message is
        # model-visible, so a payload value in either would be both a
        # classifier seam and an unbounded, unmanifested channel.
        message = "unknown permissionDecision"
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
    # Cold-S1: the same type guard on the top-level path, so the fixed-sentence
    # contract does not depend on `list == "block"` being a safe False.
    if isinstance(top_decision, str) and top_decision == "block":
        directives.append(
            Directive.block(
                _directive_text(payload.get("reason"), bound=BLOCK_REASON_MAX_CHARS)
                or "PACT refused the turn end",
                gate=hook,
            )
        )
    elif top_decision is not None and not problem:
        # B1 (PR #39 review): fixed sentence, no payload value (see above).
        message = "unknown decision"
        directives.append(Directive.hook_error(hook, stage="decode", message=message, fatal=True))
        problem = message

    # F2 (PR #39 review): sanitize each source BEFORE choosing one, so a
    # nested value that is absent after sanitization still falls back to the
    # legacy top-level source instead of silently suppressing the advisory.
    context = _directive_text(
        specific.get("additionalContext"), bound=CONTEXT_MAX_CHARS
    ) or _directive_text(payload.get("additionalContext"), bound=CONTEXT_MAX_CHARS)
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

    # A02: top-level `continue: false` is the hook's own turn-stop request,
    # independent of any permissionDecision. `continue` must be literally False
    # and only a top-level object field is read; stopReason alone emits nothing.
    # Emitted after the existing decisions so call5 keeps deny first.
    if _turn_stop_flag(payload.get("continue"), bound=TURN_STOP_FLAG_BOUND_CHARS):
        stop_reason = _turn_stop_reason(
            payload.get("stopReason"), bound=TURN_STOP_REASON_MAX_CHARS
        )
        # Provenance comes from the actual hook whose output was decoded, not
        # from another directive, a joined metadata label, or the stop text.
        directives.append(
            Directive.turn_stop(
                stop_reason or TURN_STOP_MISSING_REASON, gate=hook
            )
        )

    if not directives:
        directives.append(Directive.silent())

    return DecodedHook(directives=tuple(directives), payload=payload, problem=problem)
