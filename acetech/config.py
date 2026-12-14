"""Settings, all from the environment."""
import datetime
import os
import shlex
import sys
from dataclasses import dataclass
from typing import List, Mapping, Optional


DEFAULT_CLAUDE_CMD = [sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "launch.py")]


@dataclass
class Config:
    owner_email: str
    hub_token: str
    hub_url: str
    ingest_token: str
    bind_host: str
    bind_port: int
    db_path: str
    code_dir: str
    claude_cmd: List[str]
    claude_timeout: int
    token_issued: Optional[datetime.date]
    check_cmd: List[str]
    rw_dsn_file: str

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Config":
        owner = env.get("ACE_OWNER_EMAIL", "").strip().lower()
        token = env.get("ACE_HUB_TOKEN", "").strip()
        if not owner or not token:
            raise ValueError("ACE_OWNER_EMAIL and ACE_HUB_TOKEN must be set")
        issued = env.get("ACE_TOKEN_ISSUED", "").strip()
        return cls(
            owner_email=owner,
            hub_token=token,
            hub_url=env.get("ACE_HUB_URL", "http://127.0.0.1:8090").rstrip("/"),
            ingest_token=env.get("ACE_INGEST_TOKEN", "").strip(),
            bind_host=env.get("ACE_BIND_HOST", "127.0.0.1"),
            bind_port=int(env.get("ACE_BIND_PORT", "8089")),
            db_path=env.get("ACE_DB_PATH", "requests.db"),
            code_dir=env.get("ACE_CODE_DIR", "code"),
            claude_cmd=shlex.split(env["ACE_CLAUDE_CMD"]) if env.get("ACE_CLAUDE_CMD") else DEFAULT_CLAUDE_CMD,
            claude_timeout=int(env.get("ACE_CLAUDE_TIMEOUT", "900")),
            token_issued=datetime.date.fromisoformat(issued) if issued else None,
            check_cmd=shlex.split(env.get("ACE_CHECK_CMD", "")),
            rw_dsn_file=env.get("ACE_RW_DSN_FILE", "").strip(),
        )
