"""Record validation: evidence, state rules, dates, sites, quantities, changes and final dispositions."""

import copy
import json
import unittest
from pathlib import Path

from support import REC, Workspace, page
from mxlib import plaud as P
from mxlib import validate as V
from mxlib.util import read_json, write_json


def cell(value, *evidence, **extra):
    out = {"value": value, "basis": "transcript" if evidence else "not_stated"}
    if evidence:
        out["evidence"] = list(evidence)
    out.update(extra)
    return out


class Final(Workspace):
    """Each test breaks one thing in the reference records and expects one error code."""

    def setUp(self):
        super().setUp()
        self.run_ = self.dev_run()
        self.write_passes(self.run_)
        self.doc = self.reference(self.run_, "records")

    def codes(self, doc=None, dispositions=None):
        return self.final_codes(self.run_, doc if doc is not None else self.doc, dispositions)

    def expect(self, code):
        exit_code, errors = self.codes()
        self.assertEqual(exit_code, 1)
        self.assertIn(code, errors)

    def test_reference_records_pass(self):
        self.assertEqual(self.codes(), (0, set()))

    # Mechanical evidence

    def test_quote_with_changed_case(self):
        self.doc["evidence"]["E4"]["quote"] = "i will ask the vendor to confirm a technician."
        self.expect("QUOTE_ALTERED")

    def test_invented_quote(self):
        self.doc["evidence"]["E7"]["quote"] = "The vendor confirmed the technician."
        self.expect("QUOTE_MISMATCH")

    def test_missing_turn(self):
        self.doc["evidence"]["E4"]["turn"] = "T0099"
        self.expect("TURN_MISSING")

    def test_unknown_recording(self):
        self.doc["evidence"]["E4"]["rec"] = "R7"
        self.expect("SOURCE_MISSING")

    def test_wrong_speaker(self):
        self.doc["evidence"]["E4"]["speaker"] = "Speaker 2"
        self.expect("SPEAKER_MISMATCH")

    def test_timestamp_outside_the_turn(self):
        self.doc["evidence"]["E4"]["ts"] = 999999
        self.expect("TIMESTAMP_BOUNDS")

    def test_ellipsis_quote_must_keep_order(self):
        self.doc["evidence"]["E6"]["quote"] = "this morning ... I sent the request"
        self.expect("QUOTE_MISMATCH")

    def test_field_without_evidence(self):
        del self.record(self.doc, "A-002")["fields"]["owner"]["evidence"]
        self.expect("NO_EVIDENCE")

    def test_missing_support_verdict(self):
        del self.record(self.doc, "A-001")["fields"]["owner"]["support"]
        self.expect("SUPPORT_MISSING")

    def test_unsupported_verdict_blocks(self):
        self.record(self.doc, "A-001")["fields"]["execution"]["support"] = {"verdict": "unsupported"}
        self.expect("UNSUPPORTED")

    def test_partial_support_must_be_routed(self):
        record = self.record(self.doc, "A-002")
        record["fields"]["acceptance"]["support"] = {"verdict": "partial", "note": "The reply is brief."}
        self.expect("PARTIAL_NOT_ROUTED")
        record["review"] = {"state": "unresolved_field", "fields": ["acceptance"]}
        self.assertEqual(self.codes(), (0, set()))

    def test_review_field_takes_either_spelling(self):
        record = self.record(self.doc, "A-002")
        record["fields"]["acceptance"]["support"] = {"verdict": "partial", "note": "The reply is brief."}
        record["review"] = {"state": "unresolved_field", "fields": ["fields.acceptance"]}
        self.assertEqual(self.codes(), (0, set()))

    def test_review_field_must_exist(self):
        self.record(self.doc, "A-002")["review"] = {"state": "unresolved_field", "fields": ["acceptence"]}
        self.expect("REVIEW")

    def test_partial_date_must_be_routed(self):
        record = self.record(self.doc, "A-002")
        role = record["dates"][0]["role"]
        record["dates"][0]["support"] = {"verdict": "partial", "note": "The week is not stated."}
        self.expect("PARTIAL_NOT_ROUTED")
        record["review"] = {"state": "unresolved_field", "fields": [f"dates:{role}"]}
        self.assertEqual(self.codes(), (0, set()))

    def test_unsupported_date_blocks(self):
        self.record(self.doc, "A-002")["dates"][0]["support"] = {"verdict": "unsupported"}
        self.expect("UNSUPPORTED")

    def test_date_risk_needs_a_note(self):
        self.record(self.doc, "A-002")["dates"][0]["support"] = {"verdict": "supports", "risk": "speculation"}
        self.expect("RISK_NOTE")

    def test_named_risk_needs_a_note(self):
        self.record(self.doc, "A-001")["fields"]["execution"]["support"] = {"verdict": "supports", "risk": "third_party_report"}
        self.expect("RISK_NOTE")

    def test_access_material_fails_the_run(self):
        self.record(self.doc, "Q-001")["statement"] += " Audio: https://x.example/a.mp3?X-Amz-Signature=abcdef&Expires=1700000000"
        self.expect("SECRET")

    def test_wrong_run_id(self):
        self.doc["run_id"] = "20200101-000000-aaaa"
        self.expect("ISOLATION")

    def test_schema_rejects_unknown_keys(self):
        self.record(self.doc, "A-001")["confidence"] = 0.9
        self.expect("SCHEMA")

    # Context and identity

    def test_context_pack_cannot_supply_a_fact(self):
        self.record(self.doc, "A-002")["fields"]["execution"] = {"value": "in_progress", "basis": "context_pack"}
        self.expect("CONTEXT_OVERREACH")

    def test_value_asserted_without_evidence(self):
        self.record(self.doc, "A-002")["fields"]["execution"] = {"value": "in_progress", "basis": "not_stated"}
        self.expect("UNSUPPORTED_VALUE")

    def test_owner_from_an_unresolved_speaker(self):
        self.doc["speakers"]["R1"]["Speaker 1"] = {"person": None, "basis": "unknown"}
        self.expect("OWNER_UNRESOLVED_SPEAKER")

    def test_named_owner_must_be_named_in_the_words(self):
        owner = self.record(self.doc, "A-002")["fields"]["owner"]
        owner.update(value="Jordan", identity="named_in_speech")
        owner.pop("speaker", None)
        owner.pop("person_id", None)
        self.expect("OWNER_NOT_IN_EVIDENCE")

    def test_unnamed_owner_needs_a_reason(self):
        self.record(self.doc, "A-002")["fields"]["owner"] = {"value": None, "basis": "not_stated", "identity": "unknown"}
        self.expect("UNKNOWN_REASON")

    def test_generic_label_names_nobody(self):
        self.doc["speakers"]["R1"]["Speaker 2"] = {"person": "Speaker 2", "basis": "plaud_label"}
        self.expect("SPEAKER_BASIS")

    def test_self_identification_must_say_the_name(self):
        self.doc["speakers"]["R1"]["Speaker 1"]["evidence"] = ["E3"]
        self.expect("SPEAKER_BASIS")

    # State rules

    def test_inquiry_needs_its_outcome(self):
        del self.record(self.doc, "A-001")["links"]
        self.expect("INQUIRY_OUTCOME")

    def test_sending_a_request_does_not_confirm_the_outcome(self):
        fields = self.record(self.doc, "P-001")["fields"]
        fields["state"] = cell("confirmed_reported", "E6", support={"verdict": "supports"})
        fields["acceptance"] = cell("accepted", "E6", support={"verdict": "supports"})
        self.expect("INQUIRY_CLOSES_OUTCOME")

    def test_transcript_cannot_close_an_action(self):
        self.record(self.doc, "A-001")["fields"]["lifecycle"] = cell("closed", "E6", support={"verdict": "supports"})
        exit_code, errors = self.codes()
        self.assertEqual(exit_code, 1)
        self.assertTrue({"CLOSURE", "BEYOND_TRANSCRIPT"} <= errors)

    def test_transcript_cannot_verify_completion(self):
        self.record(self.doc, "A-001")["fields"]["verification"] = cell("supporting_artifact_checked", "E6",
                                                                        support={"verdict": "supports"})
        self.expect("BEYOND_TRANSCRIPT")

    def test_reported_completion_keeps_its_report_level(self):
        self.record(self.doc, "A-001")["fields"]["verification"] = {"value": "none", "basis": "not_stated"}
        self.expect("STATE")

    def test_request_and_acceptance_need_different_words(self):
        self.record(self.doc, "A-002")["fields"]["acceptance"]["evidence"] = ["E8"]
        self.expect("ACCEPTANCE")

    def test_commitment_needs_acceptance(self):
        fields = self.record(self.doc, "A-002")["fields"]
        fields["speech_act"]["value"] = "commitment"
        fields["acceptance"] = {"value": "not_evidenced", "basis": "not_stated"}
        self.expect("STATE")

    def test_action_needs_done_when(self):
        del self.record(self.doc, "A-002")["done_when"]
        self.expect("DONE_WHEN")

    def test_blocked_action_names_its_blocker(self):
        self.record(self.doc, "A-002")["fields"]["execution"] = cell("blocked", "E9", support={"verdict": "supports"})
        self.expect("STATE")

    def test_answered_question_cites_the_answer(self):
        self.record(self.doc, "Q-001")["fields"]["answer_state"]["value"] = "answered"
        self.expect("ANSWER")

    def test_link_to_a_missing_record(self):
        self.record(self.doc, "A-001")["links"]["outcome"] = "P-009"
        self.expect("LINK")

    def test_compound_deliverable_raises_a_lint(self):
        self.record(self.doc, "A-002")["fields"]["deliverable"]["value"] = "Send the cut sheet and schedule the install"
        exit_code, errors = self.codes()
        self.assertEqual(exit_code, 1)
        self.assertIn("LINT_OPEN", errors)
        items = read_json(Path(self.run_["_dir"]) / "reconcile" / "review_items.json")
        lint = next(item for item in items["lints"] if item["code"] == "COMPOUND")
        disp = self.reference(self.run_, "dispositions")
        disp["lints"] = [{"id": lint["id"], "verdict": "stands", "note": "One deliverable in two steps."}]
        self.assertEqual(self.codes(dispositions=disp)[0], 0)

    def test_hedged_commitment_raises_a_lint(self):
        self.doc["evidence"]["E9"]["quote"] = "I can do that."
        fields = self.record(self.doc, "Q-001")["fields"]
        fields["answer_state"] = cell("answered", "E11", support={"verdict": "supports"})
        fields["answer"] = cell("Unknown", "E11", support={"verdict": "supports"})
        self.codes()
        items = read_json(Path(self.run_["_dir"]) / "reconcile" / "review_items.json")
        self.assertIn("HEDGED", {item["code"] for item in items["lints"]})

    # Dates and sites

    def test_relative_date_is_not_silently_resolved(self):
        self.record(self.doc, "A-002")["dates"][0]["normalized"] = "2026-12-10"
        self.expect("DATE")

    def test_rule_date_waits_for_its_anchor(self):
        date = self.record(self.doc, "A-002")["dates"][0]
        date.update(normalized="2026-12-10", rule="two days after the survey", resolution_basis="assumed survey date")
        self.expect("DATE_RULE")

    def test_original_wording_must_be_quoted(self):
        self.record(self.doc, "A-002")["dates"][0]["original"] = "by Friday"
        self.expect("DATE_ORIGINAL")

    def test_unknown_date_type(self):
        self.record(self.doc, "A-002")["dates"][0]["date_type"] = "go_live"
        self.expect("DATE_TYPE")

    def test_profile_date_types_are_accepted(self):
        self.record(self.doc, "A-002")["dates"][0]["date_type"] = "vendor_eta"
        self.assertEqual(self.codes(), (0, set()))

    def test_clock_time_needs_a_zone(self):
        date = self.record(self.doc, "A-002")["dates"][0]
        date.update(normalized="2026-12-10T15:00", precision="datetime", tz_basis="unstated")
        self.expect("DATE_TZ")

    def test_conversion_is_recomputed(self):
        date = self.record(self.doc, "A-002")["dates"][0]
        date.update(normalized="2026-12-10T15:00", precision="datetime", tz_basis="America/Chicago",
                    conversions=[{"tz": "America/Los_Angeles", "value": "2026-12-10T14:00"}])
        self.expect("DATE_TZ")
        date["conversions"] = [{"tz": "America/Los_Angeles", "value": "2026-12-10T13:00"},
                               {"tz": "Africa/Cairo", "value": "2026-12-10T23:00"}]
        self.assertEqual(self.codes(), (0, set()))

    def test_verified_site_needs_a_known_store(self):
        self.record(self.doc, "A-001")["sites"][0]["store_id"] = "9999"
        self.expect("SITE_UNVERIFIED")

    def test_site_must_be_spoken(self):
        self.record(self.doc, "A-001")["sites"][0]["as_spoken"] = "Cedar Rapids"
        self.expect("SITE_AS_SPOKEN")

    # Inventory dispositions and removals

    def test_every_inventory_item_needs_a_disposition(self):
        disp = self.reference(self.run_, "dispositions")
        disp["inventory"] = disp["inventory"][1:]
        exit_code, errors = self.codes(dispositions=disp)
        self.assertEqual((exit_code, errors), (1, {"INVENTORY"}))

    def test_added_cannot_name_a_draft_record(self):
        disp = self.reference(self.run_, "dispositions")
        disp["inventory"][0]["disposition"] = "added"
        self.assertIn("INVENTORY", self.codes(dispositions=disp)[1])

    def test_resolved_later_needs_later_evidence(self):
        disp = self.reference(self.run_, "dispositions")
        disp["inventory"][1] = {"id": "U-002", "disposition": "resolved_later", "evidence": ["E1"], "note": "Settled early."}
        self.assertIn("INVENTORY", self.codes(dispositions=disp)[1])

    def test_dropped_draft_record_needs_a_reason(self):
        self.doc["records"] = [r for r in self.doc["records"] if r["id"] != "Q-001"]
        disp = self.reference(self.run_, "dispositions")
        disp["inventory"][1] = {"id": "U-002", "disposition": "insufficient_support", "note": "Dropped for the test."}
        exit_code, errors = self.codes(dispositions=disp)
        self.assertEqual((exit_code, errors), (1, {"REMOVED"}))
        disp["removed"] = [{"id": "Q-001", "reason": "unsupported", "note": "Dropped for the test."}]
        self.assertEqual(self.codes(dispositions=disp), (0, set()))

    def test_stage_benefit_counts_changes(self):
        self.record(self.doc, "Q-001")["statement"] = "Nobody could say whether the network closet has power."
        self.codes()
        benefit = read_json(Path(self.run_["_dir"]) / "checks" / "final.json")["stage_benefit"]
        self.assertEqual(benefit["changed_from_draft"], ["Q-001"])

    def test_render_refuses_unvalidated_records(self):
        self.record(self.doc, "A-001")["fields"]["owner"].pop("support")
        self.codes()
        code, _out, err = self.mx("render", "--run", self.run_["_dir"])
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", err)

    def test_render_refuses_records_edited_after_validation(self):
        self.assertEqual(self.codes()[0], 0)
        self.record(self.doc, "Q-001")["statement"] = "An edit made after the final check."
        self.write_final(self.run_, self.doc)
        self.assertEqual(self.mx("render", "--run", self.run_["_dir"])[0], 2)

    def test_a_pass_edited_after_seeding_is_caught(self):
        path = Path(self.run_["_dir"]) / "passes" / "draft.json"
        draft = read_json(path)
        draft["notes"] = ["A late edit to the draft."]
        write_json(path, draft)
        self.expect("PASS_CHANGED")
        self.assertEqual(self.mx("reconcile-prepare", "--run", self.run_["_dir"])[0], 0)
        self.assertEqual(self.codes(), (0, set()))

    def test_reviewer_notes_reach_the_outputs(self):
        self.doc["notes"] = ["The recording starts mid-topic."]
        record = self.record(self.doc, "Q-001")
        record["review"] = {"state": "unresolved_field", "fields": ["answer_state"], "note": "A cut-off reply follows the question."}
        self.assertEqual(self.codes(), (0, set()))
        self.assertEqual(self.mx("render", "--run", self.run_["_dir"])[0], 0)
        out = Path(self.run_["_dir"]) / "out"
        evidence = read_json(out / "evidence_record.json")
        self.assertEqual(evidence["notes"], ["The recording starts mid-topic."])
        self.assertIn("hash", evidence["rendered_with"])
        audit = (out / "audit_record.md").read_text(encoding="utf-8")
        self.assertIn("The recording starts mid-topic.", audit)
        self.assertIn("Review note: A cut-off reply follows the question.", audit)
        self.assertIn("1 note(s)", (out / "manager_readout.md").read_text(encoding="utf-8"))
        held = [q for q in evidence["review_queue"] if q["target"] == "Q-001" and q["field"] == "answer_state"]
        self.assertEqual(len(held), 1)
        self.assertIn("A cut-off reply follows the question.", held[0]["question"])

    def test_a_partial_field_is_queued_once(self):
        self.assertEqual(self.codes(), (0, set()))
        self.assertEqual(self.mx("render", "--run", self.run_["_dir"])[0], 0)
        queue = read_json(Path(self.run_["_dir"]) / "out" / "review_queue.json")
        for record in self.doc["records"]:
            review = record.get("review") or {}
            for name in review.get("fields") or []:
                hits = [q for q in queue if q["target"] == record["id"] and name.split(".")[-1] in (q["field"] or "").split(",")]
                self.assertLessEqual(len([q for q in hits if "held for review" in q["question"]]), 1)


