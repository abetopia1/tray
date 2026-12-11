"""Reconciliation support: pass comparison, later-mention candidates, verdict checks."""

import re
from collections import Counter

from . import schema
from .env import effective_caps, run_path, save_run, set_check
from .plaud import load_snapshots
from .util import MxError, canonical, read_json, read_jsonl, sha256_text, write_json
from .validate import Report, cell_evidence, record_evidence, validate_records

STOP = set("""a about above after again all also am an and any are as at be because been before being below between both but by can
could did do does doing down during each few for from further had has have having he her here hers him his how i if in into is it
its just like me more most my no nor not now of off on once only or other our out over own same she should so some such than that
the their them then there these they this those through to too under until up very was we were what when where which while who
whom why will with would you your yeah okay ok right well going gonna thing things think know need want make sure get got let
lets one two also still back just really actually maybe today tomorrow week weeks next last time""".split())


def _turn_keys(doc, ids):
    ev = doc.get("evidence", {})
    return {(ev[i]["rec"], ev[i]["turn"]) for i in ids if i in ev}


def _tokens(text):
    return [t for t in re.findall(r"[a-z]{4,}|\d[\d:/.-]*", (text or "").lower()) if t not in STOP]


def _stem(token):
    return token[:5] if token.isalpha() and len(token) > 5 else token


# Words that mark a correction or a new date in a later turn.
CHANGE_CUE = re.compile(
    r"\b(actually|instead|rather|no longer|not anymore|scratch that|correction|wrong|mov(e|ed|ing)|push(ed|ing)?|"
    r"chang(e|ed|ing)|cancel(s|led|ed)?|reschedul\w*|slip(s|ped)?|delay(s|ed)?|postpon\w*|"
    r"(mon|tues|wednes|thurs|fri|satur|sun)day|\w*(teenth|tieth|first|third|fourth|fifth|sixth|seventh|eighth|ninth|"
    r"tenth|eleventh|twelfth)|\d+)\b", re.I)


def _strong_terms(record):
    """Stems of the record's site, owner and date wording."""
    strong = set()
    for site in record.get("sites") or []:
        for part in (site.get("as_spoken"), site.get("name"), site.get("store_id")):
            strong |= {_stem(t) for t in _tokens(str(part or ""))}
    owner = (record.get("fields", {}).get("owner") or {}).get("value")
    strong |= {_stem(t) for t in _tokens(str(owner or ""))}
    for date in record.get("dates") or []:
        strong |= {_stem(t) for t in _tokens(date.get("original", ""))}
    return strong


def read_pass(run, name):
    path = run_path(run, "passes", f"{name}.json")
    return read_json(path)


def validate_inventory(run, doc):
    rep = Report()
    for problem in schema.validate(doc, "inventory"):
        rep.err("SCHEMA", problem.split(":")[0], problem)
    if rep.errors:
        return rep
    if doc.get("environment_id") != run["environment_id"] or doc.get("run_id") != run["run_id"]:
        rep.err("ISOLATION", "$", "environment_id and run_id must match this run")
    from .validate import _check_evidence
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    _check_evidence(rep, doc["evidence"], snaps)
    ids = [i["id"] for i in doc["items"]]
    for dup in {i for i in ids if ids.count(i) > 1}:
        rep.err("DUPLICATE_ID", dup, "inventory ids must be unique")
    for item in doc["items"]:
        for eid in item["evidence"]:
            if eid not in doc["evidence"]:
                rep.err("EVIDENCE_MISSING", item["id"], f"{eid} is not in the evidence table")
    return rep


def check_chunks(run, doc, rep, name):
    """Every chunk of every recording must be reported as processed."""
    chunks = read_json(run_path(run, "packets", name, "chunks.json"), default={})
    done = doc.get("chunks_processed") or {}
    for alias, items in chunks.items():
        missing = [c["chunk"] for c in items if c["chunk"] not in (done.get(alias) or [])]
        if missing:
            rep.err("CHUNKS", f"chunks_processed.{alias}", f"chunks {missing} are not reported as processed. "
                    "Read every chunk, then list it.")


def _pass_hash(doc):
    return sha256_text(canonical(doc))[:16]


