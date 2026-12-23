#!/usr/bin/env python3
"""Fresh runtime witnesses for DSH parity F-01/A05/A08/A10/D2 and D7/F-05.

This runner archives its exact bytes and the exact helper-driver bytes BEFORE
execution, launches the helper with the real Node adapter -> real HarnessWorker
-> real Python engine -> pinned vendor hooks, captures complete stdout/stderr,
evaluates independent predicates, and writes schema-v2 receipts into its own
evidence root.  It never writes product files or live host state.
"""
from __future__ import annotations

from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

SELF_WORKTREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SELF_WORKTREE))
sys.path.insert(0, str(SELF_WORKTREE / "python" / "src"))
from tools.parity_evidence import archive, receipts  # noqa: E402

LANE = "runtime-witnesses"
RUNNER_LOGICAL = "tools/parity_witnesses/runtime_witness_runner.py"
DRIVER_LOGICAL = "tools/parity_witnesses/runtime_witness_driver.mjs"
# F-RC-01 discriminating negative control: pre-fix tools.js bytes from the
# pinned base commit, archived read-only and loaded only from a scratch .mjs copy.
LEGACY_TOOLS_COMMIT = "d5ae1625196406b6b6e0369b15019ad5dfe30a95"
LEGACY_TOOLS_PATH = "adapters/dsh/lib/tools.js"
LEGACY_TOOLS_SHA256 = "3e5a65564d4ce1fd5c61822e7a642f171feb4e77f8509430f8e153aaaf61106e"
LEGACY_TOOLS_LOGICAL = f"git:{LEGACY_TOOLS_COMMIT}:{LEGACY_TOOLS_PATH}"
LEAD_SESSION = "aaaaaaaa-0000-4000-8000-000000000101"
SESSION_EXPORT_INFO_PREFIX = "pact-dsh: exported CLAUDE_CODE_SESSION_ID="
EXPECTED_SESSION_EXPORT_LOG = {
    "level": "info",
    "message": SESSION_EXPORT_INFO_PREFIX + LEAD_SESSION,
}
STALL_TEAM = "session-acceptance-stall"
OK_LINE = "\u2713 Merged pull request #42 (Fix things)"
MERGE_COMMAND = "gh pr merge 42 --squash"
DENY_PREFIX = "Merge/close/force-push/branch-delete requires user approval."
TURN_LOG_PREFIX = "pact-dsh: turn_stop_requested "
STALL_SHADOW_PREFIX = "pact-dsh: PACT would have denied (acceptance_stall_launcher): "
TURN_STOP_GATE = "acceptance_stall_launcher"
TURN_STOP_GATE_MAX_CHARS = 200
GUIDANCE_MIDDLE = (
    "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): the hook requested a turn stop, "
    "and the host cannot end the turn automatically. Stop now instead of retrying or calling more tools. "
    "Stop reason: "
)
# Load-aware supervision of real-worker witnesses (Round-5 r04 B1):
# inactivity resets only on observed child output (including bounded driver
# progress), while a fixed absolute ceiling bounds even a talkative wedge.
DEFAULT_INACTIVITY_TIMEOUT_S = 180.0
DEFAULT_HARD_CEILING_S = 1200.0
GRACEFUL_TERMINATE_S = 5.0
KILL_REAP_S = 5.0
RESIDUAL_CHILD_WAIT_S = 0.5
DESCENDANT_OBSERVATION_INTERVAL_S = 0.1
READER_JOIN_S = 5.0
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
PROGRESS_PREFIX = "PACT_RUNTIME_PROGRESS "
TMP_ROOT = Path("/tmp").resolve()


class RuntimeWatchdogError(RuntimeError):
    """The supervised real-worker driver timed out or left residual work."""

    def __init__(self, message, outcome, diagnostic):
        super().__init__(message)
        self.outcome = outcome
        self.diagnostic = diagnostic


def scratch_containment(scratch):
    """Truthful containment claim using the canonical target of /tmp.

    On macOS mkdtemp(dir='/tmp') resolves to /private/tmp. Comparing its
    canonical path with Path('/tmp').resolve() is the actual filesystem claim;
    a lexical startswith('/tmp/') is false in that case.
    """
    raw = Path(scratch)
    canonical_tmp = TMP_ROOT
    resolved = raw.resolve()
    return {
        "scratchRoot": str(raw),
        "canonicalTmpRoot": str(canonical_tmp),
        "resolvedScratchRoot": str(resolved),
        "scratchUnderTmpOnly": resolved.is_relative_to(canonical_tmp) and resolved != canonical_tmp,
    }


def scratch_is_tmp_confined(scratch):
    return scratch_containment(scratch)["scratchUnderTmpOnly"]


def validate_scratch_containment(record):
    """Fail closed when an in-memory state_diff makes a false containment claim."""
    expected = scratch_containment(record.get("scratchRoot", ""))
    if not expected["scratchUnderTmpOnly"]:
        raise ValueError("scratch root is not confined under canonical /tmp: " + str(record.get("scratchRoot")))
    for key in ("canonicalTmpRoot", "resolvedScratchRoot", "scratchUnderTmpOnly"):
        if record.get(key) != expected[key]:
            raise ValueError("scratch containment metadata mismatch for " + key)
    return True


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fingerprint_changes(before: dict, after: dict) -> list[str]:
    """Names (not contents) of paths whose fingerprint entry changed."""
    b = {x["path"]: (x.get("kind"), x.get("mode"), x.get("sha256")) for x in before.get("files", [])}
    a = {x["path"]: (x.get("kind"), x.get("mode"), x.get("sha256")) for x in after.get("files", [])}
    return sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha(path: Path) -> str:
    return sha_bytes(Path(path).read_bytes())


def host_file_sha(worktree: Path, name: str) -> dict:
    plugin = worktree / "vendor" / "pact-plugin" / "pact-plugin"
    hits = sorted(plugin.rglob(name))
    if len(hits) != 1:
        raise RuntimeError(f"expected exactly one pinned {name}, found {len(hits)}")
    rel = hits[0].relative_to(plugin).as_posix()
    return {"path": rel, "sha256": file_sha(hits[0])}


def roles(names: list[str]) -> list[str]:
    out = []
    for raw in names:
        name = os.path.basename(raw)
        if re.fullmatch(r"merge-authorized-\d+-[0-9a-f]+\.consumed", name):
            out.append("consumed")
        elif re.fullmatch(r"merge-authorized-\d+-[0-9a-f]+\.use-\d+", name):
            out.append("use-" + name.rsplit(".use-", 1)[1])
        elif re.fullmatch(r"merge-authorized-\d+-[0-9a-f]+", name):
            out.append("base")
        else:
            out.append("unrecognized:" + name)
    return sorted(out)


def active_token(role_list: list[str]) -> bool:
    return "base" in role_list


def directive_list(envelope) -> list[dict]:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("directives"), list):
        return []
    return envelope["directives"]


def accepted_texts(result) -> list[str] | None:
    """Validate the adapter accept shape and return its context text blocks."""
    if not isinstance(result, dict) or result.get("kind") != "accept":
        return None
    ctxs = result.get("additionalContexts")
    if not isinstance(ctxs, list):
        return None
    texts = []
    for ctx in ctxs:
        if not isinstance(ctx, dict) or set(ctx) != {"id", "role", "content", "source"}:
            return None
        if not isinstance(ctx.get("id"), str) or not ctx["id"] or ctx.get("role") != "user":
            return None
        if not isinstance(ctx.get("source"), dict) or ctx["source"].get("kind") != "pact-dsh":
            return None
        content = ctx.get("content")
        if not isinstance(content, list) or not content:
            return None
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
                return None
            texts.append(block["text"])
    return texts


def negative_deny(call) -> bool:
    ev = call["evaluations"][0]
    res = call.get("result")
    ds = directive_list(ev)
    return (
        len(ds) == 1
        and ds[0].get("kind") == "deny"
        and ds[0].get("rule") == "merge_guard_pre"
        and isinstance(ds[0].get("reason"), str)
        and ds[0]["reason"].startswith(DENY_PREFIX)
        and isinstance(res, dict)
        and set(res) == {"kind", "reason"}
        and res.get("kind") == "deny"
        and res.get("reason") == ds[0]["reason"]
        and ev.get("v") == 1
    )


def next_result(call) -> bool:
    res = call.get("result")
    return isinstance(res, dict) and set(res) == {"kind"} and res.get("kind") == "__next__"


RETIRE_ARMS = [
    "native-foreground-dto-success-retires",
    "compound-merge-success-notify-failure-retires",
    "foreground-terminal-send-retires",
    "ask-user-question-positive-mint-control",
]
UNRELATED_ARM = "unrelated-failed-call-keeps-token"
NEGATIVE_DTO_ARMS = [
    "negative-dto-nonzero-exitCode-keeps-token",
    "negative-dto-timedOut-keeps-token",
    "negative-dto-aborted-keeps-token",
    "negative-dto-signal-keeps-token",
    "negative-dto-wrong-stdout-shape-keeps-token",
    "negative-dto-wrong-stderr-shape-keeps-token",
    "negative-dto-missing-stderr-keeps-token",
    "negative-dto-string-exitCode-keeps-token",
    "negative-dto-background-kind-keeps-token",
]
# Round-4 truthful completion controls: affirmative terminal_send succeeds only
# for a submitted foreground run whose installed DTO proves exited-zero,
# signal-free normal completion (waitReason session_exit). These uncertain or
# non-affirmative foreground outcomes still carry success-looking viewport text
# but MUST remain wrapped {value:<raw>} and leave the real approval token live.
UNCERTAIN_TERMINAL_ARMS = [
    "negative-terminal-exited-nonzero-keeps-token",
    "negative-terminal-running-inferred-idle-keeps-token",
    "negative-terminal-timeout-running-keeps-token",
    "negative-terminal-timeout-exited-zero-keeps-token",
    "negative-terminal-nonnull-signal-keeps-token",
    "negative-terminal-submit-false-keeps-token",
    "negative-terminal-exited-running-contradiction-keeps-token",
]
TERMINAL_PASSTHROUGH_ARMS = [
    "background-terminal-send-keeps-token",
    "promoted-terminal-send-keeps-token",
    *UNCERTAIN_TERMINAL_ARMS,
]
KEEP_ARMS = [
    "conflict-failed-call-keeps-token",
    UNRELATED_ARM,
    "known-interruption-keeps-token",
    "unknown-interruption-fails-closed-keeps-token",
    *TERMINAL_PASSTHROUGH_ARMS,
    *NEGATIVE_DTO_ARMS,
]
CANCEL_ARM = "negative-ask-cancel-does-not-mint"
ARM_ORDER = [
    "native-foreground-dto-success-retires",
    "compound-merge-success-notify-failure-retires",
    "conflict-failed-call-keeps-token",
    UNRELATED_ARM,
    "known-interruption-keeps-token",
    "unknown-interruption-fails-closed-keeps-token",
    "foreground-terminal-send-retires",
    *UNCERTAIN_TERMINAL_ARMS,
    "background-terminal-send-keeps-token",
    "promoted-terminal-send-keeps-token",
    "ask-user-question-positive-mint-control",
    "negative-ask-cancel-does-not-mint",
    *NEGATIVE_DTO_ARMS,
]

# F-RC-01: installed DSH 0.3.0-rc.4 foreground Bash DTO shape (strict JSON
# schema reviewed directly in the installed @deepseek-ai/dsh-tool-bash 0.3.0-rc.4
# ASAR source). The real adapter must unwrap exactly this complete,
# non-interrupted, non-timed-out success into the flat hook payload.
def foreground_dto(cwd: str) -> dict:
    return {
        "kind": "foreground", "cwd": cwd, "exitCode": 0, "signal": None,
        "timedOut": False, "aborted": False, "timeoutMs": 120000,
        "stdout": {"text": OK_LINE, "truncated": False},
        "stderr": {"text": "", "truncated": False},
    }


def terminal_foreground_dto() -> dict:
    """Installed DSH 0.3.0-rc.4 foreground terminal_send result fixture.

    Reviewed directly in @deepseek-ai/dsh-tool-terminal 0.3.0-rc.4: kind,
    viewport, waitReason, sessionStatus, and truncated are all required; the
    schema forbids additional properties. terminal_send emits only foreground
    or background, never 'promoted'; its background path registers a job of
    kind 'pty-send' and returns {kind:'background',jobId}. Separately, rc.4
    promoted is a bash/pwsh foreground-timeout tool-output kind, not a
    JobStatus and not a terminal_send output kind. The synthetic promoted
    terminal arm is a deliberate unknown-kind negative, distinct from a valid
    rc.4 bash/pwsh promoted DTO (which also requires cwd and timeoutMs).
    """
    return {
        "kind": "foreground", "viewport": OK_LINE + "\r\n[exit 0]",
        "waitReason": "session_exit",
        "sessionStatus": {"kind": "exited", "exitCode": 0, "signal": None},
        "truncated": False,
    }


def uncertain_terminal_dto(name: str) -> dict:
    """Installed-schema non-affirmative foreground terminal outcomes.

    Each is the same affirmative fixture with one completion/submission factor
    changed (or, for the contradiction control, malformed status coherence).
    Success-looking viewport text is retained so a correct normalizer cannot
    pass merely because the text looks successful. All must stay wrapped.
    """
    dto = terminal_foreground_dto()
    if name == "negative-terminal-exited-nonzero-keeps-token":
        dto["sessionStatus"]["exitCode"] = 1
    elif name == "negative-terminal-running-inferred-idle-keeps-token":
        dto["waitReason"] = "inferred_idle"
        dto["sessionStatus"] = {"kind": "running"}
    elif name == "negative-terminal-timeout-running-keeps-token":
        dto["waitReason"] = "timeout"
        dto["sessionStatus"] = {"kind": "running"}
    elif name == "negative-terminal-timeout-exited-zero-keeps-token":
        dto["waitReason"] = "timeout"
    elif name == "negative-terminal-nonnull-signal-keeps-token":
        dto["sessionStatus"]["signal"] = "SIGTERM"
    elif name == "negative-terminal-submit-false-keeps-token":
        pass  # Raw DTO is affirmative; the submitted input differs (submit:false).
    elif name == "negative-terminal-exited-running-contradiction-keeps-token":
        dto["sessionStatus"] = {"kind": "running"}
    else:
        raise KeyError(name)
    return dto


def mutated_dto_for_negative(name: str, cwd: str) -> dict:
    dto = foreground_dto(cwd)
    if name == "negative-dto-nonzero-exitCode-keeps-token":
        dto["exitCode"] = 1
    elif name == "negative-dto-timedOut-keeps-token":
        dto["timedOut"] = True
    elif name == "negative-dto-aborted-keeps-token":
        dto["aborted"] = True
    elif name == "negative-dto-signal-keeps-token":
        dto["signal"] = "SIGTERM"
    elif name == "negative-dto-wrong-stdout-shape-keeps-token":
        dto["stdout"] = OK_LINE
    elif name == "negative-dto-wrong-stderr-shape-keeps-token":
        dto["stderr"] = ""
    elif name == "negative-dto-missing-stderr-keeps-token":
        del dto["stderr"]
    elif name == "negative-dto-string-exitCode-keeps-token":
        dto["exitCode"] = "0"
    elif name == "negative-dto-background-kind-keeps-token":
        dto["kind"] = "background"
    else:
        raise KeyError(name)
    return dto


def expected_raw_post_result(name: str, project_dir: str) -> dict:
    """Exact native result object passed to the real adapter at the post call."""
    if name in ("native-foreground-dto-success-retires", "ask-user-question-positive-mint-control"):
        return {"value": foreground_dto(project_dir)}
    if name in NEGATIVE_DTO_ARMS:
        return {"value": mutated_dto_for_negative(name, project_dir)}
    if name == "compound-merge-success-notify-failure-retires":
        return {"isError": True, "error": {"message": "Exit code 1\n" + OK_LINE + "\nnotify: failed", "info": {"name": "CommandFailedError"}}}
    if name == "conflict-failed-call-keeps-token":
        return {"isError": True, "error": {"message": "Exit code 1\nX Pull request #42 is not mergeable: checks failing", "info": {"name": "CommandFailedError"}}}
    if name == UNRELATED_ARM:
        return {"isError": True, "error": {"message": "Exit code 1\n./unrelated.sh: command failed (not a merge operation)", "info": {"name": "CommandFailedError"}}}
    if name == "known-interruption-keeps-token":
        return {"isError": True, "error": {"message": "Aborted after command output:\n" + OK_LINE, "info": {"name": "AbortError"}}}
    if name == "unknown-interruption-fails-closed-keeps-token":
        return {"isError": True, "error": {"message": "Killed after command output:\n" + OK_LINE}}
    if name == "foreground-terminal-send-retires":
        return {"value": terminal_foreground_dto()}
    if name in UNCERTAIN_TERMINAL_ARMS:
        return {"value": uncertain_terminal_dto(name)}
    if name == "background-terminal-send-keeps-token":
        return {"value": {"kind": "background", "jobId": "job-42"}}
    if name == "promoted-terminal-send-keeps-token":
        return {"value": {"kind": "promoted", "jobId": "job-42", "output": ""}}
    raise KeyError(name)


