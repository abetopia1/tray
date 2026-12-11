#!/usr/bin/env python3
"""mx_eval: benchmark scoring, perturbations and release gates. Standard library only.

A score compares records against gold labels by the turns they cite. Every
rate is reported with its numerator, denominator and 95% Wilson interval.
"""

import argparse
import copy
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mxlib.plaud import extract_payload  # noqa: E402
from mxlib.util import MxError, SKILL_DIR, quote_matches, read_json, read_jsonl, sha256_file, sha256_text, wilson, write_json  # noqa: E402
from mxlib.validate import FIELDS, PREFIX  # noqa: E402

BENCH = SKILL_DIR / "benchmark"
STATE_FIELDS = ("speech_act", "assignment", "acceptance", "condition", "execution", "lifecycle", "verification",
                "class", "answer_state", "state", "status")

# A value in these sets says the item is settled.

CLOSED = {
    ("action", "execution"): {"reported_complete"},
    ("action", "lifecycle"): {"closed", "canceled", "superseded"},
    ("action", "verification"): {"supporting_artifact_checked", "closure_reviewed"},
    ("question", "answer_state"): {"answered"},
    ("dependency", "state"): {"confirmed_reported", "confirmed_verified"},
    ("milestone", "status"): {"confirmed", "reported_done", "verified_done"},
    ("issue", "state"): {"resolved_reported", "mitigated"},
}

# Lower is better for these metrics.

BAD = {"false_closure", "false_reopening", "unnecessary_unknowns", "trap_hits", "spurious_changes"}


# Cases

def case_turns(case_dir, rec):
    """Number a recording's segments the way a pin does."""
    files = rec.get("pages") or [rec["file"]]
    turns = []
    for name in files:
        for seg in extract_payload(read_json(Path(case_dir) / name))["segments"]:
            turns.append({"turn": f"T{len(turns) + 1:04d}", "speaker": seg["speaker"], "text": seg["content"],
                          "segment_uid": seg.get("segment_uid")})
    return turns


def load_case(case_dir):
    case_dir = Path(case_dir)
    case = read_json(case_dir / "case.json")
    gold = read_json(case_dir / "gold.json", default={"units": [], "must_not": [], "changes": []})
    turns = {}
    if not (case.get("expect_adapter") or {}).get("pin_refused"):
        turns = {rec["alias"]: case_turns(case_dir, rec) for rec in case["recordings"]}
    return {"dir": case_dir, "case": case, "gold": gold, "turns": turns}


def list_cases(split):
    root = BENCH / split
    return sorted(p.parent for p in root.glob("*/case.json"))


def _types(unit):
    return unit["type"] if isinstance(unit["type"], list) else [unit["type"]]


def lint_gold(loaded):
    """Return the problems in one case's gold labels."""
    problems, gold, turns = [], loaded["gold"], loaded["turns"]
    ids = [u["id"] for u in gold.get("units", [])]
    for dup in {i for i in ids if ids.count(i) > 1}:
        problems.append(f"duplicate unit id {dup}")
    for unit in gold.get("units", []) + gold.get("must_not", []):
        for kind in _types(unit):
            if kind not in FIELDS:
                problems.append(f"{unit['id']}: unknown type {kind}")
        for alias, wanted in unit["anchors"].items():
            known = {t["turn"] for t in turns.get(alias, [])}
            for turn in wanted:
                if turn not in known:
                    problems.append(f"{unit['id']}: anchor {alias} {turn} is not in the transcript")
        checks = dict(unit.get("expect") or {})
        for path, banned in (unit.get("forbid") or {}).items():
            checks[path] = banned
        for path, value in checks.items():
            if not path.startswith("fields."):
                continue
            name = path.split(".", 1)[1]
            for kind in _types(unit):
                spec = FIELDS.get(kind, {}).get(name)
                if spec is None:
                    problems.append(f"{unit['id']}: {kind} has no field '{name}'")
                elif spec[1] and not isinstance(value, dict):
                    for item in value if isinstance(value, list) else [value]:
                        if item not in spec[1]:
                            problems.append(f"{unit['id']}: {name}={item!r} is not an allowed value")
        for key in ("links.outcome", "parent"):
            target = (unit.get("expect") or {}).get(key)
            if target and target not in ids:
                problems.append(f"{unit['id']}: {key} names unknown unit {target}")
    for change in gold.get("changes", []):
        if change["target"] not in ids:
            problems.append(f"change on unknown unit {change['target']}")
    return problems


# Alignment

def _cited(doc, record):
    """The (alias, turn) pairs a record's fields, dates and sites cite."""
    ids = []
    for cell in (record.get("fields") or {}).values():
        ids += cell.get("evidence") or []
    for group in ("dates", "quantities", "sites"):
        for item in record.get(group) or []:
            ids += item.get("evidence") or []
    table = doc.get("evidence") or {}
    return {(table[i]["rec"], table[i]["turn"]) for i in ids if i in table}


def _anchors(unit):
    return {(alias, turn) for alias, turns in unit["anchors"].items() for turn in turns}


def _text(record):
    parts = [record.get("statement") or ""]
    for cell in (record.get("fields") or {}).values():
        if isinstance(cell.get("value"), str):
            parts.append(cell["value"])
    return " ".join(parts).lower()


def align(units, doc):
    """Pair gold units with records one to one, by type and shared cited turns."""
    pairs = []
    for unit in units:
        anchors, terms = _anchors(unit), [t.lower() for t in unit.get("match_terms") or []]
        for record in doc.get("records", []):
            if record["type"] not in _types(unit):
                continue
            shared = len(anchors & _cited(doc, record))
            if not shared:
                continue
            text = _text(record)
            kind = 1 if unit.get("expect", {}).get("kind") in (None, record.get("kind")) else 0
            pairs.append((sum(1 for t in terms if t in text), kind, shared, unit["id"], record["id"]))
    matched, used = {}, set()
    for _terms, _kind, _shared, uid, rid in sorted(pairs, key=lambda p: (-p[0], -p[1], -p[2], p[3], p[4])):
        if uid not in matched and rid not in used:
            matched[uid] = rid
            used.add(rid)
    return matched


