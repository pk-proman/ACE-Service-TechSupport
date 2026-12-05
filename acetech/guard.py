"""PreToolUse hook: only our query tool, and reading inside the code copy. Anything unclear is refused."""
import json
import os
import re
import sys
from typing import Optional

# StructuredOutput is how Claude returns the --json-schema answer.
ALWAYS = {"mcp__ace__query", "StructuredOutput"}


def _path_problem(path: str, root: str) -> Optional[str]:
    if not path or path.startswith("~"):
        return "No usable path."
    real = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    if real != root and not real.startswith(root + os.sep):
        return "Only files in the portal code copy can be read."
    parts = os.path.relpath(real, root).split(os.sep)
    if ".git" in parts or any(p.startswith(".env") for p in parts):
        return "Environment files and repository internals are off limits."
    return None


def _pattern_problem(pattern: str) -> Optional[str]:
    if pattern.startswith(("/", "~")) or ".." in pattern or re.search(r"[{,]\s*[/~]", pattern):
        return "File patterns must stay inside the portal code copy."
    return None


def decide(tool_name: str, tool_input: dict, code_dir: str) -> Optional[str]:
    """None allows the call; a string is why it is refused."""
    if tool_name in ALWAYS:
        return None
    root = os.path.realpath(code_dir)
    if tool_name == "Read":
        return _path_problem(str(tool_input.get("file_path", "")), root)
    if tool_name in ("Grep", "Glob"):
        file_pattern = tool_input.get("pattern" if tool_name == "Glob" else "glob")
        problem = _pattern_problem(str(file_pattern)) if file_pattern else None
        return problem or _path_problem(str(tool_input.get("path") or root), root)
    return "This tool is not available to ACE Tech Support."


def main() -> int:
    try:
        event = json.load(sys.stdin)
        code_dir = os.environ["ACE_CODE_DIR"]
        if not code_dir:
            raise ValueError("ACE_CODE_DIR is empty")
        reason = decide(event["tool_name"], event["tool_input"], code_dir)
    except BaseException as e:  # fail closed
        reason = "Guard could not check this call (%s)." % type(e).__name__
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