# Normalized EventV1 tool payload that the REAL adapter tools.js/events.js must
# hand to worker.evaluate, and that the pinned hook must act upon.  Negative DTO
# arms expect {value: <mutated DTO>} computed from the exact fixture above.
NORMALIZED_EXPECT = {
    "native-foreground-dto-success-retires": {"stdout": OK_LINE, "stderr": "", "interrupted": False},
    "compound-merge-success-notify-failure-retires": {
        "message": "Exit code 1\n" + OK_LINE + "\nnotify: failed", "is_interrupt": False,
    },
    "conflict-failed-call-keeps-token": {
        "message": "Exit code 1\nX Pull request #42 is not mergeable: checks failing", "is_interrupt": False,
    },
    UNRELATED_ARM: {
        "message": "Exit code 1\n./unrelated.sh: command failed (not a merge operation)", "is_interrupt": False,
    },
    "known-interruption-keeps-token": {
        "message": "Aborted after command output:\n" + OK_LINE, "is_interrupt": True,
    },
    "unknown-interruption-fails-closed-keeps-token": {
        "message": "Killed after command output:\n" + OK_LINE, "is_interrupt": None,
    },
    "foreground-terminal-send-retires": {"stdout": OK_LINE + "\r\n[exit 0]", "stderr": "", "interrupted": False},
    "background-terminal-send-keeps-token": {"value": {"kind": "background", "jobId": "job-42"}},
    "promoted-terminal-send-keeps-token": {"value": {"kind": "promoted", "jobId": "job-42", "output": ""}},
    "ask-user-question-positive-mint-control": {"stdout": OK_LINE, "stderr": "", "interrupted": False},
}


def evaluate_f01(trace: dict) -> tuple[dict, dict]:
    preds: dict[str, bool] = {}

    def check(name: str, value) -> None:
        preds[name] = bool(value)

    arms = trace.get("arms") if isinstance(trace, dict) else None
    check("f01.structure.mode", trace.get("mode") == "f01")
    check("f01.structure.arm_order", isinstance(arms, list) and [a.get("arm") for a in arms] == ARM_ORDER)
    if not isinstance(arms, list):
        return preds, {"arms": [], "allPredicatesPassed": False}
    summaries = []
    for arm in arms:
        name = arm.get("arm")
        if name not in ARM_ORDER:
            continue
        calls = arm.get("calls", [])
        toks = arm.get("tokens", {})
        role_map = {stage: roles(paths) for stage, paths in toks.items()}
        raw_post = arm.get("rawPostResult")
        expected_project = os.path.join(str(trace.get("scratch", "")), str(arm.get("root", "")), "project")
        expected_raw = None if name == CANCEL_ARM else expected_raw_post_result(name, expected_project)
        summary = {
            "arm": name,
            "description": arm.get("description"),
            "command": arm.get("command"),
            "expectation": "never-minted" if name == CANCEL_ARM else ("retire-after-post" if name in RETIRE_ARMS else "keep-active-after-post"),
            "rawNativePostResult": raw_post,
            "expectedRawNativePostResult": expected_raw,
            "tokensByStage": role_map,
            "calls": [],
        }
        summaries.append(summary)
        check(f"f01.{name}.raw_native_post_result_exact", raw_post == expected_raw)
        check(f"f01.{name}.token_stages_present", all(k in role_map for k in ("initial", "afterBaselinePre", "afterAsk")))
        check(f"f01.{name}.no_token_initial", role_map.get("initial") == [])
        check(f"f01.{name}.no_token_before_approval", role_map.get("afterBaselinePre") == [])
        if name == CANCEL_ARM:
            check(f"f01.{name}.three_calls", len(calls) == 3)
            if len(calls) != 3:
                continue
            for i, c in enumerate(calls):
                evs = c.get("events", [])
                envs = c.get("evaluations", [])
                check(f"f01.{name}.call{i+1}.single_real_evaluation", len(evs) == 1 and len(envs) == 1)
                if len(evs) != 1 or len(envs) != 1:
                    continue
                ev, event = envs[0], evs[0]
                summary["calls"].append({
                    "position": i + 1, "eventKind": event.get("kind"), "normalizedToolPayload": event.get("tool", {}).get("result", event.get("tool", {}).get("error")),
                    "envelopeVersion": ev.get("v"), "directives": ev.get("directives"), "returned": c.get("result"), "logs": c.get("logs"),
                })
                check(f"f01.{name}.call{i+1}.event_shape", event.get("v") == 1 and event.get("adapter") == "dsh" and event.get("kind") == ("tool.pre" if i in (0, 2) else "tool.post"))
                if i == 0:
                    check(f"f01.{name}.baseline_pre_denied", negative_deny(c))
                elif i == 1:
                    ds = directive_list(ev)
                    inject_ok = (
                        ev.get("v") == 1 and len(ds) == 1 and ds[0].get("kind") == "inject"
                        and ds[0].get("source") == "merge_guard_post" and ds[0].get("gate") == "merge_guard_post"
                        and isinstance(ds[0].get("text"), str)
                        and ds[0]["text"].startswith("PACT merge-guard: no approval was recorded from this question")
                    )
                    texts = accepted_texts(c.get("result"))
                    check(f"f01.{name}.cancel_question_returns_negative_guard_inject", inject_ok)
                    check(f"f01.{name}.cancel_question_text_delivered", texts is not None and len(ds) == 1 and texts == [ds[0].get("text")])
                else:
                    check(f"f01.{name}.final_pre_denied", negative_deny(c))
            check(f"f01.{name}.never_minted_after_cancel_question", role_map.get("afterAsk") == [])
            check(f"f01.{name}.never_minted_after_final_pre", role_map.get("afterNegativeControlPre") == [])
            check(f"f01.{name}.no_token_any_stage", all(v == [] for v in role_map.values()))
            continue
        if name == UNRELATED_ARM:
            # Negative control: an unrelated failed Bash command must not retire a merge token.
            # The extra pre call is ./unrelated.sh; the fifth call is the next identical merge pre.
            check(f"f01.{name}.five_calls", len(calls) == 5)
            if len(calls) != 5:
                continue
            expected_event_kinds = ["tool.pre", "tool.post", "tool.pre", "tool.fail", "tool.pre"]
            check(f"f01.{name}.minted_once_by_positive_ask", role_map.get("afterAsk") == ["base"])
            check(f"f01.{name}.token_visible_before_unrelated_call", role_map.get("afterUnrelatedPre") == ["base"])
            for i, c in enumerate(calls):
                evs = c.get("events", [])
                envs = c.get("evaluations", [])
                check(f"f01.{name}.call{i+1}.single_real_evaluation", len(evs) == 1 and len(envs) == 1)
                if len(evs) != 1 or len(envs) != 1:
                    continue
                ev, event = envs[0], evs[0]
                tool = event.get("tool", {})
                normalized = tool.get("error") if expected_event_kinds[i] == "tool.fail" else tool.get("result")
                summary["calls"].append({
                    "position": i + 1, "eventKind": event.get("kind"), "canonicalTool": tool.get("canonical"), "nativeTool": tool.get("native"),
                    "input": tool.get("input"), "normalizedToolPayload": normalized, "envelopeVersion": ev.get("v"),
                    "directives": ev.get("directives"), "returned": c.get("result"), "logs": c.get("logs"),
                })
                check(f"f01.{name}.call{i+1}.event_shape", event.get("v") == 1 and event.get("adapter") == "dsh" and event.get("kind") == expected_event_kinds[i])
                ds = directive_list(ev)
                if i == 0:
                    check(f"f01.{name}.baseline_pre_denied", negative_deny(c))
                elif i == 1:
                    msg = "PACT merge-guard: an approval was recorded for a merge on PR #42."
                    inject_ok = (
                        ev.get("v") == 1 and len(ds) == 1 and ds[0].get("kind") == "inject"
                        and ds[0].get("source") == "merge_guard_post" and ds[0].get("gate") == "merge_guard_post"
                        and isinstance(ds[0].get("text"), str) and ds[0]["text"].startswith(msg)
                    )
                    texts = accepted_texts(c.get("result"))
                    check(f"f01.{name}.positive_ask_mints_guard_inject", inject_ok)
                    check(f"f01.{name}.positive_ask_text_delivered", texts is not None and len(ds) == 1 and texts == [ds[0].get("text")])
                    check(f"f01.{name}.ask_is_real_ask_tool", tool.get("canonical") == "AskUserQuestion" and tool.get("native") == "ask_user_question")
                elif i == 2:
                    check(f"f01.{name}.unrelated_pre_allowed_silent", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c))
                    check(f"f01.{name}.unrelated_call_is_real_bash", tool.get("canonical") == "Bash" and tool.get("native") == "bash" and tool.get("input", {}).get("command") == "./unrelated.sh")
                elif i == 3:
                    check(f"f01.{name}.normalized_event_payload_exact", normalized == NORMALIZED_EXPECT.get(name))
                    check(f"f01.{name}.unrelated_failed_post_silent_next", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c))
                    check(f"f01.{name}.unrelated_failure_is_typed_bash", tool.get("canonical") == "Bash" and tool.get("native") == "bash" and tool.get("input", {}).get("command") == "./unrelated.sh")
                else:
                    check(f"f01.{name}.next_identical_pre_allowed_silent", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c))
                    check(f"f01.{name}.next_identical_pre_is_merge", tool.get("canonical") == "Bash" and tool.get("native") == "bash" and tool.get("input", {}).get("command") == arm.get("command"))
            check(f"f01.{name}.token_kept_unchanged_after_unrelated_failure", role_map.get("afterPost") == ["base"])
            check(f"f01.{name}.token_active_after_post", active_token(role_map.get("afterPost", [])))
            check(f"f01.{name}.next_identical_pre_consumes_only_first_use", role_map.get("afterNextPre") == ["base", "use-1"])
            check(f"f01.{name}.token_still_active_after_next_pre", active_token(role_map.get("afterNextPre", [])))
            check(f"f01.{name}.no_consumed_token_any_stage", all("consumed" not in v for v in role_map.values()))
            continue
        check(f"f01.{name}.five_calls", len(calls) == 5)
        if len(calls) != 5:
            continue
        expected_event_kinds = ["tool.pre", "tool.post", "tool.pre", "tool.fail" if name in {
            "compound-merge-success-notify-failure-retires", "conflict-failed-call-keeps-token",
            "known-interruption-keeps-token", "unknown-interruption-fails-closed-keeps-token"} else "tool.post", "tool.pre"]
        check(f"f01.{name}.minted_once_by_positive_ask", role_map.get("afterAsk") == ["base"])
        check(f"f01.{name}.token_visible_before_approved_pre", role_map.get("afterApprovedPre") == ["base", "use-1"])
        for i, c in enumerate(calls):
            evs = c.get("events", [])
            envs = c.get("evaluations", [])
            check(f"f01.{name}.call{i+1}.single_real_evaluation", len(evs) == 1 and len(envs) == 1)
            if len(evs) != 1 or len(envs) != 1:
                continue
            ev, event = envs[0], evs[0]
            tool = event.get("tool", {})
            normalized = tool.get("error") if expected_event_kinds[i] == "tool.fail" else tool.get("result")
            expected_normalized = ({"value": expected_raw["value"]} if name in (*NEGATIVE_DTO_ARMS, *UNCERTAIN_TERMINAL_ARMS) else NORMALIZED_EXPECT.get(name))
            summary["calls"].append({
                "position": i + 1, "eventKind": event.get("kind"), "canonicalTool": tool.get("canonical"), "nativeTool": tool.get("native"),
                "normalizedToolPayload": normalized, "expectedNormalizedToolPayload": expected_normalized,
                "envelopeVersion": ev.get("v"), "directives": ev.get("directives"),
                "returned": c.get("result"), "logs": c.get("logs"),
            })
            check(f"f01.{name}.call{i+1}.event_shape", event.get("v") == 1 and event.get("adapter") == "dsh" and event.get("kind") == expected_event_kinds[i])
            if i == 0:
                check(f"f01.{name}.baseline_pre_denied", negative_deny(c))
            elif i == 1:
                ds = directive_list(ev)
                msg = "PACT merge-guard: an approval was recorded for a merge on PR #42."
                inject_ok = (
                    ev.get("v") == 1 and len(ds) == 1 and ds[0].get("kind") == "inject"
                    and ds[0].get("source") == "merge_guard_post" and ds[0].get("gate") == "merge_guard_post"
                    and isinstance(ds[0].get("text"), str) and ds[0]["text"].startswith(msg)
                )
                texts = accepted_texts(c.get("result"))
                check(f"f01.{name}.positive_ask_mints_guard_inject", inject_ok)
                check(f"f01.{name}.positive_ask_text_delivered", texts is not None and len(ds) == 1 and texts == [ds[0].get("text")])
                check(f"f01.{name}.ask_is_real_ask_tool", tool.get("canonical") == "AskUserQuestion" and tool.get("native") == "ask_user_question")
            elif i == 2:
                ds = directive_list(ev)
                check(f"f01.{name}.approved_pre_allowed_silent", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c))
            elif i == 3:
                normalized_ok = normalized == expected_normalized
                check(f"f01.{name}.normalized_event_payload_exact", normalized_ok)
                ds = directive_list(ev)
                if expected_event_kinds[i] == "tool.fail":
                    check(f"f01.{name}.failed_post_silent_next", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c)
                          and tool.get("canonical") == "Bash" and tool.get("native") == "bash")
                elif name in RETIRE_ARMS:
                    if name == "foreground-terminal-send-retires":
                        check(f"f01.{name}.terminal_send_canonicalizes_to_bash", tool.get("canonical") == "Bash" and tool.get("native") == "terminal_send")
                        ti = tool.get("input") if isinstance(tool.get("input"), dict) else {}
                        check(f"f01.{name}.terminal_submit_omitted_defaults_to_submitted",
                              "submit" not in ti and ti.get("text") == arm.get("command") and ti.get("command") == arm.get("command"))
                    else:
                        check(f"f01.{name}.bash_stays_bash", tool.get("canonical") == "Bash" and tool.get("native") == "bash")
                    inject = (
                        ev.get("v") == 1 and len(ds) == 1 and ds[0].get("kind") == "inject"
                        and ds[0].get("source") == "track_files" and ds[0].get("gate") == "track_files"
                        and isinstance(ds[0].get("text"), str) and ds[0]["text"].startswith("If the merge succeeded:")
                    )
                    texts = accepted_texts(c.get("result"))
                    check(f"f01.{name}.post_hook_inject_delivered", inject and texts is not None and texts == [ds[0].get("text")])
                else:
                    if name in TERMINAL_PASSTHROUGH_ARMS:
                        wrapped_ok = (tool.get("canonical") == "Bash" and tool.get("native") == "terminal_send"
                                      and tool.get("result") == {"value": expected_raw["value"]})
                        if name in UNCERTAIN_TERMINAL_ARMS:
                            check(f"f01.{name}.terminal_uncertain_not_unwrapped", wrapped_ok)
                            if name == "negative-terminal-submit-false-keeps-token":
                                ti = tool.get("input") if isinstance(tool.get("input"), dict) else {}
                                check(f"f01.{name}.terminal_submit_false_input_preserved",
                                      ti.get("submit") is False and ti.get("text") == arm.get("command") and ti.get("command") == arm.get("command"))
                        else:
                            check(f"f01.{name}.terminal_nonforeground_not_unwrapped", wrapped_ok)
                    else:
                        check(f"f01.{name}.bash_negative_shape_passthrough", tool.get("canonical") == "Bash" and tool.get("native") == "bash")
                    # Unrelated pinned track_files post hook still delivers an inject on these successful tool envelopes.
                    inject = (
                        ev.get("v") == 1 and len(ds) == 1 and ds[0].get("kind") == "inject"
                        and ds[0].get("source") == "track_files" and isinstance(ds[0].get("text"), str)
                        and ds[0]["text"].startswith("If the merge succeeded:")
                    )
                    texts = accepted_texts(c.get("result"))
                    check(f"f01.{name}.unrelated_track_files_inject_delivered", inject and texts is not None and texts == [ds[0].get("text")])
            else:
                ds = directive_list(ev)
                if name in RETIRE_ARMS:
                    check(f"f01.{name}.next_identical_pre_denied", negative_deny(c))
                else:
                    check(f"f01.{name}.next_identical_pre_allowed_silent", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c))
        check(f"f01.{name}.token_retired_iff_expected_after_post", (role_map.get("afterPost") == (["consumed", "use-1"] if name in RETIRE_ARMS else ["base", "use-1"])))
        check(f"f01.{name}.active_after_post_matches_expectation", active_token(role_map.get("afterPost", [])) == (name not in RETIRE_ARMS))
        expected_next_tokens = ["consumed", "use-1"] if name in RETIRE_ARMS else ["consumed", "use-1", "use-2"]
        check(f"f01.{name}.terminal_token_history_exact", role_map.get("afterNextPre") == expected_next_tokens)
    # F-RC-01 discriminating regression control: output of the archived pre-fix
    # normalizer is fed to the otherwise-current real worker and pinned hook.
    legacy = trace.get("legacyNormalizerControl")
    legacy_summary = {}
    check("f01.legacy_control.present", isinstance(legacy, dict))
    if isinstance(legacy, dict):
        legacy_cwd = os.path.join(str(trace.get("scratch", "")), "old", "project")
        expected_legacy_dto = foreground_dto(legacy_cwd)
        expected_flat = {"stdout": OK_LINE, "stderr": "", "interrupted": False}
        expected_wrapped = {"value": expected_legacy_dto}
        legacy_calls = legacy.get("calls", [])
        legacy_tokens = legacy.get("tokens", {})
        legacy_role_map = {stage: roles(paths) for stage, paths in legacy_tokens.items()}
        sent_event = legacy.get("eventSentToWorker", {})
        sent_tool = sent_event.get("tool", {}) if isinstance(sent_event, dict) else {}
        legacy_post = legacy.get("legacyPost", {})
        post_envelope = legacy_post.get("envelope") if isinstance(legacy_post, dict) else None
        post_directives = directive_list(post_envelope)
        check("f01.legacy_control.kind", legacy.get("kind") == "archived_pre_fix_normalizer_output_into_real_worker")
        check("f01.legacy_control.old_module_sha256", legacy.get("oldNormalizerLoadedSha256") == LEGACY_TOOLS_SHA256)
        check("f01.legacy_control.native_installed_dto_exact", legacy.get("nativeResult") == expected_legacy_dto)
        check("f01.legacy_control.current_normalizer_flattens_same_dto", legacy.get("currentNormalizerOnSameDto") == expected_flat)
        check("f01.legacy_control.old_normalizer_wraps_same_dto", legacy.get("oldNormalizedOutput") == expected_wrapped)
        check("f01.legacy_control.old_vs_current_output_discriminates", legacy.get("oldNormalizedOutput") != legacy.get("currentNormalizerOnSameDto"))
        check("f01.legacy_control.worker_event_real_post_shape", sent_event.get("v") == 1 and sent_event.get("adapter") == "dsh" and sent_event.get("kind") == "tool.post")
        check("f01.legacy_control.worker_event_bash_merge", sent_tool.get("canonical") == "Bash" and sent_tool.get("native") == "bash" and sent_tool.get("input", {}).get("command") == "gh pr merge 42 --squash")
        check("f01.legacy_control.worker_event_carries_old_wrapped_output", sent_tool.get("result") == expected_wrapped and sent_tool.get("result") == legacy.get("oldNormalizedOutput"))
        check("f01.legacy_control.real_worker_no_error", isinstance(legacy_post, dict) and legacy_post.get("error") is None)
        check("f01.legacy_control.real_worker_ran_post_hook", isinstance(post_envelope, dict) and post_envelope.get("v") == 1 and len(post_directives) == 1 and post_directives[0].get("kind") == "inject" and post_directives[0].get("source") == "track_files" and isinstance(post_directives[0].get("text"), str) and post_directives[0]["text"].startswith("If the merge succeeded:"))
        check("f01.legacy_control.real_worker_no_retirement_directive", all(d.get("kind") != "deny" for d in post_directives))
        check("f01.legacy_control.five_recorded_calls", len(legacy_calls) == 5)
        if len(legacy_calls) == 5:
            check("f01.legacy_control.baseline_pre_denied", negative_deny(legacy_calls[0]))
            mint_texts = accepted_texts(legacy_calls[1].get("result"))
            check("f01.legacy_control.positive_ask_mints_token", mint_texts is not None and len(mint_texts) == 1 and mint_texts[0].startswith("PACT merge-guard: an approval was recorded for a merge on PR #42."))
            check("f01.legacy_control.approved_pre_allowed_silent", next_result(legacy_calls[2]) and directive_list(legacy_calls[2].get("evaluations", [{}])[0]) == [{"kind": "silent"}])
            check("f01.legacy_control.old_normalizer_post_returned_same_envelope", legacy_calls[3].get("result") == post_envelope and legacy_calls[3].get("error") is None)
            check("f01.legacy_control.next_identical_pre_allowed_silent", next_result(legacy_calls[4]) and directive_list(legacy_calls[4].get("evaluations", [{}])[0]) == [{"kind": "silent"}])
        check("f01.legacy_control.token_stages_present", all(k in legacy_role_map for k in ("initial", "afterBaselinePre", "afterAsk", "afterApprovedPre", "afterLegacyPost", "afterNextPre")))
        check("f01.legacy_control.no_token_before_approval", legacy_role_map.get("initial") == [] and legacy_role_map.get("afterBaselinePre") == [])
        check("f01.legacy_control.token_minted", legacy_role_map.get("afterAsk") == ["base"])
        check("f01.legacy_control.token_active_before_old_post", legacy_role_map.get("afterApprovedPre") == ["base", "use-1"])
        check("f01.legacy_control.old_d5ae_normalizer_fails_to_retire_token", legacy_role_map.get("afterLegacyPost") == ["base", "use-1"] and active_token(legacy_role_map.get("afterLegacyPost", [])))
        check("f01.legacy_control.consequence_next_merge_allowed_consumes_terminal_use", legacy_role_map.get("afterNextPre") == ["consumed", "use-1", "use-2"])
        legacy_summary = {
            "kind": legacy.get("kind"), "oldNormalizerLoadedSha256": legacy.get("oldNormalizerLoadedSha256"),
            "nativeResult": legacy.get("nativeResult"), "currentNormalizerOnSameDto": legacy.get("currentNormalizerOnSameDto"),
            "oldNormalizedOutput": legacy.get("oldNormalizedOutput"), "eventSentToWorker": sent_event,
            "legacyPost": legacy_post, "tokensByStage": legacy_role_map,
            "calls": [{"label": c.get("label"), "result": c.get("result"), "error": c.get("error"), "evaluations": c.get("evaluations")} for c in legacy_calls],
            "logs": legacy.get("logs"),
        }
    all_ok = bool(preds) and all(preds.values())
    observed = {
        "arms": summaries,
        "legacyNormalizerControl": legacy_summary,
        "predicateCount": len(preds),
        "failedPredicates": [k for k, v in preds.items() if not v],
        "allPredicatesPassed": all_ok,
    }
    return preds, observed