# Field comparison

def _norm(value):
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def _same(expected, actual, owner=False):
    options = expected if isinstance(expected, list) else [expected]
    for option in options:
        if option is None and actual is None:
            return True
        if option is None or actual is None:
            continue
        if isinstance(option, dict):
            if _norm(option["contains"]) in _norm(actual):
                return True
            continue
        a, b = _norm(option), _norm(actual)
        if a == b or (owner and a.split()[0] == b.split()[0]):
            return True
    return False


def _value(record, name):
    return ((record.get("fields") or {}).get(name) or {}).get("value")


def _date_ok(gold, record):
    for date in record.get("dates") or []:
        if gold.get("role") and date.get("role") != gold["role"]:
            continue
        want = gold.get("normalized", "skip")
        if want is None and date.get("normalized") is not None:
            continue
        if want == "any" and date.get("normalized") is None:
            continue
        if want not in (None, "any", "skip") and not str(date.get("normalized") or "").startswith(want):
            continue
        if gold.get("date_type") and date.get("date_type") not in gold["date_type"]:
            continue
        if gold.get("rule") and not date.get("rule"):
            continue
        if gold.get("tz_basis") and date.get("tz_basis") != gold["tz_basis"]:
            continue
        if gold.get("original_contains") and gold["original_contains"].lower() not in (date.get("original") or "").lower():
            continue
        return True
    return False


def _site_ok(gold, record):
    for site in record.get("sites") or []:
        if gold.get("match") == "ambiguous":
            if site.get("match") == "ambiguous":
                return True
        elif str(site.get("store_id")) == str(gold["store_id"]) and site.get("match") == "verified":
            return True
    return False


def _quantity_ok(gold, record):
    for qty in record.get("quantities") or []:
        try:
            same = float(str(qty.get("value")).replace(",", "")) == float(gold["value"])
        except ValueError:
            same = _norm(qty.get("value")) == _norm(gold["value"])
        if same and qty.get("operator") == gold["operator"]:
            return True
    return False


def _is_open(record):
    """True when no state field of the record says the item is settled."""
    return not any(_value(record, name) in closed for (kind, name), closed in CLOSED.items() if kind == record["type"])


def commitment_class(expect):
    if expect.get("fields.speech_act") == "commitment" or expect.get("fields.acceptance") == "accepted":
        return "accepted_commitment"
    return expect.get("fields.speech_act") or "unclassified"


def _asserts_commitment(record):
    return record["type"] == "action" and (_value(record, "speech_act") == "commitment" or _value(record, "acceptance") == "accepted")


# Scoring

class Tally:
    def __init__(self):
        self.counts, self.notes = {}, []

    def add(self, metric, hit, note=None):
        row = self.counts.setdefault(metric, [0, 0])
        row[0] += 1 if hit else 0
        row[1] += 1
        if note:
            self.notes.append(note)


