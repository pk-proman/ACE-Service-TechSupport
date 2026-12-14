"""Starts Claude Code with fixed limits. The only way Claude is started.

Usage: launch.py ask [session-uuid]    (stage 3 adds: code <ACE-ref> [session-uuid])
The caller cannot pass any other option. The question arrives on standard input.
"""
import json
import os
import re
import shlex
import sys
from typing import List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
GUIDE = os.path.join(os.path.dirname(HERE), "guide", "portal-guide.md")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STATUSES = ["answered", "needs_input", "out_of_scope", "proposal"]
SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"enum": STATUSES},
        "reply": {"type": "string"},
        "change": {
            "type": "object",
            "description": "Only with status proposal: one data change for the owner to approve.",
            "properties": {
                "op": {"enum": ["update", "insert"]},
                "table": {"type": "string"},
                "match": {"type": "object", "description": "column: value or list of values; empty for insert"},
                "set": {"type": "object", "description": "column: new value"},
                "reason": {"type": "string"},
            },
            "required": ["op", "table", "match", "set", "reason"],
        },
    },
    "required": ["status", "reply"],
}


def argv(mode: str, session_id: Optional[str], code_dir: str) -> List[str]:
    if mode != "ask":
        raise ValueError("unknown mode: %r" % mode)
    if session_id is not None and not UUID.match(session_id):
        raise ValueError("session id must be a UUID")
    # -I: never import from the working directory (the portal code copy).
    python = "%s -I" % shlex.quote(sys.executable)
    # A hook that cannot start must refuse, not allow: hence "|| exit 2".
    hook = "%s %s || exit 2" % (python, shlex.quote(os.path.join(HERE, "guard.py")))
    settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook}]}]}}
    mcp = {"mcpServers": {"ace": {"command": sys.executable, "args": ["-I", os.path.join(HERE, "querytool.py")],
                                  "env": {"ACE_RO_DSN": "${ACE_RO_DSN}"}}}}
    with open(GUIDE, encoding="utf-8") as f:
        guide = f.read()
    command = [
        "claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
        "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob,mcp__ace__query",
        "--permission-mode", "dontAsk", "--permission-prompts", "none",
        "--restricted", "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
        "--settings", json.dumps(settings), "--append-system-prompt", guide,
    ]
    return command + ["--resume", session_id] if session_id else command


def main(args: List[str]) -> int:
    try:
        if not 1 <= len(args) <= 2:
            raise ValueError("expected: ask [session-uuid]")
        command = argv(args[0], args[1] if len(args) == 2 else None, os.environ.get("ACE_CODE_DIR", ""))
    except ValueError as e:
        print("launch refused: %s" % e, file=sys.stderr)
        return 2
    os.environ["DISABLE_AUTOUPDATER"] = "1"
    binary = os.environ.get("ACE_CLAUDE_BIN", "claude")
    command[0] = binary
    os.execvp(binary, command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