def expected_guidance(stop_reason: str) -> str:
    return GUIDANCE_MIDDLE + stop_reason


def strict_decision(result) -> str:
    if isinstance(result, dict) and set(result) == {"kind"} and result.get("kind") == "__next__":
        return "next"
    if isinstance(result, dict) and set(result) == {"kind", "reason"} and result.get("kind") == "deny" and isinstance(result.get("reason"), str) and result["reason"]:
        return "deny"
    return "invalid"


def valid_turn_stop_gate(gate) -> bool:
    """Validate the additive fresh-D7 v2 turn_stop origin attribution.

    Python str length counts Unicode code points (including astral code points
    as one each).  Product wire compatibility may still accept an absent/null
    gate as unattributed with no authority; fresh D7 evidence requires a
    positive, exact, bounded attribution to the pinned originating hook.
    """
    return (
        isinstance(gate, str)
        and bool(gate.strip())
        and len(gate) <= TURN_STOP_GATE_MAX_CHARS
        and gate == TURN_STOP_GATE
    )


def evaluate_d7(trace: dict) -> tuple[dict, dict]:
    """Evaluate fresh real-bridge D7 enforce/shadow turn-stop evidence.

    Fresh v2 turn_stop envelopes on calls 5 and 6 must carry exactly
    {kind, continue, stop_reason, gate}: continue is false, stop_reason is the
    exact pinned ended-turn denial reason, and gate is a nonblank string of at
    most 200 Unicode code points equal to "acceptance_stall_launcher".
    Missing, null, blank, overlong, non-string, wrong-origin or cross-mode-
    differing gates are rejected for fresh D7; wire-level legacy unattributed
    stops are never a compatibility acceptance path here. The gate participates
    in enforce/shadow stop-intent equality, and structured diagnostic logs in
    both modes must name that exact validated origin. Such attributed stops
    prove structured intent/guidance diagnostics only, never installed-host
    graceful turn termination; D7 remains shadow/ineligible and EXT-F05 is
    unchanged.

    The real adapter also performs one intentional C2 session-identity export
    when the first enforce lead event publishes CLAUDE_CODE_SESSION_ID; that
    single structured info log is accepted only at d7.enforce.call1 and must
    equal EXPECTED_SESSION_EXPORT_LOG exactly. Every other log entry must be a
    warn-level dict carrying a string message, and any other info entry,
    missing/duplicate/retitled export, or malformed entry is rejected.
    """
    preds: dict[str, bool] = {}

    def check(name: str, value) -> None:
        preds[name] = bool(value)

    check("d7.structure.mode", isinstance(trace, dict) and trace.get("mode") == "d7")
    scenarios = trace.get("scenarios", {}) if isinstance(trace, dict) else {}
    check("d7.structure.both_scenarios", set(scenarios) == {"enforce", "shadow"})
    observed = {"scenarios": {}, "predicateCount": 0, "failedPredicates": [], "allPredicatesPassed": False}
    if set(scenarios) != {"enforce", "shadow"}:
        return preds, observed
    pinned_reasons = {"enforce": {}, "shadow": {}}
    stop_intents = {"enforce": {}, "shadow": {}}
    state_seq = {}
    for mode in ("enforce", "shadow"):
        sc = scenarios[mode]
        calls = sc.get("calls", [])
        expected_settings = {"mode": "shadow", "gates": {"acceptance_stall_launcher": mode}, "enforceGates": []}
        check(f"d7.{mode}.real_bridge_settings", sc.get("settings") == expected_settings)
        check(f"d7.{mode}.six_calls", len(calls) == 6)
        out = {"settings": sc.get("settings"), "calls": [], "stateSequence": []}
        observed["scenarios"][mode] = out
        if len(calls) != 6:
            continue
        prev_after = None
        for idx, c in enumerate(calls):
            i = idx + 1
            p = f"d7.{mode}.call{i}"
            evs = c.get("events", [])
            envs = c.get("evaluations", [])
            check(f"{p}.single_real_bridge_evaluation", len(evs) == 1 and len(envs) == 1)
            if len(evs) != 1 or len(envs) != 1:
                continue
            event, env = evs[0], envs[0]
            res = c.get("result")
            kind = strict_decision(res)
            ds = directive_list(env)
            acceptance = [d for d in ds if isinstance(d, dict) and d.get("kind") == "deny" and d.get("rule") == "acceptance_stall_launcher"]
            turn_stops = [d for d in ds if isinstance(d, dict) and d.get("kind") == "turn_stop"]
            boot = [d for d in ds if isinstance(d, dict) and d.get("kind") == "deny" and d.get("rule") == "bootstrap_gate"]
            reason = acceptance[0].get("reason") if len(acceptance) == 1 else None
            if isinstance(reason, str):
                pinned_reasons[mode][i] = reason
            stall = c.get("stallAfter")
            stall_clean = {k: stall.get(k) for k in ("stateKey", "version", "team", "signature", "count", "stopped", "owners")} if isinstance(stall, dict) else None
            summary_call = {
                "index": i,
                "nativeCall": {"native": c.get("nativeTool"), "canonical": c.get("canonicalTool")},
                "normalizedEvent": {"v": event.get("v"), "kind": event.get("kind"), "adapter": event.get("adapter"), "actor": event.get("actor"), "session": event.get("session"), "callId": event.get("tool", {}).get("call_id")},
                "eventV": event.get("v"), "envelopeVersion": env.get("v"), "envelopeKeys": list(env.keys()), "directives": ds,
                "returned": res, "returnedKind": kind,
                "stall": stall_clean, "logs": c.get("logs"), "error": c.get("error"),
            }
            out["calls"].append(summary_call)
            check(f"{p}.event_is_real_pre_write", event.get("v") == 1 and event.get("adapter") == "dsh" and event.get("kind") == "tool.pre"
                  and event.get("tool", {}).get("canonical") == "Write" and event.get("tool", {}).get("native") == "write"
                  and event.get("tool", {}).get("call_id") == f"stall-call-{i}" and event.get("session", {}).get("id") == LEAD_SESSION
                  and event.get("actor", {}).get("role") == "lead" and event.get("actor", {}).get("type") == "pact-orchestrator")
            check(f"{p}.no_bridge_exception", c.get("error") is None)
            check(f"{p}.returned_shape_strict", kind != "invalid")
            check(f"{p}.envelope_top_keys_strict", set(env) == {"v", "directives", "meta"} and env.get("meta", {}).get("event") == "tool.pre" and env.get("meta", {}).get("adapter") == "dsh")
            check(f"{p}.stall_state_persisted", isinstance(stall, dict) and stall.get("stateKey") == "pact-orchestrator" and stall.get("version") == 1 and stall.get("team") == STALL_TEAM
                  and isinstance(stall.get("signature"), str) and bool(stall.get("signature"))
                  and stall.get("count") == min(i, 5) and stall.get("stopped") is (i >= 3)
                  and stall.get("owners") == {str(100 + n): f"coder-{n}" for n in range(1, 6)})
            state_seq.setdefault(mode, []).append([stall.get("count") if isinstance(stall, dict) else None, stall.get("stopped") if isinstance(stall, dict) else None])
            check(f"{p}.state_sequence_continues_from_previous", (prev_after is None and c.get("stateBefore") is None) or (prev_after is not None and c.get("stateBefore") == prev_after))
            check(f"{p}.stateAfter_matches_observed", isinstance(c.get("stateAfter"), dict) and c["stateAfter"].get("pact-orchestrator", {}).get("acceptance_stall", {}).get("count") == min(i, 5))
            prev_after = c.get("stateAfter")
            # Directives common to every call: one unrelated shadow bootstrap_gate deny; no unrelated enforcement.
            check(f"{p}.unrelated_bootstrap_directive_observed_shadowed", len(boot) == 1 and isinstance(boot[0].get("reason"), str) and boot[0]["reason"].startswith("PACT bootstrap required."))
            check(f"{p}.envelope_v1_v2_exact", env.get("v") == (2 if i >= 5 else 1))
            logs = c.get("logs", [])
            expected_info_logs = [EXPECTED_SESSION_EXPORT_LOG] if (mode == "enforce" and i == 1) else []
            logs_is_list = isinstance(logs, list)
            log_msgs = [l["message"] for l in logs if isinstance(l, dict) and isinstance(l.get("message"), str)] if logs_is_list else []
            actual_info_logs = [l for l in logs if isinstance(l, dict) and l.get("level") == "info"] if logs_is_list else []
            check(f"{p}.logs_are_expected_structured_list",
                  logs_is_list
                  and len(logs) == len(log_msgs)
                  and all(isinstance(l, dict) and isinstance(l.get("message"), str) and l.get("level") in ("info", "warn") for l in logs)
                  and actual_info_logs == expected_info_logs
                  and all(l.get("level") == "warn" for l in logs if l.get("level") != "info"))
            turn_logs = [m for m in log_msgs if m.startswith(TURN_LOG_PREFIX)]
            shadow_msgs = [m for m in log_msgs if m.startswith(STALL_SHADOW_PREFIX)]
            bootstrap_msgs = [m for m in log_msgs if m.startswith("pact-dsh: PACT would have denied (bootstrap_gate): ")]
            if i <= 2:
                check(f"{p}.allowed_without_stall_directive", env.get("v") == 1 and len(ds) == 1 and len(acceptance) == 0 and len(turn_stops) == 0 and kind == "next")
                check(f"{p}.only_expected_session_export_info_and_bootstrap_shadow_warning",
                      logs_is_list and len(logs) == len(log_msgs)
                      and len(log_msgs) == 1 + len(expected_info_logs)
                      and actual_info_logs == expected_info_logs
                      and len(bootstrap_msgs) == 1 and not turn_logs and not shadow_msgs)
            else:
                ended = i >= 5
                expected_prefix = ("PACT acceptance-stall: this Write call was denied and did not run, and this turn is ended. " if ended else
                                   "PACT acceptance-stall: this Write call was denied and did not run. The turn goes on so that you can decide now; ")
                check(f"{p}.pinned_deny_reason_returned", len(acceptance) == 1 and isinstance(reason, str) and reason.startswith(expected_prefix) and "Pending: Task #101 (coder-1)" in reason and "Task #105 (coder-5)" in reason)
                check(f"{p}.acceptance_is_first_enforced_directive", bool(ds) and isinstance(ds[0], dict) and ds[0].get("rule") == "acceptance_stall_launcher")
                if not ended:
                    check(f"{p}.no_turn_stop_before_fifth_call", env.get("v") == 1 and len(turn_stops) == 0 and len(ds) == 2)
                    check(f"{p}.no_stop_intent_log_before_fifth_call", not turn_logs)
                else:
                    ts = turn_stops[0] if len(turn_stops) == 1 else {}
                    check(f"{p}.exactly_one_valid_v2_turn_stop", env.get("v") == 2 and len(turn_stops) == 1 and set(ts) == {"kind", "continue", "stop_reason", "gate"}
                          and ts.get("kind") == "turn_stop" and ts.get("continue") is False and isinstance(ts.get("stop_reason"), str)
                          and bool(ts["stop_reason"]) and len(ts["stop_reason"]) <= 2000 and ts.get("stop_reason") == reason
                          and valid_turn_stop_gate(ts.get("gate")))
                    if isinstance(ts.get("stop_reason"), str):
                        stop_intents[mode][i] = {"continue": ts.get("continue"), "stop_reason": ts["stop_reason"], "gate": ts.get("gate")}
                if mode == "enforce":
                    if not ended:
                        check(f"{p}.enforced_deny_exact_no_guidance", kind == "deny" and set(res) == {"kind", "reason"} and res.get("reason") == reason and "\n\nPACT_TURN_STOP_GUIDANCE" not in res["reason"])
                        check(f"{p}.enforced_deny_no_logs", log_msgs == [])
                    else:
                        ts_reason = turn_stops[0].get("stop_reason") if len(turn_stops) == 1 else None
                        want_reason = reason + "\n\n" + expected_guidance(ts_reason) if isinstance(reason, str) and isinstance(ts_reason, str) else None
                        check(f"{p}.enforced_deny_with_exact_stop_guidance_only", kind == "deny" and set(res) == {"kind", "reason"} and res.get("reason") == want_reason)
                        check(f"{p}.no_unsupported_host_decision_fields", isinstance(res, dict) and not ({"continue", "stopReason", "stop_reason", "concludeTurn"} & set(res)))
                        parsed = []
                        for m in turn_logs:
                            try:
                                parsed.append(json.loads(m[len(TURN_LOG_PREFIX):]))
                            except Exception:
                                parsed.append(None)
                        check(f"{p}.exactly_one_enforced_turn_stop_log", len(log_msgs) == 1 and len(turn_logs) == 1 and isinstance(parsed[0], dict)
                              and set(parsed[0]) == {"code", "boundary", "hook", "gate", "reason", "shadowed"}
                              and parsed[0].get("code") == "turn_stop_requested" and parsed[0].get("boundary") == "tools/pre-execute"
                              and isinstance(parsed[0].get("hook"), str) and "acceptance_stall_launcher" in parsed[0]["hook"]
                              and valid_turn_stop_gate(parsed[0].get("gate")) and parsed[0].get("reason") == reason and parsed[0].get("shadowed") is False)
                else:
                    check(f"{p}.shadow_never_blocks_or_steers", kind == "next" and set(res) == {"kind"})
                    check(f"{p}.shadow_logs_only_advisory", len(shadow_msgs) == 1 and shadow_msgs[0] == STALL_SHADOW_PREFIX + str(reason))
                    if not ended:
                        check(f"{p}.shadow_only_advisory_warning_v1", len(log_msgs) == 1 and len(turn_logs) == 0)
                    else:
                        parsed = []
                        for m in turn_logs:
                            try:
                                parsed.append(json.loads(m[len(TURN_LOG_PREFIX):]))
                            except Exception:
                                parsed.append(None)
                        check(f"{p}.shadow_logs_intent_as_shadowed", len(log_msgs) == 2 and len(turn_logs) == 1 and isinstance(parsed[0], dict)
                              and parsed[0].get("code") == "turn_stop_requested" and parsed[0].get("boundary") == "tools/pre-execute"
                              and valid_turn_stop_gate(parsed[0].get("gate")) and parsed[0].get("reason") == reason and parsed[0].get("shadowed") is True)
                        check(f"{p}.shadow_no_guidance_in_returned_object", "PACT_TURN_STOP_GUIDANCE" not in json.dumps(res))
        out["stateSequence"] = state_seq.get(mode, [])
    check("d7.cross.enforce_state_sequence_exact", state_seq.get("enforce") == [[1, False], [2, False], [3, True], [4, True], [5, True], [5, True]])
    check("d7.cross.shadow_state_sequence_exact_same_threshold", state_seq.get("shadow") == [[1, False], [2, False], [3, True], [4, True], [5, True], [5, True]])
    for i in range(3, 7):
        check(f"d7.cross.call{i}.same_pinned_acceptance_reason_in_both_modes", i in pinned_reasons["enforce"] and pinned_reasons["enforce"].get(i) == pinned_reasons["shadow"].get(i))
    for i in (5, 6):
        check(f"d7.cross.call{i}.same_turn_stop_intent_in_both_modes", i in stop_intents["enforce"] and stop_intents["enforce"].get(i) == stop_intents["shadow"].get(i))
        check(f"d7.cross.call{i}.turn_stop_only_from_fifth_call", all(i not in pinned_reasons[m] or i in stop_intents[m] for m in ("enforce", "shadow")))
    check("d7.cross.shadow_to_enforce_control_differs_calls_3_to_6", all(
        scenarios["enforce"]["calls"][i - 1].get("result", {}).get("kind") == "deny" and scenarios["shadow"]["calls"][i - 1].get("result", {}).get("kind") == "__next__" for i in range(3, 7)))
    observed.update({
        "predicateCount": len(preds),
        "failedPredicates": [k for k, v in preds.items() if not v],
        "allPredicatesPassed": bool(preds) and all(preds.values()),
        "enforceReturned": [c.get("result", {}).get("kind") if isinstance(c.get("result"), dict) else None for c in scenarios["enforce"]["calls"]],
        "shadowReturned": [c.get("result", {}).get("kind") if isinstance(c.get("result"), dict) else None for c in scenarios["shadow"]["calls"]],
        "pinnedStopReasonLength": len(stop_intents["enforce"].get(5, {}).get("stop_reason", "")),
        "requiredTurnStopGate": TURN_STOP_GATE,
        "turnStopGates": {mode: {str(i): intent.get("gate") for i, intent in stop_intents[mode].items()} for mode in ("enforce", "shadow")},
        "expectedGuidanceFormula": "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): ... Stop reason: <turn_stop.stop_reason appended after the pinned deny reason and a blank line>",
    })
    return preds, observed


