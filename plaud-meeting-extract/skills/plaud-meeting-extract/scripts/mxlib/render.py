"""Deliverables rendered from validated records: review queue, audit record, manager readout.

Nothing here interprets the meeting. Every sentence comes from a record
field, so the readout cannot introduce a claim the records do not hold.
"""

from pathlib import Path

from .env import bundle_state, effective_caps, load_env, run_path
from .plaud import load_snapshots
from .reconcile import coverage, read_pass
from .util import MxError, fmt_ms, now_iso, read_json, read_jsonl, scan_secrets, write_json, write_text
from .validate import cell_evidence, review_fields

TYPE_LABEL = {"action": "Action", "decision": "Decision", "question": "Open question", "issue": "Issue",
              "dependency": "Dependency", "milestone": "Milestone"}
PLURAL = {"action": "Actions", "decision": "Decisions", "question": "Open questions", "issue": "Issues",
          "dependency": "Dependencies", "milestone": "Milestones"}
MAIN_FIELD = {"action": "deliverable", "decision": "decision", "question": "question", "issue": "issue",
              "dependency": "dependency", "milestone": "claim"}
MANAGER_LIMIT = 3


def _val(record, name):
    return (record["fields"].get(name) or {}).get("value")


def _ref(doc, snaps, eid, quote=True):
    ev = doc["evidence"].get(eid)
    if not ev:
        return eid
    turn = snaps.get(ev["rec"], {}).get("turns", {}).get(ev["turn"], {})
    head = f"{ev['rec']} {ev['turn']} @{fmt_ms(turn.get('start'))} {turn.get('speaker', '?')}"
    return f"{head}: \"{ev['quote']}\"" if quote else head


def _owner(record):
    cell = record["fields"].get("owner") or {}
    if cell.get("value"):
        return str(cell["value"])
    if cell.get("speaker"):
        return f"Unknown ({cell['speaker']}, not identified)"
    return "Unknown" if "owner" in record["fields"] else ""


def _dates(record):
    out = []
    for date in record.get("dates") or []:
        text = date["normalized"] or f"\"{date['original']}\""
        if date.get("rule"):
            text = f"rule: {date['rule']}"
        extra = f" ({date['date_type']}"
        if date.get("tz_basis") and date["tz_basis"] != "unstated":
            extra += f", {date['tz_basis']}"
        if date.get("ambiguity"):
            extra += f"; ambiguous: {date['ambiguity']}"
        out.append(f"{date['role']} {text}{extra})")
    return "; ".join(out)


def state_line(record):
    """One line giving each state dimension by name."""
    f = record["fields"]
    t = record["type"]
    if t == "action":
        parts = [f"speech act {_val(record, 'speech_act')}", f"assignment {_val(record, 'assignment')}",
                 f"acceptance {_val(record, 'acceptance')}", f"condition {_val(record, 'condition')}",
                 f"execution {_val(record, 'execution')}", f"lifecycle {_val(record, 'lifecycle')}",
                 f"verification {_val(record, 'verification')}"]
        cond = f.get("condition") or {}
        if cond.get("text"):
            parts[3] += f" ({cond['text']})"
        return ", ".join(parts)
    if t == "decision":
        return f"class {_val(record, 'class')}, authority {_val(record, 'authority') or 'not evidenced'}, lifecycle {_val(record, 'lifecycle')}"
    if t == "question":
        return f"answer state {_val(record, 'answer_state')}"
    if t == "issue":
        line = f"class {_val(record, 'class')}, state {_val(record, 'state')}"
        if _val(record, "blocks_step"):
            line += f", blocks: {_val(record, 'blocks_step')}"
        return line
    if t == "dependency":
        return f"party {_val(record, 'party') or 'unknown'}, state {_val(record, 'state')}, acceptance {_val(record, 'acceptance')}"
    line = f"type {_val(record, 'milestone_type')}, status {_val(record, 'status')}"
    if _val(record, "confirmed_by"):
        line += f", confirmed by {_val(record, 'confirmed_by')}"
    return line