def prepare(run):
    """Compare the two passes and seed the files the reconciler edits."""
    inventory, draft = read_pass(run, "inventory"), read_pass(run, "draft")
    links, unlinked = [], []
    record_turns = {r["id"]: _turn_keys(draft, record_evidence(r)) for r in draft["records"]}
    for item in inventory["items"]:
        mine = _turn_keys(inventory, item["evidence"])
        cands = [{"record": rid, "shared_turns": sorted(f"{a} {t}" for a, t in mine & turns)}
                 for rid, turns in record_turns.items() if mine & turns]
        links.append({"inventory": item["id"], "kind": item["kind"], "statement": item["statement"], "candidates": cands})
        if not cands:
            unlinked.append(item["id"])
    inv_turns = set()
    for item in inventory["items"]:
        inv_turns |= _turn_keys(inventory, item["evidence"])
    draft_only = [rid for rid, turns in record_turns.items() if not (turns & inv_turns)]
    out = {"schema": "mx.candidates/1", "run_id": run["run_id"], "inventory_links": links,
           "inventory_without_draft_match": unlinked, "draft_without_inventory_match": draft_only,
           "note": "Links come from shared cited turns. They are candidates. A shared turn does not prove the same item.",
           "pass_hashes": {"inventory": _pass_hash(inventory), "draft": _pass_hash(draft)}}
    folder = run_path(run, "reconcile")
    folder.mkdir(exist_ok=True)
    write_json(folder / "candidates.json", out)
    if not (folder / "records.json").exists():
        seed = dict(draft)
        seed["stage"] = "final"
        write_json(folder / "records.json", seed)
    if not (folder / "dispositions.json").exists():
        write_json(folder / "dispositions.json", {"schema": "mx.dispositions/1", "run_id": run["run_id"],
                                                  "inventory": [], "removed": [], "later_mentions": [], "lints": []})
    return out


def later_mentions(doc, snaps, per_record=8):
    """List later turns that may change a record. The reconciler rules on each."""
    df = Counter()
    turn_tokens = {}
    for alias, snap in snaps.items():
        for turn_id in snap["order"]:
            stems = {_stem(t) for t in _tokens(snap["turns"][turn_id]["text"])}
            turn_tokens[(alias, turn_id)] = stems
            df.update(stems)
    total = max(1, len(turn_tokens))
    changes_by_target = {}
    for change in doc.get("changes", []):
        changes_by_target.setdefault(change["target"], []).extend(
            change.get("original_evidence", []) + change.get("changing_evidence", []))
    # A site or owner named by most records cannot tell one record from another.
    strong_by_id = {r["id"]: _strong_terms(r) for r in doc["records"]}
    spread = Counter(t for terms in strong_by_id.values() for t in terms)
    count = len(doc["records"])
    common = {t for t, n in spread.items() if count >= 4 and n > count / 2}
    out = []
    for record in doc["records"]:
        cited = _turn_keys(doc, record_evidence(record) + changes_by_target.get(record["id"], []))
        if not cited:
            continue
        text = record["statement"]
        for cell in record.get("fields", {}).values():
            if isinstance(cell.get("value"), str):
                text += " " + cell["value"]
            if cell.get("text"):
                text += " " + cell["text"]
        shared = strong_by_id[record["id"]] & common
        strong = strong_by_id[record["id"]] - common
        terms = ({_stem(t) for t in _tokens(text)} | strong) - common
        terms = {t for t in terms if df[t] <= max(4, total * 0.2)}
        scored = []
        for alias, snap in snaps.items():
            positions = [i for i, t in enumerate(snap["order"]) if (alias, t) in cited]
            if not positions:
                continue
            for index in range(max(positions) + 1, len(snap["order"])):
                key = (alias, snap["order"][index])
                hit = terms & turn_tokens[key]
                weak = shared & turn_tokens[key]
                cue = bool(weak) and bool(CHANGE_CUE.search(snap["turns"][key[1]]["text"]))
                if len(hit) >= 2 or (hit & strong and len(turn_tokens[key]) >= 3) or (hit and weak) or cue:
                    score = sum(1.0 / df[t] for t in hit) + (1.0 if hit & strong else 0) + (0.25 if weak else 0)
                    scored.append((score, key, sorted(hit | weak)))
        for score, (alias, turn_id), hit in sorted(scored, key=lambda s: -s[0])[:per_record]:
            turn = snaps[alias]["turns"][turn_id]
            out.append({"id": f"LM:{record['id']}:{alias}:{turn_id}", "record": record["id"], "rec": alias,
                        "turn": turn_id, "speaker": turn["speaker"], "matched": hit, "text": turn["text"][:240]})
    return sorted(out, key=lambda c: c["id"])