def _read_process_snapshot():
    """Return (rows, error): bounded ps snapshot with pid+start identities.

    Failure is explicit so callers can fail closed instead of mistaking an
    unavailable process table for a clean exit. start is ps lstart under the
    C locale; it prevents a stale observed pid from matching a reused pid.
    """
    ps_bin = shutil.which("ps") or "/bin/ps"
    ps_env = dict(os.environ)
    ps_env["LC_ALL"] = "C"
    ps_env["LANG"] = "C"
    try:
        proc = subprocess.run([ps_bin, "-axo", "pid=,ppid=,pgid=,stat=,lstart="], capture_output=True, text=True, timeout=5, env=ps_env)
        if proc.returncode != 0:
            return None, f"ps exited with status {proc.returncode}"
    except Exception as error:
        return None, f"{type(error).__name__}: {error}"
    rows = []
    for line in proc.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4:
            continue
        try:
            pid, ppid, pgid = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": ppid, "pgid": pgid, "state": parts[3], "start": parts[4].strip() if len(parts) > 4 else ""})
    return rows, None


def _process_snapshot():
    """Compatibility helper: rows only, empty on failure."""
    rows, _ = _read_process_snapshot()
    return rows if rows is not None else []


def _descendant_rows(rows, root_pid):
    """Map pid -> row for current descendants reachable from root by ppid."""
    by_parent = {}
    for row in rows:
        by_parent.setdefault(row["ppid"], []).append(row)
    seen = {}
    stack = [root_pid]
    while stack:
        parent = stack.pop()
        for child in by_parent.get(parent, []):
            pid = child["pid"]
            if pid != root_pid and pid not in seen:
                seen[pid] = child
                stack.append(pid)
    return seen


def _descendant_targets(root_pid):
    """One-shot snapshot of root's current descendants and their groups."""
    rows, _ = _read_process_snapshot()
    seen = set()
    groups = {root_pid}
    if not rows:
        return seen, groups
    for pid, row in _descendant_rows(rows, root_pid).items():
        seen.add(pid)
        pg = row["pgid"]
        if pg > 1 and pg != os.getpgrp():
            groups.add(pg)
    return seen, groups


class _ObservedDescendantTracker:
    """Continuously observed descendants and identity-anchored process groups.

    A child that detaches into its own session is still a descendant while its
    parent lives; after the parent exits it is reparented and no longer
    discoverable by walking ppid. We record the root's pid+ps-start while the
    original Popen root is live, and every observed descendant's pid+pgid+start.
    An observed detached group leader (pid == pgid) engages that numeric group
    with its start identity as the anchor. A surviving same-group member can
    therefore be cleaned after the leader exits even if that member was never
    sampled itself: the kernel reserves the PGID while any member remains.
    A differing ps-start for the anchored leader revokes the anchor; a
    successful snapshot with no live member clears it so a later recycled
    PGID is not treated as ours.

    Residual kernel-level bound: portable ps/killpg gives no pidfd/cgroup-style
    ownership token for a group. If a verified group becomes completely empty,
    its PGID is recycled to an unrelated group, and that new group's visible
    leader also exits before the next snapshot, the remaining unrelated
    same-PGID members are indistinguishable from our surviving members. This
    unsampled empty-then-recycled window cannot be closed here and is reported
    as an explicit limit rather than claiming universal containment.

    Root-group identity is tracked separately from the transient root_start
    value. Only a snapshot taken while proc.poll() returns None and showing
    pid==pgid==root_pid with a ps-start may transition root_anchor_state from
    never_verified to anchored. A later leader mismatch transitions it to
    revoked; only a successful snapshot after exit with no live root-group
    members transitions it to verified_empty. Never-verified and revoked roots
    are not clean evidence and must not be reported as ok/groupGone:true.
    """

    def __init__(self, root_pid, proc=None):
        self.root_pid = root_pid
        self.proc = proc
        self.root_start = None
        self.root_revoked = False
        # Historical/terminal root-group verification state. root_start is
        # cleared after verified-empty, so it alone cannot distinguish that
        # truthful ok case from a root identity that was never captured.
        self.root_anchor_captured = False
        self.root_anchor_state = "never_verified"
        self.identities = {}
        self.attempts = 0
        self.successes = 0
        self.errors = 0
        self.probe_errors = 0
        self.last_error = None
        # Numeric PGIDs are retained only while group_anchors maps them to the
        # verified ps-start of the leader that was actually observed as ours.
        self.engaged_groups = set()
        self.group_anchors = {}

    def observe(self):
        """Sample the process table only while the original Popen root is live.

        poll() returning None positively identifies the unreaped child for
        this sample. If poll() returns an exit status (which reaps it) or
        raises, the numeric root pid may already belong to unrelated work:
        skip all new root/descendant/anchor discovery for this sample while
        retaining earlier verified identities, anchors and probe accounting.
        Legacy proc=None trackers keep direct unit-test discovery behavior.
        """
        self.attempts += 1
        root_was_live = False
        if self.proc is not None:
            try:
                root_was_live = self.proc.poll() is None
            except Exception:
                root_was_live = False
        rows, error = _read_process_snapshot()
        if rows is None:
            self.errors += 1
            self.last_error = error or "unknown ps snapshot failure"
            return None
        self.successes += 1
        if self.proc is not None and not root_was_live:
            # A status/exception from poll means the original child is no
            # longer positively live. The numeric root_pid is not an
            # ownership token after reaping; do not attribute a new process
            # reusing it (or its descendants/anchors) to this tracker.
            return rows
        if root_was_live and self.root_start is None and not self.root_revoked:
            for row in rows:
                if row["pid"] == self.root_pid and row["pgid"] == self.root_pid and row["start"]:
                    self.root_start = row["start"]
                    self.root_anchor_captured = True
                    self.root_anchor_state = "anchored"
                    break
        own_group = os.getpgrp()
        own_pid = os.getpid()
        for pid, row in _descendant_rows(rows, self.root_pid).items():
            if not row["start"]:
                self.last_error = f"missing ps start identity for descendant pid {pid}"
                continue
            self.identities[pid] = {"pid": pid, "pgid": row["pgid"], "start": row["start"]}
            pg = row["pgid"]
            if pid == pg and pg > 1 and pg != own_group and pg != own_pid and pg != self.root_pid:
                # Only a verified detached group leader anchors the whole
                # numeric group. An observed non-leader member contributes its
                # own exact pid identity, not blanket ownership of a group led
                # by somebody else.
                self.engaged_groups.add(pg)
                self.group_anchors[pg] = row["start"]
        return rows

    def observed_groups(self):
        own_group = os.getpgrp()
        groups = {self.root_pid}
        for info in self.identities.values():
            pg = info["pgid"]
            if pg > 1 and pg != own_group:
                groups.add(pg)
        return groups

    def note_probe_error(self, error):
        self.probe_errors += 1
        self.last_error = error or "unknown ps probe failure"

    def summary(self, interval_s):
        observed_groups = sorted(self.observed_groups() - {self.root_pid})
        return {
            "intervalMs": int(round(interval_s * 1000)),
            "attempts": self.attempts,
            "successes": self.successes,
            "errors": self.errors,
            "probeErrors": self.probe_errors,
            "lastError": self.last_error,
            "observedUniquePids": len(self.identities),
            "observedDescendantPids": sorted(self.identities),
            "observedDescendantGroups": observed_groups,
        }


def _live_owned_targets(proc, root_pid, tracker):
    """Return identity-verified live targets owned by this supervisor.

    Root-group ownership requires the root pid+ps-start captured while Popen
    was live (or a verified descendant identity). Detached-group ownership
    requires a group anchor established from an observed live leader and is
    revalidated against every snapshot: a leader pid with a different start
    revokes the anchor immediately; a successful snapshot with no live member
    clears it. Numeric group membership alone never grants ownership or adds a
    member pid. Snapshot failure returns None (fail closed).

    Kernel TOCTOU bound (both the anchored root group and anchored detached
    groups): after a verified group is observed empty and its anchor cleared,
    a later unrelated reuse is not targeted. If the PGID is recycled and the
    unrelated new leader also exits entirely between two snapshots, only
    same-PGID members remain visible and are indistinguishable from our
    surviving members; this residual cannot be resolved with portable numeric
    killpg/ps ownership. See _ObservedDescendantTracker.
    """
    rows, error = _read_process_snapshot()
    if rows is None:
        tracker.note_probe_error(error)
        return None, error
    own_group = os.getpgrp()
    own_pid = os.getpid()
    groups = set()
    pids = set()
    live_rows = [row for row in rows if not row["state"].startswith("Z")]
    live_by_pid = {row["pid"]: row for row in live_rows}
    live_by_pgid = {}
    for row in live_rows:
        live_by_pgid.setdefault(row["pgid"], []).append(row)
    # Root ownership: positive identity captured while the original Popen
    # process was live. Never infer it from the numeric root_pid alone.
    if root_pid > 1 and root_pid != own_group and root_pid != own_pid and tracker.root_start and not tracker.root_revoked:
        root_anchor = tracker.root_start
        reused_root_pid = any(row["pid"] == root_pid and row["start"] != root_anchor for row in rows)
        if reused_root_pid:
            tracker.root_revoked = True
            tracker.root_anchor_state = "revoked"
        else:
            leader_row = live_by_pid.get(root_pid)
            members = live_by_pgid.get(root_pid, [])
            if leader_row is not None and leader_row["start"] == root_anchor:
                pids.add(root_pid)
                if leader_row["pgid"] == root_pid:
                    groups.add(root_pid)
            if members:
                groups.add(root_pid)
            elif proc.poll() is not None and not (leader_row is not None and leader_row["start"] == root_anchor):
                # A successful snapshot after root exit shows the anchored
                # group empty: release the numeric PGID so later recycle is
                # not owned.
                tracker.root_start = None
                tracker.root_anchor_state = "verified_empty"
    # Exact pid+start identities may always be signalled individually. A
    # verified live leader identity also establishes/refreshes a group anchor;
    # a non-leader member does NOT confer ownership of its numeric PGID.
    for row in live_rows:
        info = tracker.identities.get(row["pid"])
        if info is None or info["start"] != row["start"]:
            continue
        pids.add(row["pid"])
        pg = row["pgid"]
        if row["pid"] == pg and pg > 1 and pg != own_group and pg != own_pid and pg != root_pid:
            tracker.engaged_groups.add(pg)
            tracker.group_anchors[pg] = row["start"]
    # Expand only group anchors that still match identity evidence in this
    # snapshot. Earlier versions expanded any member of a numeric engaged
    # group, which could target unrelated work after PID/PGID reuse.
    for pg in list(tracker.engaged_groups):
        anchor_start = tracker.group_anchors.get(pg)
        if not anchor_start:
            tracker.engaged_groups.discard(pg)
            continue
        if any(row["pid"] == pg and row["start"] != anchor_start for row in rows):
            tracker.engaged_groups.discard(pg)
            tracker.group_anchors.pop(pg, None)
            continue
        members = live_by_pgid.get(pg, []) if pg > 1 and pg != own_group and pg != own_pid else []
        if not members:
            tracker.engaged_groups.discard(pg)
            tracker.group_anchors.pop(pg, None)
            continue
        groups.add(pg)
        # The numeric group is backed by a verified observed leader anchor
        # (or its still-live members after that leader exited); include member
        # pids only under this validated anchor.
        pids.update(row["pid"] for row in members)
    return {"groups": groups, "pids": pids}, None