def _first_ref(doc, snaps, record):
    main = record["fields"].get(MAIN_FIELD[record["type"]]) or {}
    ids = cell_evidence(main)
    return _ref(doc, snaps, ids[0], quote=False) if ids else ""


def build_review_queue(run, doc, disp, snaps):
    """Route consequential uncertainty. Each entry holds one field or item."""
    queue = []

    def add(priority, target, field, question, resolve, look):
        queue.append({"priority": priority, "target": target, "field": field, "question": question,
                      "what_would_resolve": resolve, "where_to_look": look})

    for hold in run["holds"]:
        if hold["status"] == "open":
            add("high", hold["target"], None, hold["question"], "The user's answer for this exact item.", hold["why"])
    for record in doc["records"]:
        rid, look = record["id"], _first_ref(doc, snaps, record)
        review = record.get("review") or {}
        queued = set()
        for name, cell in record["fields"].items():
            unknown = cell.get("unknown")
            if unknown:
                queued.add(name)
                firm = record["type"] == "action" and _val(record, "speech_act") in ("commitment", "assignment")
                add("high" if firm or name == "authority" else "medium", rid, name,
                    f"{TYPE_LABEL[record['type']]} {rid}: {name} is unknown. {unknown['why']}",
                    unknown["resolve_with"], unknown["look_at"])
            support = cell.get("support") or {}
            if support.get("verdict") == "partial":
                queued.add(name)
                add("high", rid, name, f"{rid}.{name}: the evidence supports this only in part. {support.get('note', '')}".strip(),
                    "Read the cited turn and its neighbors.", look)
        for date in record.get("dates") or []:
            support = date.get("support") or {}
            if support.get("verdict") == "partial":
                queued |= {"dates", f"dates:{date['role']}"}
                add("high", rid, f"dates:{date['role']}", f"{rid} {date['role']} date {date['original']!r}: the evidence "
                    f"supports this only in part. {support.get('note', '')}".strip(), "Read the cited turn and its neighbors.", look)
        noted = [name for name in review_fields(record) if name not in queued]
        if review.get("state") == "unresolved_field" and review.get("note") and noted:
            add("medium", rid, ",".join(noted), f"{rid}: {', '.join(noted)} held for review. {review['note']}",
                "Read the cited turn and its neighbors.", look)
        if review.get("state") == "conflicting_evidence":
            add("high", rid, ",".join(review.get("fields") or []), f"{rid}: the meeting left conflicting statements. {review.get('note', '')}".strip(),
                "A decision from the people who disagreed, or the authoritative source.", look)
        if record["type"] == "milestone" and _val(record, "status") in ("confirmed", "reported_done"):
            add("medium", rid, "status", f"{rid}: milestone reported as {_val(record, 'status')}. A meeting statement is a report.",
                "The authoritative tracker or the confirming party's written record.", look)
        if record["type"] == "action" and _val(record, "execution") == "reported_complete":
            add("medium", rid, "execution", f"{rid}: completion was reported in the meeting and is not verified.",
                record.get("done_when") or "Evidence of the finished deliverable.", look)
        if record["type"] == "action" and _val(record, "acceptance") == "accepted" and not (record["fields"].get("owner") or {}).get("value"):
            add("high", rid, "owner", f"{rid}: someone accepted this work but the person is not identified.",
                "Identify the speaker from the roster, calendar invite or the audio.", look)
    for change in doc.get("changes", []):
        if change["type"] in ("unresolved_conflict", "corrected_recollection", "cancellation", "reopening"):
            ids = change.get("changing_evidence") or [e for c in change.get("competing", []) for e in c["evidence"]]
            add("high" if change["type"] == "unresolved_conflict" else "medium", change["target"], ",".join(change["fields"]),
                f"{change['id']}: {change['type'].replace('_', ' ')} on {change['target']}. {change.get('note', '')}".strip(),
                "Confirm the event type and the resulting value.", _ref(doc, snaps, ids[0], quote=False) if ids else "")
    inv = {i["id"]: i for i in read_pass(run, "inventory")["items"]}
    for row in disp["inventory"]:
        item = inv.get(row["id"], {})
        if row["disposition"] in ("insufficient_support", "out_of_scope") and item.get("critical"):
            add("medium", row["id"], None, f"Unresolved item set aside as {row['disposition']}: {item.get('statement', '')}",
                "Confirm it does not belong in the record.", row["note"])
    for row in disp["lints"]:
        if row["verdict"] == "stands":
            parts = row["id"].split(":")
            add("low", parts[2], parts[3] if len(parts) > 3 else None, f"A support warning was overruled: {row['note']}",
                "Read the cited turn.", row["id"])
    for check_id, check in (doc.get("source_checks") or {}).items():
        if check["agrees"] == "no":
            add("high", check["record"], check["field"], f"{check['source']} says {check['value']!r} as of {check['as_of']}; "
                "the meeting said otherwise. Both values are kept.", check.get("verification_required") or f"Check {check['source']}.", check_id)
    for alias, snap in snaps.items():
        meta = snap["snapshot"]
        if meta["completeness"]["abrupt_ending"]:
            add("medium", {"recording": alias}, None, f"Recording {alias} ends mid-sentence. Later commitments may be missing.",
                "Check whether the meeting continued after the recording stopped.", f"{alias} {snap['order'][-1]}")
        if meta["capture_fidelity"].startswith(("model_transcribed", "mixed")):
            add("medium", {"recording": alias}, None, f"Recording {alias} was copied into the snapshot by the model, not captured by a tool.",
                "Spot-check quotes against Plaud, or rerun with the capture hook.", alias)
    rank = {"high": 0, "medium": 1, "low": 2}
    queue.sort(key=lambda q: rank[q["priority"]])
    for index, entry in enumerate(queue, 1):
        entry["id"] = f"RQ-{index:03d}"
    return queue


