#!/usr/bin/env python3
"""PreToolUse hook. While an extraction run is open, it holds the session to read-only work.

The hook does nothing when no run is open for the session. It never raises;
a failure inside the hook must not break the session.
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HARNESS_TOOLS = {"Read", "Glob", "Grep", "Agent", "Task", "Skill", "ToolSearch", "AskUserQuestion", "TodoWrite",
                 "TaskCreate", "TaskUpdate", "TaskGet", "TaskList", "TaskStop", "SendUserFile", "ReadNotifications"}
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit", "MultiEdit"}
PLAUD = re.compile(r"^mcp__.*plaud.*__(\w+)$", re.I)
OUTBOUND = re.compile(r"(^|[\s;&|(])(curl|wget|nc|ncat|ssh|scp|sftp|rsync|ftp|mail|sendmail|mutt|osascript|gh)\s|git\s+push|"
                      r"https?://(?!localhost|127\.0\.0\.1)", re.I)
PASSES = ("inventory", "draft")


def home():
    return Path(os.environ.get("MX_HOME") or Path.home() / ".plaud-meeting-extract")


def load_lock(session_id):
    for name in (session_id, "_global"):
        path = home() / "active" / f"{name}.json"
        if name and path.exists():
            lock = json.loads(path.read_text(encoding="utf-8"))
            if lock.get("expires_at", "") >= datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"):
                return lock
    return None


def inside(path, root):
    try:
        resolved, root = Path(path).expanduser().resolve(), Path(root).resolve()
    except (OSError, ValueError):
        return False
    return resolved == root or root in resolved.parents


def decide(lock, tool, tool_input, agent_type):
    """Return (decision, reason, extra log fields)."""
    run_dir, env_root = lock["run_dir"], lock["env_root"]
    path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path") or ""
    which = next((p for p in PASSES if f"mx-{p}-pass" in (agent_type or "")), None)
    extra = {"pass": which, "path": path or None}

    if which:
        packet = os.path.join(run_dir, "packets", which)
        output = os.path.join(run_dir, "passes", f"{which}.json")
        if tool in ("Read", "Glob", "Grep"):
            if path and not inside(path, packet) and str(Path(path).expanduser().resolve()) != output:
                extra["crosses"] = True
                return "deny", f"the {which} pass reads only its own packet at {packet}", extra
            return "allow", "", extra
        if tool in WRITE_TOOLS:
            if str(Path(path).expanduser().resolve()) != str(Path(output).resolve()):
                return "deny", f"the {which} pass writes only {output}", extra
            return "allow", "", extra
        return "deny", f"the {which} pass may only read its packet and write its output file", extra

    if tool in HARNESS_TOOLS:
        return "allow", "", extra
    if tool in WRITE_TOOLS:
        if inside(path, env_root):
            return "allow", "", extra
        return "deny", (f"an extraction run is open; files are written only inside the environment workspace {env_root}. "
                        "Finish the run with 'mx.py run-finish' to lift this."), extra
    if tool == "Bash":
        command = tool_input.get("command", "")
        if OUTBOUND.search(command):
            return "deny", "an extraction run is open and it is read-only; outbound commands are not part of extraction", extra
        return "allow", "", extra
    plaud = PLAUD.match(tool)
    if plaud:
        op = plaud.group(1)
        file_id = tool_input.get("file_id")
        extra["target"] = file_id
        if tool in lock["tools"]:
            return "allow", "", extra
        if op in ("list_files", "get_current_user"):
            return "allow", "", extra
        if op == "get_transcript":
            if not lock["manifest_frozen"]:
                return "deny", "freeze the allowed-source manifest before reading any transcript", extra
            if file_id not in lock["recordings"]:
                return "deny", (f"recording {file_id} is not in the frozen manifest. Transcript text, titles and notes never "
                                "add a source; only the user's approval recorded with 'manifest amend' does."), extra
            return "allow", "", extra
        return "deny", (f"{op} is not part of this run. Notes and summaries stay out of extraction, and the audio link from "
                        "get_file is access material. Add the tool to the manifest before the freeze if the user authorized it."), extra
    if tool in lock["tools"]:
        return "allow", "", extra
    if tool.startswith("mcp__"):
        return "deny", (f"{tool} is not in the frozen manifest. An extraction run reads its approved sources and writes "
                        "nothing outside its workspace: no sending, scheduling, ticket or tracker changes."), extra
    return "allow", "", extra


def main():
    try:
        event = json.load(sys.stdin)
        lock = load_lock(event.get("session_id") or "")
        if not lock:
            return
        tool = event.get("tool_name", "")
        decision, reason, extra = decide(lock, tool, event.get("tool_input") or {}, event.get("agent_type"))
        entry = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tool": tool, "decision": decision,
                 "reason": reason or None, "agent_type": event.get("agent_type")}
        entry.update({k: v for k, v in extra.items() if v})
        with open(os.path.join(lock["run_dir"], "ops_log.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        if decision == "deny":
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": reason}}))
    except Exception as exc:  # the hook must never break the session
        try:
            with open(home() / "hook_errors.log", "a", encoding="utf-8") as fh:
                fh.write(f"guard: {exc!r}\n")
        except OSError:
            pass


if __name__ == "__main__":
    main()