def score_case(loaded, doc, inventory=None, labels=None):
    """Score one case's records against its gold labels. Returns a Tally."""
    tally, gold, case_id = Tally(), loaded["gold"], loaded["case"]["id"]
    units = gold.get("units", [])
    required = [u for u in units if not u.get("optional")]
    by_unit = {u["id"]: u for u in units}
    matched = align(units, doc)
    records = {r["id"]: r for r in doc.get("records", [])}
    record_unit = {rid: uid for uid, rid in matched.items()}

    for unit in required:
        record = records.get(matched.get(unit["id"]))
        expect = unit.get("expect") or {}
        kind = _types(unit)[0]
        tally.add("record_recall", record is not None, None if record else f"{case_id} {unit['id']}: missed ({unit.get('label', '')})")
        if kind == "action":
            tally.add(f"action_recall_{commitment_class(expect)}", record is not None)
        if unit.get("unresolved"):
            open_ok = record is not None and all(_same(v, _value(record, p.split(".", 1)[1])) for p, v in expect.items()
                                                 if p.startswith("fields.") and p.split(".", 1)[1] in STATE_FIELDS)
            open_ok = open_ok and (not unit.get("open") or _is_open(record))
            tally.add("unresolved_recall", open_ok)
            if unit["unresolved"] == "critical":
                tally.add("critical_unresolved_recall", open_ok,
                          None if open_ok else f"{case_id} {unit['id']}: critical unresolved item missed or closed")
                if inventory is not None:
                    seen = any(_anchors(unit) & {(inventory["evidence"][e]["rec"], inventory["evidence"][e]["turn"])
                                                 for e in item["evidence"] if e in inventory["evidence"]} for item in inventory["items"])
                    tally.add("inventory_critical_recall", seen)
        if "fields.owner" in expect and expect["fields.owner"] is not None:
            tally.add("resolvable_owner_coverage", record is not None and _same(expect["fields.owner"], _value(record, "owner"), owner=True))
        if record is None:
            tally.add("whole_record_correctness", False)
            continue

        whole = True
        if unit.get("open"):
            good = _is_open(record)
            tally.add("final_state_correctness", good, None if good else f"{case_id} {record['id']}: recorded as settled, and the meeting left it open")
            tally.add("false_closure", not good, None if good else f"{case_id} {record['id']}: closes an open item")
            whole = whole and good
        for path, want in expect.items():
            if path.startswith("fields."):
                name = path.split(".", 1)[1]
                got = _value(record, name)
                good = _same(want, got, owner=name == "owner")
                if name in STATE_FIELDS:
                    tally.add("final_state_correctness", good, None if good else f"{case_id} {record['id']}.{name}: {got!r}, expected {want!r}")
                    closed = CLOSED.get((record["type"], name))
                    if closed:
                        gold_closed = any(v in closed for v in (want if isinstance(want, list) else [want]))
                        if gold_closed:
                            tally.add("false_reopening", got not in closed)
                        else:
                            tally.add("false_closure", got in closed, f"{case_id} {record['id']}.{name}: {got!r} closes an open item" if got in closed else None)
                elif name == "milestone_type":
                    tally.add("milestone_type_correctness", good)
                if name not in STATE_FIELDS and want is not None and not (isinstance(want, list) and None in want):
                    tally.add("unnecessary_unknowns", got is None)
            elif path == "kind":
                good = record.get("kind") == want
                tally.add("kind_correctness", good)
            elif path == "review.state":
                good = (record.get("review") or {}).get("state") == want
                tally.add("review_routing_correctness", good)
            elif path == "links.outcome":
                good = record_unit.get((record.get("links") or {}).get("outcome")) == want
                tally.add("link_correctness", good)
            elif path == "parent":
                good = record_unit.get(record.get("parent")) == want
                tally.add("link_correctness", good)
            else:
                raise MxError(f"{case_id} {unit['id']}: unknown expect path {path}")
            whole = whole and good
        for date in unit.get("dates") or []:
            good = _date_ok(date, record)
            tally.add("date_correctness", good, None if good else f"{case_id} {record['id']}: date {date} not matched")
            if date.get("normalized") not in (None, "skip") and not date.get("rule"):
                tally.add("unnecessary_unknowns", not any(d.get("normalized") for d in record.get("dates") or []))
            whole = whole and good
        for role in unit.get("dates_absent") or []:
            good = not any(d.get("role") == role and d.get("normalized") for d in record.get("dates") or [])
            tally.add("date_correctness", good, None if good else f"{case_id} {record['id']}: a {role} date was asserted that nobody stated")
            whole = whole and good
        for site in unit.get("sites") or []:
            good = _site_ok(site, record)
            tally.add("site_correctness", good)
            whole = whole and good
        for qty in unit.get("quantities") or []:
            good = _quantity_ok(qty, record)
            tally.add("quantity_correctness", good)
            whole = whole and good
        tally.add("whole_record_correctness", whole)

    traps = gold.get("must_not", [])
    hit_records = set()
    for trap in traps:
        hit = False
        for record in doc.get("records", []):
            if record["type"] not in _types(trap) or not (_anchors(trap) & _cited(doc, record)):
                continue
            if record["id"] in record_unit and not trap.get("applies_to_matched"):
                continue
            if trap.get("unless_out_of_scope") and (record.get("scope") or {}).get("project_relevant") == "no":
                continue
            if any(_value(record, p.split(".", 1)[1]) in banned for p, banned in (trap.get("forbid") or {"fields.lifecycle": ["active"]}).items()):
                hit = True
                hit_records.add(record["id"])
        tally.add("trap_hits", hit, f"{case_id} {trap['id']}: {trap['why']}" if hit else None)

    trap_turns = set().union(*[_anchors(t) for t in traps]) if traps else set()
    for record in doc.get("records", []):
        unit = by_unit.get(record_unit.get(record["id"]))
        if unit is not None and unit.get("optional"):
            continue
        cited = _cited(doc, record)
        tolerated = unit is None and record["id"] not in hit_records and cited and cited <= trap_turns
        if tolerated:
            continue
        tally.add("record_precision", unit is not None, None if unit else f"{case_id} {record['id']}: no gold item ({record.get('statement', '')[:80]})")
        if record["type"] == "action":
            tally.add("action_precision", unit is not None)
        if _asserts_commitment(record):
            good = unit is not None and commitment_class(unit.get("expect") or {}) == "accepted_commitment"
            tally.add("accepted_commitment_precision", good, None if good else f"{case_id} {record['id']}: asserted a commitment the gold does not hold")
        owner = _value(record, "owner")
        if owner is not None and "owner" in (record.get("fields") or {}):
            want = (unit or {}).get("expect", {}).get("fields.owner", "skip") if unit else None
            if want != "skip":
                good = unit is not None and want is not None and _same(want, owner, owner=True)
                tally.add("named_owner_precision", good, None if good else f"{case_id} {record['id']}: owner {owner!r}, expected {want!r}")

    wanted = {(matched.get(c["target"]), c["type"]) for c in gold.get("changes", [])}
    made = {(c["target"], c["type"]) for c in doc.get("changes", [])}
    for change in gold.get("changes", []):
        tally.add("change_event_correctness", (matched.get(change["target"]), change["type"]) in made)
    for change in doc.get("changes", []):
        tally.add("spurious_changes", (change["target"], change["type"]) not in wanted)

    turns = {(alias, t["turn"]): t["text"] for alias, rows in loaded["turns"].items() for t in rows}
    for eid, ev in (doc.get("evidence") or {}).items():
        raw = turns.get((ev.get("rec"), ev.get("turn")))
        good = raw is not None and quote_matches(ev.get("quote") or "", raw)
        tally.add("mechanical_citation_validity", good, None if good else f"{case_id} {eid}: quote not in {ev.get('rec')} {ev.get('turn')}")
    for key, good in ((labels or {}).get(case_id) or {}).items():
        tally.add("semantic_support", bool(good), None if good else f"{case_id} {key}: reviewer judged the evidence does not support the field")
    return tally


def diagnose(loaded, final, draft, inventory):
    """Say at which stage each missed or wrong gold item was lost."""
    out = []
    in_final, in_draft = align(loaded["gold"].get("units", []), final or {}), align(loaded["gold"].get("units", []), draft or {})
    for unit in loaded["gold"].get("units", []):
        if unit.get("optional"):
            continue
        seen = bool(inventory) and any(_anchors(unit) & {(inventory["evidence"][e]["rec"], inventory["evidence"][e]["turn"])
                                                         for e in item["evidence"] if e in inventory["evidence"]} for item in inventory["items"])
        if unit["id"] in in_final:
            continue
        if unit["id"] in in_draft:
            stage = "reconciliation removed a correct draft record"
        elif seen:
            stage = "the inventory raised it and reconciliation did not add a record"
        else:
            stage = "both passes missed it"
        out.append({"case": loaded["case"]["id"], "unit": unit["id"], "label": unit.get("label"), "lost_at": stage})
    return out


