from __future__ import annotations

import sys

from .jsonutil import JsonError, dumps, exact_keys, loads, object_value, string


def main() -> int:
    try:
        request = object_value(
            loads(sys.stdin.buffer.read(1024 * 1024 + 1), maximum=1024 * 1024),
            "board worker request",
        )
        exact_keys(
            request,
            "board worker request",
            required={"action", "state_root", "project_dir", "session_id", "profile", "member_name"},
            optional={"message_ids"},
        )
        action = string(request["action"], "action")
        state_root = string(request["state_root"], "state_root")
        project_dir = string(request["project_dir"], "project_dir")
        session_id = string(request["session_id"], "session_id")
        profile = string(request["profile"], "profile")
        member_name = request["member_name"]
        if member_name is not None and not isinstance(member_name, str):
            raise JsonError("member_name must be a string or null")
        from pathlib import Path
        from pact_harness.mcp.board import acknowledge_session, drain_session

        if action == "drain":
            result = drain_session(
                Path(state_root),
                project_dir,
                session_id,
                profile,
                member_name=member_name,
                limit=100,
            )
        elif action == "ack":
            message_ids = request.get("message_ids")
            if not isinstance(message_ids, list) or any(not isinstance(item, str) for item in message_ids):
                raise JsonError("message_ids must be a string array")
            result = acknowledge_session(
                Path(state_root),
                project_dir,
                session_id,
                profile,
                member_name=member_name,
                message_ids=message_ids,
            )
        else:
            raise JsonError("action must be drain or ack")
        sys.stdout.buffer.write(dumps(result, maximum=8 * 1024 * 1024) + b"\n")
        return 0
    except Exception as exc:
        code = getattr(exc, "code", "board_error")
        result = {"error": {"code": str(code), "message": str(exc)[:4000]}}
        try:
            sys.stdout.buffer.write(dumps(result, maximum=1024 * 1024) + b"\n")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
