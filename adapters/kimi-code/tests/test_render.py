from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from support import PLUGIN_ROOT, evaluation_response, fixture_payloads, socket_safe_tmpdir_base

from pact_kimi.identity import IdentityStore, MAX_DEFERRED_REASON_CHARS
from pact_kimi.render import (
    DEFAULT_HOST_FAILURE_REASON,
    DEFAULT_REFUSAL_REASON,
    MAX_REFUSAL_CHARS,
    TRUNCATION_MARKER,
    UNTERMINATED_CONTROL_MARKER,
    failure_result,
    format_truncation_marker,
    observation_blocks,
    observation_refusals,
    render_success,
)
from pact_kimi.transport import TransportError, validate_evaluation_response


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pre = fixture_payloads("basic.jsonl")[3]
        self.post = fixture_payloads("basic.jsonl")[4]

    def test_additional_context(self) -> None:
        start = fixture_payloads("basic.jsonl")[0]
        response = evaluation_response([{"kind": "inject", "text": "PACT context", "target": "step", "source": "pact"}])
        result = render_success(start, response, mode="enforce")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output["hookSpecificOutput"]["additionalContext"], "PACT context")

        # R7-N1: additionalContext runs through _sanitize (G-63 control stripping, ZWNJ/ZWJ preserved,
        # PACT: skill-route rewritten) on both SessionStart and UserPromptSubmit.
        dirty_ctx = (
            '\u200e\u200f\x1b[31mInvoke Skill("PACT:bootstrap") '
            '👨\u200d👩\u200d👧 می\u200cخواهم\x1b[0m\x1b]0;spoof\x07'
        )
        expected_ctx = 'Invoke Skill("pact-harness:bootstrap") 👨\u200d👩\u200d👧 می\u200cخواهم'
        prompt = next(p for p in fixture_payloads("basic.jsonl") if p["hook_event_name"] == "UserPromptSubmit")
        for native in (start, prompt):
            with self.subTest(event=native["hook_event_name"]):
                res = render_success(
                    native,
                    evaluation_response([{"kind": "inject", "text": dirty_ctx, "target": "step", "source": "pact"}]),
                    mode="enforce",
                )
                self.assertEqual(res.exit_code, 0)
                self.assertEqual(res.output["hookSpecificOutput"]["additionalContext"], expected_ctx)
                self.assertNotIn("\u200e", res.output["hookSpecificOutput"]["additionalContext"])
                self.assertNotIn("\x1b", res.output["hookSpecificOutput"]["additionalContext"])

    def test_explicit_deny_and_shadow(self) -> None:
        response = evaluation_response([{"kind": "deny", "reason": "gate refused", "rule": "test_gate"}])
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        specific = enforced.output["hookSpecificOutput"]
        self.assertEqual(specific["permissionDecision"], "deny")
        self.assertEqual(specific["permissionDecisionReason"], "gate refused")
        self.assertEqual(enforced.stderr, "gate refused")
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertNotIn("hookSpecificOutput", shadow.output)
        self.assertIn("would refuse", shadow.output["systemMessage"])

    def test_tier3_denial_survives_untruncated_and_over_cap_truncates_at_8000(self) -> None:
        self.assertEqual(MAX_REFUSAL_CHARS, 8000)
        tail = " schedule_wakeup | never delivery evidence | CronCreate | own_write | other"
        for length in (4806, 5000):
            with self.subTest(length=length):
                reason = ("x" * (length - len(tail))) + tail
                self.assertEqual(len(reason), length)
                response = evaluation_response([{"kind": "deny", "reason": reason, "rule": "wait_filler_gate"}])
                enforced = render_success(self.pre, response, mode="enforce")
                self.assertEqual(enforced.exit_code, 2)
                self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], reason)
                self.assertEqual(enforced.stderr, reason)
                shadow = render_success(self.pre, response, mode="shadow")
                self.assertEqual(shadow.exit_code, 0)
                self.assertIn(reason, shadow.output["systemMessage"])
                for marker in ("schedule_wakeup", "never delivery evidence", "CronCreate", "own_write", "other"):
                    self.assertIn(marker, enforced.stderr)
                    self.assertIn(marker, shadow.output["systemMessage"])

        over_cap = "y" * (MAX_REFUSAL_CHARS + 1)
        response = evaluation_response([{"kind": "deny", "reason": over_cap, "rule": "wait_filler_gate"}])
        expected_marked = ("y" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER
        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], expected_marked)
        self.assertEqual(enforced.stderr, expected_marked)
        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {expected_marked}")

    def test_exact_8000_char_reason_preserves_tail_across_enforce_shadow_and_deferred(self) -> None:
        tail = "EXACT-8000-TAIL-MARKER"
        reason = ("r" * (MAX_REFUSAL_CHARS - len(tail))) + tail
        self.assertEqual(len(reason), MAX_REFUSAL_CHARS)
        response = evaluation_response([{"kind": "deny", "reason": reason, "rule": "wait_filler_gate"}])

        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], reason)
        self.assertEqual(enforced.stderr, reason)
        self.assertNotIn("[text truncated;", enforced.stderr)

        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {reason}")
        self.assertTrue(shadow.output["systemMessage"].endswith(tail))

        deferred_enforced = render_success(self.pre, evaluation_response(), mode="enforce", deferred=[reason])
        self.assertEqual(deferred_enforced.exit_code, 2)
        self.assertEqual(deferred_enforced.stderr, f"PACT deferred refusal: {reason}")
        self.assertTrue(deferred_enforced.stderr.endswith(tail))

        deferred_shadow = render_success(self.pre, evaluation_response(), mode="shadow", deferred=[reason])
        self.assertEqual(deferred_shadow.exit_code, 0)
        self.assertEqual(deferred_shadow.output["systemMessage"], f"PACT deferred refusal (shadow): {reason}")
        self.assertTrue(deferred_shadow.output["systemMessage"].endswith(tail))

    def test_decode_truncation_marker_is_preserved_verbatim_and_controls_are_scrubbed(self) -> None:
        marked = ("d" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER
        self.assertEqual(len(marked), MAX_REFUSAL_CHARS + len(TRUNCATION_MARKER))
        response = evaluation_response([{"kind": "deny", "reason": marked, "rule": "wait_filler_gate"}])

        enforced = render_success(self.pre, response, mode="enforce")
        self.assertEqual(enforced.output["hookSpecificOutput"]["permissionDecisionReason"], marked)
        self.assertEqual(enforced.stderr, marked)
        self.assertEqual(enforced.stderr.count("[text truncated;"), 1)

        shadow = render_success(self.pre, response, mode="shadow")
        self.assertEqual(shadow.output["systemMessage"], f"PACT would refuse (shadow): {marked}")

        dirty = (
            "\x1b]0;window title\x07\x1b[31mhead\x1b[0m"
            "\x00\x07\x1b\x7f\x80\x9f\u200b\u200e\u200f\u202a\u202e\u2060\u2066\u2069\ufeff"
            "\ud800\udfff\n\t👨\u200d👩\u200d👧 می\u200cخواهم \x1b]8;;https://example.test\x1b\\tail\x1b]8;;\x1b\\"
        )
        expected_clean = "head\ufffd\ufffd\n\t👨\u200d👩\u200d👧 می\u200cخواهم tail"
        dirty_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": dirty, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(dirty_res.stderr, expected_clean)
        self.assertEqual(dirty_res.output["hookSpecificOutput"]["permissionDecisionReason"], expected_clean)
        self.assertNotIn("[31m", dirty_res.stderr)
        self.assertNotIn("window title", dirty_res.stderr)
        dirty_res.stderr.encode("utf-8")

        # ANSI CSI/OSC stripping also protects host-local local_issue and failure_result surfaces.
        local_res = render_success(self.pre, evaluation_response(), mode="enforce", local_issue="\x1b[31mhost err\x1b[0m\x1b]0;t\x07")
        self.assertEqual(local_res.stderr, "PACT identity refusal: host err")
        fail_res = failure_result(self.pre, mode="enforce", reason="\x1b[1;31mboom\x1b[0m\x1b]2;x\x1b\\")
        self.assertEqual(fail_res.stderr, "PACT host failure: boom")

        # Full G-63 state-machine escape stripping parity with runtime/decode.py.
        g63_cases = (
            ("pre\x1b]0;spoofed title", f"pre{UNTERMINATED_CONTROL_MARKER}", ("]0;spoofed title", "\x1b")),
            ("pre\x1b[31", f"pre{UNTERMINATED_CONTROL_MARKER}", ("[31", "\x1b")),
            ("\x1bP1$rpayload\x1b\\ok", "ok", ("P1$rpayload", "\x1b")),
            ("\x1b_apc\x1b\\ok", "ok", ("apc", "\x1b")),
            ("\x1b^pm\x1b\\ok", "ok", ("pm", "\x1b")),
            ("\x1bXsos\x1b\\ok", "ok", ("sos", "\x1b")),
            ("pre\x1bP1$rpayload", f"pre{UNTERMINATED_CONTROL_MARKER}", ("P1$rpayload", "\x1b")),
            ("bare\x1b", f"bare{UNTERMINATED_CONTROL_MARKER}", ("\x1b",)),
        )
        for raw, expected, forbidden in g63_cases:
            with self.subTest(raw=raw):
                res = render_success(
                    self.pre,
                    evaluation_response([{"kind": "deny", "reason": raw, "rule": "test_gate"}]),
                    mode="enforce",
                )
                self.assertEqual(res.stderr, expected)
                for leaked in forbidden:
                    self.assertNotIn(leaked, res.stderr)
        unterm_local = render_success(self.pre, evaluation_response(), mode="enforce", local_issue="err \x1b]0;spoofed title")
        self.assertEqual(unterm_local.stderr, f"PACT identity refusal: err {UNTERMINATED_CONTROL_MARKER}")
        self.assertNotIn("spoofed title", unterm_local.stderr)

    def test_dynamic_truncation_markers_pass_through_and_remark_accurately(self) -> None:
        # 1. Dynamic marker from IdentityStore (e.g., 5,456 astral emoji) passes through verbatim.
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "s"
            state.mkdir(mode=0o700)
            state.chmod(0o700)
            with IdentityStore(state) as store:
                store.defer(self.pre, ["😀" * MAX_DEFERRED_REASON_CHARS])
                stored = store.deferred(self.pre)
        self.assertEqual(len(stored), 1)
        stored_item = stored[0]
        self.assertRegex(stored_item, r"\n\[text truncated; showing first \d+ characters\]\Z")
        self.assertNotIn(TRUNCATION_MARKER, stored_item)

        enforced = render_success(self.pre, evaluation_response(), mode="enforce", deferred=[stored_item])
        self.assertEqual(enforced.exit_code, 2)
        self.assertEqual(enforced.stderr, f"PACT deferred refusal: {stored_item}")
        self.assertEqual(enforced.stderr.count("[text truncated;"), 1)
        shadow = render_success(self.pre, evaluation_response(), mode="shadow", deferred=[stored_item])
        self.assertEqual(shadow.exit_code, 0)
        self.assertEqual(shadow.output["systemMessage"], f"PACT deferred refusal (shadow): {stored_item}")

        # 2. Pre-marked over-cap refusal strips prior marker and re-marks accurately at 8,000.
        over_marked = ("q" * 9000) + "\n[text truncated; showing first 9000 characters]"
        re_marked = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": over_marked, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(re_marked.stderr, ("q" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER)
        self.assertEqual(re_marked.stderr.count("[text truncated;"), 1)

        # 3. Unmarked 10,000 ASCII emits accurate 8,000-char marker.
        unmarked = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": "x" * 10000, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(unmarked.stderr, ("x" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER)

        # 4. Adversarial 4,301+ digit, leading-zero, and fullwidth Unicode-digit markers never crash
        #    int_max_str_digits; forged >8,000-char markers are canonicalized; short quoted markers stay verbatim.
        huge_digits_short = "x\n[text truncated; showing first " + ("9" * 4301) + " characters]"
        huge_short_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": huge_digits_short, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(huge_short_res.stderr, huge_digits_short)

        huge_digits_long = ("x" * 4000) + "\n[text truncated; showing first " + ("9" * 4301) + " characters]"
        huge_long_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": huge_digits_long, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(huge_long_res.stderr, huge_digits_long[:MAX_REFUSAL_CHARS] + TRUNCATION_MARKER)

        leading_zero_forged = ("a" * MAX_REFUSAL_CHARS) + "\n[text truncated; showing first " + ("0" * 4295) + "8000 characters]"
        lz_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": leading_zero_forged, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(lz_res.stderr, ("a" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER)

        fullwidth_forged = ("b" * MAX_REFUSAL_CHARS) + "\n[text truncated; showing first " + ("０" * 4295) + "８０００ characters]"
        fw_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": fullwidth_forged, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(fw_res.stderr, ("b" * MAX_REFUSAL_CHARS) + TRUNCATION_MARKER)

        short_quoted = "Hook quoted error:\n[text truncated; showing first 500 characters]"
        quoted_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": short_quoted, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(quoted_res.stderr, short_quoted)

        # 5. Skill-route expansion (PACT: -> pact-harness:, +8 chars) keeps genuine dynamic truncation
        #    marker counts accurate while leaving mismatched short quoted markers untouched verbatim.
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "s2"
            state.mkdir(mode=0o700)
            state.chmod(0o700)
            with IdentityStore(state) as store:
                store.defer(self.pre, ['Skill("PACT:bootstrap") ' + ("😀" * 7976)])
                stored_route = store.deferred(self.pre)
        self.assertEqual(len(stored_route), 1)
        route_item = stored_route[0]
        self.assertTrue(route_item.endswith("\n[text truncated; showing first 5478 characters]"))
        route_res = render_success(self.pre, evaluation_response(), mode="enforce", deferred=[route_item])
        self.assertEqual(route_res.exit_code, 2)
        prefix = "PACT deferred refusal: "
        self.assertTrue(route_res.stderr.startswith(prefix))
        rendered_body = route_res.stderr[len(prefix) :]
        head_part, sep_part, tail_part = rendered_body.partition("\n[text truncated; showing first ")
        self.assertEqual(sep_part, "\n[text truncated; showing first ")
        self.assertEqual(len(head_part), 5486)
        self.assertEqual(tail_part, "5486 characters]")
        self.assertIn("pact-harness:bootstrap", head_part)
        self.assertNotIn("PACT:bootstrap", head_part)

        # Genuine 8,000-char pre-truncated refusal with PACT:bootstrap trims cleanly to 8,000 + marker.
        pre_8000 = 'Skill("PACT:bootstrap") ' + ("a" * (MAX_REFUSAL_CHARS - 24)) + TRUNCATION_MARKER
        pre_8000_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": pre_8000, "rule": "test_gate"}]),
            mode="enforce",
        )
        head_8000, sep_8000, tail_8000 = pre_8000_res.stderr.partition("\n[text truncated; showing first ")
        self.assertEqual(sep_8000, "\n[text truncated; showing first ")
        self.assertEqual(len(head_8000), MAX_REFUSAL_CHARS)
        self.assertEqual(tail_8000, f"{MAX_REFUSAL_CHARS} characters]")
        self.assertIn("pact-harness:bootstrap", head_8000)
        self.assertNotIn("PACT:bootstrap", head_8000)

        # Short verbatim hook-quoted marker with PACT:bootstrap expands route but preserves quoted count.
        quoted_route = 'Run Skill("PACT:bootstrap") after:\n[text truncated; showing first 500 characters]'
        quoted_route_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": quoted_route, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(
            quoted_route_res.stderr,
            'Run Skill("pact-harness:bootstrap") after:\n[text truncated; showing first 500 characters]',
        )

        # 6. R7-N2: End-to-end decode_hook_output -> render_success refreshes genuine upstream marker
        #    count after Kimi strips \u200e/\u200f preserved by runtime/decode.py, and drops unterminated
        #    escape sequences before a trailing marker cleanly.
        python_src = str(PLUGIN_ROOT.parents[1] / "python" / "src")
        inserted = python_src not in sys.path
        if inserted:
            sys.path.insert(0, python_src)
        try:
            from pact_harness.runtime.decode import decode_hook_output

            hook_stdout = json.dumps(
                {
                    "hookSpecificOutput": {
                        "permissionDecision": "deny",
                        "permissionDecisionReason": ("\u200e" * 60) + ("x" * MAX_REFUSAL_CHARS),
                    }
                }
            ).encode("utf-8")
            decoded = decode_hook_output(
                hook="test_gate",
                exit_code=0,
                stdout=hook_stdout,
                stderr=b"",
            )
            deny_directives = [d.to_dict() for d in decoded.directives if d.kind == "deny"]
            self.assertEqual(len(deny_directives), 1)
            upstream_reason = deny_directives[0]["reason"]
            self.assertTrue(upstream_reason.endswith(TRUNCATION_MARKER))
            self.assertIn("\u200e", upstream_reason)

            lrm_res = render_success(self.pre, evaluation_response(deny_directives), mode="enforce")
            self.assertEqual(lrm_res.exit_code, 2)
            self.assertEqual(lrm_res.stderr, ("x" * 7940) + "\n[text truncated; showing first 7940 characters]")
            self.assertNotIn("\u200e", lrm_res.stderr)

            # R8-S2: Same upstream decode_hook_output deny AND SubagentStop block (4,000-char bound)
            # routed through IdentityStore.defer() -> render_success() refresh cleanly to 7,940 and 3,995.
            block_stdout = json.dumps(
                {"decision": "block", "reason": ("\u200e" * 5) + ("x" * 4000)}
            ).encode("utf-8")
            decoded_block = decode_hook_output(
                hook="subagent_gate",
                exit_code=0,
                stdout=block_stdout,
                stderr=b"",
            )
            block_reasons = [d.reason for d in decoded_block.directives if d.kind == "block" and d.reason]
            self.assertEqual(len(block_reasons), 1)
            self.assertTrue(block_reasons[0].endswith("\n[text truncated; showing first 4000 characters]"))

            with tempfile.TemporaryDirectory() as tmp:
                def_state = Path(tmp) / "defer-lrm"
                def_state.mkdir(mode=0o700)
                def_state.chmod(0o700)
                with IdentityStore(def_state) as store:
                    store.defer(self.pre, [upstream_reason])
                    stored_deny = store.deferred(self.pre)
                self.assertEqual(
                    stored_deny,
                    [("x" * 7940) + "\n[text truncated; showing first 7940 characters]"],
                )
                def_deny_res = render_success(self.pre, evaluation_response(), mode="enforce", deferred=stored_deny)
                self.assertEqual(
                    def_deny_res.stderr,
                    "PACT deferred refusal: " + ("x" * 7940) + "\n[text truncated; showing first 7940 characters]",
                )

                blk_state = Path(tmp) / "defer-block-lrm"
                blk_state.mkdir(mode=0o700)
                blk_state.chmod(0o700)
                with IdentityStore(blk_state) as store:
                    store.defer(self.pre, block_reasons)
                    stored_block = store.deferred(self.pre)
                self.assertEqual(
                    stored_block,
                    [("x" * 3995) + "\n[text truncated; showing first 3995 characters]"],
                )
                def_blk_res = render_success(self.pre, evaluation_response(), mode="enforce", deferred=stored_block)
                self.assertEqual(
                    def_blk_res.stderr,
                    "PACT deferred refusal: " + ("x" * 3995) + "\n[text truncated; showing first 3995 characters]",
                )

                # R9-N1: Refusal containing \u200e whose 8,000-char cut ends with literal
                # UNTERMINATED_CONTROL_MARKER refreshes cleanly to 7,990 with NO double marker
                # across both direct render_success and IdentityStore.defer() -> render_success().
                lit_fill = MAX_REFUSAL_CHARS - 10 - len(UNTERMINATED_CONTROL_MARKER)
                lit_stdout = json.dumps(
                    {
                        "hookSpecificOutput": {
                            "permissionDecision": "deny",
                            "permissionDecisionReason": (
                                ("\u200e" * 10) + ("x" * lit_fill) + UNTERMINATED_CONTROL_MARKER + "OVERFLOW"
                            ),
                        }
                    }
                ).encode("utf-8")
                decoded_lit = decode_hook_output(
                    hook="test_gate",
                    exit_code=0,
                    stdout=lit_stdout,
                    stderr=b"",
                )
                lit_directives = [d.to_dict() for d in decoded_lit.directives if d.kind == "deny"]
                self.assertEqual(len(lit_directives), 1)
                expected_lit = (
                    ("x" * lit_fill)
                    + UNTERMINATED_CONTROL_MARKER
                    + "\n[text truncated; showing first 7990 characters]"
                )
                lit_direct_res = render_success(self.pre, evaluation_response(lit_directives), mode="enforce")
                self.assertEqual(lit_direct_res.stderr, expected_lit)
                self.assertEqual(lit_direct_res.stderr.count("[text truncated;"), 1)

                lit_state = Path(tmp) / "defer-lit-marker"
                lit_state.mkdir(mode=0o700)
                lit_state.chmod(0o700)
                with IdentityStore(lit_state) as store:
                    store.defer(self.pre, [lit_directives[0]["reason"]])
                    stored_lit = store.deferred(self.pre)
                self.assertEqual(stored_lit, [expected_lit])
                lit_def_res = render_success(self.pre, evaluation_response(), mode="enforce", deferred=stored_lit)
                self.assertEqual(lit_def_res.stderr, "PACT deferred refusal: " + expected_lit)
                self.assertEqual(lit_def_res.stderr.count("[text truncated;"), 1)
        finally:
            if inserted:
                sys.path.remove(python_src)

        # R8-S2: Over-cap refusal ending with a mismatched literal hook-quoted marker trims at 8,000 (not 7,970).
        quoted_over_cap = ("a" * 7970) + "\n[text truncated; showing first 500 characters]"
        quoted_over_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": quoted_over_cap, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(quoted_over_res.stderr, quoted_over_cap[:MAX_REFUSAL_CHARS] + TRUNCATION_MARKER)

        # 10 LRM chars stripped from 8,000-char pre-truncated refusal (8,038 > 8,000 total) stays exact at 7,990.
        lrm_10 = ("\u200e" * 10) + ("x" * 7990) + TRUNCATION_MARKER
        lrm_10_res = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": lrm_10, "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(lrm_10_res.stderr, ("x" * 7990) + "\n[text truncated; showing first 7990 characters]")

        # R15-N1 + R16-N1: Multi-item deferred refusals scope per-item truncation markers to the
        # truncated item, preserve inline truncation attribution on combined overflow, avoid
        # half-chopped markers or dangling separators, and avoid cross-item quoted-marker collisions.
        from pact_kimi.identity import MAX_DEFERRED_JSON_BYTES, _fit_deferred_item

        emoji_deferred = _fit_deferred_item('Skill("PACT:bootstrap") ' + ("\U0001f600" * 7976), MAX_DEFERRED_JSON_BYTES)
        multi_expand = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=["first refusal", emoji_deferred],
        )
        self.assertEqual(multi_expand.exit_code, 2)
        self.assertIn('Skill("pact-harness:bootstrap")', multi_expand.stderr)
        self.assertNotIn('Skill("PACT:bootstrap")', multi_expand.stderr)
        self.assertTrue(
            multi_expand.stderr.endswith(" [deferred item truncated; showing first 5486 characters]"),
            multi_expand.stderr[-80:],
        )
        self.assertNotIn("[text truncated;", multi_expand.stderr)

        # R16-N1 Sub-case A: second item truncated while combined length stays <= 8,000.
        subcase_a_item = ("b" * 4000) + "\n[text truncated; showing first 4000 characters]"
        multi_subcase_a = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=["first refusal", subcase_a_item],
        )
        self.assertEqual(
            multi_subcase_a.stderr,
            "PACT deferred refusal: first refusal; "
            + ("b" * 4000)
            + " [deferred item truncated; showing first 4000 characters]",
        )
        self.assertNotIn("[text truncated;", multi_subcase_a.stderr)

        # R16-N1 Sub-case B: first item truncated + second item untruncated overflowing 8,000.
        subcase_b_item = ("x" * 3980) + "\n[text truncated; showing first 3980 characters]"
        multi_subcase_b = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=[subcase_b_item, "y" * 3980],
        )
        self.assertEqual(
            multi_subcase_b.stderr,
            "PACT deferred refusal: "
            + ("x" * 3980)
            + " [deferred item truncated; showing first 3980 characters]; "
            + ("y" * 3961)
            + "\n[text truncated; showing first 8000 characters]",
        )
        self.assertEqual(multi_subcase_b.stderr.count("[text truncated;"), 1)

        # End straddle: second item fits body but not body + inline marker.
        straddle_item = ("x" * 7980) + "\n[text truncated; showing first 7980 characters]"
        multi_straddle = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=["first", straddle_item],
        )
        self.assertEqual(
            multi_straddle.stderr,
            "PACT deferred refusal: first; "
            + ("x" * 7980)
            + "\n[text truncated; showing first 7987 characters]",
        )
        self.assertEqual(multi_straddle.stderr.count("[text truncated;"), 1)
        self.assertNotIn("[deferred item truncated;", multi_straddle.stderr)

        # Middle straddle: first item fits body but not body + inline marker.
        multi_mid_straddle = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=[straddle_item, "second"],
        )
        self.assertEqual(
            multi_mid_straddle.stderr,
            "PACT deferred refusal: "
            + ("x" * 7980)
            + "\n[text truncated; showing first 7980 characters]",
        )
        self.assertEqual(multi_mid_straddle.stderr.count("[text truncated;"), 1)
        self.assertNotIn("[deferred item truncated;", multi_mid_straddle.stderr)

        # Exact rem <= 0 boundaries: no dangling "; " separator before the outer truncation marker.
        for boundary_len in (7998, 8000):
            multi_rem = render_success(
                self.pre,
                evaluation_response(),
                mode="enforce",
                deferred=["a" * boundary_len, "second"],
            )
            self.assertEqual(
                multi_rem.stderr,
                "PACT deferred refusal: "
                + ("a" * boundary_len)
                + f"\n[text truncated; showing first {boundary_len} characters]",
            )

        # Combined overflow: first item untruncated + second item truncated exceeding 8,000.
        over_item = ("b" * 5500) + "\n[text truncated; showing first 5500 characters]"
        multi_over = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=["a" * 3000, over_item],
        )
        self.assertEqual(
            multi_over.stderr,
            "PACT deferred refusal: "
            + (("a" * 3000) + "; " + ("b" * 5500))[:MAX_REFUSAL_CHARS]
            + "\n[text truncated; showing first 8000 characters]",
        )
        self.assertEqual(multi_over.stderr.count("[text truncated;"), 1)

        # Cross-item quoted literal marker non-collision: joined length before marker equals 500
        # without being re-matched as a truncation marker.
        literal_marker = "bb\n[text truncated; showing first 500 characters]"
        multi_quoted = render_success(
            self.pre,
            evaluation_response(),
            mode="enforce",
            deferred=["a" * 496, literal_marker],
        )
        self.assertEqual(
            multi_quoted.stderr,
            "PACT deferred refusal: " + ("a" * 496) + "; " + literal_marker,
        )

        # Shadow mode multi-item deferred refusal uses the same single-pass _join_deferred output.
        multi_shadow = render_success(
            self.pre,
            evaluation_response(),
            mode="shadow",
            deferred=["first refusal", subcase_a_item],
        )
        self.assertEqual(multi_shadow.exit_code, 0)
        self.assertEqual(
            multi_shadow.output["systemMessage"],
            "PACT deferred refusal (shadow): first refusal; "
            + ("b" * 4000)
            + " [deferred item truncated; showing first 4000 characters]",
        )

        # R17-S1/R17-N1 + R20-S2: Empty-body truncated deferred items routed through the real
        # IdentityStore.defer() -> IdentityStore.deferred() -> render_success() seam never emit
        # dangling "; " or double spaces.
        empty_trunc = "\u200e\u200e\n[text truncated; showing first 2 characters]"
        with tempfile.TemporaryDirectory() as seam_tmp:
            seam_root = Path(seam_tmp)
            seam_root.chmod(0o700)
            for idx, (raw_items, expected_stderr) in enumerate(
                (
                    (
                        ["a" * 7950, empty_trunc],
                        "PACT deferred refusal: "
                        + ("a" * 7950)
                        + "\n[text truncated; showing first 7950 characters]",
                    ),
                    (
                        [empty_trunc, "b"],
                        "PACT deferred refusal: [deferred item truncated; showing first 0 characters]; b",
                    ),
                    (
                        ["first", empty_trunc],
                        "PACT deferred refusal: first; [deferred item truncated; showing first 0 characters]",
                    ),
                    (
                        [empty_trunc],
                        "PACT deferred refusal: \n[text truncated; showing first 0 characters]",
                    ),
                )
            ):
                case_root = seam_root / f"case-{idx}"
                case_root.mkdir(mode=0o700)
                with IdentityStore(case_root) as store:
                    store.defer(self.pre, raw_items)
                with IdentityStore(case_root) as store:
                    reloaded = store.deferred(self.pre)
                rendered = render_success(
                    self.pre,
                    evaluation_response(),
                    mode="enforce",
                    deferred=reloaded,
                )
                self.assertEqual(rendered.exit_code, 2, (idx, reloaded))
                self.assertEqual(rendered.stderr, expected_stderr, (idx, reloaded))
                self.assertEqual(
                    rendered.output["hookSpecificOutput"]["permissionDecisionReason"],
                    expected_stderr,
                )

        # Unterminated CSI/OSC/DCS sequences immediately before a matching marker drop the remainder cleanly.
        for unterm_before_marker in (
            ("x" * 10) + "\x1b[31" + "\n[text truncated; showing first 15 characters]",
            ("x" * 10) + "\x1b]0;spoof" + "\n[text truncated; showing first 19 characters]",
            ("x" * 10) + "\x1bP1$r" + "\n[text truncated; showing first 15 characters]",
        ):
            unterm_res = render_success(
                self.pre,
                evaluation_response([{"kind": "deny", "reason": unterm_before_marker, "rule": "test_gate"}]),
                mode="enforce",
            )
            self.assertEqual(unterm_res.stderr, ("x" * 10) + UNTERMINATED_CONTROL_MARKER)
            self.assertNotIn("[text truncated;", unterm_res.stderr)

    def test_real_vendored_wait_filler_gate_tier3_reason_renders_untruncated(self) -> None:
        repo_root = PLUGIN_ROOT.parents[1]
        plugin_root = repo_root / "vendor" / "pact-plugin" / "pact-plugin"
        python_src = repo_root / "python" / "src"
        entrypoint = PLUGIN_ROOT / "hooks" / "pact_kimi_hook.py"
        self.assertTrue((plugin_root / "hooks" / "wait_filler_gate.py").is_file())
        self.assertTrue(entrypoint.is_file())

        with tempfile.TemporaryDirectory(
            prefix="pk-wfg-",
            dir=socket_safe_tmpdir_base("s/w.sock", prefix="pk-wfg-"),
        ) as tmp:
            root = Path(tmp)
            root.chmod(0o700)
            state = root / "s"
            state.mkdir(mode=0o700)
            state.chmod(0o700)
            work = root / "w"
            work.mkdir(mode=0o700)
            sock = state / "w.sock"
            stderr_log = root / "worker.stderr.log"
            session_id = "session_451ca365-499c-4cc3-924d-862209213d3a"

            env = {
                key: val
                for key, val in os.environ.items()
                if not key.startswith(("PACT_", "CLAUDE_", "DSH_", "ANTIGRAVITY_"))
            }
            env.update(
                {
                    "HOME": str(root),
                    "PACT_PYTHON": sys.executable,
                    "PACT_PLUGIN_ROOT": str(plugin_root),
                    "PACT_HOME": str(state),
                    "CLAUDE_CONFIG_DIR": str(state),
                    "PACT_KIMI_SOCKET": str(sock),
                    "PACT_KIMI_MODE": "enforce",
                    "PACT_KIMI_MAIN_AGENT": "pact-orchestrator",
                    "PACT_KIMI_TIMEOUT_S": "15",
                    "PACT_KIMI_START_TIMEOUT_S": "10",
                    "PYTHONPATH": str(python_src),
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            )

            with stderr_log.open("wb") as stderr_file:
                worker = subprocess.Popen(
                    [
                        sys.executable,
                        "-P",
                        "-S",
                        "-m",
                        "pact_harness",
                        "serve",
                        "--socket",
                        str(sock),
                        "--plugin-root",
                        str(plugin_root),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    env=env,
                )
            try:
                def read_worker_stderr() -> str:
                    return stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""

                deadline = time.monotonic() + 10.0
                while not sock.exists():
                    rc = worker.poll()
                    if rc is not None:
                        self.fail(
                            f"real pact_harness serve exited prematurely (rc={rc}): {read_worker_stderr()}"
                        )
                    if time.monotonic() >= deadline:
                        self.fail(f"timed out waiting for warm worker socket: {read_worker_stderr()}")
                    time.sleep(0.05)

                health = subprocess.run(
                    [sys.executable, "-P", "-S", str(entrypoint), "--health"],
                    capture_output=True,
                    env=env,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(health.returncode, 0, health.stderr.decode("utf-8", errors="replace"))
                health_payload = json.loads(health.stdout)
                self.assertEqual(health_payload["status"], "ok")
                self.assertEqual(health_payload["worker"]["pin"]["pactVersion"], "4.9.12")

                def run_hook(payload: dict, *, mode: str = "enforce") -> subprocess.CompletedProcess[bytes]:
                    call_env = dict(env)
                    call_env["PACT_KIMI_MODE"] = mode
                    return subprocess.run(
                        [sys.executable, "-P", "-S", str(entrypoint)],
                        input=json.dumps(payload).encode("utf-8"),
                        capture_output=True,
                        env=call_env,
                        timeout=20,
                        check=False,
                    )

                start = run_hook(
                    {
                        "hook_event_name": "SessionStart",
                        "session_id": session_id,
                        "cwd": str(work),
                        "profile": "pact-orchestrator",
                    }
                )
                self.assertEqual(start.returncode, 0, start.stderr.decode("utf-8", errors="replace"))

                ctx_path = state / "pact-sessions" / "w" / session_id / "pact-session-context.json"
                self.assertTrue(ctx_path.is_file(), ctx_path)
                team_name = json.loads(ctx_path.read_text(encoding="utf-8"))["team_name"]
                self.assertEqual(team_name, "session-e")

                team_dir = state / "teams" / team_name
                team_dir.mkdir(parents=True, exist_ok=True)
                (team_dir / "config.json").write_text(
                    json.dumps(
                        {
                            "name": team_name,
                            "leadSessionId": session_id,
                            "leadAgentId": "team-lead",
                            "members": [
                                {"name": "team-lead", "agentId": "team-lead", "agentType": "pact-orchestrator"},
                                {
                                    "name": "backend-coder",
                                    "agentId": "coder-1",
                                    "agentType": "pact-backend-coder",
                                    "isActive": True,
                                },
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                (state / "tasks" / team_name).mkdir(parents=True, exist_ok=True)

                tier3: subprocess.CompletedProcess[bytes] | None = None
                for call_index in range(1, 4):
                    result = run_hook(
                        {
                            "hook_event_name": "PreToolUse",
                            "session_id": session_id,
                            "cwd": str(work),
                            "tool_name": "Bash",
                            "tool_call_id": f"call_sleep_{call_index}",
                            "tool_input": {"command": "sleep 5"},
                        }
                    )
                    self.assertEqual(result.returncode, 2, result.stderr.decode("utf-8", errors="replace"))
                    tier3 = result

                assert tier3 is not None
                enforced_stderr = tier3.stderr.decode("utf-8").rstrip("\n")
                enforced_out = json.loads(tier3.stdout)
                specific = enforced_out["hookSpecificOutput"]
                self.assertEqual(specific["permissionDecision"], "deny")
                self.assertEqual(specific["permissionDecisionReason"], enforced_stderr)
                self.assertGreater(len(enforced_stderr), 4000)
                self.assertLess(len(enforced_stderr), MAX_REFUSAL_CHARS)
                self.assertNotIn("[text truncated;", enforced_stderr)

                shadow_res = run_hook(
                    {
                        "hook_event_name": "PreToolUse",
                        "session_id": session_id,
                        "cwd": str(work),
                        "tool_name": "Bash",
                        "tool_call_id": "call_sleep_4",
                        "tool_input": {"command": "sleep 5"},
                    },
                    mode="shadow",
                )
                self.assertEqual(shadow_res.returncode, 0, shadow_res.stderr.decode("utf-8", errors="replace"))
                shadow_msg = json.loads(shadow_res.stdout)["systemMessage"]
                self.assertTrue(shadow_msg.startswith("PACT would refuse (shadow): "))
                self.assertNotIn("[text truncated;", shadow_msg)

                for clause in (
                    "FILLER-LOCK:",
                    "PACT-WAIT-OUTLET:",
                    "schedule_wakeup",
                    "never delivery evidence",
                    "CronCreate",
                    "something only YOU can write",
                    "anything else (a user reply, a message)",
                ):
                    self.assertIn(clause, enforced_stderr)
                    self.assertIn(clause, shadow_msg)
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait(timeout=5)

    def test_full_input_and_output_rewrites(self) -> None:
        replacement = {"command": "printf safe", "timeout": 1000}
        pre_response = evaluation_response(host=[{"kind": "update_input", "input": replacement}])
        pre_result = render_success(self.pre, pre_response, mode="enforce")
        self.assertEqual(pre_result.output["hookSpecificOutput"]["updatedInput"], replacement)
        post_response = evaluation_response(host=[{"kind": "update_tool_output", "output": "replacement output"}])
        post_result = render_success(self.post, post_response, mode="enforce")
        self.assertEqual(post_result.output["hookSpecificOutput"]["updatedToolOutput"], "replacement output")
        shadow = render_success(self.pre, pre_response, mode="shadow")
        self.assertNotIn("hookSpecificOutput", shadow.output or {})
        self.assertIn("updatedInput", shadow.output["systemMessage"])

    def test_stop_block_and_continuation(self) -> None:
        stop = fixture_payloads("acp-lifecycle.jsonl")[5]
        response = evaluation_response([{"kind": "block", "reason": "finish handoff"}])
        blocked = render_success(stop, response, mode="enforce")
        self.assertEqual(blocked.exit_code, 2)
        repeated = dict(stop, stop_hook_active=True)
        downgraded = render_success(repeated, response, mode="enforce")
        self.assertEqual(downgraded.exit_code, 0)
        self.assertIn("suppressed", downgraded.output["systemMessage"])

    def test_subagent_stop_defers_and_next_tool_blocks(self) -> None:
        subagent_stop = fixture_payloads("parallel-subagents.jsonl")[17]
        response = evaluation_response([{"kind": "block", "reason": "bad handoff"}])
        self.assertEqual(observation_blocks(response), ["bad handoff"])
        observed = render_success(subagent_stop, response, mode="enforce")
        self.assertEqual(observed.exit_code, 0)
        self.assertIn("deferred", observed.output["systemMessage"])
        shadow = render_success(subagent_stop, response, mode="shadow")
        self.assertIn("shadow", shadow.output["systemMessage"])
        deferred = render_success(self.pre, evaluation_response(), mode="enforce", deferred=["bad handoff"])
        self.assertEqual(deferred.exit_code, 2)
        self.assertIn("bad handoff", deferred.stderr)

    def test_failures_deny_only_on_blockable_events(self) -> None:
        enforced = failure_result(self.pre, mode="enforce", reason="worker unavailable")
        self.assertEqual(enforced.exit_code, 2)
        malformed = failure_result(None, mode="enforce", reason="bad JSON")
        self.assertEqual(malformed.exit_code, 2)
        observed = failure_result(self.post, mode="enforce", reason="worker unavailable")
        self.assertEqual(observed.exit_code, 0)
        shadow = failure_result(self.pre, mode="shadow", reason="worker unavailable")
        self.assertEqual(shadow.exit_code, 0)
        self.assertIn("shadow", shadow.output["systemMessage"])

    def test_identity_refusal_and_deferred_failure(self) -> None:
        result = render_success(self.pre, evaluation_response(), mode="enforce", local_issue="ambiguous role")
        self.assertEqual(result.exit_code, 2)
        self.assertIn("ambiguous role", result.stderr)

    def test_observation_only_ask_does_not_exit_two(self) -> None:
        response = evaluation_response([{"kind": "ask", "reason": "approval"}])
        result = render_success(self.post, response, mode="enforce")
        self.assertEqual(result.exit_code, 0)
        self.assertIn("observation-only", result.output["systemMessage"])

    def test_every_minimal_valid_core_directive_is_accepted(self) -> None:
        directives = [
            {"kind": "deny", "reason": "r"},
            {"kind": "ask"},
            {"kind": "cancel"},
            {"kind": "allow"},
            {"kind": "inject", "text": "t", "target": "step", "source": "pact"},
            {"kind": "notify", "text": "n", "level": "info"},
            {"kind": "block", "reason": "b"},
            {"kind": "compact_instructions", "text": "c"},
            {"kind": "silent"},
            {"kind": "hook_error", "hook": "h", "stage": "launch", "message": "m"},
        ]
        for directive in directives:
            with self.subTest(directive=directive):
                response = validate_evaluation_response(evaluation_response([directive]))
                self.assertEqual(response["envelope"]["directives"], [directive])

    def test_literal_vendored_skill_routes_resolve_after_rendering(self) -> None:
        legacy = 'Invoke Skill("PACT:bootstrap") immediately.'
        injected = render_success(
            fixture_payloads("basic.jsonl")[0],
            evaluation_response([{"kind": "inject", "text": legacy, "target": "step", "source": "pact"}]),
            mode="enforce",
        )
        denied = render_success(
            self.pre,
            evaluation_response([{"kind": "deny", "reason": legacy, "rule": "test_gate"}]),
            mode="enforce",
        )
        surfaces = [
            injected.output["hookSpecificOutput"]["additionalContext"],
            denied.output["hookSpecificOutput"]["permissionDecisionReason"],
        ]
        manifest = json.loads((PLUGIN_ROOT / "kimi.plugin.json").read_text(encoding="utf-8"))
        for text in surfaces:
            skills = re.findall(r'Skill\("([^"]+)"\)', text)
            self.assertEqual(len(skills), 1)
            namespace, separator, command = skills[0].partition(":")
            self.assertTrue(separator)
            self.assertEqual(namespace, manifest["name"])
            self.assertEqual(command, "bootstrap")

    def test_malformed_worker_envelopes_are_rejected(self) -> None:
        bad_values = [
            [],
            {"type": "evaluate", "status": "ok"},
            evaluation_response([{"kind": "unknown"}]),
            evaluation_response([{"kind": "deny"}]),
            evaluation_response(host=[{"kind": "update_input", "input": []}]),
            evaluation_response(host=[{"kind": "update_tool_output", "output": [{"type": "image", "text": "not-text"}]}]),
        ]
        for value in bad_values:
            with self.subTest(value=value), self.assertRaises((TransportError, ValueError)):
                validate_evaluation_response(value)
        wrong_adapter = evaluation_response()
        wrong_adapter["envelope"]["meta"]["adapter"] = "dsh"
        with self.assertRaises(TransportError):
            validate_evaluation_response(wrong_adapter)

    def test_r20_control_only_refusals_fail_closed_end_to_end_and_empty_inject_is_omitted(self) -> None:
        python_src = str(PLUGIN_ROOT.parents[1] / "python" / "src")
        inserted = python_src not in sys.path
        if inserted:
            sys.path.insert(0, python_src)
        try:
            from pact_harness.runtime.decode import decode_hook_output

            # 1. R20-B1: decode_hook_output -> IdentityStore.defer() -> IdentityStore.deferred() ->
            #    render_success() for SubagentStop block (4,000 LRM prefix) and PostToolUse deny
            #    (8,000 LRM prefix) persists format_truncation_marker(0) and fails closed on PreToolUse.
            zero_marker = format_truncation_marker(0)
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                tmp_root.chmod(0o700)

                sub_decoded = decode_hook_output(
                    hook="handoff_ordering_gate",
                    exit_code=0,
                    stdout=json.dumps(
                        {"decision": "block", "reason": ("\u200e" * 4000) + "CRITICAL: missing HANDOFF"}
                    ).encode("utf-8"),
                    stderr=b"",
                )
                sub_resp = evaluation_response([d.to_dict() for d in sub_decoded.directives])
                sub_blocks = observation_blocks(sub_resp)
                self.assertEqual(len(sub_blocks), 1)
                self.assertTrue(sub_blocks[0].endswith("\n[text truncated; showing first 4000 characters]"))

                sub_root = tmp_root / "subagent-lrm"
                sub_root.mkdir(mode=0o700)
                with IdentityStore(sub_root) as store:
                    store.defer(self.pre, sub_blocks)
                with IdentityStore(sub_root) as store:
                    sub_reloaded = store.deferred(self.pre)
                self.assertEqual(sub_reloaded, [zero_marker])
                sub_rendered = render_success(self.pre, evaluation_response(), mode="enforce", deferred=sub_reloaded)
                self.assertEqual(sub_rendered.exit_code, 2)
                self.assertEqual(sub_rendered.stderr, f"PACT deferred refusal: {zero_marker}")
                self.assertEqual(
                    sub_rendered.output["hookSpecificOutput"]["permissionDecisionReason"],
                    f"PACT deferred refusal: {zero_marker}",
                )

                post_decoded = decode_hook_output(
                    hook="post_gate",
                    exit_code=0,
                    stdout=json.dumps(
                        {
                            "hookSpecificOutput": {
                                "permissionDecision": "deny",
                                "permissionDecisionReason": ("\u200e" * 8000) + "CRITICAL",
                            }
                        }
                    ).encode("utf-8"),
                    stderr=b"",
                )
                post_resp = evaluation_response([d.to_dict() for d in post_decoded.directives])
                post_refs = observation_refusals(post_resp)
                self.assertEqual(len(post_refs), 1)
                self.assertTrue(post_refs[0].endswith(TRUNCATION_MARKER))

                post_root = tmp_root / "posttool-lrm"
                post_root.mkdir(mode=0o700)
                with IdentityStore(post_root) as store:
                    store.defer(self.pre, post_refs)
                with IdentityStore(post_root) as store:
                    post_reloaded = store.deferred(self.pre)
                self.assertEqual(post_reloaded, [zero_marker])
                post_rendered = render_success(self.pre, evaluation_response(), mode="enforce", deferred=post_reloaded)
                self.assertEqual(post_rendered.exit_code, 2)
                self.assertEqual(post_rendered.stderr, f"PACT deferred refusal: {zero_marker}")
                self.assertEqual(
                    post_rendered.output["hookSpecificOutput"]["permissionDecisionReason"],
                    f"PACT deferred refusal: {zero_marker}",
                )

                # 2. Bare \u200e\u200f and terminated ANSI \x1b[31m\x1b[0m deferred refusals persist
                #    DEFAULT_REFUSAL_REASON and fail closed on next PreToolUse.
                for idx, ctrl_reason in enumerate(("\u200e\u200f", "\x1b[31m\x1b[0m")):
                    ctrl_root = tmp_root / f"ctrl-{idx}"
                    ctrl_root.mkdir(mode=0o700)
                    with IdentityStore(ctrl_root) as store:
                        store.defer(self.pre, [ctrl_reason])
                    with IdentityStore(ctrl_root) as store:
                        ctrl_reloaded = store.deferred(self.pre)
                    self.assertEqual(ctrl_reloaded, [DEFAULT_REFUSAL_REASON])
                    ctrl_res = render_success(self.pre, evaluation_response(), mode="enforce", deferred=ctrl_reloaded)
                    self.assertEqual(ctrl_res.exit_code, 2)
                    self.assertEqual(ctrl_res.stderr, f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}")
                    self.assertEqual(
                        ctrl_res.output["hookSpecificOutput"]["permissionDecisionReason"],
                        f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}",
                    )

                # 3. Genuinely empty/whitespace deferred inputs are still ignored.
                blank_root = tmp_root / "blank"
                blank_root.mkdir(mode=0o700)
                with IdentityStore(blank_root) as store:
                    store.defer(self.pre, ["", "  \t\n "])
                    self.assertEqual(store.deferred(self.pre), [])

                # 4. Pre-upgrade state file carrying raw ["\u200e\u200f"] renders non-empty fallback
                #    in both enforce and shadow modes.
                legacy_root = tmp_root / "legacy-ctrl"
                legacy_root.mkdir(mode=0o700)
                with IdentityStore(legacy_root) as store:
                    store.resolve(fixture_payloads("basic.jsonl")[0])
                legacy_file = next((legacy_root / "pact-harness" / "kimi-code" / "sessions").glob("*.json"))
                raw_state = json.loads(legacy_file.read_text(encoding="utf-8"))
                raw_state["deferred"] = ["\u200e\u200f"]
                legacy_file.write_text(json.dumps(raw_state), encoding="utf-8")
                legacy_file.chmod(0o600)
                with IdentityStore(legacy_root) as store:
                    legacy_deferred = store.deferred(self.pre)
                self.assertEqual(legacy_deferred, ["\u200e\u200f"])
                legacy_enforced = render_success(
                    self.pre, evaluation_response(), mode="enforce", deferred=legacy_deferred
                )
                self.assertEqual(legacy_enforced.exit_code, 2)
                self.assertEqual(legacy_enforced.stderr, f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}")
                self.assertEqual(
                    legacy_enforced.output["hookSpecificOutput"]["permissionDecisionReason"],
                    f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}",
                )
                legacy_shadow = render_success(
                    self.pre, evaluation_response(), mode="shadow", deferred=legacy_deferred
                )
                self.assertEqual(legacy_shadow.exit_code, 0)
                self.assertEqual(
                    legacy_shadow.output["systemMessage"],
                    f"PACT deferred refusal (shadow): {DEFAULT_REFUSAL_REASON}",
                )
        finally:
            if inserted and python_src in sys.path:
                sys.path.remove(python_src)

        # 5. R20-S1: Direct PreToolUse and Stop refusals, shadow notices, SubagentStop/PostToolUse
        #    notices, notify filtering, and failure_result fallbacks after control stripping.
        stop_payload = {"hook_event_name": "Stop", "stop_hook_active": False}
        for payload in (self.pre, stop_payload):
            for ctrl_reason in ("\u200e\u200f", "\u200e \u200f"):
                resp = evaluation_response([{"kind": "deny", "reason": ctrl_reason, "rule": "test_gate"}])
                enforced = render_success(payload, resp, mode="enforce")
                self.assertEqual(enforced.exit_code, 2)
                self.assertEqual(enforced.stderr, DEFAULT_REFUSAL_REASON)
                self.assertEqual(
                    enforced.output["hookSpecificOutput"]["permissionDecisionReason"],
                    DEFAULT_REFUSAL_REASON,
                )
                shadow = render_success(payload, resp, mode="shadow")
                self.assertEqual(shadow.exit_code, 0)
                self.assertEqual(
                    shadow.output["systemMessage"],
                    f"PACT would refuse (shadow): {DEFAULT_REFUSAL_REASON}",
                )

        substop = {"hook_event_name": "SubagentStop"}
        substop_resp = evaluation_response([{"kind": "block", "reason": "\u200e\u200f"}])
        self.assertEqual(
            render_success(substop, substop_resp, mode="enforce").output["systemMessage"],
            f"PACT SubagentStop refusal deferred: {DEFAULT_REFUSAL_REASON}",
        )
        self.assertEqual(
            render_success(substop, substop_resp, mode="shadow").output["systemMessage"],
            f"PACT SubagentStop refusal would defer (shadow): {DEFAULT_REFUSAL_REASON}",
        )
        post_obs = render_success(
            self.post,
            evaluation_response([{"kind": "deny", "reason": "\u200e\u200f", "rule": "post_gate"}]),
            mode="enforce",
        )
        self.assertEqual(
            post_obs.output["systemMessage"],
            f"PACT refusal is observation-only for PostToolUse: {DEFAULT_REFUSAL_REASON}",
        )
        empty_notify = render_success(
            self.pre,
            evaluation_response([{"kind": "notify", "text": "\u200e \u200f", "level": "info"}]),
            mode="enforce",
        )
        self.assertEqual(empty_notify.exit_code, 0)
        self.assertIsNone(empty_notify.output)

        fail_enforced = failure_result(self.pre, mode="enforce", reason="\u200e\u200f")
        self.assertEqual(fail_enforced.exit_code, 2)
        self.assertEqual(fail_enforced.stderr, f"PACT host failure: {DEFAULT_HOST_FAILURE_REASON}")
        self.assertEqual(
            fail_enforced.output["hookSpecificOutput"]["permissionDecisionReason"],
            f"PACT host failure: {DEFAULT_HOST_FAILURE_REASON}",
        )
        fail_shadow = failure_result(self.pre, mode="shadow", reason="\u200e\u200f")
        self.assertEqual(fail_shadow.exit_code, 0)
        self.assertEqual(
            fail_shadow.output["systemMessage"],
            f"PACT host failure (shadow): {DEFAULT_HOST_FAILURE_REASON}",
        )

        # 6. R20-N1: Empty sanitized inject context is omitted on SessionStart/UserPromptSubmit,
        #    mixed items drop empty entries without leading "\n\n", and PreToolUse emits no notice.
        start_payload = fixture_payloads("basic.jsonl")[0]
        prompt_payload = fixture_payloads("basic.jsonl")[1]
        for ctx_payload in (start_payload, prompt_payload):
            empty_inject = render_success(
                ctx_payload,
                evaluation_response([{"kind": "inject", "text": "\u200e\u200f", "target": "step", "source": "pact"}]),
                mode="enforce",
            )
            self.assertEqual(empty_inject.exit_code, 0)
            self.assertIsNone(empty_inject.output)

            mixed_inject = render_success(
                ctx_payload,
                evaluation_response(
                    [
                        {"kind": "inject", "text": "\u200e\u200f", "target": "step", "source": "pact"},
                        {"kind": "inject", "text": "keep", "target": "step", "source": "pact"},
                    ]
                ),
                mode="enforce",
            )
            self.assertEqual(mixed_inject.exit_code, 0)
            self.assertEqual(mixed_inject.output["hookSpecificOutput"]["additionalContext"], "keep")

        pre_empty_inject = render_success(
            self.pre,
            evaluation_response([{"kind": "inject", "text": "\u200e\u200f", "target": "step", "source": "pact"}]),
            mode="enforce",
        )
        self.assertEqual(pre_empty_inject.exit_code, 0)
        self.assertIsNone(pre_empty_inject.output)

    def test_r21_control_whitespace_deferred_bypass_and_fatal_hook_error_fallback(self) -> None:
        python_src = str(PLUGIN_ROOT.parents[1] / "python" / "src")
        inserted = python_src not in sys.path
        if inserted:
            sys.path.insert(0, python_src)
        try:
            from pact_harness.runtime.decode import decode_hook_output

            # 1. R21-SEC-01: Control+whitespace reasons (" \u200b ", "\x1b[31m\x1b[0m ", "\t\ufeff\n")
            #    survive decode_hook_output as whitespace-only strings; observation_blocks and
            #    observation_refusals normalize them to non-blank reasons so IdentityStore.defer()
            #    never drops them and the next PreToolUse fails closed.
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                tmp_root.chmod(0o700)
                for idx, raw_reason in enumerate((" \u200b ", "\x1b[31m\x1b[0m ", "\t\ufeff\n")):
                    sub_decoded = decode_hook_output(
                        hook="handoff_ordering_gate",
                        exit_code=0,
                        stdout=json.dumps({"decision": "block", "reason": raw_reason}).encode("utf-8"),
                        stderr=b"",
                    )
                    sub_resp = evaluation_response([d.to_dict() for d in sub_decoded.directives])
                    sub_blocks = observation_blocks(sub_resp)
                    self.assertEqual(sub_blocks, [DEFAULT_REFUSAL_REASON], repr(raw_reason))
                    sub_root = tmp_root / f"sub-{idx}"
                    sub_root.mkdir(mode=0o700)
                    with IdentityStore(sub_root) as store:
                        store.defer(self.pre, sub_blocks)
                    with IdentityStore(sub_root) as store:
                        sub_reloaded = store.deferred(self.pre)
                    self.assertEqual(len(sub_reloaded), 1)
                    self.assertEqual(sub_reloaded, [DEFAULT_REFUSAL_REASON])
                    sub_rendered = render_success(self.pre, evaluation_response(), mode="enforce", deferred=sub_reloaded)
                    self.assertEqual(sub_rendered.exit_code, 2)
                    self.assertEqual(sub_rendered.stderr, f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}")
                    self.assertEqual(
                        sub_rendered.output["hookSpecificOutput"]["permissionDecisionReason"],
                        f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}",
                    )

                    post_decoded = decode_hook_output(
                        hook="post_gate",
                        exit_code=0,
                        stdout=json.dumps(
                            {
                                "hookSpecificOutput": {
                                    "permissionDecision": "deny",
                                    "permissionDecisionReason": raw_reason,
                                }
                            }
                        ).encode("utf-8"),
                        stderr=b"",
                    )
                    post_resp = evaluation_response([d.to_dict() for d in post_decoded.directives])
                    post_refs = observation_refusals(post_resp)
                    self.assertEqual(post_refs, ["deny"], repr(raw_reason))
                    post_root = tmp_root / f"post-{idx}"
                    post_root.mkdir(mode=0o700)
                    with IdentityStore(post_root) as store:
                        store.defer(self.pre, post_refs)
                    with IdentityStore(post_root) as store:
                        post_reloaded = store.deferred(self.pre)
                    self.assertEqual(len(post_reloaded), 1)
                    self.assertEqual(post_reloaded, ["deny"])
                    post_rendered = render_success(self.pre, evaluation_response(), mode="enforce", deferred=post_reloaded)
                    self.assertEqual(post_rendered.exit_code, 2)
                    self.assertEqual(post_rendered.stderr, "PACT deferred refusal: deny")
                    self.assertEqual(
                        post_rendered.output["hookSpecificOutput"]["permissionDecisionReason"],
                        "PACT deferred refusal: deny",
                    )

                # Protocol-valid empty-reason SubagentStop block directive also fails closed.
                empty_block_resp = validate_evaluation_response(
                    evaluation_response([{"kind": "block", "reason": ""}])
                )
                empty_blocks = observation_blocks(empty_block_resp)
                self.assertEqual(empty_blocks, [DEFAULT_REFUSAL_REASON])
                empty_root = tmp_root / "empty-block"
                empty_root.mkdir(mode=0o700)
                with IdentityStore(empty_root) as store:
                    store.defer(self.pre, empty_blocks)
                with IdentityStore(empty_root) as store:
                    empty_reloaded = store.deferred(self.pre)
                self.assertEqual(empty_reloaded, [DEFAULT_REFUSAL_REASON])
                empty_rendered = render_success(self.pre, evaluation_response(), mode="enforce", deferred=empty_reloaded)
                self.assertEqual(empty_rendered.exit_code, 2)
                self.assertEqual(empty_rendered.stderr, f"PACT deferred refusal: {DEFAULT_REFUSAL_REASON}")
        finally:
            if inserted and python_src in sys.path:
                sys.path.remove(python_src)

        # 2. R21-SEC-02: Fatal hook_error falls back cleanly on empty/whitespace/control-only
        #    messages and keeps full 8,000-char messages without prefix-induced truncation.
        for bad_msg in ("\u200e\u200f", "   ", ""):
            hook_err_resp = evaluation_response(
                [{"kind": "hook_error", "hook": "h", "stage": "exit", "message": bad_msg, "fatal": True}]
            )
            enforced_err = render_success(self.pre, hook_err_resp, mode="enforce")
            self.assertEqual(enforced_err.exit_code, 2)
            self.assertEqual(
                enforced_err.stderr,
                f"PACT host failure: PACT worker hook failure: {DEFAULT_HOST_FAILURE_REASON}",
            )
            self.assertEqual(
                enforced_err.output["hookSpecificOutput"]["permissionDecisionReason"],
                f"PACT host failure: PACT worker hook failure: {DEFAULT_HOST_FAILURE_REASON}",
            )
            shadow_err = render_success(self.pre, hook_err_resp, mode="shadow")
            self.assertEqual(shadow_err.exit_code, 0)
            self.assertEqual(
                shadow_err.output["systemMessage"],
                f"PACT host failure (shadow): PACT worker hook failure: {DEFAULT_HOST_FAILURE_REASON}",
            )

        exact_8000 = "x" * MAX_REFUSAL_CHARS
        exact_err_resp = evaluation_response(
            [{"kind": "hook_error", "hook": "h", "stage": "exit", "message": exact_8000, "fatal": True}]
        )
        enforced_8000 = render_success(self.pre, exact_err_resp, mode="enforce")
        self.assertEqual(enforced_8000.exit_code, 2)
        self.assertEqual(enforced_8000.stderr, f"PACT host failure: PACT worker hook failure: {exact_8000}")
        self.assertNotIn("[text truncated;", enforced_8000.stderr)
        shadow_8000 = render_success(self.pre, exact_err_resp, mode="shadow")
        self.assertEqual(shadow_8000.exit_code, 0)
        self.assertEqual(
            shadow_8000.output["systemMessage"],
            f"PACT host failure (shadow): PACT worker hook failure: {exact_8000}",
        )

        # 3. R23-N2: Direct callers passing ANSI/bidi controls in hook_event_name never leak raw
        #    controls into observation-only refusal or approval notices.
        dirty_event = {"hook_event_name": "\x1b[31mCustomEvent\x1b[0m\u202e"}
        dirty_deny = render_success(
            dirty_event,
            evaluation_response([{"kind": "deny", "reason": "blocked", "rule": "test_gate"}]),
            mode="enforce",
        )
        self.assertEqual(dirty_deny.exit_code, 0)
        self.assertEqual(
            dirty_deny.output["systemMessage"],
            "PACT refusal is observation-only for CustomEvent: blocked",
        )
        self.assertNotIn("\x1b", dirty_deny.output["systemMessage"])
        self.assertNotIn("\u202e", dirty_deny.output["systemMessage"])

        dirty_ask = render_success(
            dirty_event,
            evaluation_response([{"kind": "ask", "reason": "confirm"}]),
            mode="enforce",
        )
        self.assertEqual(dirty_ask.exit_code, 0)
        self.assertEqual(
            dirty_ask.output["systemMessage"],
            "PACT approval request is observation-only for CustomEvent",
        )
        self.assertNotIn("\x1b", dirty_ask.output["systemMessage"])
        self.assertNotIn("\u202e", dirty_ask.output["systemMessage"])

        for fallback_event in ({"hook_event_name": "\u200e\u200f"}, {}, {"hook_event_name": None}):
            fallback_deny = render_success(
                fallback_event,
                evaluation_response([{"kind": "deny", "reason": "blocked", "rule": "test_gate"}]),
                mode="enforce",
            )
            self.assertEqual(
                fallback_deny.output["systemMessage"],
                "PACT refusal is observation-only for unknown: blocked",
            )
            self.assertNotIn("None", fallback_deny.output["systemMessage"])
            fallback_ask = render_success(
                fallback_event,
                evaluation_response([{"kind": "ask", "reason": "confirm"}]),
                mode="enforce",
            )
            self.assertEqual(
                fallback_ask.output["systemMessage"],
                "PACT approval request is observation-only for unknown",
            )
            self.assertNotIn("None", fallback_ask.output["systemMessage"])


if __name__ == "__main__":
    unittest.main()
