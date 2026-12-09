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
classify a gate skip -- diagnostic text in that field could fake a skip.

The same sanitize/bound/label treatment applies to every refusal reason derived
from stderr -- an exit-2 refusal with no payload reason, or a deny payload with
no `permissionDecisionReason` -- because a refusal reason is model-visible too.
A payload-supplied reason is not stderr-derived and keeps its text unchanged.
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


def _sanitize_stderr(text: str) -> str:
    """Strip terminal escapes and control characters from untrusted stderr.

    The retained tail is shown to a model, so ANSI sequences (which can move the
    cursor, rewrite lines or set the title) and control characters are removed.
    Newline and tab survive because they carry a traceback's structure.

    This is not a complete terminal emulator: a malformed or unterminated escape
    can leave benign printable residue (e.g. the payload of an unterminated OSC).
    That is an accepted limit -- the guarantee is that no ESC byte and no C0/C1
    control character reaches the diagnostic.

    Unicode category-Cf characters (format/bidi controls such as U+202E RIGHT-TO-
    LEFT OVERRIDE or U+200B ZERO WIDTH SPACE) are NOT stripped here; that is a
    recorded limitation, not part of the guarantee. They can visually reorder or
    hide rendered characters but cannot introduce an ESC byte or a C0/C1 control.
    Stripping Cf classes is registered under G-63 (the docs ledger extends that
    row); it is not implemented in this cycle.
    """
    return _CONTROL_CHARS.sub("", _ANSI_ESCAPE.sub("", text))


def _stderr_tail(stderr_text: str) -> str:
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
    emit the bare message instead of an empty labelled block. The caller passes
    the text it already decoded, so stderr is never decoded twice.
    """
    text = _sanitize_stderr(stderr_text)
    if not text:
        return ""
    if len(text) <= STDERR_TAIL_CHARS:
        body = text
    else:
        body = f"{STDERR_TRUNCATION_MARKER}\n{text[-STDERR_TAIL_CHARS:]}"
    return f"{STDERR_UNTRUSTED_MARKER}\n{body}"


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
        return DecodedHook(
            directives=(
                Directive.hook_error(hook, stage="launch", message=launch_error, fatal=True),
            ),
            problem=launch_error,
        )
    if timed_out:
        problem = "hook timed out"
        tail = _stderr_tail(stderr_text)
        # A timed-out child has no exit code; its last stderr is the only clue.
        diagnostic = f"{problem}: {tail}" if tail else problem
        return DecodedHook(
            directives=(Directive.hook_error(hook, stage="exit", message=diagnostic),),
            problem=problem,
        )
    if exit_code not in (0, EXIT_REFUSED):
        problem = f"hook exited {exit_code!r}"
        tail = _stderr_tail(stderr_text)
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
                        _stderr_tail(stderr_text) or "hook refused without a reason",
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
                        _stderr_tail(stderr_text) or "hook refused without a reason",
                        rule=hook,
                    ),
                ),
            )
        return DecodedHook(directives=(Directive.silent(),))

    hook_specific = payload.get("hookSpecificOutput")
    specific = hook_specific if isinstance(hook_specific, dict) else {}

    decision = specific.get("permissionDecision")
    payload_reason = _string(specific.get("permissionDecisionReason"))
    # A refusal reason is model-visible: any reason derived from stderr gets the
    # same sanitize/bound/label treatment as a hook_error. A payload-supplied
    # reason is not stderr-derived, so it keeps its text unchanged.
    reason = payload_reason or _stderr_tail(stderr_text) or None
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
                _string(payload.get("reason")) or "PACT refused the turn end", gate=hook
            )
        )
    elif top_decision is not None and not problem:
        message = f"unknown decision {top_decision!r}"
        directives.append(Directive.hook_error(hook, stage="decode", message=message, fatal=True))
        problem = message

    context = _string(specific.get("additionalContext")) or _string(payload.get("additionalContext"))
    if context:
        directives.append(
            Directive.inject(context, target=inject_target, source=hook, gate=hook)
        )

    system_message = _string(payload.get("systemMessage"))
    if system_message:
        directives.append(Directive.notify(system_message, gate=hook))

    instructions = _string(payload.get("custom_instructions"))
    if instructions:
        directives.append(Directive.compact_instructions(instructions))

    if exit_code == EXIT_REFUSED and not any(
        directive.kind in ("deny", "ask") for directive in directives
    ):
        directives.append(Directive.deny(reason or "hook refused without a reason", rule=hook))

    if not directives:
        directives.append(Directive.silent())

    return DecodedHook(directives=tuple(directives), payload=payload, problem=problem)
