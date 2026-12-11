"""History register, human corrections, transcript corrections, audio review, pilot, research log and time zones."""

import copy
import json
import unittest
from pathlib import Path

from support import DEV, REC, Workspace, dev_segments, page
from mxlib import env as E
from mxlib import history as H
from mxlib import ops as O
from mxlib import plaud as P
from mxlib import reconcile as R
from mxlib import validate as V
from mxlib.util import MxError, read_json, write_json

SEED = {
    "IT-00001": {
        "item_id": "IT-00001", "type": "action", "statement": "Morgan orders the replacement card readers.",
        "key": {"sites": [], "workstream": None, "milestone": None, "tokens": ["card", "morgan", "orders", "reader", "replac"]},
        "state": {"speech_act": "commitment", "assignment": "self", "acceptance": "accepted", "condition": "none",
                  "execution": "not_evidenced", "lifecycle": "active", "verification": "none", "dates": []},
        "status": "active",
        "first_seen": {"run_id": "seed", "recording_ids": ["f_earlier"], "meeting_start": ["2026-11-20 15:00:00"]},
        "last_evidenced": {"run_id": "seed", "recording_ids": ["f_earlier"], "meeting_start": ["2026-11-20 15:00:00"]},
        "anchors": [{"recording_id": "f_earlier", "fingerprint": "sha256:" + "d" * 64, "segment_uids": ["f_earlier_0004"]}],
        "versions": 1,
    }
}


class Register(Workspace):

    def test_silence_closes_nothing(self):
        self.new_env()
        write_json(E.env_root("t-dev") / "register" / "items.json", SEED)
        run = self.finished_run()
        out = H.match(run)
        self.assertEqual([i["item_id"] for i in out["not_mentioned"]], ["IT-00001"])
        self.assertIn("Silence closes nothing", out["summary"])
        H.commit(E.load_run(run["_dir"]), "Dana Reviewer")
        item = read_json(E.env_root("t-dev") / "register" / "items.json")["IT-00001"]
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["last_evidenced"], SEED["IT-00001"]["last_evidenced"])
        self.assertEqual(item["versions"], 1)

    def test_register_changes_only_after_a_person_reviewed(self):
        run = self.finished_run()
        H.match(run)
        for name in ("", "claude", "Assistant"):
            with self.assertRaises(MxError):
                H.commit(run, name)
        self.assertEqual(read_json(E.env_root("t-dev") / "register" / "items.json", default={}), {})

    def test_commit_needs_a_rendered_run(self):
        run = self.dev_run()
        self.write_passes(run)
        self.final_codes(run)
        H.match(run)
        with self.assertRaises(MxError):
            H.commit(run, "Dana Reviewer")

    def test_same_passage_on_a_rerun_is_the_same_item(self):
        first = self.finished_run()
        H.match(first)
        H.commit(first, "Dana Reviewer")
        second = self.finished_run(reason="rerun after a profile change")
        out = H.match(second)
        self.assertEqual({row["status"] for row in out["rows"]}, {"same_source"})
        summary = H.commit(E.load_run(second["_dir"]), "Dana Reviewer")
        self.assertEqual((summary["new"], summary["unchanged"]), (0, 0))
        self.assertEqual(summary["skipped_already_committed"], 4)
        self.assertEqual(len(read_json(E.env_root("t-dev") / "register" / "items.json")), 4)

    def test_owner_and_date_never_decide_identity(self):
        run = self.finished_run()
        doc = read_json(Path(run["_dir"]) / "reconcile" / "records.json")
        record = self.record(doc, "A-002")
        key = H._key(record)
        record["fields"]["owner"]["value"] = "Someone Else"
        record["dates"][0]["original"] = "by Friday"
        self.assertEqual(H._key(record), key)

    def test_similar_item_is_a_candidate_not_a_match(self):
        self.new_env()
        seed = copy.deepcopy(SEED)
        item = seed["IT-00001"]
        item["statement"] = "Get the cut sheet to Priya."
        item["key"]["tokens"] = sorted(H._tokens("Get the cut sheet to Priya Alex gets the cut sheet to Priya."))
        write_json(E.env_root("t-dev") / "register" / "items.json", seed)
        run = self.finished_run()
        out = H.match(run)
        row = next(r for r in out["rows"] if r["record"] == "A-002")
        self.assertEqual(row["status"], "candidate")
        self.assertIsNone(row["decision"])
        with self.assertRaises(MxError):
            H.decide(run, "A-002", "IT-00099")
        self.assertEqual(H.decide(run, "A-002", "IT-00001")["decision"], "same")

    def test_register_is_separate_from_the_output(self):
        run = self.finished_run()
        published = self.tmp / "published"
        self.assertFalse(any(published.rglob("items.json")))
        self.assertTrue((E.env_root("t-dev") / "register").is_dir())
        self.assertEqual(run["times"]["tracker_as_of"], None)