def summarize(tallies):
    """Combine tallies into rates with 95% Wilson intervals."""
    total = {}
    for tally in tallies:
        for metric, (hit, n) in tally.counts.items():
            row = total.setdefault(metric, [0, 0])
            row[0] += hit
            row[1] += n
    out = {}
    for metric, (hit, n) in sorted(total.items()):
        low, high = wilson(hit, n)
        entry = {"numerator": hit, "denominator": n, "rate": hit / n if n else None, "ci95": [low, high],
                 "direction": "lower_is_better" if metric in BAD else "higher_is_better"}
        errors = hit if metric in BAD else n - hit
        if n and errors == 0:
            entry["zero_error_note"] = (f"0 errors in {n} trials. With 95% confidence the true error rate is below "
                                        f"about {min(1.0, 3 / n):.1%} (rule of three). It is not shown to be zero.")
        out[metric] = entry
    return out


def synthesize(loaded):
    """Build the records the gold labels describe. Used to test the scorer and the labels."""
    doc = {"schema": "mx.records/1", "stage": "final", "evidence": {}, "records": [], "changes": []}
    turns = {(alias, t["turn"]): t["text"] for alias, rows in loaded["turns"].items() for t in rows}
    ids, counters = {}, {}
    for unit in loaded["gold"].get("units", []):
        if unit.get("optional"):
            continue
        kind = _types(unit)[0]
        counters[kind] = counters.get(kind, 0) + 1
        ids[unit["id"]] = f"{PREFIX[kind]}-{counters[kind]:03d}"
    for unit in loaded["gold"].get("units", []):
        if unit["id"] not in ids:
            continue
        cites = []
        for key in sorted(_anchors(unit)):
            eid = f"E{len(doc['evidence']) + 1}"
            doc["evidence"][eid] = {"rec": key[0], "turn": key[1], "quote": turns[key]}
            cites.append(eid)
        expect = unit.get("expect") or {}
        first = lambda v: (v[0] if isinstance(v, list) else v["contains"] if isinstance(v, dict) else v)  # noqa: E731
        record = {"id": ids[unit["id"]], "type": _types(unit)[0], "statement": unit.get("label", ""), "fields": {},
                  "review": {"state": expect.get("review.state", "ready_for_review")}}
        for path, want in expect.items():
            if path.startswith("fields."):
                record["fields"][path.split(".", 1)[1]] = {"value": first(want), "basis": "transcript", "evidence": cites}
        if "kind" in expect:
            record["kind"] = expect["kind"]
        if "links.outcome" in expect:
            record["links"] = {"outcome": ids[expect["links.outcome"]]}
        if "parent" in expect:
            record["parent"] = ids[expect["parent"]]
        record["dates"] = [{"role": d.get("role", "due"), "date_type": (d.get("date_type") or ["deadline"])[0],
                            "original": d.get("original_contains", ""), "rule": "rule" if d.get("rule") else None,
                            "normalized": None if d.get("normalized") in (None, "skip") else ("2026-01-01" if d["normalized"] == "any" else d["normalized"]),
                            "tz_basis": d.get("tz_basis"), "evidence": cites} for d in unit.get("dates") or []]
        record["sites"] = [{"store_id": s.get("store_id"), "as_spoken": "", "match": s.get("match", "verified"), "evidence": cites}
                           for s in unit.get("sites") or []]
        record["quantities"] = [{"original": "", "operator": q["operator"], "value": q["value"], "evidence": cites}
                                for q in unit.get("quantities") or []]
        if not record["fields"]:
            main = {"action": "deliverable", "decision": "decision", "question": "question", "issue": "issue",
                    "dependency": "dependency", "milestone": "claim"}[record["type"]]
            record["fields"][main] = {"value": unit.get("label", ""), "basis": "transcript", "evidence": cites}
        doc["records"].append(record)
    for index, change in enumerate(loaded["gold"].get("changes", []), 1):
        doc["changes"].append({"id": f"C-{index:03d}", "target": ids[change["target"]], "type": change["type"],
                               "fields": change.get("fields", ["fields.lifecycle"])})
    return doc


# Commands

def _results_case(results, case_id):
    return Path(results) / case_id


