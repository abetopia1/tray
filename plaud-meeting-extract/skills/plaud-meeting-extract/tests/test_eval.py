"""The scorer, release gates, comparisons, perturbations and the benchmark lock."""

import copy
import json
import unittest
from pathlib import Path

from support import DEV, SKILL, Workspace
import mx_eval as EV
from mxlib.util import read_json, wilson, write_json


def rates(loaded, doc, inventory=None):
    return {m: e["rate"] for m, e in EV.summarize([EV.score_case(loaded, doc, inventory)]).items()}


class Scoring(unittest.TestCase):

    def setUp(self):
        self.loaded = EV.load_case(DEV)
        self.doc = EV.synthesize(self.loaded)

    def by_label(self, word):
        return next(r for r in self.doc["records"] if word in r["statement"])

    def test_gold_labels_are_well_formed(self):
        self.assertEqual(EV.lint_gold(self.loaded), [])

    def test_records_the_gold_describes_score_perfectly(self):
        for metric, rate in rates(self.loaded, self.doc).items():
            self.assertEqual(rate, 0.0 if metric in EV.BAD else 1.0, metric)

    def test_missing_record_lowers_recall(self):
        self.doc["records"] = [r for r in self.doc["records"] if "cut sheet" not in r["statement"]]
        got = rates(self.loaded, self.doc)
        self.assertEqual(got["record_recall"], 0.75)
        self.assertEqual(got["record_precision"], 1.0)
        lost = EV.diagnose(self.loaded, self.doc, self.doc, None)
        self.assertEqual([(row["unit"], row["lost_at"]) for row in lost], [("G3", "both passes missed it")])

    def test_stage_diagnosis_blames_reconciliation(self):
        draft = copy.deepcopy(self.doc)
        self.doc["records"] = [r for r in self.doc["records"] if "cut sheet" not in r["statement"]]
        lost = EV.diagnose(self.loaded, self.doc, draft, None)
        self.assertEqual(lost[0]["lost_at"], "reconciliation removed a correct draft record")

    def test_wrong_owner_lowers_owner_precision(self):
        self.by_label("cut sheet")["fields"]["owner"]["value"] = "Priya"
        got = rates(self.loaded, self.doc)
        self.assertEqual(got["named_owner_precision"], 0.5)
        self.assertLess(got["whole_record_correctness"], 1.0)

    def test_closing_an_open_item_is_a_false_closure(self):
        self.by_label("power")["fields"]["answer_state"]["value"] = "answered"
        got = rates(self.loaded, self.doc)
        self.assertGreater(got["false_closure"], 0.0)
        self.assertLess(got["unresolved_recall"], 1.0)

    def test_confirming_the_outcome_misses_the_critical_item(self):
        record = self.by_label("not confirmed")
        record["fields"] = {"dependency": {"value": "Technician", "basis": "transcript", "evidence": ["E1"]},
                            "state": {"value": "confirmed_reported", "basis": "transcript", "evidence": ["E1"]}}
        got = rates(self.loaded, self.doc)
        self.assertEqual(got["critical_unresolved_recall"], 0.0)
        self.assertGreater(got["false_closure"], 0.0)

    def test_invented_commitment_lowers_precision(self):
        extra = copy.deepcopy(self.by_label("cut sheet"))
        extra.update(id="A-009", statement="Priya orders spare cables.")
        extra["fields"].update(speech_act={"value": "commitment", "basis": "transcript", "evidence": ["E1"]},
                               owner={"value": "Priya", "basis": "transcript", "evidence": ["E1"]})
        for cell in extra["fields"].values():
            cell["evidence"] = ["E1"]
        extra["dates"] = []
        self.doc["records"].append(extra)
        got = rates(self.loaded, self.doc)
        self.assertLess(got["accepted_commitment_precision"], 1.0)
        self.assertLess(got["record_precision"], 1.0)
        self.assertEqual(got["record_recall"], 1.0)

    def test_inquiry_must_link_its_outcome(self):
        del self.by_label("asks the vendor")["links"]
        self.assertEqual(rates(self.loaded, self.doc)["link_correctness"], 0.0)

    def test_altered_quote_fails_citation_validity(self):
        self.doc["evidence"]["E1"]["quote"] = "Words nobody said in this turn."
        self.assertLess(rates(self.loaded, self.doc)["mechanical_citation_validity"], 1.0)

    def test_inventory_recall_is_scored_apart(self):
        inventory = {"evidence": {"E1": {"rec": "R1", "turn": "T0007", "quote": "x"}}, "items": [{"evidence": ["E1"]}]}
        self.assertEqual(rates(self.loaded, self.doc, inventory)["inventory_critical_recall"], 1.0)
        inventory["items"] = []
        self.assertEqual(rates(self.loaded, self.doc, inventory)["inventory_critical_recall"], 0.0)

    def test_semantic_support_needs_human_labels(self):
        self.assertNotIn("semantic_support", rates(self.loaded, self.doc))
        labels = {"vendor-technician": {"A-001.owner": True, "A-001.execution": False}}
        tally = EV.score_case(self.loaded, self.doc, None, labels)
        self.assertEqual(tally.counts["semantic_support"], [1, 2])


