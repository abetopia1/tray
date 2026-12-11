#!/usr/bin/env python3
"""PostToolUse hook. Saves each Plaud read of an open run to disk, byte for byte minus access material.

A capture written here is the highest-fidelity source the adapter accepts,
because the model never retypes the transcript.
"""

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hook_guard import home, load_lock  # noqa: E402
from mxlib.plaud import extract_payload  # noqa: E402
from mxlib.util import sanitize  # noqa: E402

PLAUD = re.compile(r"^mcp__.*plaud.*__(\w+)$", re.I)


def short(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16] if value else None


def main():
    try:
        event = json.load(sys.stdin)
        lock = load_lock(event.get("session_id") or "")
        match = PLAUD.match(event.get("tool_name", ""))
        if not lock or not match:
            return
        op = match.group(1)
        tool_input = dict(event.get("tool_input") or {})
        payload = extract_payload(event.get("tool_response"))
        if payload is None or op not in ("get_transcript", "list_files"):
            return
        if op == "get_transcript" and tool_input.get("file_id") not in lock["recordings"]:
            return
        removed = []
        payload = sanitize(payload, removed)
        if op == "list_files":
            for row in payload.get("data") or []:
                row.pop("name", None)
        folder = Path(lock["run_dir"]) / "captures"
        folder.mkdir(exist_ok=True)
        seq = len(list(folder.glob("*.json"))) + 1
        target = tool_input.get("file_id") or "listing"
        envelope = {"captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tool_name": event["tool_name"],
                    "tool_use_id": event.get("tool_use_id"), "tool_input": tool_input, "sanitized": sorted(set(removed)),
                    "tool_response": payload}
        (folder / f"{seq:04d}-{op}-{target}.json").write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
        with open(os.path.join(lock["run_dir"], "ops_log.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": envelope["captured_at"], "tool": event["tool_name"], "decision": "allow",
                                 "captured": True, "target": target}) + "\n")
    except Exception as exc:  # the hook must never break the session
        try:
            with open(home() / "hook_errors.log", "a", encoding="utf-8") as fh:
                fh.write(f"capture: {exc!r}\n")
        except OSError:
            pass


if __name__ == "__main__":
    main()
