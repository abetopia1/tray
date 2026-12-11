"""Operations around a run: audio review, usage, tool audit, pilot, research log, timezones."""

import random
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .env import effective_caps, env_root, load_env, run_path, save_run, set_check
from .history import MODEL_NAMES
from .plaud import load_snapshots
from .util import (MxError, SKILL_DIR, append_jsonl, mx_home, now_iso, read_json, read_jsonl, wilson,
                   write_json)

# Audio review

def audio_request(run, alias, turn_id, question, window_s=20):
    snaps = load_snapshots(run, representation="transaction") or load_snapshots(run)
    turn = snaps.get(alias, {}).get("turns", {}).get(turn_id)
    if not turn:
        raise MxError(f"{alias} {turn_id} does not exist")
    path = run_path(run, "out", "audio_review.json")
    data = read_json(path, default={"requests": []})
    entry = {"id": f"AR-{len(data['requests']) + 1:03d}", "recording_id": snaps[alias]["snapshot"]["recording_id"],
             "rec": alias, "turn": turn_id, "segment_uid": turn["segment_uid"],
             "from_ms": max(0, (turn["start"] or 0) - window_s * 1000), "to_ms": (turn["end"] or turn["start"] or 0) + window_s * 1000,
             "question": question, "status": "open", "raw_text": turn["text"], "result": None}
    data["requests"].append(entry)
    write_json(path, data)
    return entry


def audio_resolve(run, request_id, reviewer, method, heard, words, speaker, owner, note=None):
    """Record what a listening pass settled. Words, speaker and owner are separate questions."""
    env = load_env(run["environment_id"])
    if method not in ("human_in_app", "authorized_asr"):
        raise MxError("method is human_in_app or authorized_asr")
    if method == "authorized_asr" and not env["audio_review"]["authorized"]:
        raise MxError("this environment has not authorized machine audio review; a person listens in the Plaud app instead")
    if method == "human_in_app" and (not reviewer.strip() or reviewer.lower() in MODEL_NAMES):
        raise MxError("name the person who listened")
    for value in (words, speaker, owner):
        if value not in ("resolved", "unresolved", "not_in_question"):
            raise MxError("each of words, speaker and owner is resolved, unresolved or not_in_question")
    path = run_path(run, "out", "audio_review.json")
    data = read_json(path)
    for entry in data["requests"]:
        if entry["id"] == request_id:
            entry.update(status="resolved", result={"at": now_iso(), "reviewer": reviewer, "method": method, "heard": heard,
                                                    "words": words, "speaker": speaker, "owner": owner, "note": note})
            write_json(path, data)
            open_left = [r["id"] for r in data["requests"] if r["status"] == "open"]
            set_check(run, "audio_review", "PASSED" if not open_left else "NOT RUN",
                      f"{len(data['requests']) - len(open_left)} of {len(data['requests'])} targeted request(s) resolved")
            save_run(run)
            return entry
    raise MxError(f"{request_id} is not an audio review request of this run")


# Usage and tool audit

def usage_add(run, stage, calls=None, tokens=None, duration_ms=None, retries=None, review_minutes=None, note=None):
    entry = {"at": now_iso(), "stage": stage, "calls": calls, "tokens": tokens, "duration_ms": duration_ms,
             "retries": retries, "review_minutes": review_minutes, "note": note}
    append_jsonl(run_path(run, "usage.jsonl"), {k: v for k, v in entry.items() if v is not None})
    return entry


def tool_audit(run):
    """Read the hook's operations log and judge the read-only boundary and pass separation."""
    log = read_jsonl(run_path(run, "ops_log.jsonl"))
    caps = run["capabilities"].setdefault("observed", {})
    if not log:
        set_check(run, "tool_guard", "NOT RUN", "no hook log exists; the read-only boundary rests on instructions and tool grants")
        if effective_caps(run)["isolated_calls"] != "none":
            set_check(run, "context_separation", "NOT RUN", "passes ran as separate calls, but no hook log verifies what each one read")
        save_run(run)
        return {"calls": 0, "denied": 0, "by_tool": {}}
    caps["tool_guard"] = "hook"
    if any(e.get("captured") for e in log):
        caps["raw_capture"] = "hook"
    denied = [e for e in log if e["decision"] == "deny"]
    allowed = [e for e in log if e["decision"] == "allow"]
    by_tool = Counter(e["tool"] for e in allowed)
    set_check(run, "tool_guard", "PASSED", f"{len(allowed)} tool call(s) allowed, {len(denied)} denied by the guard. "
              "Bash is allowed for this tool's own commands and is checked by pattern only.")
    crossed = [e for e in allowed if e.get("pass") and e.get("path") and e.get("crosses")]
    passes = {e.get("pass") for e in log if e.get("pass")}
    if {"inventory", "draft"} <= passes:
        set_check(run, "context_separation", "FAILED" if crossed else "PASSED",
                  f"each pass ran as a restricted agent; {len(crossed)} read(s) outside its own packet")
    elif effective_caps(run)["isolated_calls"] != "none":
        set_check(run, "context_separation", "NOT RUN", "passes ran as separate calls, but the hook log does not identify them")
    save_run(run)
    return {"calls": len(allowed), "denied": len(denied), "by_tool": dict(by_tool),
            "denied_tools": dict(Counter(e["tool"] for e in denied))}


