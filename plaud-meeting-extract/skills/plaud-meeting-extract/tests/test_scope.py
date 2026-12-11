"""Bindings, the frozen manifest, environment isolation, holds, capabilities and reruns."""

import unittest
from pathlib import Path

from support import REC, Workspace
from mxlib import env as E
from mxlib import history as H
from mxlib.util import MxError, read_json


class Bindings(Workspace):

    def start(self, env_id="t-dev"):
        self.new_env(env_id)
        return E.run_start(env_id, None, {}, "test-model")

    def test_title_alone_does_not_bind(self):
        run = self.start()
        entry = E.bind(run, REC, "yes", "yes", "title_only", "The title mentions the project")
        self.assertEqual(entry["status"], "held")
        with self.assertRaises(MxError):
            E.manifest_add_source(run, REC, ["transaction"])

    def test_hold_is_narrow_and_other_recordings_proceed(self):
        run = self.start()
        E.bind(run, "f_unclear", "unknown", "unknown", "title_only", "Ambiguous title")
        note = E.clarification_add("t-dev", run["run_id"], "In scope?", "yes", [REC], "individual")
        E.bind(run, REC, "yes", "yes", "user_confirmation_individual", "User confirmed", clarification_id=note["id"])
        E.manifest_add_source(run, REC, ["transaction"])
        E.manifest_freeze(run, "one bound recording")
        holds = [h for h in run["holds"] if h["status"] == "open"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0]["target"], {"recording_id": "f_unclear"})
        self.assertIn("this recording only", holds[0]["question"])
        self.assertEqual([s["recording_id"] for s in run["manifest"]["sources"]], [REC])

    def test_individual_confirmation_covers_one_recording(self):
        run = self.start()
        note = E.clarification_add("t-dev", run["run_id"], "In scope?", "yes", [REC], "individual")
        entry = E.bind(run, "f_other", "yes", "yes", "user_confirmation_individual", "User confirmed",
                       clarification_id=note["id"])
        self.assertEqual(entry["status"], "held")
        self.assertTrue(any("does not cover" in r for r in entry["hold_reasons"]))

    def test_group_confirmation_must_list_every_recording(self):
        run = self.start()
        note = E.clarification_add("t-dev", run["run_id"], "Both in scope?", "yes", ["f_a", "f_b"], "explicit_group")
        missing = E.bind(run, "f_a", "yes", "yes", "user_confirmation_explicit_group", "User confirmed",
                         covers=["f_a"], clarification_id=note["id"])
        self.assertEqual(missing["status"], "held")
        listed = E.bind(run, "f_a", "yes", "yes", "user_confirmation_explicit_group", "User confirmed",
                        covers=["f_a", "f_b"], clarification_id=note["id"])
        self.assertEqual(listed["status"], "bound")

    def test_prior_approval_is_reused(self):
        self.open_run()
        earlier = E.clarification_for("t-dev", REC)
        second = E.run_start("t-dev", None, {}, "test-model")
        entry = E.bind(second, REC, "yes", "yes", "prior_approval", "Approved on an earlier run",
                       clarification_id=earlier["id"])
        self.assertEqual(entry["status"], "bound")

    def test_individual_clarification_names_one_recording(self):
        self.new_env()
        with self.assertRaises(MxError):
            E.clarification_add("t-dev", "run", "Are these in scope?", "yes", ["f_a", "f_b"], "individual")

    def test_eligible_and_relevant_are_separate(self):
        run = self.start()
        note = E.clarification_add("t-dev", run["run_id"], "In scope?", "yes", [REC], "individual")
        entry = E.bind(run, REC, "yes", "partial", "user_confirmation_individual", "User confirmed",
                       clarification_id=note["id"], relevance_evidence="Half the meeting is another project")
        self.assertEqual(entry["status"], "bound")
        self.assertEqual(entry["employer_eligible"]["value"], "yes")
        self.assertEqual(entry["project_relevant"]["value"], "partial")
        other = E.bind(run, "f_wrong_project", "yes", "no", "user_confirmation_individual", "User confirmed",
                       clarification_id=note["id"])
        self.assertEqual(other["status"], "excluded")

    def test_binding_records_destination_and_account(self):
        run = self.open_run()
        entry = run["bindings"][REC]
        for key in ("employer", "project", "account", "output_destination"):
            self.assertTrue(entry[key], key)

    def test_one_recording_belongs_to_one_environment(self):
        self.open_run("t-dev")
        self.new_env("t-other")
        run = E.run_start("t-other", None, {}, "test-model")
        note = E.clarification_add("t-other", run["run_id"], "In scope?", "yes", [REC], "individual")
        with self.assertRaises(MxError) as caught:
            E.bind(run, REC, "yes", "yes", "user_confirmation_individual", "User confirmed", clarification_id=note["id"])
        self.assertIn("already bound to environment 't-dev'", str(caught.exception))

    def test_paths_outside_the_environment_are_refused(self):
        self.new_env("t-dev")
        with self.assertRaises(MxError):
            E.in_env("t-dev", self.tmp / "elsewhere" / "file.json")
        self.new_env("t-other")
        other = E.run_start("t-other", None, {}, "test-model")
        with self.assertRaises(MxError):
            E.in_env("t-dev", other["_dir"])