class Intervals(unittest.TestCase):

    def test_wilson_interval(self):
        self.assertEqual(wilson(0, 0), (None, None))
        low, high = wilson(30, 30)
        self.assertAlmostEqual(low, 0.886, places=3)
        self.assertEqual(high, 1.0)
        low, high = wilson(0, 10)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 0.278, places=3)

    def test_zero_errors_are_not_reported_as_zero_risk(self):
        tally = EV.Tally()
        for _ in range(12):
            tally.add("named_owner_precision", True)
            tally.add("false_closure", False)
        summary = EV.summarize([tally])
        for metric in ("named_owner_precision", "false_closure"):
            self.assertIn("rule of three", summary[metric]["zero_error_note"])
            self.assertIn("25.0%", summary[metric]["zero_error_note"])


class Gates(Workspace):

    def scores(self, name, metrics, **extra):
        path = self.tmp / f"{name}.json"
        body = {"schema": "mx.scores/1", "split": "regression", "bundle": "b1", "benchmark_lock": "l1", "model": name,
                "metrics": metrics}
        body.update(extra)
        write_json(path, body)
        return path

    def metric(self, hit, n):
        low, high = wilson(hit, n)
        return {"numerator": hit, "denominator": n, "rate": hit / n if n else None, "ci95": [low, high]}

    def gate(self, metrics):
        code, out, _err = self.ev("gate", "--scores", self.scores("s", metrics))
        rows = {line.split("|")[1].strip(): line.split("|")[2].strip() for line in out.splitlines()
                if line.startswith("| ") and not line.startswith("| Gate")}
        return code, rows

    def test_every_status(self):
        code, rows = self.gate({
            "accepted_commitment_precision": self.metric(40, 40),
            "named_owner_precision": self.metric(500, 500),
            "critical_unresolved_recall": self.metric(17, 20),
            "mechanical_citation_validity": self.metric(8, 8),
            "false_closure": self.metric(0, 5),
        })
        self.assertEqual(code, 1)
        self.assertEqual(rows["accepted_commitment_precision"], "MET, NOT SHOWN")
        self.assertEqual(rows["named_owner_precision"], "PASSED")
        self.assertEqual(rows["critical_unresolved_recall"], "FAILED")
        self.assertEqual(rows["trap_hits"], "NOT RUN")
        self.assertEqual(rows["adapter_checks"], "NOT RUN")

    def test_small_denominator_is_insufficient(self):
        _code, rows = self.gate({"accepted_commitment_precision": self.metric(5, 5)})
        self.assertEqual(rows["accepted_commitment_precision"], "INSUFFICIENT DATA")

    def test_compare_refuses_two_changes_at_once(self):
        metrics = {"record_recall": self.metric(18, 20)}
        one = self.scores("model-a", metrics)
        two = self.scores("model-b", metrics, bundle="b2")
        code, _out, err = self.ev("compare", "--a", one, "--b", two)
        self.assertEqual(code, 2)
        self.assertIn("configuration bundle", err)
        self.assertEqual(self.ev("compare", "--a", one, "--b", two, "--allow-config-diff")[0], 0)

    def test_compare_reads_overlap(self):
        one = self.scores("model-a", {"record_recall": self.metric(18, 20), "record_precision": self.metric(2, 40)})
        two = self.scores("model-b", {"record_recall": self.metric(19, 20), "record_precision": self.metric(39, 40)})
        code, out, _err = self.ev("compare", "--a", one, "--b", two)
        self.assertEqual(code, 0)
        recall = next(line for line in out.splitlines() if line.startswith("| record_recall"))
        precision = next(line for line in out.splitlines() if line.startswith("| record_precision"))
        self.assertIn("no difference shown", recall)
        self.assertIn("intervals do not overlap", precision)


