import json
import re
import sys

BLOCKED = {
    r"git\s+push\s+(.*\s)?(--force|-f)\b": "force-push is not allowed",
    r"git\s+reset\s+(.*\s)?--hard": "git reset --hard is not allowed",
    r"--no-verify": "--no-verify is not allowed",
    r"core\.hooksPath": "changing core.hooksPath is not allowed",
    r"co-authored-by": "commits carry no Co-Authored-By or any other trailer",
}

command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
for pattern, reason in BLOCKED.items():
    if re.search(pattern, command, re.IGNORECASE):
        print(f"Blocked: {reason}. See AGENTS.md, Git.", file=sys.stderr)
        sys.exit(2)