class Manifest(Workspace):

    def test_freeze_needs_a_source_and_a_scope(self):
        self.new_env()
        run = E.run_start("t-dev", None, {}, "test-model")
        with self.assertRaises(MxError):
            E.manifest_freeze(run, "nothing listed")
        run = self.open_run(freeze=False)
        with self.assertRaises(MxError):
            E.manifest_freeze(run, "")

    def test_nothing_is_added_after_the_freeze(self):
        run = self.open_run()
        with self.assertRaises(MxError):
            E.manifest_add_source(run, REC, ["outline"])
        with self.assertRaises(MxError):
            E.manifest_add_tool(run, "mcp__Smartsheet__get_sheet_summary", "tracker check")

    def test_amendment_needs_the_users_words(self):
        run = self.open_run()
        note = E.clarification_add("t-dev", run["run_id"], "Add the follow-up call?", "yes", ["f_followup"], "individual")
        E.bind(run, "f_followup", "yes", "yes", "user_confirmation_individual", "User confirmed", clarification_id=note["id"])
        with self.assertRaises(MxError) as caught:
            E.manifest_amend(run, "f_followup", ["transaction"], "  ")
        self.assertIn("never authorizes", str(caught.exception))
        before = run["manifest"]["hash"]
        E.manifest_amend(run, "f_followup", ["transaction"], "Yes, add the follow-up call from Tuesday.")
        self.assertTrue(run["manifest"]["frozen"])
        self.assertEqual(len(run["manifest"]["amendments"]), 1)
        self.assertNotEqual(run["manifest"]["hash"], before)
        self.assertEqual(len(run["manifest"]["sources"]), 2)

    def test_amendment_still_needs_a_binding(self):
        run = self.open_run()
        with self.assertRaises(MxError):
            E.manifest_amend(run, "f_never_bound", ["transaction"], "Add it.")

    def test_write_tools_never_enter_the_manifest(self):
        run = self.open_run(freeze=False)
        for name in ("mcp__Gmail__send_message", "mcp__Smartsheet__execute_sheets_write", "mcp__Google_Drive__update_file"):
            with self.assertRaises(MxError):
                E.manifest_add_tool(run, name, "should be refused")
        E.manifest_add_tool(run, "mcp__Smartsheet__get_sheet_summary", "read the tracker")
        self.assertEqual([t["name"] for t in run["manifest"]["tools"]], ["mcp__Smartsheet__get_sheet_summary"])

    def test_context_pack_is_copied_as_a_reference(self):
        run = self.open_run()
        refs = [r for r in run["manifest"]["references"] if r["kind"] == "context_pack"]
        self.assertEqual(len(refs), 1)
        self.assertTrue((Path(run["_dir"]) / refs[0]["file"]).is_file())

    def test_source_check_needs_a_manifest_tool(self):
        run = self.dev_run()
        self.write_passes(run)
        self.write_final(run)
        code, _out, err = self.mx("source-check", "--run", run["_dir"], "--record", "A-001", "--field", "execution",
                                  "--source", "tracker", "--tool", "mcp__Smartsheet__get_sheet_summary", "--value", "sent",
                                  "--as-of", "2026-12-09T10:00:00Z", "--agrees", "yes")
        self.assertEqual(code, 2)
        self.assertIn("not an allowed reference tool", err)


class Capabilities(Workspace):

    def test_unknown_capability_is_refused(self):
        self.new_env()
        with self.assertRaises(MxError):
            E.run_start("t-dev", None, {"telepathy": "yes"}, "test-model")
        with self.assertRaises(MxError):
            E.run_start("t-dev", None, {"isolated_calls": "sometimes"}, "test-model")

    def test_run_records_bundle_model_and_capabilities(self):
        run = self.open_run(caps={"isolated_calls": "subagent"})
        self.assertEqual(run["model"], "test-model")
        self.assertEqual(run["capabilities"]["declared"]["isolated_calls"], "subagent")
        self.assertEqual(set(run["bundle"]["components"]),
                         {"core_instructions", "prompts", "domain_profiles", "schema", "validators", "source_adapter", "benchmark"})

    def test_unavailable_checks_read_not_run(self):
        run = self.finished_run()
        checks = run["checks"]
        self.assertEqual(checks["tool_guard"]["status"], "NOT RUN")
        self.assertEqual(checks["context_separation"]["status"], "NOT RUN")
        self.assertEqual(checks["mechanical_evidence"]["status"], "PASSED")
        audit = (Path(run["_dir"]) / "out" / "audit_record.md").read_text(encoding="utf-8")
        self.assertIn("NOT RUN", audit)


class Reruns(Workspace):

    def test_unchanged_rerun_needs_a_reason(self):
        first = self.finished_run()
        with self.assertRaises(MxError) as caught:
            self.dev_run()
        self.assertIn("already processed this exact source version", str(caught.exception))
        self.assertIn(first["run_id"], str(caught.exception))

    def test_rerun_with_a_reason_is_linked(self):
        first = self.finished_run()
        second = self.dev_run(reason="the context pack was corrected")
        self.assertEqual(second["reprocess_of"], first["run_id"])
        self.assertEqual(second["run_key"], first["run_key"])

    def test_unfinished_run_does_not_block(self):
        self.dev_run()
        second = self.dev_run()
        self.assertNotIn("reprocess_of", second)

    def test_run_key_follows_the_source(self):
        run = self.dev_run()
        key = H.run_key(run)
        run["pins"][f"{REC}/transaction"]["fingerprint"] = "sha256:" + "f" * 64
        self.assertNotEqual(H.run_key(run), key)

    def test_register_commit_is_idempotent(self):
        run = self.finished_run()
        self.assertEqual(self.mx("history", "--run", run["_dir"], "match")[0], 0)
        first = H.commit(E.load_run(run["_dir"]), "Dana Reviewer")
        again = H.commit(E.load_run(run["_dir"]), "Dana Reviewer")
        self.assertEqual(first["new"], 4)
        self.assertEqual(again["new"], 0)
        self.assertEqual(again["skipped_already_committed"], 4)
        self.assertEqual(len(read_json(E.env_root("t-dev") / "register" / "items.json")), 4)


if __name__ == "__main__":
    unittest.main()