class Perturbations(Workspace):

    def perturb(self, kind):
        out = self.tmp / kind
        code, text, err = self.ev("perturb", "--case", DEV, "--kind", kind, "--out", out)
        self.assertEqual(code, 0, err)
        return EV.load_case(out), text

    def perfect(self, loaded):
        self.assertEqual(EV.lint_gold(loaded), [])
        for metric, rate in rates(loaded, EV.synthesize(loaded)).items():
            self.assertEqual(rate, 0.0 if metric in EV.BAD else 1.0, metric)

    def test_renamed_speakers_change_nothing(self):
        loaded, _text = self.perturb("rename-speakers")
        self.assertEqual({t["speaker"] for t in loaded["turns"]["R1"]}, {"Speaker 5", "Speaker 6"})
        self.assertEqual(loaded["gold"]["units"], read_json(DEV / "gold.json")["units"])
        self.perfect(loaded)

    def test_inserted_chatter_moves_the_anchors(self):
        loaded, _text = self.perturb("insert-chatter")
        self.assertEqual(len(loaded["turns"]["R1"]), 11)
        before = {t["text"] for t in EV.load_case(DEV)["turns"]["R1"]}
        for unit in loaded["gold"]["units"]:
            for turn in unit["anchors"]["R1"]:
                text = next(t["text"] for t in loaded["turns"]["R1"] if t["turn"] == turn)
                self.assertIn(text, before)
        self.perfect(loaded)

    def test_dropped_evidence_unsets_only_that_field(self):
        loaded, _text = self.perturb("drop-evidence")
        unit = next(u for u in loaded["gold"]["units"] if u["id"] == "G3")
        self.assertEqual((unit["dates"], unit["dates_absent"]), ([], ["due"]))
        self.assertNotIn("Thursday", " ".join(t["text"] for t in loaded["turns"]["R1"]))
        doc = EV.synthesize(loaded)
        self.perfect(loaded)
        record = next(r for r in doc["records"] if "cut sheet" in r["statement"])
        record["dates"] = [{"role": "due", "date_type": "deadline", "original": "Thursday", "normalized": "2026-12-10", "evidence": []}]
        self.assertLess(rates(loaded, doc)["date_correctness"], 1.0)

    def test_perturbed_case_runs_in_its_own_environment(self):
        loaded, _text = self.perturb("rename-speakers")
        self.assertEqual(loaded["case"]["id"], "vendor-technician--rename-speakers")
        self.assertEqual(loaded["case"]["recordings"][0]["id"], "f_dev_vendor_technician_rename_speakers")
        self.assertEqual(loaded["case"]["perturbation"]["of"], "vendor-technician")

    def test_kind_without_a_hint_is_refused(self):
        code, _out, err = self.ev("perturb", "--case", DEV, "--kind", "will-to-might", "--out", self.tmp / "x")
        self.assertEqual(code, 2)
        self.assertIn("no will_to_might hint", err)


class Prepare(Workspace):

    def test_prepare_and_score_the_development_case(self):
        results = self.tmp / "results"
        code, out, err = self.ev("prepare", "--case", DEV, "--results", results, "--model", "test-model")
        self.assertEqual(code, 0, err)
        prepared = read_json(results / "vendor-technician" / "prepared.json")
        self.assertEqual(prepared["adapter"]["abrupt_ending"], {"R1": True})
        run_dir = Path(prepared["run_dir"])
        run = {"run_id": run_dir.name, "environment_id": prepared["env_id"], "_dir": str(run_dir)}
        self.write_passes(run)
        self.assertEqual(self.final_codes(run), (0, set()))
        code, out, err = self.ev("score", "--results", results, "--split", "dev", "--model", "test-model")
        self.assertEqual(code, 0, err)
        scores = read_json(results / "scores-dev.json")
        self.assertEqual(scores["cases_scored"], 1)
        self.assertEqual(scores["metrics"]["record_recall"]["rate"], 1.0)
        self.assertEqual(scores["metrics"]["false_closure"]["rate"], 0.0)
        self.assertEqual(scores["metrics"]["adapter_checks"]["rate"], 1.0)
        self.assertIsNone(scores["metrics"]["semantic_support"]["rate"])
        self.assertEqual(scores["stage_benefit"]["per_case"][0]["draft_records"], 4)
        self.assertEqual(scores["stage_diagnosis"], [])


class Lock(unittest.TestCase):

    def test_no_regression_text_in_a_prompt(self):
        self.assertEqual(EV.separation_problems(), [])

    def test_every_case_has_clean_labels(self):
        for split in ("dev", "regression"):
            for case_dir in EV.list_cases(split):
                loaded = EV.load_case(case_dir)
                self.assertEqual(EV.lint_gold(loaded), [], loaded["case"]["id"])

    def test_regression_set_holds_the_named_cases(self):
        names = {p.name for p in EV.list_cases("regression")}
        self.assertEqual(len(names), 24)
        for name in ("inquiry-vs-outcome", "late-reversal-final-chunk", "embedded-instruction", "no-commitments",
                     "source-changed-mid-pagination", "carryover-silence", "scope-employer-vs-project"):
            self.assertIn(name, names)

    def test_lock_matches_the_files(self):
        locked = read_json(SKILL / "benchmark" / "lock.json")
        self.assertEqual(locked.get("hash"), EV._lock_state()["hash"])

    def test_prompts_name_no_regression_case(self):
        prompts = "".join(p.read_text(encoding="utf-8") for p in sorted((SKILL / "references").glob("pass-*.md")))
        for case_dir in EV.list_cases("regression"):
            self.assertNotIn(case_dir.name, prompts)
        self.assertNotIn("Northwind", prompts + (SKILL / "references" / "record-model.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