class Corrections(Workspace):

    def corrected_run(self):
        first = self.finished_run()
        H.correction_add(first, "A-002", "owner", "Jordan", "Dana Reviewer", "review of the first run")
        return first

    def test_correction_names_a_person(self):
        run = self.finished_run()
        for name in ("", "claude"):
            with self.assertRaises(MxError):
                H.correction_add(run, "A-002", "owner", "Jordan", name, "test")
        with self.assertRaises(MxError):
            H.correction_add(run, "A-099", "owner", "Jordan", "Dana Reviewer", "test")

    def test_correction_survives_a_rerun(self):
        self.corrected_run()
        run = self.dev_run(reason="rerun with a new prompt version")
        self.write_passes(run)
        self.write_final(run)
        result = H.corrections_apply(run)
        self.assertEqual((len(result["applied"]), result["challenged"], result["orphaned"]), (1, [], []))
        doc = read_json(Path(run["_dir"]) / "reconcile" / "records.json")
        owner = self.record(doc, "A-002")["fields"]["owner"]
        self.assertEqual((owner["value"], owner["basis"], owner["ref"]), ("Jordan", "correction", "COR-0001"))
        code, _out, _err = self.mx("validate", "--run", run["_dir"], "final")
        self.assertEqual(code, 0)

    def test_changed_evidence_challenges_the_correction(self):
        self.corrected_run()
        segs = copy.deepcopy(dev_segments())
        segs[4]["content"] = "I can do that next week."
        run = self.open_run(reason="the transcript was regenerated")
        path = self.tmp / "changed.json"
        path.write_text(json.dumps(page(segs, fingerprint="sha256:" + "e" * 64)), encoding="utf-8")
        P.ingest_file(run, path, "tool_result_file")
        P.pin(run, REC, "transaction")
        self.write_final(run)
        result = H.corrections_apply(run)
        self.assertEqual((result["applied"], result["orphaned"]), ([], []))
        self.assertEqual(len(result["challenged"]), 1)
        doc = read_json(Path(run["_dir"]) / "reconcile" / "records.json")
        self.assertEqual(self.record(doc, "A-002")["fields"]["owner"]["value"], "Alex")

    def test_correction_without_its_passage_is_orphaned(self):
        self.corrected_run()
        run = self.dev_run(reason="rerun with a new prompt version")
        doc = self.reference(run, "records")
        doc["records"] = [r for r in doc["records"] if r["id"] != "A-002"]
        self.write_final(run, doc)
        result = H.corrections_apply(run)
        self.assertEqual((result["applied"], result["challenged"]), ([], []))
        self.assertEqual(len(result["orphaned"]), 1)


class TranscriptCorrections(Workspace):

    def test_raw_text_never_changes(self):
        run = self.dev_run()
        before = P.load_snapshots(run, representation="transaction")["R1"]["turns"]["T0005"]["text"]
        H.transcript_correction_add(run, "R1", "T0005", "I can do that.", "I can't do that.", "Dana Reviewer",
                                    "Heard in the audio", "negation")
        after = P.load_snapshots(run, representation="transaction")["R1"]["turns"]["T0005"]["text"]
        self.assertEqual(before, after)

    def test_meaning_changes_need_a_named_person(self):
        run = self.dev_run()
        for name in ("", "claude"):
            with self.assertRaises(MxError):
                H.transcript_correction_add(run, "R1", "T0005", "I can do that.", "I can't do that.", name, "test", "negation")
        entry = H.transcript_correction_add(run, "R1", "T0004", "cut sheet", "cut-sheet", "", "spelling", "other")
        self.assertEqual(entry["id"], "TC-0001")

    def test_original_wording_must_be_in_the_raw_text(self):
        run = self.dev_run()
        with self.assertRaises(MxError):
            H.transcript_correction_add(run, "R1", "T0005", "I cannot do that.", "I can do that.", "Dana Reviewer", "test", "negation")

    def test_corrected_reading_is_cited_beside_the_raw_text(self):
        run = self.dev_run()
        doc = self.reference(run, "draft")
        doc["evidence"]["E9"]["quote"] = "I can't do that."
        codes = {e["code"] for e in V.validate_records(run, doc, "draft").errors}
        self.assertIn("QUOTE_MISMATCH", codes)
        entry = H.transcript_correction_add(run, "R1", "T0005", "I can do that.", "I can't do that.", "Dana Reviewer",
                                            "Heard in the audio", "negation")
        doc["evidence"]["E9"].update(reading="corrected", correction_id=entry["id"])
        codes = {e["code"] for e in V.validate_records(run, doc, "draft").errors}
        self.assertFalse(codes & {"QUOTE_MISMATCH", "QUOTE_ALTERED", "CORRECTION_MISSING"})
        doc["evidence"]["E9"]["correction_id"] = "TC-0099"
        codes = {e["code"] for e in V.validate_records(run, doc, "draft").errors}
        self.assertIn("CORRECTION_MISSING", codes)


