"""Persistent history per environment: item register, carryovers, human corrections.

The register is the tool's own record of what earlier runs found. It is not
the project tracker, and nothing here writes to a tracker.
"""

import re
from pathlib import Path

from .env import env_root, run_path, save_run, set_check
from .plaud import load_snapshots
from .util import (MxError, append_jsonl, canonical, now_iso, read_json, read_jsonl, sha256_text,
                   write_json)
from .validate import cell_evidence, record_evidence

MAIN_FIELD = {"action": "deliverable", "decision": "decision", "question": "question", "issue": "issue",
              "dependency": "dependency", "milestone": "claim"}
STATE_FIELDS = ("speech_act", "assignment", "acceptance", "condition", "execution", "lifecycle", "verification",
                "class", "authority", "answer_state", "state", "status", "party", "milestone_type", "owner")
MODEL_NAMES = {"model", "claude", "assistant", "ai", "llm", "gpt", "chatgpt"}


def _tokens(text):
    stop = {"the", "and", "for", "with", "that", "this", "from", "will", "about", "into", "have", "been"}
    return {t[:6] for t in re.findall(r"[a-z]{3,}|\d+", (text or "").lower()) if t not in stop}


def run_key(run):
    prints = sorted(p["fingerprint"] for p in (run.get("pins") or {}).values())
    return sha256_text(canonical([prints, run["bundle"]["hash"]]))[:16]


def rerun_guard(run):
    """Refuse to reprocess an unchanged source and configuration without a reason."""
    key = run_key(run)
    run["run_key"] = key
    runs = env_root(run["environment_id"]) / "runs"
    for other in sorted(runs.glob("*/run.json")):
        prior = read_json(other)
        if prior["run_id"] != run["run_id"] and prior.get("run_key") == key and prior.get("status") == "finished":
            if not run.get("reason"):
                raise MxError(f"run {prior['run_id']} already processed this exact source version with this configuration. "
                              f"Reuse {other.parent / 'out'}. To reprocess, start the run with --reason.")
            run["reprocess_of"] = prior["run_id"]
    save_run(run)
    return key


def _register(env_id):
    return read_json(env_root(env_id) / "register" / "items.json", default={})


def _save_register(env_id, items):
    write_json(env_root(env_id) / "register" / "items.json", items)


def _event(env_id, event):
    event["at"] = now_iso()
    append_jsonl(env_root(env_id) / "register" / "events.jsonl", event)


def invalidate_source(env_id, recording_id, fingerprint, run_id):
    """Mark items derived from an older version of a recording as stale."""
    items = _register(env_id)
    stale = []
    for item in items.values():
        for anchor in item["anchors"]:
            if anchor["recording_id"] == recording_id and anchor["fingerprint"] != fingerprint and item["status"] != "stale_source_changed":
                item["status_before_stale"] = item["status"]
                item["status"] = "stale_source_changed"
                stale.append(item["item_id"])
                _event(env_id, {"event": "stale_source_changed", "item_id": item["item_id"], "run_id": run_id,
                                "recording_id": recording_id, "new_fingerprint": fingerprint})
                break
    if stale:
        _save_register(env_id, items)
    return stale


def _anchor(doc, snaps, record):
    by_rec = {}
    for eid in cell_evidence(record["fields"].get(MAIN_FIELD[record["type"]]) or {}) or record_evidence(record):
        ev = doc["evidence"].get(eid)
        if ev and ev["rec"] in snaps:
            turn = snaps[ev["rec"]]["turns"].get(ev["turn"])
            if turn:
                by_rec.setdefault(ev["rec"], set()).add(turn["segment_uid"])
    return [{"recording_id": snaps[a]["snapshot"]["recording_id"], "fingerprint": snaps[a]["snapshot"]["fingerprint"],
             "segment_uids": sorted(uids)} for a, uids in sorted(by_rec.items())]


def _key(record):
    sites = sorted(str(s.get("store_id") or s["as_spoken"]).lower() for s in record.get("sites") or [])
    main = (record["fields"].get(MAIN_FIELD[record["type"]]) or {}).get("value")
    return {"sites": sites, "workstream": record.get("workstream"),
            "milestone": (record["fields"].get("milestone_type") or {}).get("value"),
            "tokens": sorted(_tokens(str(main) + " " + record["statement"]))}


