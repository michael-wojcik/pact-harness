# Round-8 cold diff-only peer review

Audience: team-lead. Reviewed frozen tracked HEAD `29424780291cb2d26542666238d84fc4c55ea199` against base `949ea177dec34659740149205219693d4fe07c9f` from an isolated `/tmp` archive; adapter suite 470 passed, 0 failed. No repository files were modified by the cold reviewer. Report archived verbatim by the lead from the cold lane closing message.

**Verdict: NOT READY — one blocking P1 defect and one nonblocking P2 compatibility defect.**

## P1 — Native `TaskCreate` results are not translated into the response shape pinned hooks consume, silently losing `task_created` journal events

**Where**
- `adapters/dsh/lib/tools.js:653–689`: `normalizeToolResult` reshapes AskUserQuestion, terminal-send/Bash and native bash/pwsh results; for canonical `TaskCreate` it returns only `{value: <native result>}`.
- `adapters/dsh/lib/events.js:219`: stores that result as `event.tool.result`.
- `python/src/pact_harness/adapters/dsh.py:119–123`: synthesizes hook `tool_response` directly from it, yielding `{"value":{"id":"task-77",...}}`.
- Pinned hook `vendor/pact-plugin/pact-plugin/hooks/task_lifecycle_gate.py:1178–1195`: `_created_task_id` only reads `tool_response["task"]["id"]` (or an input `taskId`). It receives neither.
- Consequently `task_created` emission at `task_lifecycle_gate.py:2176–2190`, variety/per-write emission at `2196–2232`, and per-write snapshot binding at `2250–2259` never identify the created task.

**Reproduction**
Using a `/tmp` witness that passes the installed rc.4 native `team_task_create` flat `TaskView` (`{id,subject,description,status,ownerName,revision,...}`) through the real adapter event builder and real Python `HarnessWorker` with the pinned hook: Native flat response produced only `{"type":"lifecycle_decision","tool_name":"TaskCreate","verdict":"allow",...}` in `session-journal.jsonl`; no `task_created` event. An otherwise identical control response wrapped as `{task:{id:"task-77",owner:"lead",metadata:{},...}}` emitted `task_created` for `task-77`. This fires on the ordinary native DSH task-creation path, not a malformed input. Journal consumers therefore lose task-created facts and lineage on DSH. Existing tests pass because they do not send the actual installed flat response through the real hook post path and assert the resulting `task_created` journal event.

**Suggested repair:** canonicalize native task results for pinned consumers (for example provide the expected `task` projection for `TaskCreate`, and audit `TaskUpdate` response fields that pinned hooks otherwise default true). Add a real-worker regression asserting the journal event.

## P2 — Native `send_message` uses `agent`, while pinned `acceptance_stall_gate` reads `to`; credited wakes cannot be recognized

**Where**
- Native installed rc.4 `dsh-tool-subagent-control` `send_message` accepts `{agent,message}`.
- `adapters/dsh/lib/tools.js` maps it to canonical `SendMessage` but has no `agent → to` projection; `events.js` and Python `legacy_stdin` pass `{agent,message}` unchanged.
- Pinned `vendor/pact-plugin/pact-plugin/hooks/acceptance_stall_gate.py` reads recipient `to` at lines `1297`, `1754`, `1790`, `1803`, `1817`, and `2430`.

**Impact:** the bridge wake ledger understands `agent`, but the pinned gate cannot identify credited wake recipients or a free HALT assertion. On the installed path, its free-wake accounting cannot match ordinary native sends. This is nonblocking today because tracked DSH configuration keeps `acceptance_stall_gate` in shadow/parity-blocked/ineligible mode; it becomes a live correctness problem if enforcement is enabled. The tracked tests do not exercise a native `{agent,message}` pre-execute frame against this gate.

No further blocking correctness, security, data-loss, or consent/approval defects were confirmed within the review scope.