class Polish(Workspace):

    def test_polished_text_that_changes_meaning_is_listed(self):
        self.new_env()
        run = E.run_start("t-dev", None, {}, "test-model")
        note = E.clarification_add("t-dev", run["run_id"], "In scope?", "yes", [REC], "individual")
        E.bind(run, REC, "yes", "yes", "user_confirmation_individual", "User confirmed", clarification_id=note["id"])
        E.manifest_add_source(run, REC, ["transaction", "transaction_polish"])
        E.manifest_freeze(run, "raw and polished text of one recording")
        raw = dev_segments()
        polished = copy.deepcopy(raw)
        polished[6]["content"] = "I sent the request to the vendor this morning. We have received confirmation."
        polished[3]["content"] = "Can you also get me the cut sheet by Tuesday?"
        for name, segs, block in (("raw", raw, "transaction"), ("polish", polished, "transaction_polish")):
            body = page(segs)
            body["block"] = body["content_type"] = block
            path = self.tmp / f"{name}.json"
            path.write_text(json.dumps(body), encoding="utf-8")
            P.ingest_file(run, path, "tool_result_file")
            P.pin(run, REC, block)
        findings = P.compare_representations(run, REC)
        self.assertEqual([f["turn"] for f in findings], ["T0004", "T0007"])
        self.assertEqual(findings[1]["raw_only"], ["not"])
        snaps = P.load_snapshots(run)
        self.assertIn("We have not received confirmation.", snaps["R1"]["turns"]["T0007"]["text"])


class Audio(Workspace):

    def test_request_targets_one_span(self):
        run = self.dev_run()
        entry = O.audio_request(run, "R1", "T0005", "Does the speaker say can or can't?", window_s=10)
        self.assertEqual((entry["from_ms"], entry["to_ms"]), (7810, 29690))
        self.assertEqual(entry["status"], "open")
        with self.assertRaises(MxError):
            O.audio_request(run, "R1", "T0099", "No such turn")

    def test_resolution_separates_words_speaker_and_owner(self):
        run = self.dev_run()
        entry = O.audio_request(run, "R1", "T0005", "Who says this?")
        with self.assertRaises(MxError):
            O.audio_resolve(run, entry["id"], "claude", "human_in_app", "can", "resolved", "resolved", "resolved")
        with self.assertRaises(MxError):
            O.audio_resolve(run, entry["id"], "", "authorized_asr", "can", "resolved", "unresolved", "not_in_question")
        done = O.audio_resolve(run, entry["id"], "Dana Reviewer", "human_in_app", "I can do that", "resolved", "unresolved",
                               "not_in_question")
        self.assertEqual((done["result"]["words"], done["result"]["speaker"], done["result"]["owner"]),
                         ("resolved", "unresolved", "not_in_question"))
        self.assertEqual(E.load_run(run["_dir"])["checks"]["audio_review"]["status"], "PASSED")

    def test_machine_audio_review_needs_authorization(self):
        run = self.dev_run()
        entry = O.audio_request(run, "R1", "T0005", "Who says this?")
        code, _out, _err = self.mx("env-authorize-audio", "--env", "t-dev", "--method", "approved ASR",
                                   "--approved-by-user", "Yes, use the approved service for this project.")
        self.assertEqual(code, 0)
        done = O.audio_resolve(E.load_run(run["_dir"]), entry["id"], "", "authorized_asr", "I can do that", "resolved",
                               "not_in_question", "not_in_question")
        self.assertEqual(done["status"], "resolved")