def _state(record):
    out = {name: record["fields"][name].get("value") for name in STATE_FIELDS if name in record["fields"]}
    out["dates"] = [[d["role"], d["date_type"], d["normalized"] or d["original"]] for d in record.get("dates") or []]
    return out


def match(run):
    """Propose links between this run's records and the register. Conservative by design.

    Identity rests on a stable id, the same source anchor, or the site,
    workstream, milestone and deliverable. Owner and due date can change, so
    they never decide identity.
    """
    doc = read_json(run_path(run, "reconcile", "records.json"))
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    items = _register(run["environment_id"])
    duplicates = {a for a, s in snaps.items() if s["snapshot"]["duplicate_of"]}
    rows, matched = [], set()
    for record in doc["records"]:
        anchors = _anchor(doc, snaps, record)
        key = _key(record)
        row = {"record": record["id"], "type": record["type"], "statement": record["statement"],
               "status": "new", "item_id": None, "candidates": [], "decision": None}
        if record.get("carryover_of") in items:
            row.update(status="stable_id", item_id=record["carryover_of"], decision="same")
        else:
            for item in items.values():
                if item["type"] != record["type"]:
                    continue
                same_source = any(a["recording_id"] == b["recording_id"] and set(a["segment_uids"]) & set(b["segment_uids"])
                                  for a in anchors for b in item["anchors"])
                if same_source:
                    row.update(status="same_source", item_id=item["item_id"], decision="same")
                    break
                if key["sites"] != item["key"]["sites"] or key["milestone"] != item["key"]["milestone"]:
                    continue
                union = set(key["tokens"]) | set(item["key"]["tokens"])
                score = len(set(key["tokens"]) & set(item["key"]["tokens"])) / max(1, len(union))
                if score >= 0.45:
                    row["candidates"].append({"item_id": item["item_id"], "score": round(score, 2),
                                              "statement": item["statement"], "last_evidenced": item["last_evidenced"]})
            if row["status"] == "new" and row["candidates"]:
                row["status"] = "candidate"
                row["candidates"].sort(key=lambda c: -c["score"])
        if all(a["recording_id"] in {snaps[d]["snapshot"]["recording_id"] for d in duplicates} for a in anchors) and anchors and duplicates:
            row["duplicate_recording"] = True
        if row["item_id"]:
            matched.add(row["item_id"])
        rows.append(row)
    silent = [{"item_id": i["item_id"], "statement": i["statement"], "last_evidenced": i["last_evidenced"]}
              for i in items.values() if i["item_id"] not in matched and i["status"] == "active"]
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("new", "candidate", "same_source", "stable_id")}
    out = {"schema": "mx.history_match/1", "run_id": run["run_id"], "rows": rows, "not_mentioned": silent,
           "summary": f"{counts}; {len(silent)} active register item(s) were not mentioned. Silence closes nothing "
                      "and leaves each item's last-evidenced date as it was."}
    run_path(run, "history").mkdir(exist_ok=True)
    write_json(run_path(run, "history", "match.json"), out)
    return out


def decide(run, record_id, item_id):
    """Record the reviewer's ruling on a candidate: an item id, or 'new'."""
    path = run_path(run, "history", "match.json")
    out = read_json(path)
    for row in out["rows"]:
        if row["record"] == record_id:
            if item_id == "new":
                row.update(decision="new", item_id=None)
            elif item_id in {c["item_id"] for c in row["candidates"]} or row["item_id"] == item_id:
                row.update(decision="same", item_id=item_id)
            else:
                raise MxError(f"{item_id} is not a candidate for {record_id}")
            write_json(path, out)
            return row
    raise MxError(f"{record_id} is not in the match file")


