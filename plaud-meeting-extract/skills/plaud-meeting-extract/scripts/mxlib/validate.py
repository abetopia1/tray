"""Record validation: structure, mechanical evidence checks, state rules, lints.

Mechanical checks prove that a citation exists and its quote matches the
pinned text. They cannot prove that the quote supports the claim. The lints
at the end flag the common ways a valid quote fails to support a field, and
each lint needs an explicit verdict during reconciliation.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from . import schema
from .env import mx_home, run_path
from .plaud import load_snapshots
from .util import (MxError, SKILL_DIR, canonical, loose_text, norm_text, quote_matches, read_json,
                   read_jsonl, scan_secrets, sha256_text)

PREFIX = {"action": "A", "decision": "D", "question": "Q", "issue": "I", "dependency": "P", "milestone": "M"}

# Per type: field -> (required, allowed values or None, value needing no evidence).

FIELDS = {
    "action": {
        "deliverable": (True, None, None),
        "owner": (True, None, None),
        "speech_act": (True, ["proposal", "request", "assignment", "commitment", "progress_report"], None),
        "assignment": (True, ["self", "by_other", "none"], "none"),
        "acceptance": (True, ["accepted", "not_evidenced", "declined"], "not_evidenced"),
        "condition": (True, ["none", "unknown", "met", "not_met"], "none"),
        "execution": (True, ["not_evidenced", "not_started", "in_progress", "blocked", "reported_complete"], "not_evidenced"),
        "lifecycle": (True, ["active", "canceled", "superseded", "closed"], "active"),
        "verification": (True, ["none", "transcript_report", "supporting_artifact_checked", "closure_reviewed"], "none"),
    },
    "decision": {
        "decision": (True, None, None),
        "class": (True, ["new_approval", "reported_prior_approval", "clarification", "policy_reminder",
                         "rejected_proposal", "forecast"], None),
        "authority": (True, None, None),
        "lifecycle": (True, ["active", "canceled", "superseded"], "active"),
    },
    "question": {
        "question": (True, None, None),
        "answer_state": (True, ["unanswered", "answered", "deferred"], "unanswered"),
        "answer": (False, None, None),
        "owner": (False, None, None),
    },
    "issue": {
        "issue": (True, None, None),
        "class": (True, ["issue", "risk", "blocker"], None),
        "blocks_step": (False, None, None),
        "state": (True, ["open", "mitigated", "resolved_reported"], "open"),
        "owner": (False, None, None),
    },
    "dependency": {
        "dependency": (True, None, None),
        "party": (True, None, None),
        "state": (True, ["unresolved", "requested", "confirmed_reported", "confirmed_verified"], "unresolved"),
        "acceptance": (True, ["accepted", "not_evidenced", "declined"], "not_evidenced"),
    },
    "milestone": {
        "claim": (True, None, None),
        "milestone_type": (True, None, None),
        "status": (True, ["proposed", "planned", "scheduled", "confirmed", "reported_done", "verified_done",
                          "at_risk", "unknown"], "unknown"),
        "confirmed_by": (False, None, None),
    },
}

# These states can only come from a checked artifact or a human review.

BEYOND_TRANSCRIPT = {
    ("action", "verification"): {"supporting_artifact_checked", "closure_reviewed"},
    ("action", "lifecycle"): {"closed"},
    ("dependency", "state"): {"confirmed_verified"},
    ("milestone", "status"): {"verified_done"},
}

NEEDS_UNKNOWN = {("action", "owner"), ("decision", "authority"), ("dependency", "party")}

INQUIRY = re.compile(r"\b(ask|asks|asking|check with|checks with|follow up with|follows up with|reach out|reaches out|"
                     r"request|requests|inquire|ping|pings|find out|confirm with|confirms with|chase|query|e-?mail .{0,40}\bto (?:ask|confirm|check))\b", re.I)

ACTION_VERBS = ("send", "sends", "email", "emails", "schedule", "schedules", "arrange", "arranges", "book", "books",
                "order", "orders", "update", "updates", "create", "creates", "draft", "drafts", "review", "reviews",
                "test", "tests", "install", "installs", "configure", "configures", "ship", "ships", "call", "calls",
                "confirm", "confirms", "ask", "asks", "share", "shares", "submit", "submits", "fix", "fixes",
                "provide", "provides", "set up", "sets up", "introduce", "introduces", "escalate", "escalates",
                "verify", "verifies", "check", "checks", "deliver", "delivers", "prepare", "prepares", "upload",
                "uploads", "publish", "publishes", "enter", "enters", "complete", "completes", "notify", "notifies")

HEDGES = re.compile(r"\b(might|maybe|perhaps|possibly|probably|could|i think|i guess|i suppose|hopefully|"
                    r"we'll see|try to|should be able|if i can|if we can|not sure|no promises|in theory|would like to|ideally)\b", re.I)
NEGATION = re.compile(r"\b(not|never|no longer|hasn't|haven't|hadn't|didn't|doesn't|don't|won't|can't|cannot|isn't|aren't|wasn't|weren't|nothing|nobody|none)\b", re.I)

OPERATORS = [
    (re.compile(r"\b(more than|over|above|greater than|exceed\w*|upwards of)\b", re.I), ">"),
    (re.compile(r"\b(at least|no less than|no fewer than|minimum of|a minimum of)\b", re.I), ">="),
    (re.compile(r"\b(less than|fewer than|under|below)\b", re.I), "<"),
    (re.compile(r"\b(at most|no more than|up to|maximum of|a maximum of)\b", re.I), "<="),
    (re.compile(r"\b(about|around|roughly|approximately|approx|or so|give or take|ish)\b", re.I), "~"),
]

GENERIC_DATE_TYPES = {"deadline", "eta", "checkpoint", "appointment", "planning_date", "event", "unknown"}
DATE_ROLES = {"due", "eta", "checkpoint", "appointment", "planning", "milestone", "event", "effective"}
CHANGE_TYPES = {
    "reschedule": ("dates:",),
    "corrected_recollection": ("dates:", "fields.", "sites", "quantities"),
    "clarification": ("dates:", "fields.", "sites", "quantities"),
    "reassignment": ("fields.owner", "fields.assignment", "fields.acceptance"),
    "cancellation": ("fields.lifecycle",),
    "reopening": ("fields.lifecycle", "fields.execution", "fields.state", "fields.answer_state"),
    "unresolved_conflict": ("dates:", "fields.", "sites", "quantities"),
}


class Report:
    def __init__(self):
        self.errors, self.warnings, self.lints = [], [], []

    def err(self, code, where, msg):
        self.errors.append({"code": code, "where": where, "msg": msg})

    def warn(self, code, where, msg):
        self.warnings.append({"code": code, "where": where, "msg": msg})

    def lint(self, code, record, field, msg):
        self.lints.append({"id": f"LINT:{code}:{record}:{field}", "code": code, "record": record,
                           "field": field, "msg": msg})

    def as_dict(self):
        return {"errors": self.errors, "warnings": self.warnings, "lints": self.lints}


def transcript_corrections(env_id):
    from .env import env_root
    return {c["id"]: c for c in read_jsonl(env_root(env_id) / "corrections" / "transcript_corrections.jsonl")}


def load_profile(run):
    return read_json(SKILL_DIR / "profiles" / f"{run['profile']}.json")


def load_context(run):
    ref = next((r for r in run["manifest"]["references"] if r["kind"] == "context_pack"), None)
    return read_json(run_path(run, ref["file"])) if ref else {}


def _site_index(pack):
    """Map each lowercased site name or alias to the store ids it could mean."""
    index = {}
    for site in pack.get("sites", []):
        for name in [site.get("name")] + list(site.get("aliases", [])) + [site.get("store_id")]:
            if name:
                index.setdefault(str(name).lower(), set()).add(str(site.get("store_id")))
    return index


def cell_evidence(cell):
    return list(cell.get("evidence") or []) if isinstance(cell, dict) else []


def record_evidence(record):
    ids = []
    for cell in record.get("fields", {}).values():
        ids += cell_evidence(cell)
    for group in ("dates", "quantities", "sites"):
        for item in record.get(group, []) or []:
            ids += list(item.get("evidence") or [])
    return ids


def validate_records(run, doc, stage, corrections=None):
    """Check a draft or final records document. Returns a Report."""
    rep = Report()
    for problem in schema.validate(doc, "records"):
        rep.err("SCHEMA", problem.split(":")[0], problem)
    if rep.errors:
        return rep
    if doc.get("environment_id") != run["environment_id"] or doc.get("run_id") != run["run_id"]:
        rep.err("ISOLATION", "$", "environment_id and run_id must match this run")
    if doc.get("stage") != stage:
        rep.err("STAGE", "$.stage", f"expected stage '{stage}'")

    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    profile, pack = load_profile(run), load_context(run)
    evidence = doc.get("evidence", {})
    _check_evidence(rep, evidence, snaps, transcript_corrections(run["environment_id"]))
    _check_speakers(rep, doc.get("speakers", {}), evidence, snaps, pack)
    _check_foreign_ids(rep, run, doc)

    ids = [r["id"] for r in doc["records"]]
    for dup in {i for i in ids if ids.count(i) > 1}:
        rep.err("DUPLICATE_ID", dup, "record ids must be unique")
    by_id = {r["id"]: r for r in doc["records"]}
    used = set()
    correction_ids = {c["id"] for c in (corrections or [])}
    ref_ids = {r["id"] for r in run["manifest"]["references"]} | correction_ids | set(doc.get("source_checks", {}))
    turn_order = {(alias, t): i for alias, s in snaps.items() for i, t in enumerate(s["order"])}

    for record in doc["records"]:
        ctx = dict(rep=rep, record=record, by_id=by_id, evidence=evidence, snaps=snaps, profile=profile,
                   pack=pack, stage=stage, ref_ids=ref_ids, speakers=doc.get("speakers", {}), order=turn_order)
        _check_record(ctx)
        used.update(record_evidence(record))
    for change in doc.get("changes", []):
        _check_change(rep, change, by_id, evidence, turn_order, doc.get("changes", []))
        used.update(change.get("original_evidence", []) + change.get("changing_evidence", []))
        for comp in change.get("competing", []) or []:
            used.update(comp.get("evidence", []))
    _check_conflicts(rep, doc)
    for spk in doc.get("speakers", {}).values():
        for entry in spk.values():
            used.update(entry.get("evidence", []))
    for eid in sorted(set(evidence) - used):
        rep.warn("UNUSED_EVIDENCE", eid, "evidence entry is cited by no field")
    for kind, excerpt in scan_secrets(canonical(doc)):
        rep.err("SECRET", "$", f"access material ({kind}) found in the record: {excerpt}")
    return rep


def _check_evidence(rep, evidence, snaps, tcorr=None):
    tcorr = tcorr or {}
    for eid, ev in evidence.items():
        snap = snaps.get(ev["rec"])
        if not snap:
            rep.err("SOURCE_MISSING", eid, f"recording alias {ev['rec']} is not a pinned source of this run")
            continue
        turn = snap["turns"].get(ev["turn"])
        if not turn:
            rep.err("TURN_MISSING", eid, f"turn {ev['turn']} does not exist in {ev['rec']}")
            continue
        text = turn["text"]
        if ev.get("reading") == "corrected":
            corr = tcorr.get(ev.get("correction_id"))
            if not corr or corr["segment_uid"] != turn["segment_uid"]:
                rep.err("CORRECTION_MISSING", eid, "a corrected reading names an approved transcript correction for this turn")
                continue
            if corr["raw_sha256"] != sha256_text(turn["text"]):
                rep.err("CORRECTION_STALE", eid, f"the raw text of {ev['turn']} changed after correction {corr['id']} was approved")
                continue
            text = turn["text"].replace(corr["original"], corr["corrected"])
        if not quote_matches(ev["quote"], text):
            if loose_text(ev["quote"]) and loose_text(ev["quote"]) in loose_text(turn["text"]):
                rep.err("QUOTE_ALTERED", eid, f"quote differs from the pinned text in case or punctuation. Pinned text of "
                        f"{ev['turn']}: {turn['text'][:300]!r}")
            else:
                rep.err("QUOTE_MISMATCH", eid, f"quote is not in {ev['rec']} {ev['turn']}. Pinned text: {turn['text'][:300]!r}")
        if ev.get("speaker") and ev["speaker"] != turn["speaker"]:
            rep.err("SPEAKER_MISMATCH", eid, f"{ev['turn']} was spoken by {turn['speaker']!r}, not {ev['speaker']!r}")
        if ev.get("ts") is not None:
            lo, hi = turn.get("start"), turn.get("end")
            if lo is not None and hi is not None and not (lo <= ev["ts"] <= hi):
                rep.err("TIMESTAMP_BOUNDS", eid, f"timestamp {ev['ts']} ms is outside {ev['turn']} ({lo} to {hi} ms)")


def _check_speakers(rep, speakers, evidence, snaps, pack):
    people = {p["id"]: p for p in pack.get("people", [])}
    for alias, labels in speakers.items():
        snap = snaps.get(alias)
        if not snap:
            rep.err("SOURCE_MISSING", f"speakers.{alias}", "speaker map names a recording that is not pinned")
            continue
        known = set(snap["snapshot"]["speakers"])
        for label, entry in labels.items():
            where = f"speakers.{alias}.{label}"
            if label not in known:
                rep.err("SPEAKER_UNKNOWN", where, f"label is not in recording {alias}. Labels there: {sorted(known)}")
            basis, person = entry["basis"], entry.get("person")
            for eid in entry.get("evidence", []):
                if eid not in evidence:
                    rep.err("EVIDENCE_MISSING", where, f"{eid} is not in the evidence table")
                elif evidence[eid]["rec"] != alias:
                    rep.err("SPEAKER_CROSS_RECORDING", where, "a speaker label is resolved only by evidence from its own "
                            "recording; the same label in another recording can be another person")
            if basis == "unknown" and person:
                rep.err("SPEAKER_BASIS", where, "a named person needs a basis other than 'unknown'")
            if basis != "unknown" and not person:
                rep.err("SPEAKER_BASIS", where, "basis is given but no person is named")
            if basis == "plaud_label" and re.fullmatch(r"(?i)(speaker\s*\d+|unknown)", label):
                rep.err("SPEAKER_BASIS", where, "a generic label such as 'Speaker 2' names nobody")
            if basis in ("self_identified", "addressed_by_name", "context_roster"):
                quotes = " ".join(evidence[e]["quote"] for e in entry.get("evidence", []) if e in evidence)
                if not entry.get("evidence"):
                    rep.err("SPEAKER_BASIS", where, f"basis '{basis}' needs evidence from the transcript")
                elif basis != "context_roster" and person and person.split()[0].lower() not in quotes.lower():
                    rep.err("SPEAKER_BASIS", where, f"the cited quotes never say '{person.split()[0]}'")
            if basis == "context_roster" and entry.get("person_id") not in people:
                rep.err("SPEAKER_BASIS", where, "context_roster needs a person_id from the context pack roster")


def _check_foreign_ids(rep, run, doc):
    """A record must not name a recording that belongs to another environment."""
    index = read_json(mx_home() / "bindings_index.json", default={})
    text = canonical(doc)
    for rec_id, owner in index.items():
        if owner != run["environment_id"] and rec_id in text:
            rep.err("ISOLATION", "$", f"the document names recording {rec_id}, which is bound to another environment")


def _quotes(ctx, ids):
    return [ctx["evidence"][e]["quote"] for e in ids if e in ctx["evidence"]]


def _check_cell(ctx, name, cell, spec):
    rep, record = ctx["rep"], ctx["record"]
    where = f"{record['id']}.{name}"
    _required, allowed, absent = spec
    value, basis, ev = cell.get("value"), cell.get("basis"), cell_evidence(cell)
    for eid in ev:
        if eid not in ctx["evidence"]:
            rep.err("EVIDENCE_MISSING", where, f"{eid} is not in the evidence table")
    if allowed is not None and value not in allowed:
        rep.err("VALUE", where, f"{value!r} is not one of {allowed}")
        return
    if basis == "context_pack":
        rep.err("CONTEXT_OVERREACH", where, "context can resolve who or where a reference means. It cannot supply "
                "what was said. Use basis 'transcript' with evidence, or 'not_stated'.")
    absent_value = value is None or (absent is not None and value == absent)
    if basis in ("not_stated", "not_applicable"):
        if not absent_value:
            rep.err("UNSUPPORTED_VALUE", where, f"value {value!r} is asserted with basis '{basis}'. Cite transcript "
                    f"evidence, or use {absent!r}." if absent is not None else
                    f"value {value!r} is asserted with basis '{basis}'. Cite evidence or set the value to null.")
    elif basis == "transcript":
        if not ev:
            rep.err("NO_EVIDENCE", where, "a field taken from the transcript needs at least one evidence reference")
        if value is None:
            rep.err("VALUE", where, "basis is 'transcript' but the value is null; use basis 'not_stated'")
    elif basis in ("correction", "reference"):
        if cell.get("ref") not in ctx["ref_ids"]:
            rep.err("REF_MISSING", where, f"basis '{basis}' needs 'ref' naming an applied correction, a manifest "
                    "reference or a recorded source check")
    beyond = BEYOND_TRANSCRIPT.get((record["type"], name), set())
    if value in beyond and basis not in ("correction", "reference"):
        rep.err("BEYOND_TRANSCRIPT", where, f"'{value}' needs a checked artifact or a reviewed closure. A statement in a "
                "meeting is a report. Keep the reported state and route the item to review.")
    if value is None and (record["type"], name) in NEEDS_UNKNOWN and not cell.get("unknown"):
        rep.err("UNKNOWN_REASON", where, "an unknown here needs 'unknown': why it is unknown, what would resolve it, "
                "and where to look")
    if ctx["stage"] == "final" and ev:
        _check_support(rep, record, where, cell.get("support"), {name}, "field that cites evidence")


def review_fields(record):
    """Names held for review. 'fields.owner' and 'owner' mean the same field."""
    names = (record.get("review") or {}).get("fields") or []
    return {n[7:] if n.startswith("fields.") else n for n in names}


def _check_support(rep, record, where, support, keys, what):
    if not support:
        rep.err("SUPPORT_MISSING", where, f"final records need a support verdict on every {what}")
    elif support["verdict"] == "unsupported":
        rep.err("UNSUPPORTED", where, "the support verdict says the evidence does not support this value. "
                "Correct it or remove the claim.")
    elif support["verdict"] == "partial":
        review = record.get("review") or {}
        if review.get("state", "ready_for_review") == "ready_for_review" or not keys & review_fields(record):
            rep.err("PARTIAL_NOT_ROUTED", where, "partial support must set review.state to 'unresolved_field' "
                    f"and list {sorted(keys)[0]!r} in review.fields")
    elif support.get("risk", "none") != "none" and not support.get("note"):
        rep.err("RISK_NOTE", where, "a named interpretation risk needs a note saying why the value still stands")


def _check_record(ctx):
    rep, record = ctx["rep"], ctx["record"]
    rid, rtype = record["id"], record["type"]
    if not rid.startswith(PREFIX[rtype] + "-"):
        rep.err("ID_PREFIX", rid, f"a {rtype} id starts with '{PREFIX[rtype]}-'")
    fields = record.get("fields", {})
    spec = FIELDS[rtype]
    for name, (required, _a, _d) in spec.items():
        if required and name not in fields:
            rep.err("FIELD_MISSING", f"{rid}.{name}", f"a {rtype} record needs the field '{name}'")
    for name, cell in fields.items():
        if name not in spec:
            rep.err("FIELD_UNKNOWN", f"{rid}.{name}", f"'{name}' is not a field of {rtype}. Fields: {list(spec)}")
            continue
        _check_cell(ctx, name, cell, spec[name])
    if not any(cell_evidence(c) for c in fields.values()):
        rep.err("NO_EVIDENCE", rid, "the record cites no transcript evidence at all")

    for key in ("parent",):
        target = record.get(key)
        if target and target not in ctx["by_id"]:
            rep.err("LINK", f"{rid}.{key}", f"{target} does not exist")
        if target == rid:
            rep.err("LINK", f"{rid}.{key}", "a record cannot be its own parent")
    for key, targets in (record.get("links") or {}).items():
        for target in ([targets] if isinstance(targets, str) else targets or []):
            if target not in ctx["by_id"]:
                rep.err("LINK", f"{rid}.links.{key}", f"{target} does not exist")
            elif target == rid:
                rep.err("LINK", f"{rid}.links.{key}", "a record cannot link to itself")
    review = record.get("review") or {}
    if review.get("state") in ("unresolved_field", "conflicting_evidence") and not review.get("fields"):
        rep.err("REVIEW", f"{rid}.review", "name the affected fields so only they are held")
    known = set(fields) | {"dates"} | {f"dates:{d['role']}" for d in record.get("dates") or []}
    for name in sorted(review_fields(record) - known):
        rep.err("REVIEW", f"{rid}.review", f"'{name}' is not a field of this record. Use a field name such as "
                "'owner', or 'dates:<role>' for a date.")

    {"action": _rules_action, "decision": _rules_decision, "question": _rules_question,
     "issue": _rules_issue, "dependency": _rules_dependency, "milestone": _rules_milestone}[rtype](ctx, fields)
    _check_dates(ctx)
    _check_quantities(ctx)
    _check_sites(ctx)
    _lint_support(ctx, fields)


def _val(fields, name):
    return (fields.get(name) or {}).get("value")


def _turn_speaker(ctx, eid):
    ev = ctx["evidence"].get(eid)
    if not ev or ev["rec"] not in ctx["snaps"]:
        return None, None
    turn = ctx["snaps"][ev["rec"]]["turns"].get(ev["turn"])
    return (ev["rec"], turn["speaker"]) if turn else (None, None)


def _rules_owner(ctx, fields):
    rep, rid = ctx["rep"], ctx["record"]["id"]
    owner = fields.get("owner")
    if not owner:
        return
    where = f"{rid}.owner"
    if owner.get("basis") == "correction":
        return
    name, identity = owner.get("value"), owner.get("identity")
    if name is None:
        if identity not in ("speaker_unresolved", "unknown", "role_only"):
            rep.err("OWNER", where, "an unnamed owner has identity 'speaker_unresolved', 'role_only' or 'unknown'")
        if identity == "speaker_unresolved" and not owner.get("speaker"):
            rep.err("OWNER", where, "keep the speaker label in 'speaker' so the reviewer can resolve it")
        return
    quotes = " ".join(_quotes(ctx, cell_evidence(owner))).lower()
    first = str(name).split()[0].lower()
    if identity == "named_in_speech":
        if first not in quotes:
            rep.err("OWNER_NOT_IN_EVIDENCE", where, f"the owner evidence never says '{name}'. A named owner must be "
                    "named in the cited words, or resolved from the speaker who made the commitment.")
    elif identity == "speaker_resolved":
        label = owner.get("speaker")
        spoken = {_turn_speaker(ctx, e) for e in cell_evidence(owner)}
        recs = {r for r, s in spoken if s == label}
        if not label or not recs:
            rep.err("OWNER", where, "identity 'speaker_resolved' needs 'speaker' set to the label that spoke an owner-evidence turn")
            return
        for rec in recs:
            entry = (ctx["speakers"].get(rec) or {}).get(label)
            if not entry or not entry.get("person") or entry.get("basis") == "unknown":
                rep.err("OWNER_UNRESOLVED_SPEAKER", where, f"{label} in {rec} is not resolved to a person in the speaker "
                        "map. Leave the owner unnamed with identity 'speaker_unresolved'.")
            elif norm_text(entry["person"]).lower() != norm_text(str(name)).lower():
                rep.err("OWNER", where, f"owner '{name}' differs from the speaker map, which resolves {label} to '{entry['person']}'")
    else:
        rep.err("OWNER", where, "a named owner has identity 'named_in_speech' or 'speaker_resolved'")


def _rules_action(ctx, fields):
    rep, record = ctx["rep"], ctx["record"]
    rid = record["id"]
    _rules_owner(ctx, fields)
    speech, accept = _val(fields, "speech_act"), _val(fields, "acceptance")
    assign, cond = _val(fields, "assignment"), fields.get("condition") or {}
    execu, life, verif = _val(fields, "execution"), _val(fields, "lifecycle"), _val(fields, "verification")

    if speech == "commitment" and assign != "self" and accept != "accepted":
        rep.err("STATE", f"{rid}.speech_act", "a commitment is self-assigned or accepted. An instruction nobody accepted "
                "is an 'assignment', and a wish is a 'request' or 'proposal'.")
    if accept == "accepted":
        acc_ev = set(cell_evidence(fields.get("acceptance") or {}))
        if speech in ("proposal", "request", "assignment") and acc_ev and acc_ev <= set(cell_evidence(fields.get("speech_act") or {})):
            rep.err("ACCEPTANCE", f"{rid}.acceptance", "the request and its acceptance cite the same words. Acceptance needs "
                    "the owner's own agreement, usually in a later turn.")
        owner = fields.get("owner") or {}
        label = owner.get("speaker")
        if label and acc_ev:
            speakers = {_turn_speaker(ctx, e)[1] for e in acc_ev}
            if label not in speakers:
                rep.err("ACCEPTANCE", f"{rid}.acceptance", f"acceptance must be shown in the owner's own words. The owner speaks "
                        f"as {label}; the cited turns are spoken by {sorted(s for s in speakers if s)}.")
    if cond.get("value") in ("unknown", "met", "not_met") and not cond.get("text"):
        rep.err("CONDITION", f"{rid}.condition", "state the condition in 'text', as spoken")
    if cond.get("value") == "unknown" and not cond.get("unknown"):
        rep.err("UNKNOWN_REASON", f"{rid}.condition", "say why the condition's status is unknown and what would settle it")
    if execu == "blocked" and not (record.get("links") or {}).get("blocked_by"):
        rep.err("STATE", f"{rid}.execution", "a blocked action links to its blocker in links.blocked_by")
    if execu == "reported_complete" and verif == "none":
        rep.err("STATE", f"{rid}.verification", "a completion reported in the meeting has verification 'transcript_report'")
    if life == "closed" and verif != "closure_reviewed":
        rep.err("CLOSURE", f"{rid}.lifecycle", "only a reviewed closure closes an action. A reported completion keeps "
                "lifecycle 'active' with execution 'reported_complete'.")
    if not record.get("done_when"):
        rep.err("DONE_WHEN", rid, "state in 'done_when' what evidence would show this one deliverable is complete")

    text = str(_val(fields, "deliverable") or "")
    kind = record.get("kind")
    links = record.get("links") or {}
    if kind == "inquiry":
        outcome = links.get("outcome")
        if not outcome and not record.get("outcome_none_reason"):
            rep.err("INQUIRY_OUTCOME", rid, "an inquiry points to the outcome it seeks in links.outcome (a dependency, "
                    "question or milestone), or gives outcome_none_reason. Asking is one record; the answer is another.")
        for target in ([outcome] if isinstance(outcome, str) else outcome or []):
            other = ctx["by_id"].get(target)
            if not other:
                continue
            if other["type"] == "action":
                rep.err("INQUIRY_OUTCOME", rid, "links.outcome names a dependency, question or milestone, not another action")
            state = _val(other.get("fields", {}), "state") or _val(other.get("fields", {}), "status") or _val(other.get("fields", {}), "answer_state")
            mine = set(cell_evidence(fields.get("execution") or {}))
            theirs = set()
            for cell_name in ("state", "status", "answer_state", "acceptance", "answer"):
                theirs |= set(cell_evidence(other.get("fields", {}).get(cell_name) or {}))
            if state in ("confirmed_reported", "confirmed", "reported_done", "answered") and theirs and theirs <= mine:
                rep.err("INQUIRY_CLOSES_OUTCOME", target, f"{target} is marked '{state}' on the same words that report inquiry {rid} "
                        "as done. Sending a request does not confirm what was requested.")
    elif INQUIRY.search(text):
        rep.lint("INQUIRY_KIND", rid, "deliverable", "the deliverable reads as an inquiry (ask, check with, follow up). "
                 "Set kind 'inquiry' and link the outcome, or explain why it is the outcome itself.")
    verbs = [v for v in ACTION_VERBS if re.search(rf"\b{re.escape(v)}\b", text.lower())]
    stems = {v.rstrip("s") if not v.endswith("ss") else v for v in verbs}
    if len(stems) >= 2 and re.search(r"\b(and|then|also|plus|as well as)\b|;", text.lower()):
        rep.lint("COMPOUND", rid, "deliverable", f"the deliverable holds more than one piece of work ({sorted(stems)}). "
                 "Split it when the parts can be completed, owned, conditioned or timed apart.")


def _rules_decision(ctx, fields):
    rep, rid = ctx["rep"], ctx["record"]["id"]
    cls = _val(fields, "class")
    auth = fields.get("authority") or {}
    if cls == "new_approval" and auth.get("value") is None and not auth.get("unknown"):
        rep.err("UNKNOWN_REASON", f"{rid}.authority", "a new approval with no evidenced decider needs 'unknown' filled in")
    if cls in ("rejected_proposal", "forecast"):
        for other in ctx["by_id"].values():
            if other["type"] == "action" and rid in ((other.get("links") or {}).get("depends_on") or []):
                if _val(other["fields"], "speech_act") == "commitment":
                    rep.warn("DECISION", other["id"], f"commitment depends on {rid}, which is a {cls}; check that the work was really agreed")


def _rules_question(ctx, fields):
    rep, record = ctx["rep"], ctx["record"]
    rid = record["id"]
    state = _val(fields, "answer_state")
    answer = fields.get("answer") or {}
    if state == "answered" and not cell_evidence(answer):
        rep.err("ANSWER", f"{rid}.answer", "an answered question cites the answer")
    if state != "answered" and answer.get("value") is not None:
        rep.err("ANSWER", f"{rid}.answer", f"the question is '{state}' but carries an answer")
    children = [r for r in ctx["by_id"].values() if r.get("parent") == rid]
    if children and state == "answered":
        open_parts = [c["id"] for c in children if _val(c.get("fields", {}), "answer_state") != "answered"]
        if open_parts:
            rep.err("PARTIAL_ANSWER", rid, f"parts {open_parts} are still open, so the parent question is not answered")


def _rules_issue(ctx, fields):
    rep, record = ctx["rep"], ctx["record"]
    rid = record["id"]
    if _val(fields, "class") == "blocker":
        step = fields.get("blocks_step") or {}
        if step.get("value") is None or not cell_evidence(step):
            rep.err("BLOCKER_BASIS", f"{rid}.blocks_step", "a blocker names the next step it prevents and cites the words "
                    "that show it. Missing information alone is an issue or a question.")


def _rules_dependency(ctx, fields):
    rep, rid = ctx["rep"], ctx["record"]["id"]
    party = fields.get("party") or {}
    if _val(fields, "acceptance") == "accepted" and party.get("value") is None:
        rep.err("STATE", f"{rid}.acceptance", "acceptance needs a named party")
    if _val(fields, "state") == "confirmed_reported" and _val(fields, "acceptance") == "not_evidenced":
        rep.warn("STATE", rid, "the dependency is reported confirmed while the party's acceptance is not evidenced")


def _rules_milestone(ctx, fields):
    rep, record = ctx["rep"], ctx["record"]
    rid = record["id"]
    allowed = {m["id"] for m in ctx["profile"].get("milestones", [])}
    mtype = _val(fields, "milestone_type")
    if mtype is not None and allowed and mtype not in allowed:
        rep.err("MILESTONE_TYPE", f"{rid}.milestone_type", f"'{mtype}' is not in the profile taxonomy {sorted(allowed)}")
    if _val(fields, "status") == "confirmed":
        by = fields.get("confirmed_by") or {}
        if by.get("value") is None or not cell_evidence(by):
            rep.err("CONFIRMED_BY", f"{rid}.confirmed_by", "a confirmed milestone names who or what confirmed it, with "
                    "evidence. A planned or proposed date is not a confirmation.")


def _check_dates(ctx):
    rep, record = ctx["rep"], ctx["record"]
    types = {d["id"] for d in ctx["profile"].get("date_types", [])} | GENERIC_DATE_TYPES
    for index, date in enumerate(record.get("dates") or []):
        where = f"{record['id']}.dates[{index}]"
        if date["role"] not in DATE_ROLES:
            rep.err("DATE", where, f"role must be one of {sorted(DATE_ROLES)}")
        if date["date_type"] not in types:
            rep.err("DATE_TYPE", where, f"'{date['date_type']}' is not a known date type. Known: {sorted(types)}")
        quotes = " ".join(_quotes(ctx, date.get("evidence") or []))
        for eid in date.get("evidence") or []:
            if eid not in ctx["evidence"]:
                rep.err("EVIDENCE_MISSING", where, f"{eid} is not in the evidence table")
        if not date.get("evidence"):
            rep.err("NO_EVIDENCE", where, "a date cites the words that state it")
        elif norm_text(date["original"]).lower() not in norm_text(quotes).lower():
            rep.err("DATE_ORIGINAL", where, f"original wording {date['original']!r} is not in the cited quotes")
        normalized = date.get("normalized")
        if normalized is not None:
            try:
                datetime.fromisoformat(normalized)
            except ValueError:
                rep.err("DATE", where, f"normalized {normalized!r} is not an ISO date or datetime")
            if date.get("rule") and not date.get("anchor_resolved"):
                rep.err("DATE_RULE", where, "the date depends on a rule whose anchor is not known yet. Keep the rule and "
                        "leave 'normalized' null until the anchor date is evidenced.")
            if date["precision"] in ("relative", "week", "month", "unknown") and not date.get("resolution_basis"):
                rep.err("DATE", where, f"a '{date['precision']}' expression was normalized to one day. Give "
                        "'resolution_basis', or leave 'normalized' null and describe the ambiguity.")
            if date["precision"] == "datetime" and date.get("tz_basis") in (None, "unstated") and "T" in normalized:
                rep.err("DATE_TZ", where, "a clock time needs a timezone basis, or 'ambiguity' saying the zone was not stated")
        for conv in date.get("conversions") or []:
            _check_conversion(rep, where, date, conv)
        if ctx["stage"] == "final":
            _check_support(rep, record, where, date.get("support"), {f"dates:{date['role']}", "dates"}, "date")


def _check_conversion(rep, where, date, conv):
    try:
        base = datetime.fromisoformat(date["normalized"]).replace(tzinfo=ZoneInfo(date["tz_basis"]))
        want = base.astimezone(ZoneInfo(conv["tz"])).strftime("%Y-%m-%dT%H:%M")
    except Exception as exc:  # bad zone name or missing base time
        rep.err("DATE_TZ", where, f"cannot check the conversion to {conv.get('tz')}: {exc}")
        return
    if conv["value"][:16] != want:
        rep.err("DATE_TZ", where, f"{date['normalized']} {date['tz_basis']} is {want} in {conv['tz']}, not {conv['value']}")


def _check_quantities(ctx):
    rep, record = ctx["rep"], ctx["record"]
    for index, qty in enumerate(record.get("quantities") or []):
        where = f"{record['id']}.quantities[{index}]"
        quotes = norm_text(" ".join(_quotes(ctx, qty.get("evidence") or []))).lower()
        if norm_text(qty["original"]).lower() not in quotes:
            rep.err("QUANTITY_ORIGINAL", where, f"original wording {qty['original']!r} is not in the cited quotes")
        spoken = [op for pattern, op in OPERATORS if pattern.search(qty["original"])]
        expected = spoken[0] if spoken else "="
        if qty["operator"] != expected:
            rep.err("QUANTITY_OPERATOR", where, f"{qty['original']!r} means '{expected}', not '{qty['operator']}'. "
                    "Keep the spoken bound exactly.")
        digits = re.sub(r"[^\d.]", "", str(qty["value"]))
        if digits and digits.rstrip("0").rstrip(".") not in re.sub(r"[,\s]", "", qty["original"]):
            rep.warn("QUANTITY_VALUE", where, f"value {qty['value']} is not written in {qty['original']!r}; check a spelled-out number by hand")


def _check_sites(ctx):
    rep, record = ctx["rep"], ctx["record"]
    index = _site_index(ctx["pack"])
    for i, site in enumerate(record.get("sites") or []):
        where = f"{record['id']}.sites[{i}]"
        quotes = norm_text(" ".join(_quotes(ctx, site.get("evidence") or []))).lower()
        spoken = norm_text(site["as_spoken"]).lower()
        if spoken not in quotes:
            rep.err("SITE_AS_SPOKEN", where, f"{site['as_spoken']!r} is not in the cited quotes")
        candidates = index.get(spoken, set())
        if site["match"] == "verified":
            if not site.get("store_id") or str(site["store_id"]) not in {s for ids in index.values() for s in ids}:
                rep.err("SITE_UNVERIFIED", where, "a verified site carries a store_id found in the context pack")
            elif len(candidates) > 1 and str(site["store_id"]) not in quotes:
                rep.err("SITE_AMBIGUOUS", where, f"{site['as_spoken']!r} could be stores {sorted(candidates)}. Similar site "
                        "names do not merge. Use match 'ambiguous' unless the store number was spoken.")
            elif candidates and str(site["store_id"]) not in candidates:
                rep.err("SITE_MISMATCH", where, f"{site['as_spoken']!r} resolves to {sorted(candidates)} in the context pack, "
                        f"not {site['store_id']}")
        elif site["match"] == "unverified" and len(candidates) > 1:
            rep.err("SITE_AMBIGUOUS", where, f"{site['as_spoken']!r} matches several stores {sorted(candidates)}; use match 'ambiguous'")


def _lint_support(ctx, fields):
    """Flag quotes that often fail to support the field they are attached to."""
    rep, record = ctx["rep"], ctx["record"]
    rid, rtype = record["id"], record["type"]
    index = _site_index(ctx["pack"])
    mine = {norm_text(s["as_spoken"]).lower() for s in record.get("sites") or []}
    mine |= {str(s.get("store_id")).lower() for s in record.get("sites") or []}
    mine |= {str(s.get("name") or "").lower() for s in record.get("sites") or []}

    def quotes_of(name):
        return " ".join(_quotes(ctx, cell_evidence(fields.get(name) or {})))

    firm = []
    if rtype == "action":
        if _val(fields, "speech_act") == "commitment":
            firm.append("speech_act")
        if _val(fields, "acceptance") == "accepted":
            firm.append("acceptance")
        if _val(fields, "execution") == "reported_complete":
            firm.append("execution")
    if rtype == "decision" and _val(fields, "class") in ("new_approval", "reported_prior_approval"):
        firm.append("class")
    if rtype == "milestone" and _val(fields, "status") in ("confirmed", "reported_done", "scheduled"):
        firm.append("status")
    if rtype == "dependency" and _val(fields, "state") == "confirmed_reported":
        firm.append("state")
    if rtype == "question" and _val(fields, "answer_state") == "answered":
        firm.append("answer")
    for name in firm:
        text = quotes_of(name)
        if HEDGES.search(text):
            rep.lint("HEDGED", rid, name, f"the evidence is hedged ({HEDGES.search(text).group(0)!r}). A possibility is not a "
                     "commitment, confirmation or decision.")
        if NEGATION.search(text):
            rep.lint("NEGATED", rid, name, f"the evidence contains a negation ({NEGATION.search(text).group(0)!r}). Check that "
                     "it does not deny the state it is cited for.")
        if text.strip().endswith("?") or re.search(r"\?\s*$", text):
            rep.lint("QUESTION", rid, name, "the evidence is a question. A question asserts nothing.")
    all_quotes = norm_text(" ".join(_quotes(ctx, record_evidence(record)))).lower()
    for name, ids in index.items():
        if len(name) >= 4 and re.search(rf"\b{re.escape(name)}\b", all_quotes) and name not in mine:
            known = {s for s in ids}
            if not (known & {str(s.get("store_id")) for s in record.get("sites") or []}):
                rep.lint("OTHER_SITE", rid, "sites", f"the evidence mentions '{name}', which is not in this record's sites. "
                         "Check that the claim is attached to the right site.")
    # One first-person sentence can state the work, its owner and the commitment.
    # It rarely also states a condition, progress or a result.
    bundle = {"deliverable", "owner", "speech_act", "assignment", "acceptance"}
    counts = {}
    for name, cell in fields.items():
        for eid in cell_evidence(cell):
            counts.setdefault(eid, []).append(name)
    for eid, names in counts.items():
        beyond = [n for n in names if n not in bundle]
        if len(names) >= 6 or (len(names) >= 4 and len(beyond) >= 2 and set(names) & bundle):
            rep.lint("BLANKET_CITATION", rid, eid, f"{eid} is cited for {len(names)} fields ({names}). One passage rarely "
                     "establishes owner, acceptance, condition and progress together. Cite each field's own words.")


def _field_ok(change_type, path):
    return any(path.startswith(prefix) for prefix in CHANGE_TYPES[change_type])


def _check_change(rep, change, by_id, evidence, order, changes):
    cid = change["id"]
    target = by_id.get(change["target"])
    if not target:
        rep.err("CHANGE", cid, f"target {change['target']} does not exist")
        return
    ctype = change["type"]
    for path in change["fields"]:
        if not _field_ok(ctype, path):
            rep.err("CHANGE_SCOPE", cid, f"a {ctype} may change {list(CHANGE_TYPES[ctype])}, not '{path}'. Record a second "
                    "change event if the meeting really changed that too.")
        if path.startswith("fields.") and path.split(".", 1)[1] not in target.get("fields", {}):
            rep.err("CHANGE", cid, f"{change['target']} has no field '{path}'")
        if path.startswith("dates:") and path.split(":", 1)[1] not in {d["role"] for d in target.get("dates") or []}:
            rep.err("CHANGE", cid, f"{change['target']} has no date with role '{path.split(':', 1)[1]}'")
    for key in ("original_evidence", "changing_evidence"):
        for eid in change.get(key, []):
            if eid not in evidence:
                rep.err("EVIDENCE_MISSING", cid, f"{eid} is not in the evidence table")
    if ctype == "unresolved_conflict":
        if len(change.get("competing") or []) < 2:
            rep.err("CHANGE", cid, "an unresolved conflict keeps at least two competing assertions, each with evidence")
        if (target.get("review") or {}).get("state") != "conflicting_evidence":
            rep.err("CHANGE", cid, f"{change['target']} must carry review.state 'conflicting_evidence'")
        return
    if not change.get("original_evidence") or not change.get("changing_evidence"):
        rep.err("CHANGE", cid, "a change event keeps the original evidence and the changing evidence")
        return

    def pos(eid):
        ev = evidence.get(eid)
        return order.get((ev["rec"], ev["turn"]), -1) if ev else -1

    same_rec = {evidence[e]["rec"] for e in change["original_evidence"] + change["changing_evidence"] if e in evidence}
    if len(same_rec) == 1 and max(pos(e) for e in change["original_evidence"]) >= min(pos(e) for e in change["changing_evidence"]):
        rep.err("CHANGE_ORDER", cid, "the changing evidence must come after the original evidence")
    fields = target.get("fields", {})
    if ctype == "cancellation" and (fields.get("lifecycle") or {}).get("value") != "canceled":
        later = [c for c in changes if c["target"] == change["target"] and c["type"] == "reopening"]
        if not later:
            rep.err("CHANGE", cid, f"{change['target']} was canceled, so its lifecycle is 'canceled' unless a later reopening is recorded")
    if ctype == "reassignment":
        owner = (fields.get("owner") or {}).get("value")
        if change.get("after") is not None and owner is not None and str(change["after"]).lower() not in str(owner).lower():
            rep.err("CHANGE", cid, f"after the reassignment the owner is '{change['after']}', but the record says '{owner}'")


def _check_conflicts(rep, doc):
    """A reopening needs something to reopen; attach change lists for cancel checks."""
    by_target = {}
    for change in doc.get("changes", []):
        by_target.setdefault(change["target"], []).append(change)
    ids = [c["id"] for c in doc.get("changes", [])]
    for dup in {i for i in ids if ids.count(i) > 1}:
        rep.err("DUPLICATE_ID", dup, "change ids must be unique")
    records = {r["id"]: r for r in doc["records"]}
    for target, changes in by_target.items():
        types = [c["type"] for c in changes]
        record = records.get(target)
        if not record:
            continue
        fields = record.get("fields", {})
        if "cancellation" in types and "reopening" not in types and (fields.get("lifecycle") or {}).get("value") not in ("canceled", None):
            pass  # reported by _check_change
        if "reopening" in types:
            reported = (fields.get("execution") or {}).get("value") == "reported_complete"
            if "cancellation" not in types and not reported and types.count("reopening") == len(types):
                rep.warn("CHANGE", target, "a reopening usually follows a cancellation or a reported completion; check the event type")
        if record["type"] == "action" and "reassignment" in types:
            acc = fields.get("acceptance") or {}
            last = [c for c in changes if c["type"] == "reassignment"][-1]
            if acc.get("value") == "accepted" and set(cell_evidence(acc)) & set(last.get("original_evidence", [])):
                rep.err("CHANGE_SCOPE", target, "after a reassignment, the earlier owner's acceptance does not carry over. "
                        "Cite the new owner's own acceptance, or set acceptance to 'not_evidenced'.")
