---
name: telegram-setup
description: Set up Telegram notifications for PACT
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

# pact-telegram Setup

Configure an externally supplied bridge without exposing credentials to the agent, tool transcript, shell command text, process arguments, or command output.

**External prerequisite**: the shipped `pact-harness` managed plugin declares only the `pact` MCP server. Telegram requires a separately installed and configured external `pact-telegram` MCP server that exposes `telegram_notify`, `telegram_ask`, `telegram_check_replies`, and `telegram_status`. This command does not install or implement that server. If the server or any required tool is absent, report `UNSUPPORTED: Telegram MCP tools are not available in this Kimi Code installation` and stop; the protected files and curl checks do not make native Telegram notifications available.

**Security boundary**: the user creates every secret-bearing file locally. Agents never read, write, print, source, or validate the contents of those files. Agents use only their paths. Bot tokens must never be pasted into the conversation or into an agent-executed command.

## Step 1: Check existing configuration

Do not read the configuration contents. Check only its presence and permissions:

```bash
CONFIG_DIR="${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram"
if [ -f "$CONFIG_DIR/.env" ]; then
  echo "EXISTS"
else
  echo "MISSING"
fi
stat -f '%Lp' "$CONFIG_DIR/.env" "$CONFIG_DIR/getUpdates.conf" "$CONFIG_DIR/sendMessage.conf"
```

Expected mode for every file is `600`. If a file is missing or has a broader mode, ask the user to create it or run `chmod 600` locally before continuing. If **EXISTS**, ask whether to reconfigure, test, or cancel with `AskUserQuestion`.

## Step 2: Create the bot and protect its token

1. Ask the user to open Telegram and message **@BotFather**, then run `/newbot` and follow the prompts.
2. Tell the user to keep the resulting token to themselves. Do not ask them to paste it into chat.
3. Ask the user to create `${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram/.env` locally with these values, then run `chmod 600` on it:

   ```text
   TELEGRAM_BOT_TOKEN=<their token>
   TELEGRAM_CHAT_ID=<their chat id, known after Step 4>
   PACT_TELEGRAM_MODE=passive
   ```

4. Ask the user to create two more mode-600 files locally. These files carry the token in Telegram's required URL, so the agent must never read them:

   `getUpdates.conf`:
   ```text
   url = "https://api.telegram.org/bot<their token>/getUpdates"
   ```

   `sendMessage.conf`:
   ```text
   url = "https://api.telegram.org/bot<their token>/sendMessage"
   data = "chat_id=<their chat id>"
   data = "text=pact-telegram setup complete! You will receive session notifications here."
   data = "parse_mode=Markdown"
   ```

The user performs all token insertion and format validation locally. The agent only checks file presence and permissions.

## Step 3: Confirm the protected files

```bash
CONFIG_DIR="${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram"
test -r "$CONFIG_DIR/.env" && test -r "$CONFIG_DIR/getUpdates.conf" && test -r "$CONFIG_DIR/sendMessage.conf"
stat -f '%Lp' "$CONFIG_DIR/.env" "$CONFIG_DIR/getUpdates.conf" "$CONFIG_DIR/sendMessage.conf"
```

Stop unless every file exists with mode `600`. Do not run `cat`, `source`, `printenv`, or any validation that prints these files or their values.

## Step 4: Detect the chat ID

1. Ask the user to send `/start` or any message to the bot in Telegram, then wait for their confirmation.
2. Execute curl with the protected config path. No token appears in this command or in its process arguments:

   ```bash
   CONFIG_DIR="${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram"
   RESPONSE="${TMPDIR:-/tmp}/pact-telegram-getUpdates.json"
   curl -s --config "$CONFIG_DIR/getUpdates.conf" --output "$RESPONSE"
   python3 -c 'import json,sys; p=json.load(open(sys.argv[1])); print("API_OK" if p.get("ok") else "API_ERROR"); results=p.get("result",[]); print("CHAT_ID="+str(results[-1]["message"]["chat"]["id"]) if results else "NO_UPDATES")' "$RESPONSE"
   ```

3. If the output is `NO_UPDATES`, ask the user to send another message and retry once. If it is `API_ERROR`, report only that status and ask the user to check the token and network locally. Never print the raw response or config files.
4. The user records the printed chat ID in both protected config files locally and runs `chmod 600` on them again.

## Step 5: Verify the external MCP prerequisite

1. Run `/plugins mcp list` and inspect the active MCP servers and tool list.
2. If `pact-telegram` or any of `telegram_notify`, `telegram_ask`, `telegram_check_replies`, and `telegram_status` is absent, report the exact `UNSUPPORTED` outcome from the prerequisite above and stop. This is the expected outcome for the shipped managed plugin, which declares only `pact`.
3. Only when the user has separately supplied the external server and all four tools are visible, continue. If that declared server is present but disabled, run `/plugins mcp enable pact-harness pact-telegram`, then `/plugins reload` or start a fresh Kimi session and verify all four tools again. Do not register another host's server or edit `mcp.json` by hand.

## Step 6: Send a test notification

```bash
CONFIG_DIR="${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram"
RESPONSE="${TMPDIR:-/tmp}/pact-telegram-sendMessage.json"
curl -s --config "$CONFIG_DIR/sendMessage.conf" --output "$RESPONSE"
python3 -c 'import json,sys; p=json.load(open(sys.argv[1])); print("MESSAGE_SENT" if p.get("ok") else "MESSAGE_FAILED")' "$RESPONSE"
```

Ask the user to confirm receipt in Telegram. On `MESSAGE_FAILED`, report only that status and offer to retry or reconfigure. Delete the response files after parsing; keep the mode-600 protected configs.

## Outcome

- **Unsupported native installation**: when the external server/tools are absent, end with `UNSUPPORTED: Telegram MCP tools are not available in this Kimi Code installation`. Do not claim passive notifications, active questions, tool availability, or a successful Telegram setup.
- **Externally supported installation**: only after all four external tools are verified and the user confirms the test notification, report that the external bridge is configured. Passive mode notifies on session end; active mode permits orchestrator questions after the user changes `PACT_TELEGRAM_MODE=active` locally.
- **Toggle an external server**: use `/plugins mcp disable pact-harness pact-telegram` or the matching enable command only when that server is declared, then `/plugins reload` or a fresh session.
- Configuration remains in `${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram/` with mode `600`. Agents use only those paths.
- To reconfigure later, invoke `Skill("pact-harness:telegram-setup")`.
