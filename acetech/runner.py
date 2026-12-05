"""Starts Claude Code with its limits and reads the answer."""
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

from .config import Config

HERE = os.path.dirname(os.path.abspath(__file__))
GUIDE = os.path.join(os.path.dirname(HERE), "guide", "portal-guide.md")
SCHEMA = {
    "type": "object",
    "properties": {"status": {"enum": ["answered", "needs_input", "out_of_scope"]}, "reply": {"type": "string"}},
    "required": ["status", "reply"],
}
# Anything that would send Claude somewhere other than the owner's plan.
DROP_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
            "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "[hidden private key]"),
    (re.compile(r"""(?i)((?:secret|password|passwd|token|api_?key|private_?key)\w*["']?\s*[:=]\s*["']?)[^\s"',]{6,}"""),
     r"\1[hidden]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), "[hidden key]"),
    (re.compile(r"(\b[a-z][a-z0-9+.\-]*://[^:/@\s]+:)[^@\s]+@"), r"\1[hidden]@"),
    (re.compile(r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}"), "[hidden hash]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/\-]{8,}=*"), r"\1[hidden]"),
)


@dataclass
class Answer:
    status: str
    reply: str
    session_id: Optional[str] = None


def redact(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


def _command(config: Config, session_id: Optional[str]) -> list:
    # -I: never import from the working directory (the portal code copy).
    python = "%s -I" % shlex.quote(sys.executable)
    # A hook that cannot start must refuse, not allow: hence "|| exit 2".
    hook = "%s %s || exit 2" % (python, shlex.quote(os.path.join(HERE, "guard.py")))
    settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook}]}]}}
    mcp = {"mcpServers": {"ace": {"command": sys.executable, "args": ["-I", os.path.join(HERE, "querytool.py")],
                                  "env": {"ACE_RO_DSN": "${ACE_RO_DSN}"}}}}
    with open(GUIDE, encoding="utf-8") as f:
        guide = f.read()
    command = config.claude_cmd + [
        "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
        "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob,mcp__ace__query",
        "--permission-mode", "dontAsk", "--permission-prompts", "none",
        "--restricted", "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
        "--settings", json.dumps(settings), "--append-system-prompt", guide,
    ]
    return command + ["--resume", session_id] if session_id else command


def _read(returncode: int, stdout: str, stderr: str) -> Answer:
    try:
        data = json.loads(stdout)
        session = data.get("session_id")
    except (ValueError, AttributeError):
        detail = (stderr or stdout).strip()[:500] or "exit code %s" % returncode
        return Answer("failed", "Claude did not give a readable answer: %s" % detail)
    out = data.get("structured_output")
    if (returncode == 0 and not data.get("is_error") and isinstance(out, dict)
            and out.get("status") in SCHEMA["properties"]["status"]["enum"] and out.get("reply")):
        return Answer(out["status"], str(out["reply"]), session)
    detail = str(data.get("result") or data.get("subtype") or stderr).strip()[:500]
    return Answer("failed", "Claude could not finish: %s" % (detail or "no answer returned"), session)


def ask(config: Config, prompt: str, session_id: Optional[str]) -> Answer:
    env = {k: v for k, v in os.environ.items() if k not in DROP_ENV}
    env["ACE_CODE_DIR"] = config.code_dir
    # On the server only the Claude user may enter the code copy; run-claude changes into it itself.
    cwd = config.code_dir if os.access(config.code_dir, os.X_OK) else None
    try:
        done = subprocess.run(_command(config, session_id), input=prompt, capture_output=True, text=True,
                              cwd=cwd, env=env, timeout=config.claude_timeout)
        answer = _read(done.returncode, done.stdout, done.stderr)
    except subprocess.TimeoutExpired:
        answer = Answer("failed", "No answer after %s seconds, so the request was stopped." % config.claude_timeout)
    except OSError as e:
        answer = Answer("failed", "Claude could not be started: %s" % e)
    answer.reply = redact(answer.reply)
    return answer