def _rank(record, doc, order):
    f, t = record["fields"], record["type"]
    review = (record.get("review") or {}).get("state")
    score = 10
    if t == "issue" and _val(record, "class") == "blocker" and _val(record, "state") == "open":
        score = 100
    elif review == "conflicting_evidence":
        score = 90
    elif t == "milestone" and _val(record, "status") in ("confirmed", "scheduled", "at_risk"):
        score = 80
    elif t == "action" and _val(record, "lifecycle") == "active" and (_val(record, "speech_act") == "commitment" or _val(record, "acceptance") == "accepted"):
        score = 70 if _val(record, "execution") != "reported_complete" else 40
    elif t == "dependency" and _val(record, "state") in ("unresolved", "requested"):
        score = 65
    elif t == "question" and _val(record, "answer_state") != "answered":
        score = 60
    elif t == "decision" and _val(record, "class") == "new_approval":
        score = 55
    elif t == "action" and _val(record, "lifecycle") == "active":
        score = 45
    if (record.get("scope") or {}).get("project_relevant") == "no":
        score = 0
    ids = cell_evidence(f.get(MAIN_FIELD[t]) or {})
    ev = doc["evidence"].get(ids[0]) if ids else None
    pos = order.get((ev["rec"], ev["turn"]), 0) if ev else 0
    return (-score, pos)