def check_final(run, corrections=None):
    """Run every final check. Returns (report dict, passed)."""
    folder = run_path(run, "reconcile")
    doc = read_json(folder / "records.json")
    disp = read_json(folder / "dispositions.json")
    inventory, draft = read_pass(run, "inventory"), read_pass(run, "draft")
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)

    rep = validate_records(run, doc, "final", corrections)
    compared = read_json(folder / "candidates.json", default={}).get("pass_hashes") or {}
    for name, current in (("inventory", inventory), ("draft", draft)):
        if compared.get(name) not in (None, _pass_hash(current)):
            rep.err("PASS_CHANGED", f"passes/{name}.json", "this pass changed after reconcile-prepare compared the passes. "
                    "Carry the change into records.json, then run reconcile-prepare again.")
    for problem in schema.validate(disp, "dispositions"):
        rep.err("SCHEMA", "dispositions" + problem.split(":")[0][1:], problem)
    structural = bool(rep.errors) and any(e["code"] == "SCHEMA" for e in rep.errors)
    mentions = [] if structural else later_mentions(doc, snaps)
    if not structural:
        _check_inventory_dispositions(rep, doc, disp, inventory, draft, snaps)
        _check_removed(rep, doc, disp, draft)
        _check_verdicts(rep, doc, disp, mentions)

    review_items = {"schema": "mx.review_items/1", "run_id": run["run_id"], "later_mentions": mentions, "lints": rep.lints}
    write_json(folder / "review_items.json", review_items)
    passed = not rep.errors
    report = rep.as_dict()
    report["stage_benefit"] = stage_benefit(doc, draft, disp)
    report["passed"] = passed
    report["records_hash"] = _doc_hash(doc, disp)
    run_path(run, "checks").mkdir(exist_ok=True)
    write_json(run_path(run, "checks", "final.json"), report)

    caps = effective_caps(run)
    detail = f"{len(rep.errors)} error(s), {len(rep.warnings)} warning(s)"
    set_check(run, "structure_and_state_rules", "PASSED" if passed else "FAILED", detail)
    mech = [e for e in rep.errors if e["code"] in ("SOURCE_MISSING", "TURN_MISSING", "QUOTE_ALTERED", "QUOTE_MISMATCH",
                                                  "SPEAKER_MISMATCH", "TIMESTAMP_BOUNDS", "EVIDENCE_MISSING")]
    set_check(run, "mechanical_evidence", "FAILED" if mech else "PASSED",
              f"{len(doc['evidence'])} citations checked against the pinned text; {len(mech)} failure(s)")
    open_v = [e for e in rep.errors if e["code"] in ("LATER_MENTION", "LINT_OPEN", "INVENTORY", "REMOVED")]
    set_check(run, "omission_dispositions", "FAILED" if any(e["code"] in ("INVENTORY", "REMOVED") for e in open_v) else "PASSED",
              f"{len(inventory['items'])} inventory item(s) each need one disposition")
    set_check(run, "final_state_review", "FAILED" if any(e["code"] == "LATER_MENTION" for e in open_v) else "PASSED",
              f"{len(mentions)} later-mention candidate(s) across all record types")
    supported = sum(1 for r in doc["records"] for c in r["fields"].values() if cell_evidence(c) and c.get("support"))
    set_check(run, "semantic_support", "FAILED" if any(e["code"] in ("SUPPORT_MISSING", "UNSUPPORTED", "LINT_OPEN") for e in rep.errors) else "PASSED",
              f"{supported} field verdict(s) recorded by the reconciler; {len(rep.lints)} lint(s) ruled on. "
              "A verdict is the reconciler's judgment, not a mechanical proof.")
    if caps["isolated_calls"] == "none":
        set_check(run, "context_separation", "NOT RUN", "no isolated calls were available; both passes ran in one context")
    save_run(run)
    return report, passed


def _doc_hash(doc, disp):
    return sha256_text(canonical(doc) + canonical(disp))[:16]