class Coverage(Workspace):

    def test_five_kinds_are_reported_apart(self):
        run = self.finished_run()
        cov = R.coverage(run, read_json(Path(run["_dir"]) / "reconcile" / "records.json"))
        self.assertEqual(set(cov), {"discovery", "retrieval", "recording_completeness", "extraction", "review_checks"})
        self.assertEqual(cov["retrieval"]["R1"]["retrieved_items"], 8)
        self.assertTrue(cov["recording_completeness"]["R1"]["abrupt_ending"])
        self.assertEqual(cov["extraction"]["R1"]["inventory_chunks"], "1/1")

    def test_discovery_statement_follows_the_method(self):
        run = self.dev_run()
        for method, phrase in (("explicit_ids", "No search for other relevant calls"),
                               ("name_query", "other relevant calls may exist"),
                               ("full_window_listing", "only partly covered")):
            run["discovery"]["method"] = method
            self.assertIn(phrase, R.coverage(run)["discovery"]["statement"])
        run["discovery"]["exhausted"] = True
        self.assertIn("Every recording in the window", R.coverage(run)["discovery"]["statement"])

    def test_readout_is_built_from_the_records(self):
        run = self.finished_run()
        out = Path(run["_dir"]) / "out"
        manager = (out / "manager_readout.md").read_text(encoding="utf-8")
        audit = (out / "audit_record.md").read_text(encoding="utf-8")
        record = read_json(out / "evidence_record.json")
        self.assertEqual(len(record["records"]), 4)
        self.assertIn("R1 T0007", audit)
        self.assertIn("ends mid-sentence", manager)
        self.assertNotIn("https://", manager + audit)
        for rid in ("A-001", "A-002", "P-001", "Q-001"):
            self.assertIn(rid, audit)

    def test_usage_records_only_what_was_observed(self):
        run = self.dev_run()
        O.usage_add(run, "inventory", calls=1, tokens=5200, retries=0)
        O.usage_add(run, "review", review_minutes=6.5)
        summary = O.usage_summary(E.load_run(run["_dir"]))
        self.assertEqual((summary["totals"]["tokens"], summary["totals"]["review_minutes"]), (5200, 6.5))
        self.assertIn("not visible", summary["note"])


class Pilot(Workspace):

    def test_sample_and_report(self):
        run = self.finished_run()
        sample = O.pilot_sample("t-dev", seed=3, rate=1.0)
        self.assertEqual(len(sample["items"]), 4)
        self.assertTrue({i["stratum"] for i in sample["items"]} <= {"flagged", "unflagged_sample"})
        for item, verdict in zip(sample["items"], ("correct", "corrected", "correct", "correct")):
            O.pilot_log("t-dev", run["run_id"], item["record"], item["stratum"], verdict, 2.0, "Dana Reviewer")
        report = O.pilot_report("t-dev")
        self.assertEqual(report["reviewed"], 4)
        total = sum(s["needing_correction"] for s in report["strata"].values())
        self.assertEqual(total, 1)
        for stratum in report["strata"].values():
            if stratum["reviewed"]:
                self.assertEqual(len(stratum["ci95"]), 2)
        self.assertEqual(O.pilot_sample("t-dev", seed=3, rate=1.0)["items"], [])

    def test_bad_verdict_is_refused(self):
        self.new_env()
        with self.assertRaises(MxError):
            O.pilot_log("t-dev", "run", "A-001", "flagged", "fine", 1.0, "Dana Reviewer")


class Research(Workspace):

    ENTRY = {"title": "A test paper", "kind": "new_research", "task_measured": "action item recall", "dataset": "not reported",
             "denominator": "120 meetings", "metric": "recall", "comparison_conditions": "single pass against two passes",
             "publication_status": "preprint", "limitations": "one domain", "implication": "worth an experiment",
             "decision": "experiment_proposed"}

    def test_entry_needs_every_field(self):
        entry = dict(self.ENTRY)
        del entry["denominator"]
        with self.assertRaises(MxError):
            O.research_add(entry)

    def test_promotion_needs_a_benchmark_result(self):
        entry = dict(self.ENTRY, decision="promoted")
        with self.assertRaises(MxError):
            O.research_add(entry)
        result = self.tmp / "scores.json"
        result.write_text("{}", encoding="utf-8")
        self.assertEqual(O.research_add(dict(entry, benchmark_result=str(result)))["decision"], "promoted")

    def test_no_change_is_a_valid_decision(self):
        O.research_add(dict(self.ENTRY, decision="no_change_warranted"))
        titles = [row["title"] for row in O.research_list()]
        self.assertIn("A test paper", titles)
        self.assertGreater(len(titles), 1)


class TimeZones(unittest.TestCase):

    def test_offsets_follow_the_date(self):
        winter = O.tz_convert("2026-01-15T12:00", "America/Chicago", ["America/Los_Angeles", "Africa/Cairo"])
        self.assertEqual([c["value"] for c in winter["conversions"]], ["2026-01-15T10:00", "2026-01-15T20:00"])
        spring = O.tz_convert("2026-03-20T12:00", "America/Chicago", ["Africa/Cairo"])
        self.assertEqual(spring["conversions"][0]["value"], "2026-03-20T19:00")

    def test_date_shift_is_reported(self):
        out = O.tz_convert("2026-07-15T20:00", "America/Chicago", ["Africa/Cairo"])
        self.assertEqual((out["conversions"][0]["value"], out["conversions"][0]["date_shift_days"]), ("2026-07-16T04:00", 1))

    def test_bad_zone_is_refused(self):
        with self.assertRaises(MxError):
            O.tz_convert("2026-07-15T20:00", "Mars/Olympus", ["Africa/Cairo"])


if __name__ == "__main__":
    unittest.main()