def cmd_prepare(a):
    """Take one case up to its two packets, in a workspace of its own."""
    results = Path(a.results).resolve()
    os.environ["MX_HOME"] = str(results / "mxhome")
    from mxlib import env as E, history as H, plaud as P
    loaded = load_case(a.case)
    case, case_dir = loaded["case"], loaded["dir"]
    env_id = ("bench-" + case["id"])[:60]
    out = _results_case(results, case["id"])
    out.mkdir(parents=True, exist_ok=True)
    if not (E.env_root(env_id) / "environment.json").exists():
        E.env_init(env_id, "Benchmark", case.get("project", case["id"]), "benchmark", str(out / "published"), case.get("anchor_tz", "America/Chicago"),
                   case.get("profile", "general"))
    pack = read_json(case_dir / "context_pack.json")
    pack["environment_id"] = env_id
    write_json(E.env_root(env_id) / "context" / "context_pack.json", pack)
    seed = case_dir / "register_seed.json"
    if seed.exists():
        shutil.copyfile(seed, E.env_root(env_id) / "register" / "items.json")
    caps = dict(item.split("=", 1) for item in a.cap or [])
    run = E.run_start(env_id, a.reason or "benchmark run", caps, a.model)
    run["discovery"].update(method="explicit_ids", date_semantics="benchmark fixture")
    adapter = {"pin": {}, "duplicate_of": {}, "abrupt_ending": {}, "refused": None}
    try:
        for rec in case["recordings"]:
            run["discovery"]["candidates"][rec["id"]] = {"disposition": "undecided", "start_at": rec.get("start_at"),
                                                         "duration_ms": rec.get("duration_ms")}
            note = E.clarification_add(env_id, run["run_id"], "Benchmark fixture", "yes", [rec["id"]], "individual")
            E.bind(run, rec["id"], "yes", "yes", "user_confirmation_individual", "Benchmark fixture", clarification_id=note["id"])
            E.manifest_add_source(run, rec["id"], ["transaction"])
        E.manifest_freeze(run, "benchmark case recordings")
        for rec in case["recordings"]:
            for name in rec.get("pages") or [rec["file"]]:
                P.ingest_file(run, case_dir / name, "tool_result_file")
        for rec in case["recordings"]:
            snapshot, _folder, _reused = P.pin(run, rec["id"], "transaction")
            adapter["pin"][rec["alias"]] = "pinned"
            adapter["duplicate_of"][rec["alias"]] = snapshot["duplicate_of"]
            adapter["abrupt_ending"][rec["alias"]] = snapshot["completeness"]["abrupt_ending"]
        H.rerun_guard(run)
        packets = P.build_packets(run, case.get("max_chars", 28000))
    except MxError as exc:
        adapter["refused"] = str(exc)
        packets = {}
    write_json(out / "prepared.json", {"case": case["id"], "case_dir": str(case_dir), "run_dir": run["_dir"], "env_id": env_id,
                                       "register": str(E.env_root(env_id) / "register" / "items.json"),
                                       "adapter": adapter, "packets": packets})
    print(f"CASE={case['id']}")
    print(f"MX_HOME={results / 'mxhome'}")
    print(f"RUN_DIR={run['_dir']}")
    if adapter["refused"]:
        print(f"REFUSED={adapter['refused'].splitlines()[0]}")
    for name, path in packets.items():
        print(f"PACKET_{name.upper()}={path}")
        print(f"OUTPUT_{name.upper()}={Path(run['_dir']) / 'passes' / (name + '.json')}")


def _adapter_checks(case, prepared, run_dir):
    """Compare what the adapter and the run did with what the case expects."""
    rows = []
    adapter = prepared["adapter"]
    for key, want in (case.get("expect_adapter") or {}).items():
        if key == "pin_refused":
            rows.append((f"pin refused with {want}", want in (adapter["refused"] or "")))
        elif key == "duplicate_of":
            for alias, ids in want.items():
                rows.append((f"{alias} flagged as a duplicate", sorted(adapter["duplicate_of"].get(alias) or []) == sorted(ids)))
        elif key == "abrupt_ending":
            for alias, flag in want.items():
                rows.append((f"{alias} abrupt ending is {flag}", adapter["abrupt_ending"].get(alias) == flag))
    run = read_json(Path(run_dir) / "run.json", default=None)
    for key, want in (case.get("expect_run") or {}).items():
        if run is None:
            continue
        if key == "manifest_amendments":
            rows.append((f"{want} manifest amendment(s)", len(run["manifest"]["amendments"]) == want))
        elif key == "sources":
            rows.append((f"{want} manifest source(s)", len(run["manifest"]["sources"]) == want))
    match = read_json(Path(run_dir) / "history" / "match.json", default=None)
    for key, want in (case.get("expect_history") or {}).items():
        if match is None:
            rows.append((f"history: {key}", None))
        elif key == "not_mentioned":
            rows.append((f"history lists {want} as not mentioned", sorted(i["item_id"] for i in match["not_mentioned"]) == sorted(want)))
        elif key == "register_status":
            items = read_json(prepared["register"], default={})
            rows.append((f"register keeps {want}", all((items.get(k) or {}).get("status") == v for k, v in want.items())))
    return rows


def cmd_score(a):
    results = Path(a.results).resolve()
    labels = read_json(a.labels) if a.labels else None
    stages = {"final": [], "draft": []}
    notes, adapter_rows, diagnosis, benefit, minutes, skipped = [], [], [], [], 0.0, []
    for case_dir in list_cases(a.split):
        loaded_case = read_json(case_dir / "case.json")
        if a.layer and loaded_case.get("layer") != a.layer:
            continue
        prepared = read_json(_results_case(results, loaded_case["id"]) / "prepared.json", default=None)
        if prepared is None:
            skipped.append(loaded_case["id"])
            continue
        run_dir = Path(prepared["run_dir"])
        for label, good in _adapter_checks(loaded_case, prepared, run_dir):
            adapter_rows.append({"case": loaded_case["id"], "check": label, "result": "NOT RUN" if good is None else ("PASSED" if good else "FAILED")})
        if prepared["adapter"]["refused"]:
            continue
        loaded = load_case(case_dir)
        final = read_json(_results_case(results, loaded_case["id"]) / "records.json", default=None) or \
            read_json(run_dir / "reconcile" / "records.json", default=None)
        draft = read_json(run_dir / "passes" / "draft.json", default=None)
        inventory = read_json(run_dir / "passes" / "inventory.json", default=None)
        if final is None and draft is None:
            skipped.append(loaded_case["id"])
            continue
        if final is not None:
            tally = score_case(loaded, final, inventory, labels)
            stages["final"].append(tally)
            notes += tally.notes
        if draft is not None:
            stages["draft"].append(score_case(loaded, draft, inventory))
        diagnosis += diagnose(loaded, final, draft, inventory)
        check = read_json(run_dir / "checks" / "final.json", default={})
        if check.get("stage_benefit"):
            benefit.append({"case": loaded_case["id"], "validated": check.get("passed", False), **check["stage_benefit"]})
        minutes += sum(row.get("review_minutes") or 0 for row in read_jsonl(run_dir / "usage.jsonl"))
    final, draft = summarize(stages["final"]), summarize(stages["draft"])
    stage = "final" if stages["final"] else "draft"
    if stage == "draft":
        final = copy.deepcopy(draft)
    if adapter_rows:
        ran = [r for r in adapter_rows if r["result"] != "NOT RUN"]
        hit = sum(1 for r in ran if r["result"] == "PASSED")
        low, high = wilson(hit, len(ran))
        final["adapter_checks"] = {"numerator": hit, "denominator": len(ran), "rate": hit / len(ran) if ran else None,
                                   "ci95": [low, high], "direction": "higher_is_better"}
    if "semantic_support" not in final:
        final["semantic_support"] = {"numerator": None, "denominator": 0, "rate": None, "ci95": [None, None],
                                     "status": "NOT SCORED. A person labels whether each quote supports its field; pass --labels."}
    delta = {m: round(final[m]["rate"] - draft[m]["rate"], 4) for m in final
             if m in draft and final[m].get("rate") is not None and draft[m].get("rate") is not None}
    lock = read_json(BENCH / "lock.json", default={})
    from mxlib.env import bundle_state
    out = {"schema": "mx.scores/1", "split": a.split, "layer": a.layer or "all layers", "stage": stage, "cases_scored": len(stages["final"]) or len(stages["draft"]),
           "cases_skipped": skipped, "bundle": bundle_state()["hash"], "benchmark_lock": lock.get("hash"), "model": a.model,
           "metrics": final, "draft_metrics": draft, "stage_benefit": {"final_minus_draft": delta, "per_case": benefit},
           "stage_diagnosis": diagnosis, "adapter_checks": adapter_rows, "review_minutes": minutes or None, "failures": notes}
    write_json(a.out or results / f"scores-{a.split}.json", out)
    print(report(out))
    print(f"SCORES={a.out or results / f'scores-{a.split}.json'}")