def _check_inventory_dispositions(rep, doc, disp, inventory, draft, snaps):
    final_ids = {r["id"] for r in doc["records"]}
    draft_ids = {r["id"] for r in draft["records"]}
    by_inv = {}
    for row in disp["inventory"]:
        if row["id"] in by_inv:
            rep.err("INVENTORY", row["id"], "an inventory item gets exactly one disposition")
        by_inv[row["id"]] = row
    order = {(alias, t): i for alias, s in snaps.items() for i, t in enumerate(s["order"])}
    final_turns = {r["id"]: _turn_keys(doc, record_evidence(r)) for r in doc["records"]}
    for item in inventory["items"]:
        row = by_inv.get(item["id"])
        if not row:
            rep.err("INVENTORY", item["id"], f"no disposition for inventory item: {item['statement'][:120]!r}. Choose added, "
                    "already_represented, resolved_later, duplicate, out_of_scope or insufficient_support.")
            continue
        kind = row["disposition"]
        mine = _turn_keys(inventory, item["evidence"])
        recs = row.get("records") or []
        if kind in ("added", "already_represented"):
            if not recs:
                rep.err("INVENTORY", item["id"], f"'{kind}' names the final record(s) in 'records'")
            for rid in recs:
                if rid not in final_ids:
                    rep.err("INVENTORY", item["id"], f"{rid} is not in the final records")
                elif kind == "added" and rid in draft_ids:
                    rep.err("INVENTORY", item["id"], f"{rid} was already in the draft, so it was not added; use already_represented")
                elif kind == "already_represented" and not (mine & final_turns.get(rid, set())):
                    rep.warn("INVENTORY", item["id"], f"{rid} cites none of the turns this inventory item cites; "
                             "confirm it is the same item and not a neighbor")
        elif kind == "resolved_later":
            ev = [doc["evidence"].get(e) for e in row.get("evidence") or []]
            if not ev or any(e is None for e in ev):
                rep.err("INVENTORY", item["id"], "'resolved_later' cites the resolving words from the final evidence table")
            else:
                last = max((order.get(k, -1) for k in mine), default=-1)
                same = {a for a, _t in mine}
                if not any(order.get((e["rec"], e["turn"]), -1) > last for e in ev if e["rec"] in same):
                    rep.err("INVENTORY", item["id"], "the resolving evidence must come after the turns where the item was raised")
        elif kind == "duplicate":
            other = by_inv.get(row.get("duplicate_of"))
            if row.get("duplicate_of") == item["id"] or row.get("duplicate_of") not in {i["id"] for i in inventory["items"]}:
                rep.err("INVENTORY", item["id"], "'duplicate' names another inventory item in 'duplicate_of'")
            elif other and other["disposition"] == "duplicate":
                rep.err("INVENTORY", item["id"], "duplicate_of points to an item that is itself a duplicate")
    for extra in set(by_inv) - {i["id"] for i in inventory["items"]}:
        rep.warn("INVENTORY", extra, "disposition names an id that is not in the inventory")


def _check_removed(rep, doc, disp, draft):
    final_ids = {r["id"] for r in doc["records"]}
    removed = {row["id"]: row for row in disp["removed"]}
    for record in draft["records"]:
        if record["id"] in final_ids:
            continue
        row = removed.get(record["id"])
        if not row:
            rep.err("REMOVED", record["id"], "this draft record is missing from the final records with no reason given. "
                    "List it under 'removed' with a reason, or restore it.")
        elif row["reason"] in ("merged_into", "split_into"):
            targets = row.get("records") or []
            if not targets or any(t not in final_ids for t in targets):
                rep.err("REMOVED", record["id"], f"'{row['reason']}' names existing final record(s) in 'records'")


def _check_verdicts(rep, doc, disp, mentions):
    change_targets = {c["id"]: c["target"] for c in doc.get("changes", [])}
    ruled = {row["id"]: row for row in disp["later_mentions"]}
    for cand in mentions:
        row = ruled.get(cand["id"])
        if not row:
            rep.err("LATER_MENTION", cand["id"], f"{cand['rec']} {cand['turn']} may bear on {cand['record']}: {cand['text'][:140]!r}. "
                    "Rule on it: no_change, restatement, unrelated, or change with the change id.")
        elif row["verdict"] == "change":
            if change_targets.get(row.get("change")) != cand["record"]:
                rep.err("LATER_MENTION", cand["id"], "verdict 'change' names a change event whose target is this record")
    lint_rows = {row["id"]: row for row in disp["lints"]}
    for lint in rep.lints:
        row = lint_rows.get(lint["id"])
        if not row:
            rep.err("LINT_OPEN", lint["id"], lint["msg"] + " Fix the record, or rule 'stands' or 'not_applicable' with a note.")
        elif row["verdict"] == "fixed":
            rep.err("LINT_OPEN", lint["id"], "the verdict says 'fixed' but the lint still fires. " + lint["msg"])


