from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping


# Parity with runtime/decode.py::DENY_REASON_MAX_CHARS (v4.9.12 wait_filler_gate Tier-3 lead max: 4,806 chars).
MAX_REFUSAL_CHARS = 8000
DEFAULT_REFUSAL_REASON = "PACT refused this operation"
DEFAULT_HOST_FAILURE_REASON = "unknown host failure"
TRUNCATION_MARKER = f"\n[text truncated; showing first {MAX_REFUSAL_CHARS} characters]"
UNTERMINATED_CONTROL_MARKER = "[unterminated control sequence dropped]"
TRUNCATION_MARKER_RE = re.compile(
    r"\n\[text truncated; showing first (0|[1-9][0-9]{0,5}) characters\]\Z"
)
# Extends runtime/decode.py's 12-char G-63 bidi/zero-width set with LRM (U+200E)
# and RLM (U+200F) (14 chars total) while preserving ZWNJ (U+200C) and ZWJ (U+200D)
# for Arabic/Indic shaping and ZWJ emoji.
_TARGETED_FORMAT_CONTROLS = frozenset(
    "\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff"
)


@dataclass(frozen=True, slots=True)
class RenderResult:
    exit_code: int = 0
    output: dict[str, Any] | None = None
    stderr: str | None = None


def render_success(
    native: Mapping[str, Any],
    response: Mapping[str, Any],
    *,
    mode: str,
    local_issue: str | None = None,
    deferred: list[str] | None = None,
) -> RenderResult:
    event = native.get("hook_event_name")
    directives = response["envelope"]["directives"]
    host_directives = response.get("host", {}).get("directives", [])
    notices = [
        clean
        for item in directives
        if item["kind"] == "notify" and (clean := _bounded(str(item["text"]))).strip()
    ]
    context = [str(item["text"]) for item in directives if item["kind"] == "inject"]
    for item in directives:
        if item["kind"] == "compact_instructions":
            notices.append("PACT compaction instructions cannot be rendered by this Kimi event")
        elif item["kind"] == "block" and event == "SubagentStop":
            label = "deferred" if mode == "enforce" else "would defer (shadow)"
            notices.append(
                f"PACT SubagentStop refusal {label}: {_bounded_or_fallback(str(item.get('reason') or ''))}"
            )
        elif item["kind"] in {"deny", "block", "cancel"} and event not in {"PreToolUse", "UserPromptSubmit", "Stop", "SubagentStop"}:
            safe_event = _bounded_or_fallback(str(event or ""), fallback="unknown")
            notices.append(
                f"PACT refusal is observation-only for {safe_event}: "
                f"{_bounded_or_fallback(str(item.get('reason') or item['kind']))}"
            )
        elif item["kind"] == "ask" and event == "PreToolUse":
            notices.append("PACT requests approval; deferring to Kimi's native permission decision")
        elif item["kind"] == "ask" and event not in {"UserPromptSubmit", "Stop"}:
            safe_event = _bounded_or_fallback(str(event or ""), fallback="unknown")
            notices.append(f"PACT approval request is observation-only for {safe_event}")
        elif item["kind"] == "hook_error":
            if item.get("fatal"):
                return failure_result(
                    native,
                    mode=mode,
                    reason=str(item.get("message") or ""),
                    detail_prefix="PACT worker hook failure: ",
                )
    deferred = deferred or []
    refusal = _refusal(directives, native)
    if deferred and _blockable(native):
        reason = _join_deferred(deferred)
        if not reason.strip():
            reason = DEFAULT_REFUSAL_REASON
        if mode == "enforce":
            return _deny(native, reason, prefix="PACT deferred refusal: ", already_bounded=True)
        notices.append(f"PACT deferred refusal (shadow): {reason}")
    if local_issue:
        if mode == "enforce" and _blockable(native):
            return _deny(native, local_issue, prefix="PACT identity refusal: ")
        label = "shadow" if mode == "shadow" else "observation-only"
        notices.append(f"PACT identity refusal ({label}): {_bounded_or_fallback(local_issue)}")
    if refusal:
        reason = str(refusal.get("reason") or DEFAULT_REFUSAL_REASON)
        if mode == "enforce":
            return _deny(native, reason)
        notices.append(f"PACT would refuse (shadow): {_bounded_or_fallback(reason)}")
    rewrites = _rewrites(event, host_directives)
    if rewrites and mode == "enforce":
        return _success(native, context, notices, rewrites=rewrites)
    for rewrite in rewrites:
        notices.append(f"PACT would apply {rewrite} (shadow)")
    return _success(native, context, notices)