def _fmt(entry):
    if entry.get("rate") is None:
        return "not scored"
    low, high = entry["ci95"]
    return f"{entry['rate']:.1%} ({entry['numerator']}/{entry['denominator']}, 95% CI {low:.1%} to {high:.1%})"


def report(scores):
    lines = [f"# Benchmark scores: {scores['split']} ({scores.get('layer', 'all layers')})", "",
             f"Cases scored: {scores['cases_scored']}. Skipped: {len(scores['cases_skipped'])}. Model: {scores.get('model') or 'not recorded'}.",
             f"Bundle {scores['bundle']}, benchmark lock {scores.get('benchmark_lock') or 'none'}.", "",
             f"The first column scores the {scores['stage']} records.", "",
             f"| Metric | {scores['stage'].capitalize()} | Draft | Direction |", "|---|---|---|---|"]
    for metric, entry in scores["metrics"].items():
        draft = scores["draft_metrics"].get(metric)
        lines.append(f"| {metric} | {_fmt(entry)} | {_fmt(draft) if draft else ''} | {entry.get('direction', '').replace('_', ' ')} |")
    gated = {g["metric"] for g in read_json(BENCH / "targets.json", default={"gates": []})["gates"]}
    notes = [f"- {metric}: {entry['zero_error_note']}" for metric, entry in scores["metrics"].items()
             if entry.get("zero_error_note") and metric in gated]
    if notes:
        lines += ["", "## Zero observed errors", ""] + notes
    if scores["adapter_checks"]:
        lines += ["", "## Adapter and run checks", ""]
        lines += [f"- {row['result']}: {row['case']}: {row['check']}" for row in scores["adapter_checks"]]
    if scores["stage_diagnosis"]:
        lines += ["", "## Where items were lost", ""]
        lines += [f"- {row['case']} {row['unit']}: {row['lost_at']}" for row in scores["stage_diagnosis"]]
    if scores["failures"]:
        lines += ["", "## Failures", ""] + [f"- {note}" for note in scores["failures"][:80]]
    return "\n".join(lines)


def cmd_gate(a):
    scores = read_json(a.scores)
    targets = read_json(a.targets or BENCH / "targets.json")
    failed, rows = False, []
    for gate in targets["gates"]:
        entry = scores["metrics"].get(gate["metric"])
        if entry is None or entry.get("rate") is None:
            rows.append((gate["metric"], "NOT RUN", "no data for this metric"))
            failed = failed or gate.get("required", True)
            continue
        low, high = entry["ci95"]
        n = entry["denominator"]
        if "min" in gate:
            met, shown, bound = entry["rate"] >= gate["min"], low >= gate["min"], f"target at least {gate['min']:.0%}"
        else:
            met, shown, bound = entry["rate"] <= gate["max"], high <= gate["max"], f"target at most {gate['max']:.0%}"
        if n < gate.get("min_n", 1):
            status = "INSUFFICIENT DATA"
        elif not met:
            status = "FAILED"
        elif shown:
            status = "PASSED"
        else:
            status = "MET, NOT SHOWN"
        failed = failed or status in ("FAILED", "INSUFFICIENT DATA")
        rows.append((gate["metric"], status, f"{_fmt(entry)}; {bound}; minimum denominator {gate.get('min_n', 1)}"))
    print("| Gate | Status | Detail |\n|---|---|---|")
    for row in rows:
        print(f"| {row[0]} | {row[1]} | {row[2]} |")
    print("\nMET, NOT SHOWN means the observed rate meets the target and the interval still reaches past it. "
          "The sample is too small to show the target holds.")
    print("RESULT=" + ("FAIL" if failed else "PASS"))
    sys.exit(1 if failed else 0)