SEGMENTS = [
    ("Speaker 1", "This is Sam. I will send the wiring plan to the vendor by March 3."),
    ("Speaker 2", "This is Lee. We need at least four terminals at the counter."),
    ("Speaker 1", "Actually, move the wiring plan to March 10."),
    ("Speaker 2", "Lee will take the wiring plan instead of Sam."),
    ("Speaker 1", "Cancel the wiring plan for now."),
    ("Speaker 2", "The install is on the ninth."),
    ("Speaker 1", "No, the install is on the twelfth."),
]


class Changes(Workspace):
    """Change events, quantities and conflicts on a transcript written for the purpose."""

    def setUp(self):
        super().setUp()
        self.run_ = self.open_run()
        segs = [{"segment_uid": f"{REC}_{i:04d}", "start_time": i * 6000, "end_time": i * 6000 + 5000, "content": text,
                 "speaker": who, "original_speaker": who} for i, (who, text) in enumerate(SEGMENTS)]
        path = self.tmp / "custom.json"
        path.write_text(json.dumps(page(segs)), encoding="utf-8")
        P.ingest_file(self.run_, path, "tool_result_file")
        P.pin(self.run_, REC, "transaction")
        self.doc = {
            "schema": "mx.records/1", "stage": "draft", "run_id": self.run_["run_id"],
            "environment_id": self.run_["environment_id"], "chunks_processed": {"R1": ["C01"]},
            "speakers": {"R1": {"Speaker 1": {"person": "Sam", "basis": "self_identified", "evidence": ["E1"]},
                                "Speaker 2": {"person": "Lee", "basis": "self_identified", "evidence": ["E2"]}}},
            "evidence": {
                "E1": {"rec": "R1", "turn": "T0001", "quote": "This is Sam."},
                "E2": {"rec": "R1", "turn": "T0002", "quote": "This is Lee."},
                "E3": {"rec": "R1", "turn": "T0001", "quote": "I will send the wiring plan to the vendor by March 3."},
                "E4": {"rec": "R1", "turn": "T0002", "quote": "We need at least four terminals at the counter."},
                "E5": {"rec": "R1", "turn": "T0003", "quote": "move the wiring plan to March 10"},
                "E6": {"rec": "R1", "turn": "T0004", "quote": "Lee will take the wiring plan instead of Sam."},
                "E7": {"rec": "R1", "turn": "T0005", "quote": "Cancel the wiring plan for now."},
                "E8": {"rec": "R1", "turn": "T0006", "quote": "The install is on the ninth."},
                "E9": {"rec": "R1", "turn": "T0007", "quote": "No, the install is on the twelfth."},
            },
            "records": [{
                "id": "A-001", "type": "action", "kind": "deliverable",
                "statement": "Sam sends the wiring plan to the vendor.",
                "done_when": "The vendor has the wiring plan.",
                "fields": {
                    "deliverable": cell("Send the wiring plan to the vendor", "E3"),
                    "owner": cell("Sam", "E3", speaker="Speaker 1", identity="speaker_resolved"),
                    "speech_act": cell("commitment", "E3"), "assignment": cell("self", "E3"),
                    "acceptance": cell("accepted", "E3"), "condition": cell("none"),
                    "execution": cell("not_evidenced"), "lifecycle": cell("active"), "verification": cell("none"),
                },
                "dates": [{"role": "due", "date_type": "deadline", "original": "March 10", "normalized": None,
                           "precision": "day", "tz_basis": "unstated", "ambiguity": "No year was spoken.", "evidence": ["E5"]}],
            }],
            "changes": [{"id": "C-001", "target": "A-001", "type": "reschedule", "fields": ["dates:due"],
                         "before": "March 3", "after": "March 10", "original_evidence": ["E3"], "changing_evidence": ["E5"]}],
        }

    def codes(self):
        report = V.validate_records(self.run_, self.doc, "draft")
        return {e["code"] for e in report.errors}

    def test_reschedule_passes(self):
        self.assertEqual(self.codes(), set())

    def test_reschedule_cannot_change_the_owner(self):
        self.doc["changes"][0]["fields"].append("fields.owner")
        self.assertEqual(self.codes(), {"CHANGE_SCOPE"})

    def test_change_keeps_both_sides(self):
        del self.doc["changes"][0]["original_evidence"]
        self.assertEqual(self.codes(), {"CHANGE"})

    def test_changing_evidence_comes_later(self):
        change = self.doc["changes"][0]
        change["original_evidence"], change["changing_evidence"] = ["E5"], ["E3"]
        self.assertEqual(self.codes(), {"CHANGE_ORDER"})

    def test_change_names_an_existing_date_role(self):
        self.doc["changes"][0]["fields"] = ["dates:eta"]
        self.assertEqual(self.codes(), {"CHANGE"})

    def test_reassignment_drops_the_old_acceptance(self):
        record = self.doc["records"][0]
        record["fields"]["owner"] = cell("Lee", "E6", identity="named_in_speech")
        self.doc["changes"].append({"id": "C-002", "target": "A-001", "type": "reassignment", "fields": ["fields.owner"],
                                    "before": "Sam", "after": "Lee", "original_evidence": ["E3"], "changing_evidence": ["E6"]})
        self.assertEqual(self.codes(), {"CHANGE_SCOPE"})
        record["fields"]["acceptance"] = cell("not_evidenced")
        record["fields"]["speech_act"] = cell("assignment", "E6")
        record["fields"]["assignment"] = cell("by_other", "E6")
        self.assertEqual(self.codes(), set())

    def test_reassignment_must_match_the_record(self):
        self.doc["changes"].append({"id": "C-002", "target": "A-001", "type": "reassignment", "fields": ["fields.owner"],
                                    "before": "Sam", "after": "Lee", "original_evidence": ["E1"], "changing_evidence": ["E6"]})
        self.assertIn("CHANGE", self.codes())

    def test_cancellation_sets_the_lifecycle(self):
        self.doc["changes"].append({"id": "C-002", "target": "A-001", "type": "cancellation", "fields": ["fields.lifecycle"],
                                    "original_evidence": ["E3"], "changing_evidence": ["E7"]})
        self.assertEqual(self.codes(), {"CHANGE"})
        self.doc["records"][0]["fields"]["lifecycle"] = cell("canceled", "E7")
        self.assertEqual(self.codes(), set())

    def test_conflict_keeps_both_assertions(self):
        milestone = {
            "id": "M-001", "type": "milestone", "statement": "The install date is disputed.",
            "fields": {"claim": cell("The install date", "E8"), "milestone_type": cell("installation", "E8"),
                       "status": cell("unknown")},
            "dates": [{"role": "milestone", "date_type": "install_window", "original": "the ninth", "normalized": None,
                       "precision": "day", "evidence": ["E8"]}],
            "review": {"state": "conflicting_evidence", "fields": ["dates"]},
        }
        self.doc["records"].append(milestone)
        conflict = {"id": "C-002", "target": "M-001", "type": "unresolved_conflict", "fields": ["dates:milestone"],
                    "competing": [{"value": "the ninth", "evidence": ["E8"], "asserted_by": "Speaker 2"}]}
        self.doc["changes"].append(conflict)
        self.assertEqual(self.codes(), {"CHANGE"})
        conflict["competing"].append({"value": "the twelfth", "evidence": ["E9"], "asserted_by": "Speaker 1"})
        self.assertEqual(self.codes(), set())
        milestone["review"] = {"state": "ready_for_review"}
        self.assertEqual(self.codes(), {"CHANGE"})

    def test_milestone_type_comes_from_the_profile(self):
        self.doc["records"].append({
            "id": "M-001", "type": "milestone", "statement": "The install is on the ninth.",
            "fields": {"claim": cell("The install date", "E8"), "milestone_type": cell("go_live", "E8"), "status": cell("unknown")}})
        self.assertEqual(self.codes(), {"MILESTONE_TYPE"})

    def test_confirmed_milestone_names_who_confirmed(self):
        self.doc["records"].append({
            "id": "M-001", "type": "milestone", "statement": "The install is on the ninth.",
            "fields": {"claim": cell("The install date", "E8"), "milestone_type": cell("installation", "E8"),
                       "status": cell("confirmed", "E8")}})
        self.assertEqual(self.codes(), {"CONFIRMED_BY"})

    def test_blocker_names_the_step_it_prevents(self):
        self.doc["records"].append({
            "id": "I-001", "type": "issue", "statement": "The counter needs four terminals.",
            "fields": {"issue": cell("Terminal count at the counter", "E4"), "class": cell("blocker", "E4"), "state": cell("open")}})
        self.assertEqual(self.codes(), {"BLOCKER_BASIS"})

    def test_spoken_bound_is_kept(self):
        record = self.doc["records"][0]
        record["quantities"] = [{"original": "at least four", "operator": "=", "value": 4, "unit": "terminals", "evidence": ["E4"]}]
        self.assertEqual(self.codes(), {"QUANTITY_OPERATOR"})
        record["quantities"][0]["operator"] = ">="
        self.assertEqual(self.codes(), set())

    def test_quantity_wording_must_be_quoted(self):
        self.doc["records"][0]["quantities"] = [{"original": "at least six", "operator": ">=", "value": 6, "evidence": ["E4"]}]
        self.assertEqual(self.codes(), {"QUANTITY_ORIGINAL"})

    def test_speaker_label_is_local_to_its_recording(self):
        doc = copy.deepcopy(self.doc)
        doc["evidence"]["E1"]["rec"] = "R2"
        codes = {e["code"] for e in V.validate_records(self.run_, doc, "draft").errors}
        self.assertTrue({"SOURCE_MISSING", "SPEAKER_CROSS_RECORDING"} <= codes)


