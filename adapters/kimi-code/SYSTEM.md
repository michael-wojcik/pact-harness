# PACT on Kimi Code

Use the `pact-harness` agents, commands, skills, protocols, and MCP tools for PACT work. The vendored command spelling `/PACT:<command>` maps to `/pact-harness:<command>`; invoke a command-shaped Skill explicitly as `Skill(skill="pact-harness:<name>")` when the host does not expand a slash command.

Start PACT sessions with the `pact-orchestrator` agent. Lead-aware hooks require `PACT_KIMI_MAIN_AGENT=pact-orchestrator` in the deliberately configured managed environment because Kimi's native `profile` remains `agent` even for that launch; otherwise the bridge reports an unknown role. The orchestrator coordinates and specialists execute. Run exactly one specialist at a time: wait for its `Agent` result before dispatching another. Do not use `AgentSwarm`, nested delegation, or overlapping background specialists for PACT workflows. Kimi shares one session id across parent and child hooks and supplies no early child agent id, so parallel role assignment is not supported.

The MCP task board is the PACT coordination surface. Native background tasks and Tower missions have different semantics. Do not treat a native task notification as a PACT task-board transition without the corresponding MCP state.

Kimi hook launch failures and timeouts fail open. Keep permission approval available for high-risk operations; enforce mode converts every bridge, parser, transport, and worker failure into an explicit denial only while the shim itself is running.
