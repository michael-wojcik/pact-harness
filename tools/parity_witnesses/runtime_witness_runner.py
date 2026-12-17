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
import stat
import subprocess
import sys
import tempfile
import time

SELF_WORKTREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SELF_WORKTREE))
sys.path.insert(0, str(SELF_WORKTREE / "python" / "src"))
from tools.parity_evidence import archive, receipts  # noqa: E402

LANE = "runtime-witnesses"
RUNNER_LOGICAL = "tools/parity_witnesses/runtime_witness_runner.py"
DRIVER_LOGICAL = "tools/parity_witnesses/runtime_witness_driver.mjs"
LEAD_SESSION = "aaaaaaaa-0000-4000-8000-000000000101"
STALL_TEAM = "session-acceptance-stall"
OK_LINE = "\u2713 Merged pull request #42 (Fix things)"
DENY_PREFIX = "Merge/close/force-push/branch-delete requires user approval."
TURN_LOG_PREFIX = "pact-dsh: turn_stop_requested "
STALL_SHADOW_PREFIX = "pact-dsh: PACT would have denied (acceptance_stall_launcher): "
GUIDANCE_MIDDLE = (
    "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): the hook requested a turn stop, "
    "and the host cannot end the turn automatically. Stop now instead of retrying or calling more tools. "
    "Stop reason: "
)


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
    "native-success-retires",
    "compound-merge-success-notify-failure-retires",
    "foreground-terminal-send-retires",
    "ask-user-question-positive-mint-control",
]
KEEP_ARMS = [
    "conflict-failed-call-keeps-token",
    "known-interruption-keeps-token",
    "unknown-interruption-fails-closed-keeps-token",
    "background-terminal-send-keeps-token",
    "promoted-terminal-send-keeps-token",
    "negative-unormalized-exitCode-1-keeps-token",
    "negative-unormalized-string-exitCode-keeps-token",
    "negative-unormalized-missing-stderr-keeps-token",
    "negative-unormalized-signal-present-keeps-token",
]
CANCEL_ARM = "negative-ask-cancel-does-not-mint"
ARM_ORDER = [
    "native-success-retires",
    "compound-merge-success-notify-failure-retires",
    "conflict-failed-call-keeps-token",
    "known-interruption-keeps-token",
    "unknown-interruption-fails-closed-keeps-token",
    "foreground-terminal-send-retires",
    "background-terminal-send-keeps-token",
    "promoted-terminal-send-keeps-token",
    "ask-user-question-positive-mint-control",
    "negative-ask-cancel-does-not-mint",
    "negative-unormalized-exitCode-1-keeps-token",
    "negative-unormalized-string-exitCode-keeps-token",
    "negative-unormalized-missing-stderr-keeps-token",
    "negative-unormalized-signal-present-keeps-token",
]
# Normalized EventV1 tool payload that the REAL adapter tools.js/events.js must
# hand to worker.evaluate, and that the pinned hook must act upon.
NORMALIZED_EXPECT = {
    "native-success-retires": {"stdout": OK_LINE, "stderr": "", "interrupted": False},
    "compound-merge-success-notify-failure-retires": {
        "message": "Exit code 1\n" + OK_LINE + "\nnotify: failed", "is_interrupt": False,
    },
    "conflict-failed-call-keeps-token": {
        "message": "Exit code 1\nX Pull request #42 is not mergeable: checks failing", "is_interrupt": False,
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
    "negative-unormalized-exitCode-1-keeps-token": {"value": {"stdout": OK_LINE, "stderr": "", "exitCode": 1}},
    "negative-unormalized-string-exitCode-keeps-token": {"value": {"stdout": OK_LINE, "stderr": "", "exitCode": "0"}},
    "negative-unormalized-missing-stderr-keeps-token": {"value": {"stdout": OK_LINE, "exitCode": 0}},
    "negative-unormalized-signal-present-keeps-token": {"value": {"stdout": OK_LINE, "stderr": "", "exitCode": 0, "signal": "SIGTERM"}},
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
        summary = {
            "arm": name,
            "description": arm.get("description"),
            "command": arm.get("command"),
            "expectation": "never-minted" if name == CANCEL_ARM else ("retire-after-post" if name in RETIRE_ARMS else "keep-active-after-post"),
            "tokensByStage": role_map,
            "calls": [],
        }
        summaries.append(summary)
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
            summary["calls"].append({
                "position": i + 1, "eventKind": event.get("kind"), "canonicalTool": tool.get("canonical"), "nativeTool": tool.get("native"),
                "normalizedToolPayload": normalized, "envelopeVersion": ev.get("v"), "directives": ev.get("directives"),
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
                normalized_ok = normalized == NORMALIZED_EXPECT.get(name)
                check(f"f01.{name}.normalized_event_payload_exact", normalized_ok)
                ds = directive_list(ev)
                if expected_event_kinds[i] == "tool.fail":
                    check(f"f01.{name}.failed_post_silent_next", ev.get("v") == 1 and ds == [{"kind": "silent"}] and next_result(c)
                          and tool.get("canonical") == "Bash" and tool.get("native") == "bash")
                elif name in RETIRE_ARMS:
                    if name == "foreground-terminal-send-retires":
                        check(f"f01.{name}.terminal_send_canonicalizes_to_bash", tool.get("canonical") == "Bash" and tool.get("native") == "terminal_send")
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
                    if name in ("background-terminal-send-keeps-token", "promoted-terminal-send-keeps-token"):
                        kind = "background" if "background" in name else "promoted"
                        native = {"kind": kind, "jobId": "job-42"}
                        if kind == "promoted":
                            native["output"] = ""
                        check(f"f01.{name}.terminal_nonforeground_not_unwrapped", tool.get("canonical") == "Bash" and tool.get("native") == "terminal_send" and tool.get("result") == {"value": native})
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
    all_ok = bool(preds) and all(preds.values())
    observed = {
        "arms": summaries,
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


def evaluate_d7(trace: dict) -> tuple[dict, dict]:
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
            check(f"{p}.logs_are_warn_list", isinstance(logs, list) and all(isinstance(l, dict) and l.get("level") == "warn" and isinstance(l.get("message"), str) for l in logs))
            log_msgs = [l.get("message", "") for l in logs] if isinstance(logs, list) else []
            turn_logs = [m for m in log_msgs if m.startswith(TURN_LOG_PREFIX)]
            shadow_msgs = [m for m in log_msgs if m.startswith(STALL_SHADOW_PREFIX)]
            bootstrap_msgs = [m for m in log_msgs if m.startswith("pact-dsh: PACT would have denied (bootstrap_gate): ")]
            if i <= 2:
                check(f"{p}.allowed_without_stall_directive", env.get("v") == 1 and len(ds) == 1 and len(acceptance) == 0 and len(turn_stops) == 0 and kind == "next")
                check(f"{p}.only_unrelated_bootstrap_shadow_warning", len(log_msgs) == 1 and len(bootstrap_msgs) == 1 and not turn_logs and not shadow_msgs)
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
                    check(f"{p}.exactly_one_valid_v2_turn_stop", env.get("v") == 2 and len(turn_stops) == 1 and set(ts) == {"kind", "continue", "stop_reason"}
                          and ts.get("kind") == "turn_stop" and ts.get("continue") is False and isinstance(ts.get("stop_reason"), str)
                          and bool(ts["stop_reason"]) and len(ts["stop_reason"]) <= 2000 and ts.get("stop_reason") == reason)
                    if isinstance(ts.get("stop_reason"), str):
                        stop_intents[mode][i] = {"continue": ts.get("continue"), "stop_reason": ts["stop_reason"]}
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
                              and parsed[0].get("gate") == "acceptance_stall_launcher" and parsed[0].get("reason") == reason and parsed[0].get("shadowed") is False)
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
                              and parsed[0].get("gate") == "acceptance_stall_launcher" and parsed[0].get("reason") == reason and parsed[0].get("shadowed") is True)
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
        "expectedGuidanceFormula": "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): ... Stop reason: <turn_stop.stop_reason appended after the pinned deny reason and a blank line>",
    })
    return preds, observed


def make_archive_cmd(evidence_root: Path, worktree: Path, tag: str) -> str:
    script = RUNNER_LOGICAL
    # Replay deliberately targets a fresh sibling root so append-only official
    # receipts are never overwritten by a replay.
    replay_root = f"/tmp/runtime-witnesses-replay-{tag}" if tag else "/tmp/runtime-witnesses-replay"
    return (f"PYTHONPATH={worktree}/tools:{worktree}/python/src {sys.executable} {worktree}/{script} "
            f"--worktree {worktree} --evidence-root {replay_root}" + (f" --tag {tag}" if tag else ""))


def run_driver(worktree: Path, scratch: Path, driver_bytes: bytes, mode: str, root: Path) -> dict:
    scratch_copy = scratch / "runtime_witness_driver.mjs"
    scratch_copy.write_bytes(driver_bytes)
    os.chmod(scratch_copy, 0o644)
    env = receipts._probe_env(worktree, scratch)
    node = shutil.which("node", path=env["PATH"])
    if not node:
        raise RuntimeError("node executable not found on probe PATH")
    argv = [node, str(scratch_copy), mode, str(scratch), str(worktree)]
    started = time.monotonic()
    proc = subprocess.run(argv, cwd=str(worktree), env=env, capture_output=True, timeout=240)
    duration_ms = int(round((time.monotonic() - started) * 1000))
    base = "f01-arms" if mode == "f01" else "d7-calls"
    trace_rel = f"raw/{base}.trace.json"
    err_rel = f"raw/{base}.stderr.txt"
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / trace_rel).write_bytes(proc.stdout)
    (root / err_rel).write_bytes(proc.stderr)
    return {
        "argv": argv, "cwd": str(worktree), "exitCode": proc.returncode, "durationMs": duration_ms,
        "stdout": proc.stdout, "stderr": proc.stderr, "traceRel": trace_rel, "stderrRel": err_rel,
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
    try:
        receipts._make_scratch(scratch)
        runner_info = archive.archive_script(Path(__file__).resolve(), root, source_path=RUNNER_LOGICAL)
        driver_src = worktree / DRIVER_LOGICAL
        driver_info = archive.archive_script(driver_src, root, source_path=DRIVER_LOGICAL)
        driver_bytes = (root / driver_info["archivePath"]).read_bytes()
        if sha_bytes(driver_bytes) != driver_info["sha256"]:
            raise RuntimeError("archived driver bytes do not match archive name")
        fp_before = receipts.source_tree_fingerprint(worktree)
        baseline = receipts._baseline(worktree, fingerprint=fp_before)
        replay = make_archive_cmd(root, worktree, tag)
        results = []
        for mode in ("f01", "d7"):
            started_at = utc_now()
            run = run_driver(worktree, scratch, driver_bytes, mode, root)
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
                    {"rowId": "F-01", "aspect": "real_worker_pinned_hook_arm_matrix", "statement": "Real adapter wire/HarnessWorker/Python worker/pinned merge_guard_pre+post executed 14 fresh-state arms with synthetic DSH-shaped tool envelopes; predicates cover native success, typed non-interrupt post-success failure, conflict failure, known interruption, unknown interruption, foreground terminal_send, background/promoted terminal_send, AskUserQuestion mint/cancel, and four un-normalized negative controls."},
                    {"rowId": "A05", "aspect": "normalized_event_result_shapes", "statement": "Normalized EventV1 tool.result observed exactly as {stdout,stderr,interrupted:false} only for canonical Bash native bash exitCode===0 without recognized interrupt and for foreground terminal_send; background, promoted, non-zero/string exitCode, missing stderr, and signal-present shapes passed through as {value:<native>} and did not retire."},
                    {"rowId": "A08", "aspect": "typed_tool_failure_interrupt_classification", "statement": "Normalized EventV1 tool.error observed with string message and typed is_interrupt: false for CommandFailedError non-interrupt failures, true for AbortError/aborted signal, and null for the unknown interruption shape (then fail-closed to legacy true by adapter)."},
                    {"rowId": "A10", "aspect": "legacy_hook_frame_failure_projection", "statement": "The real Python adapter/worker projected typed tool.error into pinned hook frames such that typed false non-interrupt post-success failure retired the token, while known/unknown interruption fail-closed kept it; no arbitrary object was stringified as error."},
                    {"rowId": "D2", "aspect": "merge_guard_pre_fresh_runtime_eligibility_evidence", "statement": "Fresh final-code receipt evidence for D2 merge_guard_pre eligibility: native immediate success retire, post-success-failure retire, conflict keep, known/unknown interruption fail-closed keep, foreground terminal retire, background/promoted keep, AskUserQuestion positive mint and cancel negative control, plus discriminating un-normalized negative controls. This receipt records evidence only; it does not itself edit gate-matrix status."},
                ]
                inputs = {
                    "mode": "f01", "driverScript": driver_info, "executedArgv": run["argv"], "scratchRoot": str(scratch),
                    "workerEnvExport": {"CLAUDE_CONFIG_DIR": "stateRoot"}, "armCount": len(ARM_ORDER),
                    "arms": [{"index": i + 1, "name": nm, "expectedBucket": "ask-cancel-negative" if nm == CANCEL_ARM else ("retire" if nm in RETIRE_ARMS else "keep")} for i, nm in enumerate(ARM_ORDER)],
                    "syntheticInputs": "DSH-shaped native tool results/errors and one pinned AskUserQuestion merge confirmation; no network gh execution",
                }
                oracle = {
                    "kind": "real pinned upstream merge_guard_pre and merge_guard_post hooks reached only through real DSH adapter worker", "vendorCommit": baseline["vendorCommit"],
                    "pinnedHookFiles": {"merge_guard_pre": host_file_sha(worktree, "merge_guard_pre.py"), "merge_guard_post": host_file_sha(worktree, "merge_guard_post.py")},
                }
                expected = {
                    "allArmsMustMatch": True,
                    "retireAfterPost": RETIRE_ARMS, "keepActiveAfterPostUntilNextAllowedCall": KEEP_ARMS, "neverMinted": CANCEL_ARM,
                    "tokenLifecycle": {"retireAfterPostRoles": ["consumed", "use-1"], "keepAfterPostRoles": ["base", "use-1"], "keepAfterNextAllowedCallRoles": ["consumed", "use-1", "use-2"]},
                    "normalizedToolPayloads": NORMALIZED_EXPECT,
                    "decisions": {"retireArmsNextIdenticalPre": "deny with pinned merge_guard_pre reason", "keepArmsNextIdenticalPre": "allowed silent, consuming/retiring token", "askCancel": "no token ever minted; final pre denied"},
                }
                positive = ["AskUserQuestion merge approval mints pinned token; positive post inject and approved pre allow", "native successful merge Bash success retires immediately; next identical pre denied", "foreground terminal_send success normalizes and retires; next identical pre denied", "compound merge-success then notify failure with typed CommandFailedError/is_interrupt:false retires immediately"]
                negative = ["conflict/failed merge keeps token active; next identical pre allowed", "known interruption (AbortError + aborted signal) keeps token despite success-looking text", "unknown interruption (typed null -> legacy fail-closed true) keeps token despite success-looking text", "background terminal_send keeps token", "promoted terminal_send keeps token", "AskUserQuestion Cancel never mints token", "exitCode 1 native Bash result not normalized, keeps token", "string exitCode '0' not normalized, keeps token", "missing stderr not normalized, keeps token", "present signal key not normalized, keeps token"]
                state_diff = {
                    "liveHostStateTouched": False, "scratchRoot": str(scratch), "scratchUnderTmpOnly": str(scratch).startswith("/tmp/"),
                    "tokenTransitionsScopedToPerArmStateRoot": [{ "arm": s["arm"], "rolesByStage": s["tokensByStage"]} for s in observed.get("arms", [])],
                    "pinnedTokenHistoryNote": "Pinned merge_guard leaves .use-N and .consumed history files; active iff a base (un-suffixed) merge-authorized token exists. Ask-cancel was never minted, not retired.",
                }
                limitations = [
                    "Harness calls the real exported adapter wire()/dependenciesFor() with a capturing Cordis-like ctx instead of booting the installed DSH GUI host; process/tool execution outside the adapter is not exercised.",
                    "Native bash/terminal_send/AskUserQuestion results are synthetic DSH-shaped envelopes, intentionally not live GitHub network merges; pinned hooks and normalization act on those typed outputs.",
                    "Each real HarnessWorker is launched with {...process.env, CLAUDE_CONFIG_DIR: stateRoot}. Production apply() exports stateRoot when the operator did not set CLAUDE_CONFIG_DIR; the evidence harness globally uses a scratch CLAUDE_CONFIG_DIR, so this per-arm export prevents cross-arm contamination. Operator-configured differing CLAUDE_CONFIG_DIR behavior is outside this receipt.",
                    "macOS Node adds __CF_USER_TEXT_ENCODING to process.env; the receipt whitelist is the actual observed sorted key set (all 13 forwarded keys plus that platform-added key), verified against the trace.",
                    "Only scratch directories under TMPDIR/scratch are mutated and the runner removes scratch after capture; no live PACT, Claude, or DSH profile/state is read or written. Raw trace retains all nondeterministic scratch paths, UUIDs, elapsed_ms, and token timestamps.",
                    "This receipt supplies fresh runtime evidence for D2 eligibility; it does not itself change gate-matrix eligibility or claim coverage of F-01 aspects outside the listed scope statements.",
                ]
                observed_extra = {"normalizedToolPayloadExpectations": NORMALIZED_EXPECT}
            else:
                preds, observed = evaluate_d7(trace)
                rows = ["D7", "F-05", "A11", "A14", "EXT-F05"]
                scopes = [
                    {"rowId": "D7", "aspect": "fresh_real_bridge_calls_1_to_6", "statement": "Fresh-state real adapter wire -> real HarnessWorker -> real Python worker -> pinned acceptance_stall_launcher calls 1-6 in enforce and shadow modes. Enforce returned next,next,deny,deny,deny-with-guidance,deny-with-guidance; counts 1..5 persisted and stopped latched at call 3. Shadow returned next on all calls while counts/stopped advanced identically, proving no enforcement or steering. This replaces stale Claude Code witness evidence for the runtime threshold/reason portion of D7."},
                    {"rowId": "F-05", "aspect": "real_pinned_threshold_and_turn_stop_intent", "statement": "Calls 1-2 allowed; calls 3-4 pinned launcher emitted enforced deny without turn_stop (v1); calls 5-6 emitted v2 envelope containing pinned deny plus turn_stop {continue:false, stop_reason exact pinned ended-turn reason}. Enforce appended exact PACT_TURN_STOP_GUIDANCE to a single supported deny and logged shadowed:false; shadow logged intent shadowed:true only. Receipt proves structured intent/diagnostic behavior, NOT graceful host turn termination."},
                    {"rowId": "A11", "aspect": "runtime_turn_stop_interpretation_observed", "statement": "Real adapter runtime surfaced turn_stop intent only from validated v2 call5-6 envelopes: enforce added guidance/log, shadow exposed intent in envelope/log without steering; no claim here about pure helper unit coverage or malformed-input validation beyond real pinned output."},
                    {"rowId": "A14", "aspect": "strict_pretooldecision_deny_with_bounded_guidance", "statement": "Enforced calls 3-6 returned exactly {kind:'deny',reason}; call5-6 reason is pinned reason + blank line + bounded guidance naming gate, host cannot end automatically, stop instead of retrying/calling more tools, and sanitized stop reason. No continue/stopReason/stop_reason/concludeTurn fields leaked into the returned object. Calls1-2 returned the harness next sentinel (unblocked). Shadow returned next sentinel even with v2 intent and never added guidance."},
                    {"rowId": "EXT-F05", "aspect": "real_bridge_half_of_boundary_evidence_only", "statement": "This receipt supplies the real-bridge half of EXT-F05: preserved deny+turn_stop at call5-6 and explicit honest stop-now guidance/diagnostic. It does not by itself prove installed-host API limits or gracefully end a turn; EXT-F05 remains a separately proved documented external limit and D7 stays shadow/ineligible for host graceful end."},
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
                positive = ["enforce calls 1-2 allowed; calls 3-4 deny without turn_stop; calls 5-6 deny with v2 turn_stop continue:false, strict deny shape and exact bounded stop-now guidance", "real worker returned v2 only when turn_stop present; ordinary calls stayed v1", "turn_stop_requested structured warning logged only at calls 5-6 in enforce with shadowed:false", "shadow calls 3-6 logged the pinned would-deny reasons and calls 5-6 logged turn_stop_requested shadowed:true while never steering"]
                negative = ["shadow control calls 1-6 all returned next sentinel; no deny/guidance steered the caller despite identical state counts/stopped latch and v2 intent at calls 5-6", "calls 1-2 had no acceptance_stall_launcher directive and advanced count to 1,2", "calls 3-4 v1 envelopes contained no turn_stop and returned unmodified pinned denial reason (turn goes on)", "no turn_stop_requested log before call 5 in either mode", "no unsupported continue/stopReason/concludeTurn keys added to supported deny"]
                state_diff = {
                    "liveHostStateTouched": False, "scratchRoot": str(scratch), "scratchUnderTmpOnly": str(scratch).startswith("/tmp/"),
                    "stallStateSequences": observed.get("scenarios", {}),
                    "note": "Only scratch stall-state files under each scenario stateRoot/pact-filler-state/"+LEAD_SESSION+".json changed (counts/stopped latch/signature/owners); no live state.",
                }
                limitations = [
                    "Harness drives real exported adapter wire() with a capturing Cordis-like ctx and a fake next() sentinel. It does not boot or control the installed DSH GUI host; enforce calls 3-6 return the adapter's real deny object and calls 1-2/shadow pass through to the sentinel.",
                    "Pinned launcher emitted structured turn_stop intent at call5-6; the adapter can only return a supported PreToolDecision deny plus explicit PACT_TURN_STOP_GUIDANCE telling the model/user to stop. It cannot gracefully end an installed host turn; EXT-F05 is a separate installed-host API proof and remains a documented external limit. D7 is not upgraded to host graceful-end enforcement.",
                    "Global settings mode is shadow with only acceptance_stall_launcher explicitly enforced (or shadow). Unrelated pinned bootstrap_gate directives therefore appear as unenforced/shadow warnings on calls 1-2 in both modes and remain present in envelopes; they never steer the returned result and are disclosed in observed directives/logs.",
                    "Each real HarnessWorker is launched with {...process.env, CLAUDE_CONFIG_DIR: stateRoot} to mirror production apply() export for a host with unset CLAUDE_CONFIG_DIR while isolating the evidence harness scratch env per scenario.",
                    "macOS Node adds __CF_USER_TEXT_ENCODING to process.env; the receipt whitelist is the actual observed sorted key set (all 13 forwarded keys plus that platform-added key), verified against the trace.",
                    "Scratch directories and per-scenario state are ephemeral under /tmp and removed by the runner after raw capture; no live PACT/Claude/DSH state is touched. Raw trace preserves nondeterministic scratch paths and elapsed_ms.",
                    "This receipt is runtime evidence for the listed aspect of D7/F-05/A11/A14 and only the real-bridge half of EXT-F05. It does not claim pure helper unit coverage, all four capability-skew cases, or installed-host graceful turn ending.",
                ]
                observed_extra = {}
            fails = [k for k, v in preds.items() if not v]
            all_ok = bool(preds) and not fails
            rid = f01_id if mode == "f01" else d7_id
            comparison = {
                "result": "match" if all_ok else "divergence",
                "summary": (f"{len(preds)} runtime predicates passed; all {len(ARM_ORDER)} arms matched pinned-hook expectations" if all_ok and mode == "f01" else
                            (f"{len(preds)} runtime predicates passed; enforce calls1-2 next, calls3-4 deny, calls5-6 deny+guidance; shadow all next with v2 intent shadowed; structured intent only, no claim of host graceful end" if all_ok else
                             f"{len(fails)} of {len(preds)} runtime predicates failed: {', '.join(fails[:12])}")),
                "predicateResults": dict(sorted(preds.items())),
            }
            observed_full = dict(observed)
            observed_full.update({"environment": observed_env, "worktree": trace.get("worktree"), "scratch": trace.get("scratch"), "rawTraceArtifact": run["traceRel"], "rawStderrArtifact": run["stderrRel"]})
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
                tool={"driverScript": driver_info, "node": run["argv"][0], "python": sys.executable, "pythonVersion": platform.python_version(), "platform": platform.platform()},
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
