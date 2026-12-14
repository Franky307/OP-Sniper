"""Claude Code hook: runs the unit tests before every `git commit` and blocks the commit if they fail.

Reads the planned tool call as JSON on stdin (PreToolUse). Exit code 2 stops the call and shows the message to Claude.
"""
import json
import os
import re
import subprocess
import sys


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (call.get("tool_input") or {}).get("command") or ""
    if not re.search(r"\bgit\s+(-C\s+\S+\s+)?commit\b", command):
        return 0
    root = os.environ.get("CLAUDE_PROJECT_DIR") or call.get("cwd") or "."
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], cwd=root,
                            capture_output=True, text=True, timeout=600)
    if result.returncode == 0:
        return 0
    tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-40:])
    print("Commit gestoppt: Die Tests sind nicht grün (python -m unittest discover -s tests).\n" + tail, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
