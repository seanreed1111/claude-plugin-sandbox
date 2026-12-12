"""Sandbox probe hook: logs each hook input it receives, and nothing else.

The runner (scripts/sandbox.py) reads `.sandbox-run/probe.jsonl` after a live run to see which
PostToolUse and Stop hooks fired, on which files, and with what `stop_hook_active`. It always exits
0 and prints nothing, so it can never change what the session under test does.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")
    file_path = (payload.get("tool_input") or {}).get("file_path")
    if isinstance(file_path, str):
        try:
            file_path = str(Path(file_path).resolve().relative_to(project.resolve()))
        except ValueError:
            pass
    record = {
        "event": event,
        "hook_event_name": payload.get("hook_event_name"),
        "session_id": payload.get("session_id"),
        "tool_name": payload.get("tool_name"),
        "file": file_path,
        "stop_hook_active": payload.get("stop_hook_active"),
        "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        folder = project / ".sandbox-run"
        folder.mkdir(exist_ok=True)
        # One write() on an O_APPEND file: parallel hooks can't interleave lines.
        fd = os.open(
            folder / "probe.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644
        )
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