def commit(run, reviewed_by):
    """Write this run's reviewed records into the register. Idempotent per run key."""
    if not (reviewed_by or "").strip() or reviewed_by.lower() in MODEL_NAMES:
        raise MxError("the register changes only after a person reviewed the run; pass --reviewed-by with their name")
    if not run_path(run, "out", "evidence_record.json").exists():
        raise MxError("render the run before committing it to the register")
    env_id = run["environment_id"]
    doc = read_json(run_path(run, "reconcile", "records.json"))
    out = read_json(run_path(run, "history", "match.json"))
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    items = _register(env_id)
    by_id = {r["id"]: r for r in doc["records"]}
    key = run.get("run_key") or run_key(run)
    meeting = {a: s["snapshot"]["recording"]["start_at"] for a, s in snaps.items()}
    seen = {e.get("dedupe") for e in read_jsonl(env_root(env_id) / "register" / "events.jsonl")}
    summary = {"new": 0, "changed": 0, "unchanged": 0, "duplicate": 0, "canceled": 0, "superseded": 0, "skipped_already_committed": 0}
    for row in out["rows"]:
        record = by_id[row["record"]]
        anchors = _anchor(doc, snaps, record)
        dedupe = sha256_text(canonical([key, record["type"], anchors]))[:16]
        if dedupe in seen:
            summary["skipped_already_committed"] += 1
            continue
        stamp = {"run_id": run["run_id"], "recording_ids": [a["recording_id"] for a in anchors],
                 "meeting_start": sorted(v for v in meeting.values() if v)[:1] or [None]}
        if row.get("duplicate_recording"):
            summary["duplicate"] += 1
            _event(env_id, {"event": "duplicate", "record": record["id"], "run_id": run["run_id"], "dedupe": dedupe})
            continue
        state = _state(record)
        lifecycle = state.get("lifecycle")
        if row["decision"] == "same" and row["item_id"] in items:
            item = items[row["item_id"]]
            changed = sorted(k for k in state if state[k] != item["state"].get(k))
            kind = "changed" if changed else "unchanged"
            if lifecycle in ("canceled", "superseded") and item["status"] == "active":
                kind = lifecycle
                item["status"] = lifecycle
            item["state"] = state
            item["statement"] = record["statement"]
            item["last_evidenced"] = stamp
            item["versions"] += 1 if kind != "unchanged" else 0
            item["anchors"] = item["anchors"] + [a for a in anchors if a not in item["anchors"]]
            summary[kind] += 1
            _event(env_id, {"event": kind, "item_id": item["item_id"], "fields": changed, "run_id": run["run_id"],
                            "reviewed_by": reviewed_by, "dedupe": dedupe})
        else:
            item_id = f"IT-{len(items) + 1:05d}"
            item = {"item_id": item_id, "type": record["type"], "key": _key(record), "statement": record["statement"],
                    "state": state, "status": lifecycle if lifecycle in ("canceled", "superseded") else "active",
                    "first_seen": stamp, "last_evidenced": stamp, "anchors": anchors, "versions": 1}
            if row["status"] == "candidate" and row["decision"] is None:
                item["possible_duplicate_of"] = [c["item_id"] for c in row["candidates"]]
            items[item_id] = item
            summary["new"] += 1
            _event(env_id, {"event": "new", "item_id": item_id, "run_id": run["run_id"], "reviewed_by": reviewed_by, "dedupe": dedupe})
    _save_register(env_id, items)
    set_check(run, "history_commit", "PASSED", f"{summary}; reviewed by {reviewed_by}")
    save_run(run)
    return summary


# Human corrections

def _corr_path(env_id, kind):
    return env_root(env_id) / "corrections" / f"{kind}_corrections.jsonl"


def correction_add(run, record_id, field, new_value, reviewer, source, note=None):
    if not reviewer.strip() or reviewer.lower() in MODEL_NAMES:
        raise MxError("a correction names the person who made it")
    doc = read_json(run_path(run, "reconcile", "records.json"))
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    record = next((r for r in doc["records"] if r["id"] == record_id), None)
    if not record:
        raise MxError(f"{record_id} is not in the final records")
    if field not in record["fields"]:
        raise MxError(f"{record_id} has no field '{field}'")
    hashes = {}
    for eid in set(record_evidence(record)):
        ev = doc["evidence"][eid]
        turn = snaps[ev["rec"]]["turns"][ev["turn"]]
        hashes[turn["segment_uid"]] = {"recording_id": snaps[ev["rec"]]["snapshot"]["recording_id"],
                                       "text_sha256": sha256_text(turn["text"])}
    path = _corr_path(run["environment_id"], "record")
    entry = {"id": f"COR-{len(read_jsonl(path)) + 1:04d}", "at": now_iso(), "reviewer": reviewer, "source": source,
             "note": note, "run_id": run["run_id"], "type": record["type"], "field": field,
             "old_value": record["fields"][field].get("value"), "new_value": new_value,
             "main_anchor": _anchor(doc, snaps, record), "evidence_hashes": hashes}
    append_jsonl(path, entry)
    return entry