def failure_result(
    native: Mapping[str, Any] | None,
    *,
    mode: str,
    reason: str,
    force_deny: bool = False,
    detail_prefix: str = "",
) -> RenderResult:
    text = reason or DEFAULT_HOST_FAILURE_REASON
    enforce_prefix = f"PACT host failure: {detail_prefix}"
    if native is not None and mode == "enforce" and force_deny:
        return _deny(
            native,
            text,
            prefix=enforce_prefix,
            fallback=DEFAULT_HOST_FAILURE_REASON,
        )
    if native is None and mode == "enforce":
        return _deny(
            {"hook_event_name": "PreToolUse"},
            text,
            prefix=enforce_prefix,
            fallback=DEFAULT_HOST_FAILURE_REASON,
        )
    if native is not None and mode == "enforce" and _blockable(native):
        return _deny(
            native,
            text,
            prefix=enforce_prefix,
            fallback=DEFAULT_HOST_FAILURE_REASON,
        )
    label = "shadow" if mode == "shadow" else "observation-only"
    bounded_text = _bounded_or_fallback(text, fallback=DEFAULT_HOST_FAILURE_REASON)
    return RenderResult(output={"systemMessage": f"PACT host failure ({label}): {detail_prefix}{bounded_text}"})


def observation_blocks(response: Mapping[str, Any]) -> list[str]:
    reasons = []
    for item in response["envelope"]["directives"]:
        if item["kind"] == "block":
            raw = str(item.get("reason") or "")
            reasons.append(raw if raw.strip() else DEFAULT_REFUSAL_REASON)
    return reasons


def observation_refusals(response: Mapping[str, Any]) -> list[str]:
    reasons = []
    for item in response["envelope"]["directives"]:
        if item["kind"] in {"deny", "block", "cancel"}:
            raw = str(item.get("reason") or "")
            reasons.append(raw if raw.strip() else str(item["kind"]))
    return reasons


def _refusal(directives: list[dict[str, Any]], native: Mapping[str, Any]) -> dict[str, Any] | None:
    event = native.get("hook_event_name")
    kinds = {"deny", "cancel"} if event in {"PreToolUse", "UserPromptSubmit"} else set()
    if event == "Stop":
        kinds = {"deny", "block", "cancel"}
    if event == "SubagentStop":
        kinds = set()
    for directive in directives:
        if directive["kind"] in kinds:
            return directive
    for directive in directives:
        if directive["kind"] == "ask":
            if event == "PreToolUse":
                return None
            if event in {"UserPromptSubmit", "Stop"}:
                return {"reason": directive.get("reason") or "PACT requires approval"}
    return None


def _rewrites(event: Any, directives: list[dict[str, Any]]) -> dict[str, Any]:
    rewrites: dict[str, Any] = {}
    for directive in directives:
        if directive["kind"] == "update_input" and event == "PreToolUse":
            rewrites["updatedInput"] = directive["input"]
        elif directive["kind"] == "update_tool_output" and event == "PostToolUse":
            rewrites["updatedToolOutput"] = directive["output"]
    return rewrites


def _success(
    native: Mapping[str, Any],
    context: list[str],
    notices: list[str],
    *,
    rewrites: dict[str, Any] | None = None,
) -> RenderResult:
    event = native.get("hook_event_name")
    output: dict[str, Any] = {}
    specific: dict[str, Any] = {}
    sanitized_context = [clean for item in context if (clean := _sanitize(item)).strip()]
    if sanitized_context and event in {"SessionStart", "UserPromptSubmit"}:
        specific["additionalContext"] = "\n\n".join(sanitized_context)
    elif sanitized_context:
        notices.append("PACT additionalContext is unsupported for this Kimi event")
    specific.update(rewrites or {})
    if notices:
        output["systemMessage"] = "\n".join(notices)
    if specific:
        output["hookSpecificOutput"] = specific
    return RenderResult(output=output or None)


def _deny(
    native: Mapping[str, Any],
    reason: str,
    *,
    prefix: str = "",
    already_bounded: bool = False,
    fallback: str = DEFAULT_REFUSAL_REASON,
) -> RenderResult:
    bounded_body = reason if already_bounded else _bounded(reason)
    if not bounded_body.strip():
        bounded_body = fallback
    bounded = f"{prefix}{bounded_body}" if prefix else bounded_body
    if native.get("hook_event_name") == "Stop" and native.get("stop_hook_active") is True:
        return RenderResult(output={"systemMessage": f"PACT Stop block suppressed on continuation: {bounded}"})
    output = {
        "hookSpecificOutput": {
            "permissionDecision": "deny",
            "permissionDecisionReason": bounded,
        }
    }
    return RenderResult(exit_code=2, output=output, stderr=bounded)


def _blockable(native: Mapping[str, Any]) -> bool:
    if native.get("hook_event_name") not in {"PreToolUse", "UserPromptSubmit", "Stop"}:
        return False
    return not (
        native.get("hook_event_name") == "Stop"
        and native.get("stop_hook_active") is True
    )


def _native_skill_routes(value: str) -> str:
    return re.sub(r'(Skill\(\s*["\'])PACT:([A-Za-z0-9_-]+)', r'\1pact-harness:\2', value)


def format_truncation_marker(count: int) -> str:
    return f"\n[text truncated; showing first {count} characters]"


def _format_item_truncation_marker(count: int, *, leading_space: bool = True) -> str:
    prefix = " " if leading_space else ""
    return f"{prefix}[deferred item truncated; showing first {count} characters]"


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
    """Consume an OSC/DCS/SOS/PM/APC payload; return the index after BEL/ST, or None if unterminated."""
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