def usage_summary(run):
    rows = read_jsonl(run_path(run, "usage.jsonl"))
    total = {"calls": 0, "tokens": 0, "duration_ms": 0, "retries": 0, "review_minutes": 0}
    for row in rows:
        for key in total:
            total[key] += row.get(key) or 0
    return {"recorded": rows, "totals": total, "tool_calls": tool_audit(run),
            "note": "Only observed figures appear. Plaud Work Credits are not visible to this tool; read them in Plaud."}


# Prospective draft-only pilot

def pilot_sample(env_id, seed, rate):
    """Pick every flagged record and a random share of unflagged records for review."""
    root = env_root(env_id)
    logged = {(r["run_id"], r["record"]) for r in read_jsonl(root / "pilot" / "log.jsonl")}
    rng = random.Random(seed)
    sample = []
    for path in sorted((root / "runs").glob("*/out/evidence_record.json")):
        record = read_json(path)
        flagged = {q["target"] for q in record["review_queue"] if isinstance(q["target"], str)}
        for item in record["records"]:
            key = (record["run_id"], item["id"])
            if key in logged:
                continue
            if item["id"] in flagged:
                sample.append({"run_id": key[0], "record": key[1], "stratum": "flagged", "statement": item["statement"]})
            elif rng.random() < rate:
                sample.append({"run_id": key[0], "record": key[1], "stratum": "unflagged_sample", "statement": item["statement"]})
    out = {"created_at": now_iso(), "seed": seed, "unflagged_rate": rate, "items": sample}
    write_json(root / "pilot" / f"sample-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json", out)
    return out


def pilot_log(env_id, run_id, record, stratum, verdict, minutes, reviewer, note=None):
    if verdict not in ("correct", "corrected", "wrong", "missing_item"):
        raise MxError("verdict is correct, corrected, wrong or missing_item")
    if stratum not in ("flagged", "unflagged_sample"):
        raise MxError("stratum is flagged or unflagged_sample")
    entry = {"at": now_iso(), "run_id": run_id, "record": record, "stratum": stratum, "verdict": verdict,
             "minutes": minutes, "reviewer": reviewer, "note": note}
    append_jsonl(env_root(env_id) / "pilot" / "log.jsonl", entry)
    return entry


def pilot_report(env_id):
    rows = read_jsonl(env_root(env_id) / "pilot" / "log.jsonl")
    out = {"reviewed": len(rows), "strata": {}}
    for stratum in ("flagged", "unflagged_sample"):
        subset = [r for r in rows if r["stratum"] == stratum]
        bad = sum(1 for r in subset if r["verdict"] != "correct")
        low, high = wilson(bad, len(subset))
        out["strata"][stratum] = {"reviewed": len(subset), "needing_correction": bad,
                                  "rate": (bad / len(subset)) if subset else None, "ci95": [low, high],
                                  "review_minutes": sum(r.get("minutes") or 0 for r in subset)}
    out["note"] = ("Rates carry their denominators and 95% intervals. Zero observed corrections in a small sample "
                   "does not show a negligible error rate.")
    return out


# Research log

RESEARCH_REQUIRED = ("title", "kind", "task_measured", "dataset", "denominator", "metric", "comparison_conditions",
                     "publication_status", "limitations", "implication", "decision")
RESEARCH_KINDS = ("new_research", "guide_citing_older_measurements", "vendor_announcement", "internal_measurement")
RESEARCH_DECISIONS = ("no_change_warranted", "experiment_proposed", "promoted")


def research_path():
    return mx_home() / "research_log.jsonl"


def research_add(entry):
    missing = [k for k in RESEARCH_REQUIRED if not str(entry.get(k) or "").strip()]
    if missing:
        raise MxError(f"a research entry needs {missing}. Write 'not reported' where the source gives no figure.")
    if entry["kind"] not in RESEARCH_KINDS:
        raise MxError(f"kind is one of {RESEARCH_KINDS}")
    if entry["decision"] not in RESEARCH_DECISIONS:
        raise MxError(f"decision is one of {RESEARCH_DECISIONS}")
    if entry["decision"] == "promoted":
        result = entry.get("benchmark_result")
        if not result or not Path(result).expanduser().exists():
            raise MxError("a change is promoted only after a benchmark run shows the benefit; pass the results file. "
                          "A paper can justify an experiment. It cannot justify a production change by itself.")
    entry["logged_at"] = now_iso()
    append_jsonl(research_path(), entry)
    return entry


def research_list():
    seed = read_jsonl(SKILL_DIR / "benchmark" / "research_log.seed.jsonl")
    return seed + read_jsonl(research_path())


# Timezones

def tz_convert(local, source, targets):
    """Convert one local date-time with the zone rules in force on that date."""
    try:
        base = datetime.fromisoformat(local).replace(tzinfo=ZoneInfo(source))
    except Exception as exc:
        raise MxError(f"cannot read {local!r} in {source!r}: {exc}") from exc
    out = {"source": {"tz": source, "value": base.strftime("%Y-%m-%dT%H:%M"), "utc_offset": base.strftime("%z")}, "conversions": []}
    for target in targets:
        moved = base.astimezone(ZoneInfo(target))
        out["conversions"].append({"tz": target, "value": moved.strftime("%Y-%m-%dT%H:%M"), "utc_offset": moved.strftime("%z"),
                                   "date_shift_days": (moved.date() - base.date()).days})
    return out