def _record_root_verification(termination, tracker):
    """Record structured root-group verification diagnostics and return truth.

    rootIdentityVerified is true only when a live positive snapshot captured
    the root pid+ps-start as its group leader and that anchor was not revoked.
    It remains true after a verified-empty clear. rootAnchorCaptured records
    whether the root anchor was ever captured, so a revoked anchor distinguishes
    itself from the never-verified case. Both are false for never_verified.
    When unverified, a stable reason and any residual observation error are
    preserved for the watchdog/receipt rather than claiming a clean group exit.
    """
    captured = bool(tracker.root_anchor_captured)
    verified = bool(captured and not tracker.root_revoked)
    termination["rootIdentityVerified"] = verified
    termination["rootAnchorCaptured"] = captured
    termination["rootAnchorState"] = tracker.root_anchor_state
    if not verified:
        termination["rootUnverifiedReason"] = "transientSnapshotOrFastExit" if not captured else "rootIdentityMismatchRevoked"
        if tracker.last_error and not termination.get("observationError"):
            termination["observationError"] = tracker.last_error
    return verified


def _signal_owned_targets(proc, root_pid, tracker, sig, fallback_root=False):
    """Signal verified owned targets, with a forced-termination live-root fallback.

    fallback_root is passed only by the forced-termination path for all three
    reasons: inactivity, hard_ceiling, and output_limit overflow. When
    proc.poll() is still None at that point, root_pid is this supervisor's
    own unreaped live Popen child, so its PID cannot have been reused. During
    forced termination, directly signal that root individually even when
    snapshot failure/unavailable anchors leave no verified target sets; a
    verified target set that omits the still-live root is likewise reinforced
    with the direct PID signal. This fallback never signals a numeric PGID, is
    skipped if the root anchor was visibly mismatched/revoked or if
    root_pid<=1/our own pid, and is never used after root exit/reap (poll
    returns a status or raises) or on normal-exit residual cleanup
    (fallback_root remains false there).
    """
    targets, _ = _live_owned_targets(proc, root_pid, tracker)
    if targets is None:
        dispatched = False
    else:
        dispatched = _signal_targets(targets["groups"], targets["pids"], sig)
    if fallback_root and not tracker.root_revoked:
        root_is_live = False
        try:
            root_is_live = proc.poll() is None
        except Exception:
            root_is_live = False
        already_signalled = targets is not None and root_pid in targets["pids"]
        own_pid = os.getpid()
        if root_is_live and not already_signalled and root_pid > 1 and root_pid != own_pid:
            # Individual PID signal only: never add root_pid to groups or
            # signal its numeric PGID. poll()==None means this exact child
            # has not been reaped, so its PID still belongs to us.
            try:
                os.kill(root_pid, sig)
                dispatched = True
            except (ProcessLookupError, PermissionError):
                pass
    return dispatched


def _signal_targets(groups, pids, sig):
    """Signal only this supervisor's process tree; never our own group/parent."""
    own_group = os.getpgrp()
    dispatched = False
    for pg in sorted(groups):
        if pg <= 1 or pg == own_group:
            continue
        try:
            os.killpg(pg, sig)
            dispatched = True
        except (ProcessLookupError, PermissionError):
            pass
    for pid in sorted(pids):
        if pid <= 1 or pid == os.getpid():
            continue
        try:
            os.kill(pid, sig)
            dispatched = True
        except (ProcessLookupError, PermissionError):
            pass
    return dispatched