def _strip_format_controls_with_flag(text: str) -> tuple[str, bool]:
    """Single-pass O(N) G-63 stripper returning ``(cleaned, unterminated_dropped)``."""
    out: list[str] = []
    index = 0
    length = len(text)
    unterminated_dropped = False
    while index < length:
        char = text[index]
        code = ord(char)
        if char == "\x1b":
            if index + 1 >= length:
                out.append(UNTERMINATED_CONTROL_MARKER)
                unterminated_dropped = True
                break
            introducer = text[index + 1]
            if introducer == "[":
                next_index = _consume_csi(text, index + 2)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    unterminated_dropped = True
                    break
                index = next_index
                continue
            if introducer == "]":
                next_index = _consume_to_terminator(text, index + 2, bel_terminates=True)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    unterminated_dropped = True
                    break
                index = next_index
                continue
            if introducer in "PX^_":
                next_index = _consume_to_terminator(text, index + 2, bel_terminates=False)
                if next_index is None:
                    out.append(UNTERMINATED_CONTROL_MARKER)
                    unterminated_dropped = True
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
    return "".join(out), unterminated_dropped


def strip_format_controls(text: str) -> str:
    """Single-pass O(N) G-63 terminal escape, C0/DEL/C1, surrogate, and targeted bidi stripper."""
    return _strip_format_controls_with_flag(text)[0]


def strip_and_refresh_truncation_marker(
    value: str, *, strip_whitespace: bool = False
) -> tuple[str, bool]:
    raw_match = TRUNCATION_MARKER_RE.search(value)
    if raw_match is not None and int(raw_match.group(1)) == raw_match.start():
        head_stripped, head_unterminated = _strip_format_controls_with_flag(
            value[: raw_match.start()]
        )
        if not head_unterminated:
            if strip_whitespace:
                head_stripped = head_stripped.strip()
            return head_stripped, True
    stripped = strip_format_controls(value)
    pre_match = TRUNCATION_MARKER_RE.search(stripped)
    if pre_match is not None and int(pre_match.group(1)) == pre_match.start():
        head = stripped[: pre_match.start()]
        if strip_whitespace:
            head = head.strip()
        return head, True
    if strip_whitespace:
        stripped = stripped.strip()
    return stripped, False


def _sanitize(value: str) -> str:
    body, has_marker = strip_and_refresh_truncation_marker(value, strip_whitespace=False)
    body = _native_skill_routes(body)
    if has_marker:
        return f"{body}{format_truncation_marker(len(body))}"
    return body


def _bounded(value: str) -> str:
    body, has_marker = strip_and_refresh_truncation_marker(value, strip_whitespace=False)
    body = _native_skill_routes(body)
    if has_marker:
        trimmed = body[:MAX_REFUSAL_CHARS]
        return f"{trimmed}{format_truncation_marker(len(trimmed))}"
    if len(body) <= MAX_REFUSAL_CHARS:
        return body
    trimmed = body[:MAX_REFUSAL_CHARS]
    return f"{trimmed}{format_truncation_marker(len(trimmed))}"


def _bounded_or_fallback(value: str, fallback: str = DEFAULT_REFUSAL_REASON) -> str:
    bounded = _bounded(value)
    return bounded if bounded.strip() else fallback


def _join_deferred(deferred: list[str]) -> str:
    normalized: list[tuple[str, bool]] = []
    for item in deferred:
        body, has_marker = strip_and_refresh_truncation_marker(item, strip_whitespace=False)
        body = _native_skill_routes(body)
        if len(body) > MAX_REFUSAL_CHARS:
            body = body[:MAX_REFUSAL_CHARS]
            truncated = True
        else:
            truncated = has_marker
        normalized.append((body, truncated))
    if len(normalized) == 1:
        body, truncated = normalized[0]
        return f"{body}{format_truncation_marker(len(body))}" if truncated else body
    items = [(body, truncated) for body, truncated in normalized if body.strip() or truncated]
    if not items:
        return ""
    if len(items) == 1:
        body, truncated = items[0]
        return f"{body}{format_truncation_marker(len(body))}" if truncated else body
    chunks: list[str] = []
    used = 0
    for body, truncated in items:
        sep = "; " if chunks else ""
        rem = MAX_REFUSAL_CHARS - used - len(sep)
        if rem <= 0:
            return f"{''.join(chunks)}{format_truncation_marker(used)}"
        marker = _format_item_truncation_marker(len(body), leading_space=bool(body)) if truncated else ""
        if len(body) + len(marker) <= rem:
            chunks.append(f"{sep}{body}{marker}")
            used += len(sep) + len(body) + len(marker)
        else:
            piece = body[:rem]
            if not piece and chunks:
                return f"{''.join(chunks)}{format_truncation_marker(used)}"
            chunks.append(f"{sep}{piece}")
            total = used + len(sep) + len(piece)
            return f"{''.join(chunks)}{format_truncation_marker(total)}"
    return "".join(chunks)
