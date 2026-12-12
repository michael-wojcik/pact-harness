# Capture provenance

The six M3 JSONL files are unmodified hook records from the empirical survey of Kimi Code CLI 2.10.0 (binary SHA-256 `79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391`). Each record contains the native hook `payload`, selected sandbox environment values, and the recorder's nanosecond timestamp. `orchestrator-profile.jsonl` is the direct native payload from M4's later real orchestrator launch. Tests normalize only native payloads and retain them as raw evidence.

- `basic.jsonl`: `/tmp/kimi-m3-basic-record.XXXXXX7ev3b9p6/hooks.jsonl`
- `acp-lifecycle.jsonl`: `/tmp/kimi-m3-acp-record.XXXXXX8loy8tw0/hooks.jsonl`
- `compact.jsonl`: `/tmp/kimi-m3-acp-compact-record.XXXXXX2qsfszms/hooks.jsonl`
- `background-task.jsonl`: `/tmp/kimi-m3-acp-background-record.XXXXXX1fbdho1w/hooks.jsonl`
- `parallel-subagents.jsonl`: `/tmp/kimi-m3-parallel-subagents-record.XXXXXXa12gequ3/hooks.jsonl`
- `stop-failure.jsonl`: `/tmp/kimi-m3-stop-failure-record.XXXXXXd34jsrr6/hooks.jsonl`
- `orchestrator-profile.jsonl`: latest `SessionStart` record in `/tmp/pact-kimi-live-u2g12mgi/hooks.jsonl`, captured by M4 from a real `kimi --agent pact-orchestrator` run; it proves that `profile` remains `agent`.
- `agent-resume.jsonl`: `/tmp/pact-kimi-resume-k01t_lbp/hooks.jsonl`, a real serial spawn followed by `Agent(description="Second child", prompt="M4-RESUME-SECOND", resume="agent-0")`; both parent results confirm `agent-0`.

The scripted provider used `mock` as its model and credential marker. No live configuration or credentials are included.