def _checks_table(run):
    caps = effective_caps(run)
    lines = ["| Check | Status | Detail |", "|---|---|---|"]
    for name, check in sorted(run["checks"].items()):
        detail = check["detail"]
        if isinstance(detail, list):
            detail = "; ".join(str(d) for d in detail)
        lines.append(f"| {name} | {check['status']} | {detail or ''} |")
    known = set(run["checks"])
    if "tool_guard" not in known:
        status = "NOT RUN" if caps["tool_guard"] == "none" else "PASSED"
        lines.append(f"| tool_guard | {status} | {'no hook enforced the read-only boundary; it rests on instructions' if status == 'NOT RUN' else 'hook active'} |")
    if caps["audio_review"] == "none" and "audio_review" not in known:
        lines.append("| audio_review | NOT RUN | no authorized audio review was available |")
    if caps["current_source_checks"] == "none" and "current_source_checks" not in known:
        lines.append("| current_source_checks | NOT RUN | no authorized current source was in the manifest; statuses are as of meeting end |")
    return lines


def render(run, published=False):
    """Write the evidence record, audit record, review queue and manager readout."""
    final = read_json(run_path(run, "checks", "final.json"), default={})
    folder = run_path(run, "reconcile")
    doc, disp = read_json(folder / "records.json"), read_json(folder / "dispositions.json")
    from .reconcile import _doc_hash
    if not final.get("passed") or final.get("records_hash") != _doc_hash(doc, disp):
        raise MxError("render refused: the current records have not passed 'validate final'. "
                      "The readout is generated only from validated records.")
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    env = load_env(run["environment_id"])
    order = {(alias, t): i for alias, s in snaps.items() for i, t in enumerate(s["order"])}
    queue = build_review_queue(run, doc, disp, snaps)
    cov = coverage(run, doc)
    usage = read_jsonl(run_path(run, "usage.jsonl"))
    corrections = read_json(run_path(run, "reconcile", "corrections_applied.json"), default={"applied": [], "challenged": [], "orphaned": []})
    history = read_json(run_path(run, "history", "match.json"), default=None)
    out = run_path(run, "out")
    out.mkdir(exist_ok=True)

    times = {"meeting": {a: {"start_at": s["snapshot"]["recording"]["start_at"], "basis": s["snapshot"]["recording"]["start_at_basis"]}
                         for a, s in snaps.items()},
             "retrieved_at": {a: s["snapshot"]["retrieved_at"] for a, s in snaps.items()},
             "status_as_of": "meeting end", "tracker_as_of": run["times"]["tracker_as_of"], "rendered_at": now_iso()}
    record = {
        "schema": "mx.evidence_record/1", "run_id": run["run_id"], "environment_id": run["environment_id"],
        "employer": env["employer"], "project": env["project"], "bundle": run["bundle"], "model": run.get("model"),
        "capabilities": run["capabilities"], "manifest": run["manifest"],
        "bindings": run["bindings"], "holds": run["holds"],
        "sources": {a: s["snapshot"] for a, s in snaps.items()},
        "times": times, "coverage": cov, "checks": run["checks"],
        "speakers": doc.get("speakers", {}), "evidence": doc["evidence"], "records": doc["records"],
        "changes": doc.get("changes", []), "source_checks": doc.get("source_checks", {}),
        "notes": doc.get("notes", []), "rendered_with": _rendered_with(),
        "dispositions": disp, "stage_benefit": final.get("stage_benefit"),
        "review_queue": queue, "corrections": corrections, "history": history, "usage": usage,
    }
    write_json(out / "evidence_record.json", record)
    write_json(out / "review_queue.json", queue)
    audit = _audit(run, env, doc, disp, snaps, queue, cov, times, usage, corrections, history, final)
    manager = _manager(run, env, doc, snaps, queue, order, cov, times)
    for name, text in (("audit_record.md", audit), ("manager_readout.md", manager)):
        hits = scan_secrets(text)
        if hits:
            raise MxError(f"render refused: {name} would contain access material {hits[:3]}")
        write_text(out / name, text)
    result = {"out": str(out), "published": None}
    if published:
        dest = Path(env["output_dir"])
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / f"meeting_readout_{run['run_id']}.md"
        write_text(target, manager)
        write_text(dest / f"meeting_audit_{run['run_id']}.md", audit)
        result["published"] = str(target)
    return result