class LaterMentions(unittest.TestCase):
    """The search for later turns that may change a record."""

    SITE = [{"store_id": "9002", "name": "Birch Lane", "as_spoken": "Birch Lane", "match": "verified", "evidence": ["E1"]}]

    def snaps(self, *later):
        texts = ["First, Birch Lane.", "The kiosk stands shipped.", "The install is set for the fourteenth.",
                 "The menu import is finished.", "The staff still have to be retrained."] + list(later)
        order = [f"T{i + 1:04d}" for i in range(len(texts))]
        return {"R1": {"order": order, "turns": {t: {"text": x, "speaker": "Speaker 1"} for t, x in zip(order, texts)}}}

    def doc(self, sites=None):
        claims = ["The kiosk stands shipped", "The install is set for the fourteenth", "The menu import is finished",
                  "The staff still have to be retrained"]
        evidence = {"E1": {"rec": "R1", "turn": "T0001", "quote": "Birch Lane"}}
        records = []
        for i, claim in enumerate(claims):
            evidence[f"E{i + 2}"] = {"rec": "R1", "turn": f"T{i + 2:04d}", "quote": claim}
            records.append({"id": f"M-{i + 1:03d}", "type": "milestone", "statement": claim,
                            "sites": copy.deepcopy(self.SITE if sites is None else sites[i]),
                            "fields": {"claim": cell(claim, f"E{i + 2}")}})
        return {"evidence": evidence, "records": records, "changes": []}

    def found(self, doc, snaps):
        from mxlib.reconcile import later_mentions
        return {(c["record"], c["turn"]) for c in later_mentions(doc, snaps)}

    def test_a_site_every_record_shares_does_not_flag_alone(self):
        found = self.found(self.doc(), self.snaps("One more note for Birch Lane, the parking lot is being repaved."))
        self.assertEqual(found, set())

    def test_shared_site_with_a_date_word_flags(self):
        found = self.found(self.doc(), self.snaps("Birch Lane is now the eighteenth."))
        self.assertEqual({turn for _, turn in found}, {"T0006"})
        self.assertIn(("M-002", "T0006"), found)

    def test_shared_site_with_a_correction_word_flags(self):
        found = self.found(self.doc(), self.snaps("Actually, hold everything at Birch Lane for now."))
        self.assertIn(("M-001", "T0006"), found)

    def test_shared_site_with_one_record_term_flags_that_record(self):
        found = self.found(self.doc(), self.snaps("The Birch Lane install needs a second crew, I hear."))
        self.assertEqual(found, {("M-002", "T0006")})

    def test_a_site_one_record_names_flags_alone(self):
        other = [{"store_id": "9003", "name": "Oak Hollow", "as_spoken": "Oak Hollow", "match": "verified", "evidence": ["E1"]}]
        doc = self.doc(sites=[self.SITE, self.SITE, self.SITE, other])
        found = self.found(doc, self.snaps("Oak Hollow has a new manager starting in the spring."))
        self.assertEqual(found, {("M-004", "T0006")})


if __name__ == "__main__":
    unittest.main()