def stage_benefit(doc, draft, disp):
    """Count what reconciliation added, removed and changed relative to the draft."""
    draft_by = {r["id"]: r for r in draft["records"]}
    final_by = {r["id"]: r for r in doc["records"]}
    changed = [rid for rid in final_by if rid in draft_by and _strip(final_by[rid]) != _strip(draft_by[rid])]
    return {
        "draft_records": len(draft_by),
        "final_records": len(final_by),
        "added_after_draft": sorted(set(final_by) - set(draft_by)),
        "removed_from_draft": {row["id"]: row["reason"] for row in disp["removed"] if row["id"] in draft_by},
        "changed_from_draft": sorted(changed),
        "inventory_dispositions": dict(Counter(row["disposition"] for row in disp["inventory"])),
        "change_events": dict(Counter(c["type"] for c in doc.get("changes", []))),
    }


def _strip(record):
    """A record without support verdicts, for comparing draft and final content."""
    import copy
    rec = copy.deepcopy(record)
    for cell in rec.get("fields", {}).values():
        cell.pop("support", None)
    for group in ("dates", "quantities"):
        for item in rec.get(group, []) or []:
            item.pop("support", None)
    return rec


def coverage(run, doc=None):
    """Report the five kinds of coverage separately."""
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    disc = run["discovery"]
    counts = Counter(c.get("disposition", "undecided") for c in disc["candidates"].values())
    discovery = {
        "method": disc["method"], "window": disc["window"], "anchor_tz": disc["anchor_tz"],
        "date_semantics": disc["date_semantics"], "query": disc["query"],
        "pages": len(disc["pages"]), "listing_exhausted": disc["exhausted"],
        "candidates": dict(counts), "unresolved_candidates": counts.get("undecided", 0) + counts.get("held", 0),
        "statement": _discovery_statement(disc, counts),
    }
    retrieval, completeness = {}, {}
    for alias, snap in snaps.items():
        meta = snap["snapshot"]
        comp = meta["completeness"]
        retrieval[alias] = {"recording_id": meta["recording_id"], "retrieved_items": comp["retrieved_items"],
                            "reported_total": comp["reported_total"], "pages": len(meta["pages"]),
                            "capture_fidelity": meta["capture_fidelity"], "fingerprint": meta["fingerprint"]}
        completeness[alias] = {k: comp[k] for k in ("abrupt_ending", "ends_mid_sentence", "tail_gap_ms",
                                                   "processing_status", "overlapping_turns", "out_of_order_turns")}
        completeness[alias]["duplicate_of"] = meta["duplicate_of"]
    extraction = {}
    if doc:
        cited = _turn_keys(doc, list(doc["evidence"]))
        for alias, snap in snaps.items():
            substantive = [t for t in snap["order"] if len(snap["turns"][t]["text"].split()) >= 6]
            hit = [t for t in substantive if (alias, t) in cited]
            spans, start = [], None
            for turn_id in snap["order"] + [None]:
                quiet = turn_id is not None and (alias, turn_id) not in cited
                if quiet and start is None:
                    start = turn_id
                if not quiet and start is not None:
                    last = snap["order"][snap["order"].index(turn_id) - 1] if turn_id else snap["order"][-1]
                    spans.append((snap["order"].index(last) - snap["order"].index(start) + 1, start, last))
                    start = None
            extraction[alias] = {
                "substantive_turns": len(substantive), "substantive_turns_cited": len(hit),
                "longest_uncited_spans": [{"turns": n, "from": a, "to": b} for n, a, b in sorted(spans, reverse=True)[:5]],
                "note": "Most turns in a meeting carry no item. Spot-check the longest uncited spans.",
            }
    for name in ("inventory", "draft"):
        path = run_path(run, "passes", f"{name}.json")
        if path.exists():
            done = read_json(path).get("chunks_processed") or {}
            chunks = read_json(run_path(run, "packets", name, "chunks.json"), default={})
            for alias, items in chunks.items():
                extraction.setdefault(alias, {})[f"{name}_chunks"] = f"{len(done.get(alias) or [])}/{len(items)}"
    return {"discovery": discovery, "retrieval": retrieval, "recording_completeness": completeness,
            "extraction": extraction, "review_checks": run["checks"]}


def _discovery_statement(disc, counts):
    if disc["method"] == "explicit_ids":
        return "The user named the recordings. No search for other relevant calls was made."
    if disc["method"] == "name_query":
        return ("Recordings were found by a title search. Plaud matches titles only and scans at most 500 recordings, "
                "so other relevant calls may exist.")
    if disc["method"] == "full_window_listing":
        if disc["exhausted"]:
            return f"Every recording in the window was listed and given a disposition; {counts.get('undecided', 0)} remain undecided."
        return "The window listing stopped before the last page, so the window is only partly covered."
    return "Discovery was not recorded."