def _rendered_with():
    state = bundle_state()
    return {"bundle_version": state["bundle_version"], "hash": state["hash"]}


def _manager(run, env, doc, snaps, queue, order, cov, times):
    records = [r for r in doc["records"] if (r.get("scope") or {}).get("project_relevant") != "no"]
    ranked = sorted(records, key=lambda r: _rank(r, doc, order))
    lines = [f"# Meeting readout: {env['project']}", ""]
    for alias, snap in sorted(snaps.items()):
        title = (run["bindings"].get(snap["snapshot"]["recording_id"]) or {}).get("title") or snap["snapshot"]["recording_id"]
        lines.append(f"- Source {alias}: {title}. Recording started {times['meeting'][alias]['start_at'] or 'time unknown'} "
                     f"({times['meeting'][alias]['basis']}).")
    lines += ["- Every status below is as of the end of the meeting. It is not the current tracker status.",
              "- Draft for review. Nothing was sent, scheduled, closed or written to a tracker.", ""]
    lines.append(f"## Top items ({min(MANAGER_LIMIT, len(ranked))} of {len(records)})")
    lines.append("")
    for index, record in enumerate(ranked[:MANAGER_LIMIT], 1):
        lines.append(f"{index}. **{TYPE_LABEL[record['type']]} {record['id']}.** {record['statement']}")
        owner, dates = _owner(record), _dates(record)
        sites = "; ".join(f"{x.get('name') or x['as_spoken']} ({x.get('store_id') or 'no store id'}, {x['match']})" for x in record.get("sites") or [])
        if sites:
            lines.append(f"   - Site: {sites}")
        if owner:
            lines.append(f"   - Owner: {owner}")
        if dates:
            lines.append(f"   - Dates: {dates}")
        lines.append(f"   - State: {state_line(record)}")
        lines.append(f"   - Source: {_first_ref(doc, snaps, record)}")
    if len(ranked) > MANAGER_LIMIT:
        lines += ["", f"The other {len(ranked) - MANAGER_LIMIT} item(s) are in the audit record. This list is a ranking, not the inventory."]
    high = [q for q in queue if q["priority"] == "high"]
    shown = (high + [q for q in queue if q["priority"] == "medium"])[:8]
    lines += ["", f"## Needs your review ({len(high)} high priority, {len(queue)} in total)", ""]
    for entry in shown:
        lines.append(f"- **{entry['id']}** [{entry['priority']}] {entry['question']}")
        lines.append(f"  - Resolve with: {entry['what_would_resolve']}")
        lines.append(f"  - Look at: {entry['where_to_look']}")
    if len(queue) > len(shown):
        lines.append(f"- {len(queue) - len(shown)} more entries are in review_queue.json.")
    if not queue:
        lines.append("- Nothing is queued.")
    changes = doc.get("changes", [])
    if changes:
        lines += ["", "## Changes recorded in the meeting", ""]
        wording = {"reschedule": "Rescheduled", "corrected_recollection": "Corrected recollection (the plan did not change)",
                   "clarification": "Clarified", "reassignment": "Reassigned", "cancellation": "Canceled",
                   "reopening": "Reopened", "unresolved_conflict": "Unresolved conflict"}
        for change in changes:
            detail = f"{change.get('before')!r} to {change.get('after')!r}" if change["type"] != "unresolved_conflict" else \
                " versus ".join(repr(c["value"]) for c in change.get("competing", []))
            lines.append(f"- {wording[change['type']]}: {change['target']} {', '.join(change['fields'])}: {detail}.")
    if doc.get("notes"):
        lines += ["", "## Reviewer notes", "", f"- The reconciler left {len(doc['notes'])} note(s) about this recording. They are in the audit record."]
    lines += ["", "## Counts", "", "| Type | Total | Held for review |", "|---|---|---|"]
    for rtype, label in TYPE_LABEL.items():
        subset = [r for r in records if r["type"] == rtype]
        held = [r for r in subset if (r.get("review") or {}).get("state", "ready_for_review") != "ready_for_review"]
        lines.append(f"| {label} | {len(subset)} | {len(held)} |")
    lines += ["", "## Coverage", "", f"- Discovery: {cov['discovery']['statement']}"]
    for alias, ret in sorted(cov["retrieval"].items()):
        comp = cov["recording_completeness"][alias]
        lines.append(f"- {alias}: {ret['retrieved_items']} of {ret['reported_total'] or 'an unreported number of'} turns retrieved "
                     f"({ret['capture_fidelity']})." + (" The recording ends mid-sentence." if comp["abrupt_ending"] else ""))
    not_run = [line for line in _checks_table(run)[2:] if "| NOT RUN |" in line or "| FAILED |" in line]
    lines += ["", "## Checks that did not run or failed", ""]
    lines += [f"- {l.split('|')[1].strip()}: {l.split('|')[2].strip()}. {l.split('|')[3].strip()}" for l in not_run] or ["- None."]
    lines += ["", "Full inventory, evidence and dispositions: audit_record.md and evidence_record.json in the run folder."]
    return "\n".join(lines) + "\n"