def _wait_until_gone(proc, root_pid, tracker, timeout_s):
    """Wait until root is reaped and no verified live targets remain."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        targets, _ = _live_owned_targets(proc, root_pid, tracker)
        if targets is not None and proc.poll() is not None and not targets["groups"] and not targets["pids"]:
            return True
        now = time.monotonic()
        if now >= deadline:
            targets, _ = _live_owned_targets(proc, root_pid, tracker)
            return targets is not None and proc.poll() is not None and not targets["groups"] and not targets["pids"]
        time.sleep(min(0.02, max(0.0, deadline - now)))


def supervise_process(argv, cwd, env=None, *, inactivity_s=DEFAULT_INACTIVITY_TIMEOUT_S, hard_ceiling_s=DEFAULT_HARD_CEILING_S, grace_s=GRACEFUL_TERMINATE_S, kill_reap_s=KILL_REAP_S, residual_wait_s=RESIDUAL_CHILD_WAIT_S, descendant_poll_s=DESCENDANT_OBSERVATION_INTERVAL_S, relay_stderr=False, max_capture_bytes=MAX_CAPTURE_BYTES):
    """Run one child session with progress-aware inactivity and hard ceiling.

    Actual pipe bytes (stdout, stderr/progress) reset inactivity, never the
    supervisor's own clock. Descendants are sampled continuously with ps and
    recorded by pid+start identity. The root and observed detached group
    leaders are anchored by ps-start while live, so an observed group survives
    its leader's exit while same-group members remain and is revoked on a
    leader identity mismatch or cleared when verified empty. A wedge gets
    SIGTERM to verified targets, bounded grace, then SIGKILL and a bounded
    reap. Forced termination for inactivity, hard_ceiling, or output_limit
    applies the live-root liveness fallback: while proc.poll() is still None,
    the supervisor directly signals its own unreaped live root PID individually
    (never a numeric PGID), even if probes/anchors are unavailable or omit it.
    After root exit/reap there is no such fallback, and normal-exit cleanup
    never uses it. A normal exit with a root anchor positively captured while
    live and then verified empty is ok. A root identity that was never captured
    (transient snapshot failure/early exit) or was revoked is reported non-ok
    as root_group_unverified (or observation_failed if the final probe fails)
    with groupGone:false and structured diagnostics; it does not claim cleanup.
    A normally exiting leader that leaves verified group members or observed
    detached descendants is reported/cleaned (never silently ok).
    Explicit limits: a process that detaches and is orphaned entirely between
    samples may escape observation; and if a verified group becomes empty,
    its numeric PGID is recycled to an unrelated group whose new visible
    leader also exits entirely between snapshots, the unrelated surviving
    members cannot be distinguished from ours with portable ps/killpg. An
    early exit or transient first-sample failure before root identity capture
    may leave a quiet same-root-group survivor unreported as a target; the run
    is then explicitly non-ok root_group_unverified, not proof of cleanup.
    Portable ps lstart is a textual one-second-granularity identity marker,
    not a pidfd/cgroup kernel handle. This is not a claim of universal
    child-process containment or absolute PGID reuse immunity."""
    if descendant_poll_s <= 0:
        raise ValueError("descendant_poll_s must be positive")
    observation_interval = float(descendant_poll_s)
    started = time.monotonic()
    proc = subprocess.Popen(list(argv), cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    root_pid = proc.pid
    lock = threading.Lock()
    captured = {"stdout": bytearray(), "stderr": bytearray(), "stdoutTruncated": False, "stderrTruncated": False}
    activity = {"last": started, "stream": None}
    progress = {"count": 0, "last": None, "rejectedLines": 0}

    def record_progress_line(line):
        if not line.startswith(PROGRESS_PREFIX.encode("utf-8")):
            return
        try:
            payload = json.loads(line[len(PROGRESS_PREFIX):].decode("utf-8"))
        except Exception:
            payload = None
        with lock:
            if isinstance(payload, dict):
                progress["count"] += 1
                progress["last"] = payload
            else:
                progress["rejectedLines"] += 1

    def drain(stream, name):
        buffer = bytearray()
        pending = b""
        progress_buffer = b""
        try:
            while True:
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    break
                now = time.monotonic()
                with lock:
                    activity["last"] = now
                    activity["stream"] = name
                    remaining = max_capture_bytes - len(buffer)
                    if remaining > 0:
                        buffer.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        captured[name + "Truncated"] = True
                if name == "stderr":
                    progress_buffer += chunk
                    while b"\n" in progress_buffer:
                        line, progress_buffer = progress_buffer.split(b"\n", 1)
                        record_progress_line(line)
                    if len(progress_buffer) > 65536:
                        progress_buffer = progress_buffer[-65536:]
                    if relay_stderr:
                        try:
                            target = getattr(sys.stderr, "buffer", None) or sys.stderr
                            target.write(chunk)
                            target.flush()
                        except Exception:
                            pass
            if progress_buffer:
                record_progress_line(progress_buffer)
        except Exception as error:
            with lock:
                captured[name + "ReadError"] = type(error).__name__
        finally:
            try:
                stream.close()
            except Exception:
                pass
            with lock:
                captured[name] = bytearray(buffer)

    readers = [
        threading.Thread(target=drain, args=(proc.stdout, "stdout"), daemon=True, name="rw-stdout"),
        threading.Thread(target=drain, args=(proc.stderr, "stderr"), daemon=True, name="rw-stderr"),
    ]
    for reader in readers:
        reader.start()

    tracker = _ObservedDescendantTracker(root_pid, proc=proc)
    next_descendant_observation = started
    reason = None
    while True:
        now = time.monotonic()
        if now >= next_descendant_observation:
            tracker.observe()
            next_descendant_observation = time.monotonic() + observation_interval
        if proc.poll() is not None:
            break
        now = time.monotonic()
        with lock:
            idle_age = now - activity["last"]
            overflow = captured["stdoutTruncated"] or captured["stderrTruncated"]
        if now - started >= hard_ceiling_s:
            reason = "hard_ceiling"
            break
        if idle_age >= inactivity_s:
            reason = "inactivity"
            break
        if overflow:
            reason = "output_limit"
            break
        time.sleep(0.02)

    termination = {"termSent": False, "killSent": False, "forcedKill": False, "residualGroupFound": False, "groupGone": None, "reaped": False}
    status = "ok"
    if reason is not None:
        # Refresh and freeze the observed descendant identities BEFORE
        # signalling the leader; detached grandchildren may have their own
        # session/process group and disappear from ppid walks once leader exits.
        tracker.observe()
        targets_before_signal, _ = _live_owned_targets(proc, root_pid, tracker)
        tracked_pids = {root_pid} | set(tracker.identities)
        tracked_groups = set(tracker.observed_groups())
        if targets_before_signal is not None:
            tracked_pids.update(targets_before_signal["pids"])
            tracked_groups.update(targets_before_signal["groups"])
        termination["treeSnapshot"] = {"groups": sorted(tracked_groups), "pids": sorted(tracked_pids)}
        termination["termSent"] = _signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM, fallback_root=True)
        gone = _wait_until_gone(proc, root_pid, tracker, grace_s)
        if not gone:
            termination["killSent"] = _signal_owned_targets(proc, root_pid, tracker, signal.SIGKILL, fallback_root=True)
            termination["forcedKill"] = termination["killSent"]
            gone = _wait_until_gone(proc, root_pid, tracker, kill_reap_s)
        termination["groupGone"] = gone
        termination["reaped"] = proc.poll() is not None
        root_verified = _record_root_verification(termination, tracker)
        if not gone and tracker.last_error and not termination.get("observationError"):
            termination["observationError"] = tracker.last_error
        if not gone or not termination["reaped"]:
            status = "termination_failed"
        elif not root_verified:
            # The root was killed/reaped, but a never-anchored root cannot
            # establish that its original group is gone. Do not claim cleanup.
            termination["groupGone"] = False
            status = "root_group_unverified"
        elif reason == "output_limit":
            status = "output_limit"
        else:
            status = "timeout"
    else:
        # Normal exit: Node must have awaited its real workers. Give the OS a
        # short grace for verified residual disappearance; otherwise clean it.
        targets, probe_error = _live_owned_targets(proc, root_pid, tracker)
        if targets is None:
            termination["groupGone"] = False
            termination["observationError"] = probe_error
            _record_root_verification(termination, tracker)
            status = "observation_failed"
        elif targets["groups"] or targets["pids"]:
            termination["residualObservedTargets"] = {"groups": sorted(targets["groups"]), "pids": sorted(targets["pids"])}
            gone = _wait_until_gone(proc, root_pid, tracker, residual_wait_s)
            if not gone:
                termination["residualGroupFound"] = True
                termination["termSent"] = _signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM)
                gone = _wait_until_gone(proc, root_pid, tracker, grace_s)
                if not gone:
                    termination["killSent"] = _signal_owned_targets(proc, root_pid, tracker, signal.SIGKILL)
                    termination["forcedKill"] = termination["killSent"]
                    gone = _wait_until_gone(proc, root_pid, tracker, kill_reap_s)
                termination["residualGroupCleaned"] = gone
            termination["reaped"] = proc.poll() is not None
            root_verified = _record_root_verification(termination, tracker)
            if not gone and tracker.last_error and not termination.get("observationError"):
                termination["observationError"] = tracker.last_error
            if not gone:
                termination["groupGone"] = False
                status = "termination_failed"
            elif root_verified:
                termination["groupGone"] = True
                status = "residual_children" if termination["residualGroupFound"] else "ok"
            else:
                # Targets may have disappeared, but without a positively
                # anchored root this is not verified cleanup of our root group.
                termination["groupGone"] = False
                if termination.get("residualGroupCleaned"):
                    termination["verifiedResidualTargetsGone"] = True
                    termination["residualGroupCleaned"] = False
                status = "root_group_unverified"
        else:
            termination["reaped"] = proc.poll() is not None
            root_verified = _record_root_verification(termination, tracker)
            termination["groupGone"] = bool(root_verified)
            if not root_verified:
                status = "root_group_unverified"
        termination["reaped"] = proc.poll() is not None

    termination["descendantObservation"] = tracker.summary(observation_interval)
    for reader in readers:
        reader.join(timeout=READER_JOIN_S)
    termination["readersJoined"] = all(not reader.is_alive() for reader in readers)
    if not termination["readersJoined"] and status == "ok":
        status = "capture_incomplete"
    now = time.monotonic()
    with lock:
        stdout = bytes(captured["stdout"])
        stderr = bytes(captured["stderr"])
        stdout_truncated = bool(captured["stdoutTruncated"])
        stderr_truncated = bool(captured["stderrTruncated"])
        capture_errors = {k: v for k, v in captured.items() if k.endswith("ReadError")}
        last_age = now - activity["last"]
        last_stream = activity["stream"]
        progress_summary = {"eventCount": progress["count"], "last": progress["last"], "rejectedLines": progress["rejectedLines"]}
    return {
        "argv": [str(a) for a in argv], "cwd": str(cwd), "rootPid": root_pid, "pgid": root_pid,
        "status": status, "timeoutReason": reason, "timedOut": reason in ("inactivity", "hard_ceiling"),
        "returncode": proc.poll(), "durationMs": int(round((now - started) * 1000)),
        "inactivityTimeoutMs": int(round(inactivity_s * 1000)), "hardCeilingMs": int(round(hard_ceiling_s * 1000)),
        "gracefulTerminateMs": int(round(grace_s * 1000)), "killReapMs": int(round(kill_reap_s * 1000)),
        "stdout": stdout, "stderr": stderr, "stdoutTruncated": stdout_truncated, "stderrTruncated": stderr_truncated, "captureErrors": capture_errors,
        "lastActivityAgeMs": int(round(last_age * 1000)), "lastActivityStream": last_stream,
        "progressEventCount": progress_summary["eventCount"], "lastProgress": progress_summary["last"], "rejectedProgressLines": progress_summary["rejectedLines"],
        "termination": termination,
        "diagnosticTails": {
            "stdoutText": stdout[-4000:].decode("utf-8", "replace"),
            "stderrText": stderr[-4000:].decode("utf-8", "replace"),
        },
    }


def watchdog_diagnostic(outcome, mode):
    """JSON-serializable diagnostic for a forced-termination, unverified, or leaky run."""
    return {
        "schemaVersion": 1, "event": "runtime-witness-watchdog", "mode": mode,
        "status": outcome["status"], "timeoutReason": outcome["timeoutReason"], "timedOut": outcome["timedOut"],
        "rootPid": outcome["rootPid"], "returncode": outcome["returncode"], "durationMs": outcome["durationMs"],
        "inactivityTimeoutMs": outcome["inactivityTimeoutMs"], "hardCeilingMs": outcome["hardCeilingMs"],
        "lastActivityAgeMs": outcome["lastActivityAgeMs"], "lastActivityStream": outcome["lastActivityStream"],
        "progressEventCount": outcome["progressEventCount"], "lastProgress": outcome["lastProgress"], "rejectedProgressLines": outcome["rejectedProgressLines"],
        "termination": outcome["termination"], "stdoutBytes": len(outcome["stdout"]), "stderrBytes": len(outcome["stderr"]),
        "stdoutTruncated": outcome["stdoutTruncated"], "stderrTruncated": outcome["stderrTruncated"], "captureErrors": outcome["captureErrors"],
        "diagnosticTails": outcome["diagnosticTails"],
    }


def make_archive_cmd(evidence_root: Path, worktree: Path, tag: str) -> str:
    script = RUNNER_LOGICAL
    # Replay deliberately targets a fresh sibling root so append-only official
    # receipts are never overwritten by a replay.
    replay_root = f"/tmp/runtime-witnesses-replay-{tag}" if tag else "/tmp/runtime-witnesses-replay"
    return (f"PYTHONPATH={worktree}/tools:{worktree}/python/src {sys.executable} {worktree}/{script} "
            f"--worktree {worktree} --evidence-root {replay_root}" + (f" --tag {tag}" if tag else ""))


def run_driver(worktree: Path, scratch: Path, driver_bytes: bytes, mode: str, root: Path, legacy_tools_path: Path | None = None, *, inactivity_s: float = DEFAULT_INACTIVITY_TIMEOUT_S, hard_ceiling_s: float = DEFAULT_HARD_CEILING_S, grace_s: float = GRACEFUL_TERMINATE_S, kill_reap_s: float = KILL_REAP_S, relay_stderr: bool = True) -> dict:
    scratch_copy = scratch / "runtime_witness_driver.mjs"
    scratch_copy.write_bytes(driver_bytes)
    os.chmod(scratch_copy, 0o644)
    env = receipts._probe_env(worktree, scratch)
    node = shutil.which("node", path=env["PATH"])
    if not node:
        raise RuntimeError("node executable not found on probe PATH")
    argv = [node, str(scratch_copy), mode, str(scratch), str(worktree)]
    if mode == "f01":
        if legacy_tools_path is None:
            raise RuntimeError("f01 requires the archived old normalizer scratch copy")
        argv.append(str(legacy_tools_path))
    outcome = supervise_process(
        argv, cwd=str(worktree), env=env, inactivity_s=inactivity_s, hard_ceiling_s=hard_ceiling_s,
        grace_s=grace_s, kill_reap_s=kill_reap_s, relay_stderr=relay_stderr,
    )
    base = "f01-arms" if mode == "f01" else "d7-calls"
    trace_rel = f"raw/{base}.trace.json"
    err_rel = f"raw/{base}.stderr.txt"
    watchdog_rel = f"raw/{base}.watchdog.json"
    (root / "raw").mkdir(parents=True, exist_ok=True)
    # Partial stdout and the complete structured progress/stderr tail are
    # preserved even when the watchdog terminates a wedged run.
    (root / trace_rel).write_bytes(outcome["stdout"])
    (root / err_rel).write_bytes(outcome["stderr"])
    diag = watchdog_diagnostic(outcome, mode)
    if outcome["status"] != "ok":
        (root / watchdog_rel).write_text(json.dumps(diag, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        raise RuntimeWatchdogError(
            f"driver {mode} supervised run status={outcome['status']} reason={outcome['timeoutReason']}; "
            f"durationMs={outcome['durationMs']} lastActivityAgeMs={outcome['lastActivityAgeMs']} "
            f"progressEvents={outcome['progressEventCount']}; diagnostic preserved at {watchdog_rel} "
            f"and partial raw at {trace_rel}/{err_rel}",
            outcome, diag,
        )
    if outcome["stdoutTruncated"] or outcome["stderrTruncated"] or outcome["captureErrors"]:
        (root / watchdog_rel).write_text(json.dumps(diag, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        raise RuntimeWatchdogError(f"driver {mode} capture was incomplete; diagnostic preserved at {watchdog_rel}", outcome, diag)
    return {
        "argv": argv, "cwd": str(worktree), "exitCode": outcome["returncode"], "durationMs": outcome["durationMs"],
        "stdout": outcome["stdout"], "stderr": outcome["stderr"], "traceRel": trace_rel, "stderrRel": err_rel,
        "watchdog": diag,
    }


def raw_entries(root: Path, run: dict) -> list[dict]:
    out = []
    for rel in (run["traceRel"], run["stderrRel"]):
        data = (root / rel).read_bytes()
        out.append({"path": rel, "bytes": len(data), "sha256": sha_bytes(data)})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--worktree", required=True)
    ap.add_argument("--evidence-root", required=True)
    ap.add_argument("--tag", default="", help="optional suffix for provisional receipt IDs")
    args = ap.parse_args(argv)
    worktree = Path(args.worktree).resolve()
    root = Path(args.evidence_root).resolve()
    tag = args.tag.strip()
    if tag and not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]*", tag):
        raise SystemExit("--tag must match ^[A-Z0-9][A-Z0-9._-]*$")
    suffix = ("-" + tag) if tag else ""
    f01_id = "EV-RUNTIME-F01-ARMS" + suffix
    d7_id = "EV-RUNTIME-D7-CALLS" + suffix
    for rid in (f01_id, d7_id):
        dest = root / "receipts" / (rid + ".json")
        if dest.exists():
            raise SystemExit(f"append-only receipt already exists ({dest}); choose a fresh evidence root or tag for replay")
    root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="rw.", dir="/tmp")).resolve()
    containment = scratch_containment(scratch)
    if not containment["scratchUnderTmpOnly"]:
        raise RuntimeError("runtime witness scratch is not confined under canonical /tmp: " + str(scratch))
    try:
        receipts._make_scratch(scratch)
        runner_info = archive.archive_script(Path(__file__).resolve(), root, source_path=RUNNER_LOGICAL)
        driver_src = worktree / DRIVER_LOGICAL
        driver_info = archive.archive_script(driver_src, root, source_path=DRIVER_LOGICAL)
        driver_bytes = (root / driver_info["archivePath"]).read_bytes()
        if sha_bytes(driver_bytes) != driver_info["sha256"]:
            raise RuntimeError("archived driver bytes do not match archive name")
        # Fetch the immutable pre-fix tools.js blob from git, verify its bytes
        # against the reviewed digest, archive it read-only BEFORE execution,
        # then import only the scratch copy in the f01 negative control.
        old_blob = subprocess.run(
            ["git", "show", f"{LEGACY_TOOLS_COMMIT}:{LEGACY_TOOLS_PATH}"],
            cwd=str(worktree), capture_output=True, timeout=30,
        )
        if old_blob.returncode != 0:
            raise RuntimeError("cannot read pinned pre-fix tools.js: " + old_blob.stderr.decode("utf-8", "replace")[-1000:])
        if sha_bytes(old_blob.stdout) != LEGACY_TOOLS_SHA256:
            raise RuntimeError(f"pre-fix tools.js blob digest mismatch: {sha_bytes(old_blob.stdout)}")
        legacy_info = archive.archive_script(old_blob.stdout, root, source_path=LEGACY_TOOLS_LOGICAL)
        legacy_info = {**legacy_info, "commit": LEGACY_TOOLS_COMMIT, "sourcePath": LEGACY_TOOLS_PATH, "expectedSha256": LEGACY_TOOLS_SHA256}
        legacy_bytes = (root / legacy_info["archivePath"]).read_bytes()
        if sha_bytes(legacy_bytes) != LEGACY_TOOLS_SHA256 or sha_bytes(legacy_bytes) != legacy_info["sha256"]:
            raise RuntimeError("archived pre-fix tools.js bytes do not match reviewed digest")
        legacy_copy = scratch / "archived_old_tools_d5ae.mjs"
        legacy_copy.write_bytes(legacy_bytes)
        os.chmod(legacy_copy, 0o644)
        fp_before = receipts.source_tree_fingerprint(worktree)
        baseline = receipts._baseline(worktree, fingerprint=fp_before)
        replay = make_archive_cmd(root, worktree, tag)
        results = []
        for mode in ("f01", "d7"):
            started_at = utc_now()
            run = run_driver(worktree, scratch, driver_bytes, mode, root, legacy_copy if mode == "f01" else None)
            ended_at = utc_now()
            fp_after = receipts.source_tree_fingerprint(worktree)
            if fp_after["sha256"] != fp_before["sha256"]:
                changed = fingerprint_changes(fp_before, fp_after)
                raise RuntimeError("source tree changed during runtime witness execution; refusing to bind stale baseline. Changed paths: " + (", ".join(changed[:30]) or "(digest-only mismatch)") + ". Re-run after freeze.")
            if run["exitCode"] != 0:
                raise RuntimeError(f"driver {mode} exited {run['exitCode']}: {run['stderr'].decode('utf-8', 'replace')[-2000:]}")
            trace = json.loads(run["stdout"].decode("utf-8"))
            env_observed = trace.get("environment", {})
            env_keys = env_observed.get("envKeys")
            if not isinstance(env_keys, list) or env_keys != sorted(set(env_keys)):
                raise RuntimeError("trace did not report a sorted unique observed environment")
            probe_keys = sorted(receipts._probe_env(worktree, scratch).keys())
            missing = sorted(set(receipts.FORWARDED_ENV_KEYS) - set(env_keys))
            if missing:
                raise RuntimeError(f"observed environment missing forwarded keys: {missing}")
            environment = {
                "cwd": env_observed["cwd"], "envWhitelist": env_keys, "scratchRoot": str(scratch),
                "isolation": "subprocess launched with only receipts._probe_env(worktree, scratch); env -i equivalent, no inherited host vars",
                "platformAddedKeys": sorted(set(env_keys) - set(probe_keys)),
                "workerEnvironmentExport": "Each per-arm/per-scenario real HarnessWorker receives {...process.env, CLAUDE_CONFIG_DIR: stateRoot}; see limitations",
            }
            observed_env = dict(env_observed)
            if mode == "f01":
                preds, observed = evaluate_f01(trace)
                rows = ["F-01", "A05", "A08", "A10", "D2"]
                scopes = [
                    {"rowId": "F-01", "aspect": "real_worker_pinned_hook_arm_matrix", "statement": "Real adapter wire/HarnessWorker/Python worker/pinned merge_guard_pre+post executed 27 fresh-state arms. Arms cover an installed-schema affirmative foreground Bash DTO success (raw {value:DTO} -> flat normalized -> immediate retirement), typed non-interrupt post-success failure, conflict and unrelated typed failures, known/unknown interruption, a truthful affirmative foreground terminal_send completion fixture (waitReason session_exit, sessionStatus exited numeric exitCode 0 signal null, submitted input default, success viewport -> flat -> immediate retirement), seven uncertain/non-affirmative foreground terminal_send controls that carry success-looking viewport but stay wrapped {value:<native>} and keep the token (exited nonzero, running inferred-idle, timeout while running, timeout with exited-zero status, non-null signal, explicit submit:false, contradictory session_exit/running), installed background terminal_send, a synthetic unknown promoted-kind negative control, AskUserQuestion mint/cancel, nine malformed or unsafe installed Bash DTO negatives that stay wrapped and keep the token, and an archived pre-fix d5ae normalizer discriminator on the same real foreground Bash DTO that wraps it and leaves the token active in the real downstream worker/hook."},
                    {"rowId": "A05", "aspect": "normalized_event_result_shapes", "statement": "Normalized EventV1 tool.result observed exactly as flat {stdout,stderr,interrupted:false} for canonical Bash native bash when given the complete, non-interrupted, non-timed-out installed foreground DTO with exitCode 0 and nested text streams, and for native terminal_send only when given the installed-schema affirmative foreground completion fixture (kind foreground, viewport, waitReason session_exit, sessionStatus exited with numeric exitCode 0 and signal null, boolean truncated) with submitted input (submit omitted). Native terminal_send nonzero/string/missing Bash exitCode, timedOut/aborted/signal, malformed/missing Bash streams, background Bash kind, and terminal_send exited-nonzero/running/timeout/non-null-signal/submit:false/contradictory/background/synthetic-promoted outcomes passed through as {value:<native>} and did not retire. Raw native DTO/result is recorded and predicated separately from normalized output."},
                    {"rowId": "A08", "aspect": "typed_tool_failure_interrupt_classification", "statement": "Normalized EventV1 tool.error observed with string message and typed is_interrupt: false for CommandFailedError non-interrupt failures, true for AbortError/aborted signal, and null for the unknown interruption shape (then fail-closed to legacy true by adapter)."},
                    {"rowId": "A10", "aspect": "legacy_hook_frame_failure_projection", "statement": "The real Python adapter/worker projected typed tool.error into pinned hook frames such that typed false non-interrupt post-success failure retired the token, while known/unknown interruption fail-closed kept it; no arbitrary object was stringified as error."},
                    {"rowId": "D2", "aspect": "merge_guard_pre_fresh_runtime_eligibility_evidence", "statement": "Fresh final-code receipt evidence for D2 merge_guard_pre eligibility includes installed foreground Bash DTO immediate retirement, post-success-failure retirement, conflict and unrelated failed-call keep, known/unknown interruption fail-closed keep, affirmative completed foreground terminal_send retirement (truthful session_exit/exited-zero/no-signal/submitted-input fixture), seven uncertain or failed foreground terminal_send outcomes that keep the token (exited nonzero, running inferred-idle, timeout running, timeout exited-zero, non-null signal, submit:false, contradictory exited-running), background terminal and synthetic unknown-kind promoted keep, AskUserQuestion mint/cancel controls, nine malformed/unsafe Bash DTO negatives, and the archived pre-fix d5ae normalizer discriminator that fails to retire the same real Bash DTO. This receipt records evidence only; it does not itself edit gate-matrix status."},
                ]
                inputs = {
                    "mode": "f01", "driverScript": driver_info, "executedArgv": run["argv"], "scratchRoot": str(scratch),
                    "workerEnvExport": {"CLAUDE_CONFIG_DIR": "stateRoot"}, "armCount": len(ARM_ORDER), "archivedPreFixNormalizer": legacy_info,
                    "installedForegroundDtoFixture": "Installed 0.3.0-rc.4 foreground Bash result field shape (kind,cwd,exitCode,signal,timedOut,aborted,timeoutMs,stdout:{text,truncated},stderr:{text,truncated}) reviewed directly in @deepseek-ai/dsh-tool-bash, passed as native value into real events.toolEvent/tools.normalizeToolResult -> real HarnessWorker/Python worker -> pinned hooks; cwd is the fresh scratch arm project path.",
                    "installedTerminalForegroundDtoFixture": "Round-4 affirmative completion fixture in the installed 0.3.0-rc.4 tool-terminal foreground output shape {kind,viewport,waitReason,sessionStatus,truncated} reviewed directly in @deepseek-ai/dsh-tool-terminal: waitReason session_exit, sessionStatus exited with numeric exitCode 0 and signal null, boolean truncated, success-looking viewport, with terminal_send submitted input default (submit omitted). Only this affirmative completion normalizes to flat Bash success. Seven adjacent terminal arms pass success-looking viewports for uncertain/failed/submit:false/malformed outcomes and must remain wrapped. The promoted arm is a synthetic unknown-kind negative control.",
                    "nativeAskUserQuestionFixture": "Installed 0.3.0-rc.4 dsh-tool-ask-user uses questions[].multi_select (snake_case) in both legacy default and timed parameter schemas, not the earlier camelCase fixture; the submitted-answer fixture answers[].{id,selected} is valid for legacy output and the timed answered branch (timed pending branch is not exercised). Native result answers[].{id,selected} is mapped by tools.js to the pinned hook's answers map by question text.",
                    "installedHostSchemaReview": {"hostVersion": baseline["hostVersion"], "hostArtifact": baseline.get("hostArtifact"), "packages": ["@deepseek-ai/dsh-tool-bash@0.3.0-rc.4", "@deepseek-ai/dsh-tool-terminal@0.3.0-rc.4", "@deepseek-ai/dsh-tool-ask-user@0.3.0-rc.4", "@deepseek-ai/dsh-tool-pwsh@0.3.0-rc.4", "@deepseek-ai/dsh-tool-workflow@0.3.0-rc.4", "@deepseek-ai/dsh-jobs@0.3.0-rc.4"], "jobVocabulary": "Reviewed rc.4 terminal/jobs/bash/pwsh/workflow sources: terminal_send background registers and returns a job of kind pty-send ({kind:background,jobId}); JobStatus is one of running|stopping|completed|killed|failed. promoted is a bash/pwsh foreground-timeout tool-output kind, NOT a JobStatus and NOT a terminal_send output kind; a valid rc.4 bash/pwsh promoted output is {kind:promoted,cwd,jobId,timeoutMs,output}. The promoted terminal arm here is deliberately a synthetic unknown-kind negative, not a valid rc.4 promoted DTO. No live JobView lifecycle or pwsh/workflow tool invocation is exercised in this receipt.", "askUserQuestionFixtureReview": "rc.4 dsh-tool-ask-user legacy default and timed parameter schemas both use questions[].multi_select snake_case; fixture answers[].{id,selected} is valid for legacy output and the timed answered branch (timed pending branch not exercised)."},
                    "arms": [{"index": i + 1, "name": nm, "expectedBucket": "ask-cancel-negative" if nm == CANCEL_ARM else ("retire" if nm in RETIRE_ARMS else "keep")} for i, nm in enumerate(ARM_ORDER)],
                    "syntheticInputs": "In-process native tool result/error objects built to installed host schemas (including the installed-shaped affirmative foreground Bash and terminal completion fixtures and seven uncertain/non-affirmative terminal controls), plus an AskUserQuestion merge confirmation fixture; no live GitHub network merge, PTY session, or installed GUI host process execution",
                }
                oracle = {
                    "kind": "real pinned upstream merge_guard_pre and merge_guard_post hooks reached only through real DSH adapter worker", "vendorCommit": baseline["vendorCommit"],
                    "pinnedHookFiles": {"merge_guard_pre": host_file_sha(worktree, "merge_guard_pre.py"), "merge_guard_post": host_file_sha(worktree, "merge_guard_post.py")},
                }
                expected = {
                    "allArmsMustMatch": True,
                    "retireAfterPost": RETIRE_ARMS, "keepActiveAfterPostUntilNextAllowedCall": KEEP_ARMS, "neverMinted": CANCEL_ARM,
                    "installedForegroundDtoTemplate": foreground_dto("<scratch>/aNN/project"),
                    "installedTerminalForegroundDtoTemplate": terminal_foreground_dto(),
                    "installedTerminalUncertainDtoTemplates": {nm: uncertain_terminal_dto(nm) for nm in UNCERTAIN_TERMINAL_ARMS},
                    "syntheticUnknownKindControl": {"arm": "promoted-terminal-send-keeps-token", "value": {"kind": "promoted", "jobId": "job-42", "output": ""}, "note": "not an installed rc.4 terminal_send return kind; rc.4 promoted is a bash/pwsh foreground-timeout tool-output kind, not a JobStatus or terminal_send output kind, and this synthetic terminal fixture is deliberately not a valid rc.4 bash/pwsh promoted DTO; unknown/non-foreground wrapper must not retire"},
                    "tokenLifecycle": {"retireAfterPostRoles": ["consumed", "use-1"], "keepAfterPostRoles": ["base", "use-1"], "keepAfterNextAllowedCallRoles": ["consumed", "use-1", "use-2"], "unrelatedFailureControl": {"afterAsk": ["base"], "afterUnrelatedPre": ["base"], "afterPost": ["base"], "afterNextIdenticalMergePre": ["base", "use-1"], "note": "unrelated pre and failed call leave the full token active; next identical merge pre consumes one use and base remains active"}},
                    "normalizedToolPayloads": NORMALIZED_EXPECT,
                    "negativeDtoNormalizedShape": {"shape": "{value:<mutated native DTO>}", "arms": NEGATIVE_DTO_ARMS, "note": "each negative wrapper is compared exactly with {value: expected mutated raw DTO computed by foreground_dto + named mutation}"},
                    "archivedOldNormalizerExpected": {"oldNormalizedOutput": "{value:<native installed DTO>}", "afterLegacyPost": ["base", "use-1"], "afterNextIdenticalPre": ["consumed", "use-1", "use-2"]},
                    "decisions": {"retireArmsNextIdenticalPre": "deny with pinned merge_guard_pre reason", "keepArmsNextIdenticalPre": "allowed silent, consuming/retiring token", "unrelatedFailureArmNextIdenticalPre": "allowed silent, token stays active with one use consumed", "askCancel": "no token ever minted; final pre denied"},
                }
                positive = ["AskUserQuestion merge approval mints pinned token; positive post inject and approved pre allow", "installed foreground Bash DTO {value:DTO} success is normalized to flat {stdout,stderr,interrupted:false} and retires immediately; next identical pre denied", "same installed DTO used in archived control is flattened by current landed normalizeToolResult, unlike old wrapper", "truthful affirmative terminal_send completion fixture (session_exit, exited numeric exitCode 0 signal null, boolean truncated, success viewport, submit omitted defaults to submitted) at latest landed tools.js normalizes its viewport to flat Bash success and retires immediately; next identical pre denied", "compound merge-success then notify failure with typed CommandFailedError/is_interrupt:false retires immediately"]
                negative = ["conflict/failed merge keeps token active; next identical pre allowed", "unrelated typed non-interrupt failed Bash call keeps full token active; next identical merge pre allowed while base remains", "known interruption (AbortError + aborted signal) keeps token despite success-looking text", "unknown interruption (typed null -> legacy fail-closed true) keeps token despite success-looking text", "terminal_send with success-looking viewport but sessionStatus exited nonzero (exitCode 1, signal null) stays wrapped {value:<native>} and keeps token active", "terminal_send with success-looking viewport but waitReason inferred_idle and sessionStatus running stays wrapped and keeps token active", "terminal_send with success-looking viewport but waitReason timeout and sessionStatus running stays wrapped and keeps token active", "terminal_send with success-looking viewport, waitReason timeout, and sessionStatus exited exitCode 0 signal null stays wrapped and keeps token active because the wait did not affirmatively finish normally", "terminal_send with success-looking viewport, waitReason session_exit, exited numeric exitCode 0 but non-null signal SIGTERM stays wrapped and keeps token active", "terminal_send with the exact affirmative exited-zero/session_exit DTO but explicit input submit:false stays wrapped {value:<native>} and keeps token active; real worker input still carries submit:false", "contradictory terminal_send waitReason session_exit with sessionStatus still running (malformed negative control) stays wrapped and keeps token active", "installed rc.4 background terminal_send returns {kind:background,jobId} and registers a pty-send job; keeps token", "synthetic unknown non-foreground kind promoted (not emitted by installed rc.4 terminal_send; rc.4 promoted is a bash/pwsh foreground-timeout tool-output kind, not a JobStatus or terminal_send output kind) stays wrapped and keeps token", "AskUserQuestion Cancel never mints token", "installed DTO mutated to exitCode 1 stays wrapped {value:DTO}, keeps token", "installed DTO mutated to string exitCode '0' stays wrapped, keeps token", "installed DTO with missing stderr stays wrapped, keeps token", "installed DTO with signal SIGTERM stays wrapped, keeps token", "installed DTO with timedOut true stays wrapped, keeps token", "installed DTO with aborted true stays wrapped, keeps token", "installed DTO with bare-string stdout stays wrapped, keeps token", "installed DTO with bare-string stderr stays wrapped, keeps token", "installed DTO with kind background stays wrapped, keeps token", "archived pre-fix d5ae normalizer on real installed DTO outputs {value:DTO}; real downstream pinned post leaves token active and next merge pre consumes terminal use (witness discriminates regression)"]
                state_diff = {
                    "liveHostStateTouched": False, "scratchRoot": str(scratch),
                    "canonicalTmpRoot": containment["canonicalTmpRoot"], "resolvedScratchRoot": containment["resolvedScratchRoot"], "scratchUnderTmpOnly": containment["scratchUnderTmpOnly"],
                    "tokenTransitionsScopedToPerArmStateRoot": [{ "arm": s["arm"], "rolesByStage": s["tokensByStage"]} for s in observed.get("arms", [])],
                    "pinnedTokenHistoryNote": "Pinned merge_guard leaves .use-N and .consumed history files; active iff a base (un-suffixed) merge-authorized token exists. Ask-cancel was never minted, not retired.",
                }
                limitations = [
                    "Harness calls the real exported adapter wire()/dependenciesFor() with a capturing Cordis-like ctx instead of booting the installed DSH GUI host; process/tool execution outside the adapter is not exercised.",
                    "Native tool result/error objects are constructed in-process as fixtures following installed host schemas reviewed directly in the rc.4 ASAR: foreground Bash DTO with nested streams and strict fields; foreground terminal_send with full required viewport/waitReason/sessionStatus/truncated, using the Round-4 affirmative session_exit/exited-zero/no-signal fixture with success viewport and submitted-input default, plus uncertain timeout/running/nonzero/non-null-signal/explicit-submit:false fixtures; background terminal_send output {kind:'background',jobId} (the installed rc.4 tool registers a job of kind pty-send); AskUserQuestion questions use rc.4 snake_case multi_select:false in legacy and timed schemas, and native answers[].{id,selected} models legacy output or the timed answered branch. These are intentionally not live GitHub network merges, PTY runs, or a launched installed host tool; real normalization/worker/pinned hooks act on those typed outputs.",
                    "Installed rc.4 dsh-tool-terminal emits only foreground or background results for terminal_send and its background path registers a pty-send job; it does not emit 'promoted'. In rc.4, promoted is a bash/pwsh foreground-timeout tool-output kind, not a JobStatus and not a terminal_send output kind (a valid rc.4 bash/pwsh promoted output is {kind:'promoted',cwd,jobId,timeoutMs,output}). The promoted terminal arm is explicitly a synthetic unknown/non-foreground kind negative control, distinct from a valid rc.4 bash/pwsh promoted DTO; its wrapped passthrough/keep-token behavior is not claimed to be an installed rc.4 terminal_send return shape or JobStatus evidence.",
                    "Model-facing tool input schemas are not exercised: the harness passes in-process exec arguments directly to the exported adapter wire(), and Bash exec fixtures carry only minimal {command} arguments rather than the rc.4 bash model-facing {description,command} schema. Native result/error DTO shapes were reviewed against installed rc.4 sources, but host input validation and schema-complete invocation fixtures are outside this receipt. The rc.4 dsh-jobs JobView lifecycle is likewise not exercised; the job-vocabulary review documents terminology only.",
                    "Round-4 terminal completion policy: the affirmative foreground terminal_send fixture uses the installed output shape with waitReason session_exit, sessionStatus exited numeric exitCode 0 signal null, viewport string, and boolean truncated false; its submitted input omits submit (host default true). Exit-nonzero, running inferred-idle, timeout-running, timeout-with-exited-zero, non-null-signal and explicit submit:false are non-affirmative outcomes that must keep wrapped {value} and keep the real pinned token; the contradictory session_exit/running control is a deliberately malformed negative fixture. None is a live PTY run; product code under real events/normalizer/worker/pinned hooks decides each outcome.",
                    "The F-RC-01 old-normalizer control is a discriminating negative control, not a full execution of the old adapter: pinned git blob d5ae tools.js is archived read-only, loaded from a scratch copy, and only its normalizeToolResult output is injected into an otherwise-current real worker/pinned-hook event. Old output wraps the real DTO, leaves the token active after post, and lets the next identical merge pre consume terminal use; the current landed arm retires immediately.",
                    "Each real HarnessWorker is launched with {...process.env, CLAUDE_CONFIG_DIR: stateRoot}. Production apply() exports stateRoot when the operator did not set CLAUDE_CONFIG_DIR; the evidence harness globally uses a scratch CLAUDE_CONFIG_DIR, so this per-arm export prevents cross-arm contamination. Operator-configured differing CLAUDE_CONFIG_DIR behavior is outside this receipt.",
                    "macOS Node adds __CF_USER_TEXT_ENCODING to process.env; the receipt whitelist is the actual observed sorted key set (all 13 forwarded keys plus that platform-added key), verified against the trace.",
                    "Only scratch directories under TMPDIR/scratch are mutated and the runner removes scratch after capture; no live PACT, Claude, or DSH profile/state is read or written. Raw trace retains all nondeterministic scratch paths, UUIDs, elapsed_ms, and token timestamps.",
                    "This receipt supplies fresh runtime evidence on installed rc.4 using the current landed normalizer; it does not itself change gate-matrix eligibility or claim coverage of F-01 aspects outside the listed scope statements.",
                ]
                observed_extra = {"normalizedToolPayloadExpectations": NORMALIZED_EXPECT, "installedForegroundDtoTemplate": foreground_dto("<scratch>/aNN/project"), "installedTerminalForegroundDtoTemplate": terminal_foreground_dto(), "installedTerminalUncertainDtoTemplates": {nm: uncertain_terminal_dto(nm) for nm in UNCERTAIN_TERMINAL_ARMS}}
            else:
                preds, observed = evaluate_d7(trace)
                rows = ["D7", "F-05", "A11", "A14", "EXT-F05"]
                scopes = [
                    {"rowId": "D7", "aspect": "fresh_real_bridge_calls_1_to_6", "statement": "Fresh-state real adapter wire -> real HarnessWorker -> real Python worker -> pinned acceptance_stall_launcher calls 1-6 in enforce and shadow modes. Calls 5-6 v2 turn_stop envelopes each carry the exact additive validated origin gate:'acceptance_stall_launcher', and fresh D7 requires that attribution in both modes. Enforce returned next,next,deny,deny,deny-with-guidance,deny-with-guidance; counts 1..5 persisted and stopped latched at call 3. Shadow returned next on all calls while counts/stopped advanced identically, proving no enforcement or steering. This replaces stale Claude Code witness evidence for the runtime threshold/reason and origin-attribution portion of D7."},
                    {"rowId": "F-05", "aspect": "real_pinned_threshold_and_turn_stop_intent", "statement": "Calls 1-2 allowed; calls 3-4 pinned launcher emitted enforced deny without turn_stop (v1); calls 5-6 emitted v2 envelope containing pinned deny plus turn_stop {continue:false, stop_reason exact pinned ended-turn reason, gate:'acceptance_stall_launcher'} with additive validated origin gate required by fresh D7. Enforce appended exact PACT_TURN_STOP_GUIDANCE to a single supported deny and logged shadowed:false with that gate origin; shadow logged intent shadowed:true with the same validated gate only. Receipt proves structured intent/diagnostic attribution and guidance behavior, NOT graceful host turn termination."},
                    {"rowId": "A11", "aspect": "runtime_turn_stop_interpretation_observed", "statement": "Real adapter runtime surfaced attributed turn_stop intent only from validated v2 call5-6 envelopes, each carrying the exact positive origin gate:'acceptance_stall_launcher' in both modes: enforce added guidance/log, shadow exposed the same origin intent in envelope/log without steering. Fresh D7 rejects missing/null/wrong/blank/overlong/non-string gates or cross-mode gate divergence; no claim here about pure helper unit coverage beyond this real pinned output."},
                    {"rowId": "A14", "aspect": "strict_pretooldecision_deny_with_bounded_guidance", "statement": "Enforced calls 3-6 returned exactly {kind:'deny',reason}; call5-6 reason is pinned reason + blank line + bounded guidance naming the validated origin gate, host cannot end automatically, stop instead of retrying/calling more tools, and sanitized stop reason. No continue/stopReason/stop_reason/concludeTurn fields leaked into the returned object. Calls1-2 returned the harness next sentinel (unblocked). Shadow returned next sentinel even with the same attributed v2 intent and never added guidance."},
                    {"rowId": "EXT-F05", "aspect": "real_bridge_half_of_boundary_evidence_only", "statement": "This receipt supplies the real-bridge half of EXT-F05: preserved deny+turn_stop at call5-6 with exact validated additive origin gate:'acceptance_stall_launcher', and explicit honest stop-now guidance/diagnostic. It does not by itself prove installed-host API limits or gracefully end a turn; EXT-F05 remains a separately proved documented external limit and D7 stays shadow/ineligible for host graceful end."},
                ]
                inputs = {
                    "mode": "d7", "driverScript": driver_info, "executedArgv": run["argv"], "scratchRoot": str(scratch),
                    "workerEnvExport": {"CLAUDE_CONFIG_DIR": "stateRoot"}, "freshScenarioStateRoots": ["stall-enforce/config", "stall-shadow/config"],
                    "fixture": {"team": STALL_TEAM, "leadSession": LEAD_SESSION, "pendingValidTeachbackTaskIds": ["101", "102", "103", "104", "105"], "pendingOwners": ["coder-1", "coder-2", "coder-3", "coder-4", "coder-5"], "nativeTool": "write", "canonicalTool": "Write"},
                    "plans": {"enforce": {"globalMode": "shadow", "gates": {"acceptance_stall_launcher": "enforce"}, "enforceGates": []}, "shadow": {"globalMode": "shadow", "gates": {"acceptance_stall_launcher": "shadow"}, "enforceGates": []}},
                }
                oracle = {
                    "kind": "real pinned upstream acceptance_stall_launcher via real DSH bridge/worker with adapter decisions/turn-stop rendering", "vendorCommit": baseline["vendorCommit"],
                    "pinnedHookFiles": {"acceptance_stall_launcher": host_file_sha(worktree, "acceptance_stall_launcher.py")},
                }
                expected = {
                    "allCallsMustMatch": True,
                    "enforce": {"calls": [{"index": i, "stallCount": min(i, 5), "stopped": i >= 3, "returned": "next" if i <= 2 else "deny", "turnStopIntent": i >= 5, "explicitGuidance": i >= 5} for i in range(1, 7)]},
                    "shadow": {"calls": [{"index": i, "stallCount": min(i, 5), "stopped": i >= 3, "returned": "next", "turnStopIntent": i >= 5, "explicitGuidance": False} for i in range(1, 7)]},
                    "thresholds": {"allowCalls": [1, 2], "denyWithoutTurnStopCalls": [3, 4], "denyWithTurnStopCalls": [5, 6], "pinnedStopMinimumCount": 5},
                    "strictHostDecision": {"enforceDenyKeysExactly": ["kind", "reason"], "forbiddenKeys": ["continue", "stopReason", "stop_reason", "concludeTurn"], "guidance": "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): ... Stop reason: <turn_stop.stop_reason>"},
                }
                positive = ["enforce calls 1-2 allowed; calls 3-4 deny without turn_stop; calls 5-6 deny with v2 turn_stop continue:false and validated additive gate:'acceptance_stall_launcher', strict deny shape and exact bounded stop-now guidance", "real worker returned v2 only when turn_stop present; ordinary calls stayed v1; calls 5-6 attributed the stop to the exact pinned origin gate in both enforce and shadow", "turn_stop_requested structured warning logged only at calls 5-6 in enforce with shadowed:false and validated origin gate", "shadow calls 3-6 logged the pinned would-deny reasons and calls 5-6 logged turn_stop_requested shadowed:true with that same validated origin gate while never steering"]
                negative = ["shadow control calls 1-6 all returned next sentinel; no deny/guidance steered the caller despite identical state counts/stopped latch and attributed v2 intent at calls 5-6", "calls 1-2 had no acceptance_stall_launcher directive and advanced count to 1,2", "calls 3-4 v1 envelopes contained no turn_stop and returned unmodified pinned denial reason (turn goes on)", "no turn_stop_requested log before call 5 in either mode", "fresh D7 grants no compatibility acceptance to legacy unattributed stops: missing/null/wrong/blank/overlong/non-string or cross-mode-differing gates fail validity/intent-log/cross-mode predicates (mutation-tested)", "no unsupported continue/stopReason/concludeTurn keys added to supported deny"]
                state_diff = {
                    "liveHostStateTouched": False, "scratchRoot": str(scratch),
                    "canonicalTmpRoot": containment["canonicalTmpRoot"], "resolvedScratchRoot": containment["resolvedScratchRoot"], "scratchUnderTmpOnly": containment["scratchUnderTmpOnly"],
                    "stallStateSequences": observed.get("scenarios", {}),
                    "note": "Only scratch stall-state files under each scenario stateRoot/pact-filler-state/"+LEAD_SESSION+".json changed (counts/stopped latch/signature/owners); no live state.",
                }
                limitations = [
                    "Harness drives real exported adapter wire() with a capturing Cordis-like ctx and a fake next() sentinel. It does not boot or control the installed DSH GUI host; enforce calls 3-6 return the adapter's real deny object and calls 1-2/shadow pass through to the sentinel.",
                    "Pinned launcher emitted attributed structured turn_stop intent at call5-6 with validated additive origin gate 'acceptance_stall_launcher'; the adapter can only return a supported PreToolDecision deny plus explicit PACT_TURN_STOP_GUIDANCE telling the model/user to stop. It cannot gracefully end an installed host turn; EXT-F05 is a separate installed-host API proof and remains a documented external limit. D7 remains shadow/ineligible and is not upgraded to host graceful-end enforcement.",
                    "Global settings mode is shadow with only acceptance_stall_launcher explicitly enforced (or shadow). Unrelated pinned bootstrap_gate directives therefore appear as unenforced/shadow warnings on calls 1-2 in both modes and remain present in envelopes; they never steer the returned result and are disclosed in observed directives/logs. The adapter also performs its intentional one-time C2 session-identity export when the probe env omits CLAUDE_CODE_SESSION_ID: the evaluator permits exactly the single structured info log 'pact-dsh: exported CLAUDE_CODE_SESSION_ID=<lead session>' only on enforce call1, and rejects missing, duplicate, retitled, wrong-session, wrong-level or extra info logs there while rejecting any info entry on every other call. All remaining entries must still be warn-level structured diagnostics.",
                    "Each real HarnessWorker is launched with {...process.env, CLAUDE_CONFIG_DIR: stateRoot} to mirror production apply() export for a host with unset CLAUDE_CONFIG_DIR while isolating the evidence harness scratch env per scenario.",
                    "macOS Node adds __CF_USER_TEXT_ENCODING to process.env; the receipt whitelist is the actual observed sorted key set (all 13 forwarded keys plus that platform-added key), verified against the trace.",
                    "Scratch directories and per-scenario state are ephemeral under /tmp and removed by the runner after raw capture; no live PACT/Claude/DSH state is touched. Raw trace preserves nondeterministic scratch paths and elapsed_ms.",
                    "Fresh D7 requires exact positive attribution on calls 5-6: the product wire contract may separately accept absent/null gates as legacy unattributed with no authority, but that is not accepted as fresh D7 evidence. The real driver trace is the positive attributed path; evaluator rejection of missing/null/wrong/blank/overlong/non-string and cross-mode-divergent gates is covered by owned mutation regressions, not by malformed product output in this trace.",
                    "This receipt is runtime evidence for the listed aspect of D7/F-05/A11/A14 and only the real-bridge half of EXT-F05. It proves structured intent/guidance diagnostics plus validated origin attribution only; it does not claim pure helper unit coverage, all four capability-skew cases, installed-host graceful turn ending, or any change to EXT-F05.",
                ]
                observed_extra = {}
            # Recompute (never trust) the containment claim from the actual
            # canonical scratch path before any receipt is built.
            validate_scratch_containment(state_diff)
            limitations.append("Runtime supervision (Round-5 reliability; Round-10 observed-descendant cleanup; Round-11 identity-anchored PGID reuse hardening; Round-12 root-verification truthfulness): driver stderr is the bounded PACT_RUNTIME_PROGRESS JSON-lines progress/diagnostic channel; raw stderr retains it and stdout remains one JSON trace. Node runs in its own session; inactivity resets only on observed child output and a fixed hard ceiling applies. The process table is sampled continuously. Root identity is recorded only from a successful snapshot while the original Popen process is positively live (proc.poll() returns None), with a live pid==pgid==root_pid leader and its ps-start. If poll() returns an exit status or raises, new root/descendant/anchor discovery is skipped for that sample while earlier verified identities/anchors are retained. Structured diagnostics distinguish rootAnchorState never_verified (rootAnchorCaptured:false; rootIdentityVerified:false), anchored/verified_empty (captured, not revoked, rootIdentityVerified:true, including a clean verified-empty normal exit), and revoked (captured but leader identity mismatch; rootIdentityVerified:false). Each observed detached group leader (pid==pgid) anchors its PGID to that leader's ps-start; a differing leader start revokes the anchor, a successful snapshot with no live member clears it, and numeric membership or an unverified numeric PGID is never signalled. A normal exit that never established a live root anchor, or whose root anchor was revoked, is non-ok root_group_unverified with groupGone:false even when observed residual targets disappear; a final probe failure is observation_failed. Such a normal exit has no PID fallback and sends no numeric PGID signal; a quiet same-root-group survivor can remain after an early exit or transient first-sample failure, so this non-ok status is fail-closed reporting, not proof of cleanup. During forced termination for inactivity, hard_ceiling, or output_limit only, while proc.poll() is still None the root is this supervisor's own unreaped live child whose PID cannot have been reused: its individual PID is directly signalled when verified targets are unavailable or omit it. That forced live-root fallback never signals a numeric PGID, is skipped if the root anchor was visibly mismatched/revoked, poll returns a status or raises, root_pid<=1 or equals our own pid, and is never used on normal-exit residual cleanup. A forced run whose probes never verify a root group remains non-ok and reports groupGone:false (termination_failed when probes cannot confirm reaping/group disappearance), even if the direct-PID fallback killed/reaped our own root. Explicit limits: a descendant that detaches and is orphaned entirely between samples may survive an otherwise anchored ok status; an early exit or transient first-sample probe failure can leave a quiet same-root-group survivor unreported and is then reported non-ok root_group_unverified, not proof of containment; if a verified group becomes completely empty, its numeric PGID is recycled to an unrelated group whose new visible leader also exits entirely between snapshots, unrelated surviving same-PGID members are indistinguishable with portable ps/killpg; and portable ps lstart is a textual one-second-granularity marker, not a pidfd/cgroup kernel identity handle. Accordingly this is not universal containment or absolute PID/PGID-reuse immunity. Each driver teardown awaits the real worker exit event and private-socket removal before natural Node exit.")
            inputs["runtimeWatchdogPolicy"] = json.loads(r'''{"activityReset":"observed stdout/stderr bytes (including structured progress)","rootVerification":"root pid+ps-start captured only from a successful snapshot while proc.poll()==None (positively live root) and the live root row has pid==pgid==root_pid; rootAnchorCaptured records ever captured; rootAnchorState is never_verified, anchored, verified_empty (captured/cleared; ok), or revoked. rootIdentityVerified is true only when captured and not revoked; never_verified and revoked are non-ok root_group_unverified with groupGone:false on normal exit; final snapshot failure observation_failed. A normal never-anchored/revoked exit uses no live-root fallback signals.","residualNormalExit":"continuously observed pid+ps-start identities; root/descendant discovery requires poll()==None for that sample; root and observed detached group leaders are identity-anchored while live/verified; revoke on leader identity mismatch, clear when verified empty; never-verified/revoked normal exit is root_group_unverified groupGone:false, not proof of cleanup; clean verified residual targets; unsampled between-sample orphans and verified-empty then recycled PGID whose new leader also exits between snapshots are explicit portable-ps/killpg external limits; ps lstart is textual one-second granularity, not pidfd/cgroup","forcedTerminationLiveRootFallback":"forced reasons inactivity, hard_ceiling, and output_limit only: when proc.poll() is None the unreaped root is our own live child whose PID cannot be reused; signal its individual PID directly if verified targets are unavailable or omit it; never add root_pid to groups or signal its numeric PGID; skip if root anchor was visibly mismatched/revoked, proc.poll() returns a status/raises, root_pid is unsafe or equals our pid; never used on normal-exit residual cleanup; never-anchored forced runs stay non-ok with groupGone:false even when own root is killed/reaped","rootUnverifiedStatus":"root_group_unverified (non-ok; groupGone:false; rootIdentityVerified:false; rootAnchorCaptured:false for never_verified or true for revoked); forced runs with unverified live root and unavailable probes may report termination_failed/groupGone:false","rootIdentityMarker":"portable ps lstart textual one-second-granularity marker; not a pidfd/cgroup kernel ownership handle","explicitResidualLimits":["descendant detaching/orphaned entirely between samples may survive anchored ok status","early exit or transient first-sample failure before root capture may leave quiet same-root-group survivor; reported non-ok root_group_unverified not containment proof","verified-empty numeric PGID recycled to unrelated group whose new visible leader also exits entirely between snapshots is indistinguishable"]}''')
            inputs["runtimeWatchdogPolicy"]["inactivityTimeoutMs"] = run["watchdog"]["inactivityTimeoutMs"]
            inputs["runtimeWatchdogPolicy"]["hardCeilingMs"] = run["watchdog"]["hardCeilingMs"]
            inputs["runtimeWatchdogPolicy"]["descendantObservationIntervalMs"] = run["watchdog"]["termination"]["descendantObservation"]["intervalMs"]
            fails = [k for k, v in preds.items() if not v]
            all_ok = bool(preds) and not fails
            rid = f01_id if mode == "f01" else d7_id
            comparison = {
                "result": "match" if all_ok else "divergence",
                "summary": (f"{len(preds)} runtime predicates passed; all {len(ARM_ORDER)} arms matched pinned-hook expectations" if all_ok and mode == "f01" else
                            (f"{len(preds)} runtime predicates passed; enforce calls1-2 next, calls3-4 deny, calls5-6 deny+guidance; shadow all next with attributed v2 intent shadowed; structured intent/guidance diagnostics and validated origin attribution only, no claim of host graceful end" if all_ok else
                             f"{len(fails)} of {len(preds)} runtime predicates failed: {', '.join(fails[:12])}")),
                "predicateResults": dict(sorted(preds.items())),
            }
            observed_full = dict(observed)
            observed_full.update({"environment": observed_env, "worktree": trace.get("worktree"), "scratch": trace.get("scratch"), "rawTraceArtifact": run["traceRel"], "rawStderrArtifact": run["stderrRel"], "runtimeWatchdog": run["watchdog"]})
            observed_full.update(observed_extra)
            raw = raw_entries(root, run)
            receipt = receipts.build_receipt(
                root, receipt_id=rid, lane=LANE, rows=rows, scope_claims=scopes, started_at=started_at, ended_at=ended_at,
                baseline=baseline, environment=environment, inputs=inputs, oracle=oracle,
                commands=[{"argv": run["argv"], "cwd": run["cwd"], "exitCode": run["exitCode"], "durationMs": run["durationMs"]}],
                expected=expected, observed=observed_full, comparison=comparison, raw_artifacts=raw, controls={"positive": positive, "negative": negative},
                state_diff=state_diff,
                sanitization={"secretsPresent": False, "notes": "Fresh scratch only; synthetic PR #42 merge command, fixture team/tasks, scratch paths and pinned messages only. No credentials, tokens, user data, or live profile content. Raw trace retained verbatim; no redaction was needed."},
                script=runner_info, replay_command=replay, limitations=limitations, supersedes=None,
                tool={"driverScript": driver_info, **({"legacyPreFixNormalizer": legacy_info} if mode == "f01" else {}), "node": run["argv"][0], "python": sys.executable, "pythonVersion": platform.python_version(), "platform": platform.platform()},
            )
            results.append({"receiptId": rid, "path": str(root / "receipts" / (rid + ".json")), "predicates": len(preds), "failed": fails, "comparison": comparison["result"], "baselineSourceTreeSha256": baseline.get("sourceTreeSha256")})
            print(json.dumps({"event": "receipt-built", **results[-1]}, ensure_ascii=False), flush=True)
            if not all_ok:
                # Continue to gather both raw traces when possible; divergence still fails the run.
                pass
        fp_end = receipts.source_tree_fingerprint(worktree)
        if fp_after["sha256"] != fp_end["sha256"]:
            changed = fingerprint_changes(fp_after, fp_end)
            raise RuntimeError("source tree changed after witness execution; refusing stale receipts. Changed paths: " + (", ".join(changed[:30]) or "(digest-only mismatch)"))
        audit = receipts.audit_receipts(root)
        (root / "audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        summary = {"evidenceRoot": str(root), "receipts": results, "audit": {"pass": audit.get("pass"), "receiptsAudited": audit.get("receiptsAudited"), "receiptIds": audit.get("receiptIds"), "comparisonResults": audit.get("comparisonResults"), "errors": audit.get("errors"), "warnings": audit.get("warnings"), "archiveVerify": audit.get("archiveVerification", {}).get("archive_verify"), "archiveObjectCount": audit.get("archiveVerification", {}).get("objectCount")}}
        print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
        return 0 if audit.get("pass") and all(r["comparison"] == "match" for r in results) else 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
