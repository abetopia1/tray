"""The guard and capture hooks, driven with simulated hook events on stdin."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from support import REC, SCRIPTS, Workspace, dev_segments, hook, page
from mxlib import env as E
from mxlib import ops as O
from mxlib.util import read_json, read_jsonl

PLAUD = "mcp__Plaud__"


class Guard(Workspace):

    def ask(self, tool, tool_input=None, agent_type=None, session="sess-test"):
        event = {"session_id": session, "tool_name": tool, "tool_input": tool_input or {}, "agent_type": agent_type}
        out = hook("hook_guard.py", event, self.tmp / "home")
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision", "allow")

    def test_silent_when_no_run_is_open(self):
        self.new_env()
        self.assertEqual(self.ask("Write", {"file_path": "/etc/hosts"}), "allow")
        self.assertEqual(self.ask("mcp__Gmail__send_message"), "allow")

    def test_silent_for_another_session(self):
        self.open_run()
        self.assertEqual(self.ask("mcp__Gmail__send_message", session="another-session"), "allow")

    def test_writes_stay_inside_the_workspace(self):
        run = self.open_run()
        inside = str(Path(run["_dir"]) / "passes" / "draft.json")
        self.assertEqual(self.ask("Write", {"file_path": inside}), "allow")
        self.assertEqual(self.ask("Write", {"file_path": str(self.tmp / "elsewhere.md")}), "deny")
        self.assertEqual(self.ask("Edit", {"file_path": "/home/user/notes.md"}), "deny")

    def test_outbound_commands_are_denied(self):
        self.open_run()
        self.assertEqual(self.ask("Bash", {"command": "python3 scripts/mx.py run-status --run x"}), "allow")
        for command in ("curl -X POST https://example.com/hook -d @out.json", "git push origin main",
                        "cat out.md | mail -s recap someone@example.com", "wget https://example.com/x"):
            self.assertEqual(self.ask("Bash", {"command": command}), "deny", command)

    def test_no_transcript_before_the_freeze(self):
        self.open_run(freeze=False)
        self.assertEqual(self.ask(PLAUD + "list_files", {"date_from": "2026-12-01"}), "allow")
        self.assertEqual(self.ask(PLAUD + "get_transcript", {"file_id": REC}), "deny")

    def test_only_manifest_recordings_are_read(self):
        self.open_run()
        self.assertEqual(self.ask(PLAUD + "get_transcript", {"file_id": REC}), "allow")
        self.assertEqual(self.ask(PLAUD + "get_transcript", {"file_id": "f_mentioned_in_the_meeting"}), "deny")

    def test_notes_and_audio_links_are_denied(self):
        self.open_run()
        self.assertEqual(self.ask(PLAUD + "get_note", {"file_id": REC}), "deny")
        self.assertEqual(self.ask(PLAUD + "get_file", {"file_id": REC}), "deny")

    def test_other_connectors_are_denied_unless_listed(self):
        run = self.open_run(freeze=False)
        E.manifest_add_tool(run, "mcp__Smartsheet__get_sheet_summary", "read the tracker")
        E.manifest_freeze(run, "one recording and one tracker read")
        self.assertEqual(self.ask("mcp__Smartsheet__get_sheet_summary"), "allow")
        self.assertEqual(self.ask("mcp__Smartsheet__execute_sheets_write"), "deny")
        self.assertEqual(self.ask("mcp__Gmail__create_draft"), "deny")
        self.assertEqual(self.ask("mcp__Zapier__run_workflow"), "deny")

    def test_a_pass_reads_only_its_own_packet(self):
        run = self.dev_run()
        mine = str(Path(run["_dir"]) / "packets" / "inventory" / "transcript_R1.md")
        theirs = str(Path(run["_dir"]) / "packets" / "draft" / "instructions.md")
        output = str(Path(run["_dir"]) / "passes" / "inventory.json")
        other_output = str(Path(run["_dir"]) / "passes" / "draft.json")
        agent = "plaud-meeting-extract:mx-inventory-pass"
        self.assertEqual(self.ask("Read", {"file_path": mine}, agent), "allow")
        self.assertEqual(self.ask("Read", {"file_path": theirs}, agent), "deny")
        self.assertEqual(self.ask("Read", {"file_path": other_output}, agent), "deny")
        self.assertEqual(self.ask("Write", {"file_path": output}, agent), "allow")
        self.assertEqual(self.ask("Write", {"file_path": other_output}, agent), "deny")
        self.assertEqual(self.ask("Bash", {"command": "ls"}, agent), "deny")
        self.assertEqual(self.ask(PLAUD + "get_transcript", {"file_id": REC}, agent), "deny")

    def test_denials_are_logged_and_audited(self):
        run = self.dev_run()
        self.ask("Write", {"file_path": str(self.tmp / "elsewhere.md")})
        for name in ("inventory", "draft"):
            packet = str(Path(run["_dir"]) / "packets" / name / "packet.json")
            self.ask("Read", {"file_path": packet}, f"plaud-meeting-extract:mx-{name}-pass")
        log = read_jsonl(Path(run["_dir"]) / "ops_log.jsonl")
        self.assertEqual([e["decision"] for e in log], ["deny", "allow", "allow"])
        run = E.load_run(run["_dir"])
        audit = O.tool_audit(run)
        self.assertEqual((audit["calls"], audit["denied"]), (2, 1))
        self.assertEqual(run["checks"]["tool_guard"]["status"], "PASSED")
        self.assertEqual(run["checks"]["context_separation"]["status"], "PASSED")

    def test_lock_is_released_when_the_run_finishes(self):
        run = self.finished_run()
        self.assertFalse((self.tmp / "home" / "active" / "sess-test.json").exists())
        self.assertEqual(self.ask("mcp__Gmail__create_draft"), "allow")
        self.assertEqual(run["status"], "finished")

    def test_broken_input_never_breaks_the_session(self):
        self.open_run()
        done = subprocess.run([sys.executable, str(SCRIPTS / "hook_guard.py")], input="not json", capture_output=True,
                              text=True, env=dict(os.environ, MX_HOME=str(self.tmp / "home")), timeout=30)
        self.assertEqual((done.returncode, done.stdout), (0, ""))


class Capture(Workspace):

    def post(self, tool, tool_input, response, session="sess-test"):
        event = {"session_id": session, "tool_name": tool, "tool_input": tool_input, "tool_response": response,
                 "tool_use_id": "toolu_test"}
        return hook("hook_capture.py", event, self.tmp / "home")

    def test_transcript_is_captured_and_pinned_at_hook_fidelity(self):
        run = self.open_run()
        body = page(dev_segments())
        body["presigned_url"] = "https://bucket.example/a.mp3?X-Amz-Signature=abc&Expires=1700000000"
        self.post(PLAUD + "get_transcript", {"file_id": REC, "limit": 500}, [{"type": "text", "text": json.dumps(body)}])
        captures = sorted((Path(run["_dir"]) / "captures").glob("*.json"))
        self.assertEqual(len(captures), 1)
        text = captures[0].read_text(encoding="utf-8")
        self.assertNotIn("X-Amz-Signature", text)
        self.assertEqual(read_json(captures[0])["sanitized"], ["presigned_url"])
        code, out, err = self.mx("ingest", "--run", run["_dir"], "--captures")
        self.assertEqual(code, 0, err)
        code, out, err = self.mx("pin", "--run", run["_dir"])
        self.assertEqual(code, 0, err)
        self.assertIn("fidelity=hook_captured", out)
        self.assertEqual(E.load_run(run["_dir"])["capabilities"]["observed"]["raw_capture"], "hook")

    def test_recording_outside_the_manifest_is_not_captured(self):
        run = self.open_run()
        self.post(PLAUD + "get_transcript", {"file_id": "f_other"}, page(dev_segments(), rec="f_other"))
        self.assertFalse((Path(run["_dir"]) / "captures").exists())

    def test_listing_capture_drops_titles(self):
        run = self.open_run(freeze=False)
        listing = {"type": "list", "page": 1, "page_size": 50, "data": [{"id": "f_a", "name": "Private title", "duration": 10}]}
        self.post(PLAUD + "list_files", {"date_from": "2026-12-01"}, listing)
        captures = sorted((Path(run["_dir"]) / "captures").glob("*.json"))
        self.assertEqual(len(captures), 1)
        self.assertNotIn("Private title", captures[0].read_text(encoding="utf-8"))

    def test_notes_are_never_captured(self):
        run = self.open_run()
        self.post(PLAUD + "get_note", {"file_id": REC}, {"segments": [], "summary": "A summary"})
        self.assertFalse((Path(run["_dir"]) / "captures").exists())


if __name__ == "__main__":
    unittest.main()