def corrections_apply(run):
    """Carry reviewed corrections into this run, or flag the evidence change that challenges them."""
    env_id = run["environment_id"]
    path = run_path(run, "reconcile", "records.json")
    doc = read_json(path)
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    by_uid = {}
    for alias, snap in snaps.items():
        for turn in snap["turns"].values():
            by_uid[(snap["snapshot"]["recording_id"], turn["segment_uid"])] = (alias, turn)
    in_run = {s["snapshot"]["recording_id"] for s in snaps.values()}
    result = {"applied": [], "challenged": [], "orphaned": [], "list": []}
    for corr in read_jsonl(_corr_path(env_id, "record")):
        recs = {h["recording_id"] for h in corr["evidence_hashes"].values()}
        if not recs & in_run:
            continue
        changed = [uid for uid, h in corr["evidence_hashes"].items()
                   if (h["recording_id"], uid) not in by_uid or sha256_text(by_uid[(h["recording_id"], uid)][1]["text"]) != h["text_sha256"]]
        if changed:
            result["challenged"].append(f"{corr['id']} ({corr['field']} = {corr['new_value']!r} by {corr['reviewer']}): "
                                        f"the cited text changed in {len(changed)} segment(s); review it again")
            continue
        want = {(a["recording_id"], uid) for a in corr["main_anchor"] for uid in a["segment_uids"]}
        target = None
        for record in doc["records"]:
            if record["type"] != corr["type"] or corr["field"] not in record["fields"]:
                continue
            have = set()
            for eid in record_evidence(record):
                ev = doc["evidence"][eid]
                turn = snaps[ev["rec"]]["turns"][ev["turn"]]
                have.add((snaps[ev["rec"]]["snapshot"]["recording_id"], turn["segment_uid"]))
            if want & have:
                target = record
                break
        if not target:
            result["orphaned"].append(f"{corr['id']} ({corr['field']} = {corr['new_value']!r}): no record in this run cites the corrected passage")
            continue
        cell = target["fields"][corr["field"]]
        cell.update(value=corr["new_value"], basis="correction", ref=corr["id"])
        if cell.get("evidence"):
            cell["support"] = {"verdict": "supports", "risk": "none", "note": f"value set by reviewed correction {corr['id']}"}
        if corr["field"] == "owner":
            cell["identity"] = "named_in_speech"
        cell.pop("unknown", None)
        result["applied"].append(f"{corr['id']} -> {target['id']}.{corr['field']} = {corr['new_value']!r}")
        result["list"].append({"id": corr["id"]})
    write_json(path, doc)
    write_json(run_path(run, "reconcile", "corrections_applied.json"), result)
    return result


def applied_corrections(run):
    return read_json(run_path(run, "reconcile", "corrections_applied.json"), default={"list": []})["list"]


def transcript_correction_add(run, alias, turn_id, original, corrected, approved_by, reason, cls):
    """Record a corrected reading beside the raw text. The raw text never changes."""
    protected = {"negation", "modality", "name", "date", "number"}
    if cls not in protected | {"other"}:
        raise MxError(f"class must be one of {sorted(protected | {'other'})}")
    if cls in protected and (not approved_by.strip() or approved_by.lower() in MODEL_NAMES):
        raise MxError(f"a correction to a {cls} changes meaning; a person must approve it by name")
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    turn = snaps.get(alias, {}).get("turns", {}).get(turn_id)
    if not turn:
        raise MxError(f"{alias} {turn_id} does not exist")
    if original not in turn["text"]:
        raise MxError(f"the original wording is not in the raw text of {turn_id}: {turn['text'][:200]!r}")
    path = _corr_path(run["environment_id"], "transcript")
    entry = {"id": f"TC-{len(read_jsonl(path)) + 1:04d}", "at": now_iso(), "recording_id": snaps[alias]["snapshot"]["recording_id"],
             "segment_uid": turn["segment_uid"], "raw_sha256": sha256_text(turn["text"]), "original": original,
             "corrected": corrected, "approved_by": approved_by, "reason": reason, "class": cls}
    append_jsonl(path, entry)
    return entry


def transcript_corrections(env_id):
    return {c["id"]: c for c in read_jsonl(_corr_path(env_id, "transcript"))}