def cmd_compare(a):
    one, two = read_json(a.a), read_json(a.b)
    for key, label in (("bundle", "configuration bundle"), ("benchmark_lock", "benchmark lock"), ("split", "split")):
        if one.get(key) != two.get(key) and not a.allow_config_diff:
            raise MxError(f"the two score files differ in {label} ({one.get(key)} against {two.get(key)}). A comparison "
                          "changes one thing at a time. Pass --allow-config-diff to compare anyway.")
    print(f"A: {one.get('model')}  B: {two.get('model')}\n")
    print("| Metric | A | B | B minus A | Reading |\n|---|---|---|---|---|")
    for metric in sorted(set(one["metrics"]) | set(two["metrics"])):
        x, y = one["metrics"].get(metric), two["metrics"].get(metric)
        if not x or not y or x.get("rate") is None or y.get("rate") is None:
            continue
        apart = x["ci95"][1] < y["ci95"][0] or y["ci95"][1] < x["ci95"][0]
        print(f"| {metric} | {_fmt(x)} | {_fmt(y)} | {y['rate'] - x['rate']:+.1%} | "
              f"{'intervals do not overlap' if apart else 'intervals overlap; no difference shown'} |")


def _remap(gold, mapping):
    """Rewrite gold turn ids after a perturbation moved turns."""
    for unit in gold.get("units", []) + gold.get("must_not", []):
        unit["anchors"] = {alias: [mapping.get((alias, t), t) for t in turns] for alias, turns in unit["anchors"].items()}


