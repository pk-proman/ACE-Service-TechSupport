#!/usr/bin/env python3
"""Stands in for the claude command: records what it got, then behaves as FAKE_MODE says."""
import json, os, sys, time

with open(os.environ["FAKE_RECORD"], "w") as f:
    json.dump({"argv": sys.argv[1:], "env": dict(os.environ), "stdin": sys.stdin.read(), "cwd": os.getcwd()}, f)
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "ok":
    print(json.dumps({"is_error": False, "session_id": "s-1", "result": "",
                      "structured_output": {"status": "answered", "reply": os.environ.get("FAKE_REPLY", "There are 60.")}}))
elif mode in ("proposal", "proposal_without_change"):
    out = {"status": "proposal", "reply": "Region fix for two customers."}
    if mode == "proposal":
        out["change"] = json.loads(os.environ["FAKE_CHANGE"])
    print(json.dumps({"is_error": False, "session_id": "s-1", "result": "", "structured_output": out}))
elif mode == "limit":
    print(json.dumps({"is_error": True, "result": "You've hit your usage limit.", "session_id": "s-1"}))
    sys.exit(1)
elif mode == "no_structure":
    print(json.dumps({"is_error": False, "result": "free text", "session_id": "s-1"}))
elif mode == "not_json":
    print("boom"); sys.exit(3)
elif mode == "hang":
    time.sleep(20)
