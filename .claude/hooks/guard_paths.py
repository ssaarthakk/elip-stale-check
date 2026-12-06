import json
import sys
from pathlib import PurePath

name = PurePath(json.load(sys.stdin).get("tool_input", {}).get("file_path", "")).name.lower()
if (name.startswith(".env") and name != ".env.example") or "playbook" in name:
    print(f"Blocked: {name} is a secret or playbook file. The owner edits it.", file=sys.stderr)
    sys.exit(2)