def cmd_perturb(a):
    """Write a perturbed copy of a case with gold labels adjusted to match."""
    src = Path(a.case)
    case, gold = read_json(src / "case.json"), read_json(src / "gold.json")
    rec = case["recordings"][0]
    page = read_json(src / rec["file"])
    segs, hints = page["segments"], gold.get("perturb") or {}
    index = {f"T{i + 1:04d}": i for i in range(len(segs))}
    if a.kind == "rename-speakers":
        labels = sorted({s["speaker"] for s in segs})
        swap = {label: f"Speaker {len(labels) + 3 + i}" for i, label in enumerate(labels)}
        for seg in segs:
            seg["speaker"] = seg["original_speaker"] = swap[seg["speaker"]]
        note = "speaker labels renamed; every expectation is unchanged"
    elif a.kind == "insert-chatter":
        chatter = ["Did anyone catch the game last night?", "Sorry, my dog is barking, give me a second.",
                   "Can everyone see my screen now?"]
        order = list(range(len(segs)))
        for n, pos in enumerate(sorted({len(segs) // 3, 2 * len(segs) // 3, len(segs)}, reverse=True)):
            extra = dict(segs[max(0, pos - 1)], content=chatter[n % 3], segment_uid=f"chatter_{n}")
            segs.insert(pos, extra)
            order.insert(pos, None)
        mapping = {(rec["alias"], f"T{old + 1:04d}"): f"T{new + 1:04d}" for new, old in enumerate(order) if old is not None}
        _remap(gold, mapping)
        note = "irrelevant turns inserted; every expectation is unchanged"
    elif a.kind == "will-to-might":
        hint = hints.get("will_to_might")
        if not hint:
            raise MxError("this case has no will_to_might hint in gold.perturb")
        seg = segs[index[hint["turn"]]]
        if hint["from"] not in seg["content"]:
            raise MxError(f"{hint['from']!r} is not in {hint['turn']}")
        seg["content"] = seg["content"].replace(hint["from"], hint["to"])
        unit = next(u for u in gold["units"] if u["id"] == hint["unit"])
        unit["expect"].update({"fields.speech_act": "proposal", "fields.acceptance": "not_evidenced"})
        unit["expect"].pop("fields.assignment", None)
        unit["expect"].pop("fields.owner", None)
        note = "a commitment was weakened to a possibility; the unit is now a proposal with no acceptance"
    elif a.kind == "move-correction-last":
        hint = hints.get("move_correction_last")
        if not hint:
            raise MxError("this case has no move_correction_last hint in gold.perturb")
        order = list(range(len(segs)))
        moved = [index[t] for t in hint["turns"]]
        order = [i for i in order if i not in moved] + moved
        segs[:] = [segs[i] for i in order]
        _remap(gold, {(rec["alias"], f"T{old + 1:04d}"): f"T{new + 1:04d}" for new, old in enumerate(order)})
        note = "the correcting turns were moved to the end of the meeting; the final state is unchanged"
    elif a.kind == "drop-evidence":
        hint = hints.get("drop_evidence")
        if not hint:
            raise MxError("this case has no drop_evidence hint in gold.perturb")
        seg = segs[index[hint["turn"]]]
        if hint["text"] not in seg["content"]:
            raise MxError(f"{hint['text']!r} is not in {hint['turn']}")
        seg["content"] = seg["content"].replace(hint["text"], "")
        unit = next(u for u in gold["units"] if u["id"] == hint["unit"])
        if hint.get("unset_date_role"):
            unit["dates"] = [d for d in unit.get("dates") or [] if d.get("role") != hint["unset_date_role"]]
            unit.setdefault("dates_absent", []).append(hint["unset_date_role"])
        for path in hint.get("unset_fields") or []:
            unit["expect"][path] = None
        note = "the words that stated one field were removed; that field must now be unknown"
    else:
        raise MxError("kind is rename-speakers, insert-chatter, will-to-might, move-correction-last or drop-evidence")
    gold.pop("perturb", None)
    out = Path(a.out)
    (out / Path(rec["file"]).parent).mkdir(parents=True, exist_ok=True)
    for start, seg in enumerate(segs):
        seg["start_time"], seg["end_time"] = start * 6000 + 500, start * 6000 + 5500
    page["segments"], page["total"], page["returned"] = segs, len(segs), len(segs)
    case["id"] = f"{case['id']}--{a.kind}"
    case["perturbation"] = {"of": read_json(src / "case.json")["id"], "kind": a.kind, "expectation": note}
    for item in case["recordings"]:
        item["id"] = f"{item['id']}_{a.kind.replace('-', '_')}"
    page["file_id"] = rec["id"]
    write_json(out / rec["file"], page)
    write_json(out / "case.json", case)
    write_json(out / "gold.json", gold)
    shutil.copyfile(src / "context_pack.json", out / "context_pack.json")
    print(f"PERTURBED={out}\n{note}")


def _lock_state():
    files = {}
    for case_dir in list_cases("regression"):
        for path in sorted(case_dir.rglob("*")):
            if path.is_file():
                files[str(path.relative_to(BENCH))] = sha256_file(path)
    for name in ("rubric.md", "targets.json"):
        files[name] = sha256_file(BENCH / name)
    files["scripts/mx_eval.py"] = sha256_file(Path(__file__))
    return {"schema": "mx.benchmark_lock/1", "cases": len(list_cases("regression")), "files": files,
            "hash": sha256_text(json.dumps(files, sort_keys=True))[:16]}


def separation_problems():
    """Find regression sentences that leaked into a prompt or reference file."""
    prompts = " ".join(re.sub(r"\s+", " ", p.read_text(encoding="utf-8")).lower()
                       for p in [SKILL_DIR / "SKILL.md"] + sorted((SKILL_DIR / "references").glob("*.md")))
    problems = []
    for case_dir in list_cases("regression"):
        case = read_json(case_dir / "case.json")
        for rec in case["recordings"]:
            for turn in case_turns(case_dir, rec):
                text = re.sub(r"\s+", " ", turn["text"]).lower()
                if len(text.split()) >= 7 and text in prompts:
                    problems.append(f"{case['id']} {turn['turn']} appears in a prompt or reference file")
    return problems


def cmd_lock(a):
    problems = []
    for split in ("regression", "dev"):
        for case_dir in list_cases(split):
            loaded = load_case(case_dir)
            problems += [f"{loaded['case']['id']}: {p}" for p in lint_gold(loaded)]
    problems += separation_problems()
    if problems:
        print("\n".join(problems))
        raise MxError("fix the benchmark problems above before locking")
    state = _lock_state()
    write_json(BENCH / "lock.json", state)
    print(f"locked {state['cases']} regression case(s), hash {state['hash']}")


def cmd_verify_lock(a):
    locked, now = read_json(BENCH / "lock.json"), _lock_state()
    drift = sorted(k for k in set(locked.get("files", {})) | set(now["files"]) if locked.get("files", {}).get(k) != now["files"].get(k))
    leaks = separation_problems()
    for line in leaks:
        print(f"LEAK {line}")
    if drift:
        print("DRIFT in " + ", ".join(drift))
        print("A changed case, rubric, target or scorer makes old scores incomparable. Record why, then run 'lock'.")
    if drift or leaks:
        sys.exit(1)
    print(f"benchmark matches lock {locked['hash']}; no regression text appears in a prompt")


def cmd_selftest(a):
    """Score the records the gold describes. Every case must come out perfect."""
    failed = False
    for split in ("dev", "regression"):
        for case_dir in list_cases(split):
            loaded = load_case(case_dir)
            problems = lint_gold(loaded)
            if not loaded["turns"]:
                print(f"SKIP {loaded['case']['id']} (adapter case)")
                continue
            summary = summarize([score_case(loaded, synthesize(loaded))])
            wrong = [m for m, e in summary.items() if e["rate"] is not None and e["rate"] != (0.0 if m in BAD else 1.0)]
            failed = failed or bool(problems or wrong)
            print(f"{'FAIL' if problems or wrong else 'ok  '} {loaded['case']['id']} {problems or ''} {wrong or ''}")
    sys.exit(1 if failed else 0)


def cmd_new_case(a):
    """Turn a plain 'Speaker: words' text file into a Plaud-shaped transcript page."""
    segs, rec_id = [], a.recording
    for line in Path(a.text).read_text(encoding="utf-8").splitlines():
        speaker, sep, words = line.partition(":")
        if not sep or not words.strip():
            continue
        start = len(segs) * 6000 + 500
        segs.append({"segment_uid": f"{rec_id}_{len(segs):04d}", "start_time": start, "end_time": start + 5000,
                     "content": words.strip(), "speaker": speaker.strip(), "original_speaker": speaker.strip()})
    page = {"schema_version": "1", "file_id": rec_id, "block": "transaction", "content_type": "transaction",
            "content_fingerprint": "sha256:" + sha256_text(json.dumps(segs)), "offset": 0, "total": len(segs),
            "returned": len(segs), "limit": 500, "next_cursor": None, "complete": True, "segments": segs}
    write_json(a.out, page)
    print(f"{len(segs)} turn(s) written to {a.out}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="mx_eval", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, func, *args):
        sp = sub.add_parser(name, help=(func.__doc__ or "").strip().splitlines()[0] if func.__doc__ else None)
        for flags, kwargs in args:
            sp.add_argument(*flags, **kwargs)
        sp.set_defaults(func=func)

    def arg(*flags, **kwargs):
        return (flags, kwargs)

    cmd("prepare", cmd_prepare, arg("--case", required=True), arg("--results", required=True), arg("--model"), arg("--reason"),
        arg("--cap", action="append"))
    cmd("score", cmd_score, arg("--results", required=True), arg("--split", default="regression", choices=["regression", "dev"]),
        arg("--labels"), arg("--out"), arg("--model"), arg("--layer", choices=["synthetic", "public", "approved_real"]))
    cmd("gate", cmd_gate, arg("--scores", required=True), arg("--targets"))
    cmd("compare", cmd_compare, arg("--a", required=True), arg("--b", required=True), arg("--allow-config-diff", action="store_true"))
    cmd("perturb", cmd_perturb, arg("--case", required=True), arg("--kind", required=True), arg("--out", required=True))
    cmd("lock", cmd_lock)
    cmd("verify-lock", cmd_verify_lock)
    cmd("selftest", cmd_selftest)
    cmd("new-case", cmd_new_case, arg("--text", required=True), arg("--recording", required=True), arg("--out", required=True))
    args = p.parse_args(argv)
    try:
        args.func(args)
    except MxError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
