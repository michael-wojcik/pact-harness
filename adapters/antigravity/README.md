# Antigravity (`agy`) Adapter

The **Antigravity** (CLI binary: **`agy`**) Tier T2 integration lives inside the `pact_harness` Python package rather than as a duplicated static plugin tree under `adapters/antigravity/`.

## Why no static plugin files live here

Unlike `adapters/dsh/` (a Node.js bridge) or `adapters/kimi-code/` (a static host plugin tree), the Antigravity adapter, hook bridge, pure-stdlib fail-closed hook shim, and dynamic zero-symlink plugin installer are packaged directly in `python/src/pact_harness/`. At install time, `pact install antigravity` compiles and materializes a self-contained native plugin from the pinned `vendor/pact-plugin` submodule into `~/.gemini/config/plugins/pact` (global) or `.agents/plugins/pact` (workspace).

## Source and documentation

- **Adapter & capability contract**: [`python/src/pact_harness/adapters/antigravity.py`](../../python/src/pact_harness/adapters/antigravity.py)
- **Hook bridge & warm-worker dispatch**: [`python/src/pact_harness/adapters/antigravity_bridge.py`](../../python/src/pact_harness/adapters/antigravity_bridge.py)
- **Dynamic zero-symlink plugin installer**: [`python/src/pact_harness/install/antigravity.py`](../../python/src/pact_harness/install/antigravity.py)
- **CLI subcommands & doctor audits (`install`, `uninstall`, `doctor`, hook handlers)**: [`python/src/pact_harness/cli_antigravity.py`](../../python/src/pact_harness/cli_antigravity.py)
- **Platform guide & Tier T2 limits**: [`docs/platforms/antigravity.md`](../../docs/platforms/antigravity.md)
- **Conformance claim matrix**: [`docs/conformance/antigravity-claim-matrix.json`](../../docs/conformance/antigravity-claim-matrix.json)

## Quickstart

```sh
pact install antigravity
agy --agent pact-orchestrator
pact doctor --adapter antigravity
```

`antigravity` is the canonical adapter ID. The CLI and registry also accept `agy` as a shorthand alias (for example `pact install agy`, `pact doctor --adapter agy`, or `PACT_ADAPTER=agy`).