def _audit(run, env, doc, disp, snaps, queue, cov, times, usage, corrections, history, final):
    caps = effective_caps(run)
    L = [f"# Audit record: run {run['run_id']}", "",
         f"- Environment: {run['environment_id']} ({env['employer']}, {env['project']})",
         f"- Configuration bundle: {run['bundle']['bundle_version']} ({run['bundle']['hash']}); model: {run.get('model') or 'not recorded'}",
         f"- Manifest: {run['manifest'].get('hash')} frozen {run['manifest'].get('frozen_at')}; scope: {run['manifest'].get('retrieval_scope')}",
         f"- Status as of: meeting end. Tracker as of: {times['tracker_as_of'] or 'no tracker was read'}.",
         f"- Rerun reason: {run.get('reason') or 'first run for this source and configuration'}"]
    rendered = _rendered_with()
    if rendered["hash"] != run["bundle"]["hash"]:
        L.append(f"- Rendered with bundle {rendered['bundle_version']} ({rendered['hash']}), which differs from the bundle the run started with.")
    L += ["", "## Sources", "", "| Alias | Recording | Representation | Fingerprint | Retrieved | Fidelity | Binding evidence |", "|---|---|---|---|---|---|---|"]
    for alias, snap in sorted(snaps.items()):
        meta = snap["snapshot"]
        binding = run["bindings"].get(meta["recording_id"], {})
        ev = binding.get("employer_eligible", {})
        L.append(f"| {alias} | {meta['recording_id']} | {meta['representation']} | {meta['fingerprint'][:23]} | {meta['retrieved_at']} | "
                 f"{meta['capture_fidelity']} | {ev.get('evidence_type')}: {ev.get('evidence')} |")
    L += ["", "## Capabilities", "", "| Capability | Declared | Observed |", "|---|---|---|"]
    for key, value in run["capabilities"]["declared"].items():
        L.append(f"| {key} | {value} | {run['capabilities'].get('observed', {}).get(key, '')} |")
    L += ["", "## Checks", ""] + _checks_table(run)
    L += ["", "## Coverage", "", f"- Discovery: {cov['discovery']['statement']} Window: {cov['discovery']['window']}. "
          f"Candidates: {cov['discovery']['candidates']}."]
    for alias in sorted(cov["retrieval"]):
        L.append(f"- Retrieval {alias}: {cov['retrieval'][alias]}")
        L.append(f"- Recording completeness {alias}: {cov['recording_completeness'][alias]}")
        L.append(f"- Extraction {alias}: {cov['extraction'].get(alias)}")
    if doc.get("speakers"):
        L += ["", "## Speakers (labels are local to each recording)", "", "| Recording | Label | Person | Basis | Note |", "|---|---|---|---|---|"]
        for alias, labels in sorted(doc["speakers"].items()):
            for label, entry in sorted(labels.items()):
                L.append(f"| {alias} | {label} | {entry.get('person') or 'not identified'} | {entry['basis']} | {entry.get('note') or ''} |")
    if doc.get("notes"):
        L += ["", f"## Reviewer notes ({len(doc['notes'])})", "", "Free text from the passes and the reconciler. A note is not a validated field.", ""]
        L += [f"- {note}" for note in doc["notes"]]
    for rtype, label in TYPE_LABEL.items():
        subset = [r for r in doc["records"] if r["type"] == rtype]
        if not subset:
            continue
        L += ["", f"## {PLURAL[rtype]} ({len(subset)})"]
        for record in subset:
            L += ["", f"### {record['id']}: {record['statement']}", ""]
            if record.get("parent") or record.get("group"):
                L.append(f"- Parent: {record.get('parent') or 'none'}; presentation group: {record.get('group') or 'none'}")
            if record["type"] == "action":
                L.append(f"- Kind: {record.get('kind', 'deliverable')}; done when: {record.get('done_when')}")
            scope = record.get("scope")
            if scope:
                L.append(f"- Project relevance: {scope['project_relevant']} ({scope['basis']})")
            review = record.get("review") or {"state": "ready_for_review"}
            L.append(f"- Review state: {review['state']}" + (f" on {review.get('fields')}" if review.get("fields") else ""))
            if review.get("note"):
                L.append(f"- Review note: {review['note']}")
            L += ["", "| Field | Value | Basis | Support | Evidence |", "|---|---|---|---|---|"]
            for name, cell in record["fields"].items():
                value = cell.get("value")
                if name == "owner":
                    value = _owner(record)
                if cell.get("text"):
                    value = f"{value} ({cell['text']})"
                support = cell.get("support") or {}
                sup = support.get("verdict", "")
                if support.get("risk", "none") != "none":
                    sup += f" (risk: {support['risk']})"
                if support.get("note"):
                    sup += f": {support['note']}"
                evs = "<br>".join(_ref(doc, snaps, e) for e in cell_evidence(cell))
                if cell.get("unknown"):
                    u = cell["unknown"]
                    evs = (evs + "<br>" if evs else "") + f"Unknown because: {u['why']} Resolve with: {u['resolve_with']} Look at: {u['look_at']}"
                L.append(f"| {name} | {value} | {cell['basis']} | {sup} | {evs} |")
            for date in record.get("dates") or []:
                L.append(f"| date:{date['role']} | {date['normalized']} from \"{date['original']}\" ({date['date_type']}, {date['precision']}, "
                         f"tz {date.get('tz_basis') or 'unstated'}{', rule: ' + date['rule'] if date.get('rule') else ''}"
                         f"{', ambiguity: ' + date['ambiguity'] if date.get('ambiguity') else ''}) | transcript | "
                         f"{(date.get('support') or {}).get('verdict', '')} | {'<br>'.join(_ref(doc, snaps, e) for e in date['evidence'])} |")
            for qty in record.get("quantities") or []:
                L.append(f"| quantity | {qty['operator']} {qty['value']} {qty.get('unit') or ''} {qty.get('currency') or ''} from \"{qty['original']}\" | transcript | "
                         f"{(qty.get('support') or {}).get('verdict', '')} | {'<br>'.join(_ref(doc, snaps, e) for e in qty['evidence'])} |")
            for site in record.get("sites") or []:
                L.append(f"| site | {site.get('store_id') or 'no id'} {site.get('name') or ''} as spoken \"{site['as_spoken']}\" ({site['match']}) | "
                         f"transcript | | {'<br>'.join(_ref(doc, snaps, e) for e in site['evidence'])} |")
            links = record.get("links") or {}
            if links:
                L += ["", f"- Links: {links}"]
    if doc.get("changes"):
        L += ["", "## Change events", "", "| Id | Target | Type | Fields | Before | After | Original evidence | Changing evidence |", "|---|---|---|---|---|---|---|---|"]
        for c in doc["changes"]:
            L.append(f"| {c['id']} | {c['target']} | {c['type']} | {', '.join(c['fields'])} | {c.get('before')} | {c.get('after')} | "
                     f"{'<br>'.join(_ref(doc, snaps, e) for e in c.get('original_evidence', []))} | "
                     f"{'<br>'.join(_ref(doc, snaps, e) for e in c.get('changing_evidence', []))} |")
            for comp in c.get("competing") or []:
                L.append(f"| | | competing | | {comp['value']} | | {'<br>'.join(_ref(doc, snaps, e) for e in comp['evidence'])} | |")
    if doc.get("source_checks"):
        L += ["", "## Current-source checks (read only)", "", "| Id | Record | Field | Source | Value | As of | Agrees | Verification required |", "|---|---|---|---|---|---|---|---|"]
        for cid, c in doc["source_checks"].items():
            L.append(f"| {cid} | {c['record']} | {c['field']} | {c['source']} | {c['value']} | {c['as_of']} | {c['agrees']} | {c.get('verification_required', '')} |")
    inv = {i["id"]: i for i in read_pass(run, "inventory")["items"]}
    L += ["", "## Unresolved-item inventory and dispositions", "", "| Item | Kind | Statement | Disposition | Records | Note |", "|---|---|---|---|---|---|"]
    for row in disp["inventory"]:
        item = inv.get(row["id"], {})
        L.append(f"| {row['id']} | {item.get('kind')} | {item.get('statement')} | {row['disposition']} | {', '.join(row.get('records') or [])} | {row['note']} |")
    if disp["removed"]:
        L += ["", "## Draft records removed in reconciliation", ""] + [f"- {r['id']}: {r['reason']} {r.get('records') or ''}. {r['note']}" for r in disp["removed"]]
    L += ["", "## Stage benefit (this run)", "", f"- {final.get('stage_benefit')}",
          "- These counts say what reconciliation changed. They do not say whether the changes were correct. The benchmark measures that."]
    L += ["", f"## Later-mention review ({len(disp['later_mentions'])} rulings)", ""]
    L += [f"- {r['id']}: {r['verdict']}" + (f" ({r.get('change')})" if r.get("change") else "") + (f". {r['note']}" if r.get("note") else "") for r in disp["later_mentions"]] or ["- No candidates."]
    if disp["lints"]:
        L += ["", "## Support warnings and rulings", ""] + [f"- {r['id']}: {r['verdict']}. {r['note']}" for r in disp["lints"]]
    L += ["", f"## Review queue ({len(queue)})", ""]
    L += [f"- {q['id']} [{q['priority']}] {q['question']} Resolve with: {q['what_would_resolve']} Look at: {q['where_to_look']}" for q in queue] or ["- Empty."]
    if run["holds"]:
        L += ["", "## Holds", ""] + [f"- {h['id']} [{h['status']}] {h['question']} ({h['why']})" for h in run["holds"]]
    L += ["", "## Human corrections", "", f"- Applied: {len(corrections['applied'])}; challenged by changed evidence: {len(corrections['challenged'])}; "
          f"without a matching record: {len(corrections['orphaned'])}"]
    L += [f"  - {c}" for c in corrections["challenged"] + corrections["orphaned"]]
    if history:
        L += ["", "## History match", "", f"- {history.get('summary')}"]
    L += ["", "## Cost and latency (observed only)", ""]
    L += [f"- {u.get('stage')}: {u}" for u in usage] or ["- No usage was recorded. Plaud Work Credits are not observable from this tool."]
    return "\n".join(L) + "\n"
