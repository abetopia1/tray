#!/usr/bin/env python3
"""mx: command line for plaud-meeting-extract. Standard library only.

Exit codes: 0 success, 1 a check failed, 2 the command was refused.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mxlib import env as E  # noqa: E402
from mxlib import history as H  # noqa: E402
from mxlib import ops as O  # noqa: E402
from mxlib import plaud as P  # noqa: E402
from mxlib import reconcile as R  # noqa: E402
from mxlib import render as RD  # noqa: E402
from mxlib import validate as V  # noqa: E402
from mxlib.util import MxError, SKILL_DIR, read_json, write_json  # noqa: E402


def show(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def print_report(report, limit=60):
    for key, label in (("errors", "ERROR"), ("warnings", "WARN"), ("lints", "LINT")):
        rows = report.get(key, [])
        for row in rows[:limit]:
            where = row.get("where") or row.get("id")
            print(f"{label} [{row['code']}] {where}: {row['msg']}")
        if len(rows) > limit:
            print(f"... {len(rows) - limit} more {label} rows in the report file")
    print(f"SUMMARY errors={len(report.get('errors', []))} warnings={len(report.get('warnings', []))} lints={len(report.get('lints', []))}")


# Environment and run

def env_init(a):
    root = E.env_init(a.env, a.employer, a.project, a.account, a.output_dir, a.tz, a.profile)
    print(f"ENV_ROOT={root}")
    print(f"Fill in {root / 'context' / 'context_pack.json'} with the verified roster and sites before the first run.")


def env_show(a):
    show(E.load_env(a.env))


def env_authorize_audio(a):
    env = E.load_env(a.env)
    if not a.approved_by_user.strip():
        raise MxError("quote the user's approval")
    env["audio_review"] = {"authorized": True, "method": a.method, "approved_by_user": a.approved_by_user}
    write_json(E.env_root(a.env) / "environment.json", env)
    print("audio review authorized for this environment")


def run_start(a):
    caps = dict(item.split("=", 1) for item in a.cap or [])
    run = E.run_start(a.env, a.reason, caps, a.model)
    print(f"RUN_DIR={run['_dir']}")
    print(f"RUN_ID={run['run_id']}")
    print(f"BUNDLE={run['bundle']['bundle_version']} {run['bundle']['hash']}")
    print("CAPABILITIES=" + json.dumps(run["capabilities"]["declared"]))


def run_status(a):
    run = E.load_run(a.run)
    m = run["manifest"]
    steps = [
        ("bind recordings", any(b["status"] == "bound" for b in run["bindings"].values())),
        ("freeze manifest", m["frozen"]),
        ("pin sources", bool(run.get("pins")) and all(f"{s['recording_id']}/transaction" in run.get("pins", {}) or
                                                       f"{s['recording_id']}/plaud_export" in run.get("pins", {}) for s in m["sources"])),
        ("build packets", bool(run.get("packets"))),
        ("inventory pass", E.run_path(run, "passes", "inventory.json").exists()),
        ("draft pass", E.run_path(run, "passes", "draft.json").exists()),
        ("reconcile prepare", E.run_path(run, "reconcile", "candidates.json").exists()),
        ("validate final", read_json(E.run_path(run, "checks", "final.json"), default={}).get("passed", False)),
        ("render", E.run_path(run, "out", "manager_readout.md").exists()),
        ("finish", run["status"] == "finished"),
    ]
    for name, done in steps:
        print(f"[{'x' if done else ' '}] {name}")
    nxt = next((name for name, done in steps if not done), None)
    print(f"NEXT={nxt or 'nothing; the run is finished'}")
    open_holds = [h for h in run["holds"] if h["status"] == "open"]
    for hold in open_holds:
        print(f"HOLD {hold['id']}: {hold['question']}")


def run_finish(a):
    run = E.load_run(a.run)
    if not E.run_path(run, "out", "manager_readout.md").exists():
        raise MxError("render the run before finishing it")
    audit = O.tool_audit(run)
    E.run_finish(run)
    print("run finished; the hook lock is released")
    show(audit)


def clarify(a):
    run = E.load_run(a.run)
    entry = E.clarification_add(run["environment_id"], run["run_id"], a.question, a.answer,
                                [c for c in a.covers.split(",") if c], a.scope)
    print(f"CLARIFICATION={entry['id']}")


def discover_set(a):
    run = E.load_run(a.run)
    if a.method not in ("full_window_listing", "name_query", "explicit_ids"):
        raise MxError("method is full_window_listing, name_query or explicit_ids")
    d = run["discovery"]
    d.update(method=a.method, window={"date_from": a.date_from, "date_to": a.date_to}, query=a.query,
             date_semantics=a.semantics or "Plaud filters on recording time in the server timezone; start_at carries no offset")
    if a.note:
        d["notes"].append(a.note)
    E.save_run(run)
    print("discovery recorded")


def discover_dispose(a):
    run = E.load_run(a.run)
    if a.disposition not in ("outside_environment", "excluded", "undecided", "not_relevant"):
        raise MxError("disposition is outside_environment, excluded, not_relevant or undecided")
    cand = run["discovery"]["candidates"].setdefault(a.recording, {})
    cand.update(disposition=a.disposition, reason=a.reason)
    E.save_run(run)
    print(f"{a.recording}: {a.disposition}")


def bind(a):
    run = E.load_run(a.run)
    entry = E.bind(run, a.recording, a.eligible, a.relevant, a.evidence_type, a.evidence,
                   covers=[c for c in (a.covers or "").split(",") if c] or None, clarification_id=a.clarification,
                   title=a.title, hold_question=a.hold_question, relevance_evidence=a.relevance_evidence)
    print(f"{entry['recording_id']} alias={entry['alias']} status={entry['status']}")
    for reason in entry["hold_reasons"]:
        print(f"HELD because {reason}")
    if entry["status"] == "held":
        print("Carry on with the recordings that are bound. Ask the user only the hold question.")


def hold_cmd(a):
    run = E.load_run(a.run)
    if a.action == "add":
        target = {"record": a.record, "field": a.field} if a.record else {"recording_id": a.recording}
        hold = E.hold_add(run, target, a.question, a.why or "")
        print(f"HOLD={hold['id']}")
    else:
        for hold in run["holds"]:
            if hold["id"] == a.id:
                hold.update(status="answered", answer=a.answer)
                print(f"{a.id} answered")
    E.save_run(run)


def manifest_cmd(a):
    run = E.load_run(a.run)
    if a.action == "add-source":
        E.manifest_add_source(run, a.recording, a.representation or ["transaction"])
    elif a.action == "add-reference":
        show(E.manifest_add_reference(run, a.file, a.kind))
    elif a.action == "add-tool":
        E.manifest_add_tool(run, a.name, a.purpose or "")
        run["capabilities"]["declared"]["current_source_checks"] = "authorized"
        E.save_run(run)
    elif a.action == "freeze":
        m = E.manifest_freeze(run, a.scope)
        print(f"MANIFEST_HASH={m['hash']}")
    elif a.action == "amend":
        E.manifest_amend(run, a.recording, a.representation or ["transaction"], a.approved_by_user)
    show(E.load_run(a.run)["manifest"])


# Sources

def ingest(a):
    run = E.load_run(a.run)
    files = [(Path(f), a.fidelity) for f in a.file or []]
    if a.captures:
        done = set(run.get("ingested", []))
        for path in sorted(E.run_path(run, "captures").glob("*.json")):
            if path.name not in done:
                files.append((path, "hook_captured"))
    if not files:
        raise MxError("nothing to ingest. Pass --file, or --captures when the capture hook is active.")
    for path, fidelity in files:
        if not fidelity:
            raise MxError("--fidelity is required with --file: tool_result_file, plaud_export or model_transcribed")
        kind, result = P.ingest_file(run, path, fidelity, a.recording, a.representation)
        run.setdefault("ingested", []).append(path.name)
        print(f"{path.name}: {kind} -> {result}")
    fids = {f for _p, f in files}
    observed = run["capabilities"].setdefault("observed", {})
    observed["raw_capture"] = {"hook_captured": "hook", "tool_result_file": "tool_result_file", "plaud_export": "plaud_export",
                               "model_transcribed": "model_transcribed"}[sorted(fids)[0]]
    observed["plaud_read"] = "available"
    E.save_run(run)


def pin(a):
    run = E.load_run(a.run)
    targets = []
    for source in run["manifest"]["sources"]:
        if a.recording and source["recording_id"] != a.recording:
            continue
        for rep in source["representations"]:
            if not a.representation or rep == a.representation:
                targets.append((source["recording_id"], rep))
    if not targets:
        raise MxError("no manifest source matches")
    for rec_id, rep in targets:
        snapshot, folder, reused = P.pin(run, rec_id, rep)
        stale = H.invalidate_source(run["environment_id"], rec_id, snapshot["fingerprint"], run["run_id"]) if rep == "transaction" else []
        comp = snapshot["completeness"]
        print(f"PINNED {rec_id}/{rep} alias={snapshot['alias']} fingerprint={snapshot['fingerprint'][:23]} turns={snapshot['turn_count']} "
              f"fidelity={snapshot['capture_fidelity']} reused={reused}")
        print(f"  retrieved {comp['retrieved_items']} of {comp['reported_total']} items; abrupt_ending={comp['abrupt_ending']}; "
              f"tail_gap_ms={comp['tail_gap_ms']}; overlapping_turns={comp['overlapping_turns']}")
        if snapshot["duplicate_of"]:
            print(f"  DUPLICATE of {snapshot['duplicate_of']}: extract from one recording and count the pair as one source")
        if snapshot["supersedes"]:
            print(f"  SOURCE CHANGED: earlier snapshot(s) {snapshot['supersedes']} differ; {len(stale)} register item(s) marked stale")


def compare_reps(a):
    run = E.load_run(a.run)
    findings = P.compare_representations(run, a.recording)
    write_json(E.run_path(run, "checks", f"representation_diff_{a.recording}.json"), findings)
    print(f"{len(findings)} turn(s) differ in a protected token (negation, modality, name, date, number)")
    for row in findings[:20]:
        print(f"  {row['turn']}: raw-only {row['raw_only']} polished-only {row['polished_only']}")


def packets(a):
    run = E.load_run(a.run)
    key = H.rerun_guard(run)
    built = P.build_packets(run, a.max_chars)
    print(f"RUN_KEY={key}")
    for name, path in built.items():
        print(f"PACKET_{name.upper()}={path}")
        print(f"OUTPUT_{name.upper()}={E.run_path(run, 'passes', name + '.json')}")
    print("Give each pass only its own packet folder. Neither pass may see the other's output.")


def validate_cmd(a):
    run = E.load_run(a.run)
    if a.target == "final":
        report, passed = R.check_final(run, H.applied_corrections(run))
        print_report(report)
        print(f"REVIEW_ITEMS={E.run_path(run, 'reconcile', 'review_items.json')}")
        print("RESULT=" + ("PASS" if passed else "FAIL"))
        sys.exit(0 if passed else 1)
    doc = R.read_pass(run, a.target)
    if a.target == "inventory":
        rep = R.validate_inventory(run, doc)
    else:
        rep = V.validate_records(run, doc, "draft")
    R.check_chunks(run, doc, rep, a.target)
    report = rep.as_dict()
    write_json(E.run_path(run, "checks", f"pass_{a.target}.json"), report)
    print_report(report)
    passed = not rep.errors
    E.set_check(run, f"pass_{a.target}", "PASSED" if passed else "FAILED",
                f"{len(doc.get('items', doc.get('records', [])))} item(s); {len(rep.errors)} error(s)")
    E.save_run(run)
    print("RESULT=" + ("PASS" if passed else "FAIL"))
    sys.exit(0 if passed else 1)


def reconcile_prepare(a):
    run = E.load_run(a.run)
    for name in ("inventory", "draft"):
        if run["checks"].get(f"pass_{name}", {}).get("status") != "PASSED":
            raise MxError(f"the {name} pass has not passed 'validate {name}'")
    out = R.prepare(run)
    folder = E.run_path(run, "reconcile")
    print(f"CANDIDATES={folder / 'candidates.json'}")
    print(f"RECORDS={folder / 'records.json'}  (seeded from the draft; edit this file)")
    print(f"DISPOSITIONS={folder / 'dispositions.json'}")
    print(f"inventory items without a draft match: {out['inventory_without_draft_match']}")
    print(f"draft records without an inventory match: {out['draft_without_inventory_match']}")


def source_check(a):
    run = E.load_run(a.run)
    tools = [t["name"] for t in run["manifest"]["tools"]]
    if a.tool not in tools:
        raise MxError(f"{a.tool} is not an allowed reference tool in the frozen manifest {tools}. "
                      "A current-source check uses only a source the manifest authorizes.")
    path = E.run_path(run, "reconcile", "records.json")
    doc = read_json(path)
    if a.record not in {r["id"] for r in doc["records"]}:
        raise MxError(f"{a.record} is not in the final records")
    profile = V.load_profile(run)
    authority = next((f for f in profile.get("field_authority", []) if f["field"] == a.authority_field), None)
    checks = doc.setdefault("source_checks", {})
    cid = f"SC-{len(checks) + 1:03d}"
    checks[cid] = {"record": a.record, "field": a.field, "source": a.source, "tool": a.tool, "value": a.value,
                   "as_of": a.as_of, "agrees": a.agrees,
                   "authority": authority["authority"] if authority else "no registry entry; authority not established",
                   "verification_required": a.verification_required or (authority or {}).get("verify", "")}
    write_json(path, doc)
    run["times"]["tracker_as_of"] = a.as_of
    E.set_check(run, "current_source_checks", "PASSED", f"{len(checks)} read-only check(s); meeting values were not overwritten")
    E.save_run(run)
    print(f"SOURCE_CHECK={cid}")


def corrections_cmd(a):
    run = E.load_run(a.run)
    if a.action == "add":
        show(H.correction_add(run, a.record, a.field, json.loads(a.value) if a.json else a.value, a.reviewer, a.source, a.note))
    elif a.action == "apply":
        result = H.corrections_apply(run)
        show({k: v for k, v in result.items() if k != "list"})
    else:
        show(H.transcript_correction_add(run, a.rec, a.turn, a.original, a.corrected, a.approved_by, a.reason, a.cls))


def history_cmd(a):
    run = E.load_run(a.run)
    if a.action == "match":
        out = H.match(run)
        print(out["summary"])
        for row in out["rows"]:
            if row["status"] == "candidate":
                print(f"CANDIDATE {row['record']}: {[c['item_id'] + ' ' + str(c['score']) for c in row['candidates']]}")
        print(f"MATCH={E.run_path(run, 'history', 'match.json')}")
    elif a.action == "decide":
        show(H.decide(run, a.record, a.item))
    else:
        show(H.commit(run, a.reviewed_by))


def audio_cmd(a):
    run = E.load_run(a.run)
    if a.action == "request":
        show(O.audio_request(run, a.rec, a.turn, a.question, a.window))
    else:
        show(O.audio_resolve(run, a.id, a.reviewer, a.method, a.heard, a.words, a.speaker, a.owner, a.note))


def usage_cmd(a):
    run = E.load_run(a.run)
    if a.action == "add":
        show(O.usage_add(run, a.stage, a.calls, a.tokens, a.duration_ms, a.retries, a.review_minutes, a.note))
    else:
        show(O.usage_summary(run))


def render_cmd(a):
    run = E.load_run(a.run)
    O.tool_audit(run)
    result = RD.render(run, a.publish)
    print(f"OUT={result['out']}")
    print(f"MANAGER_READOUT={Path(result['out']) / 'manager_readout.md'}")
    print(f"AUDIT_RECORD={Path(result['out']) / 'audit_record.md'}")
    if result["published"]:
        print(f"PUBLISHED={result['published']}")


def coverage_cmd(a):
    run = E.load_run(a.run)
    path = E.run_path(run, "reconcile", "records.json")
    show(R.coverage(run, read_json(path) if path.exists() else None))


def pilot_cmd(a):
    if a.action == "sample":
        out = O.pilot_sample(a.env, a.seed, a.rate)
        print(f"{len(out['items'])} record(s) sampled")
        show(out["items"][:40])
    elif a.action == "log":
        show(O.pilot_log(a.env, a.run_id, a.record, a.stratum, a.verdict, a.minutes, a.reviewer, a.note))
    else:
        show(O.pilot_report(a.env))


def research_cmd(a):
    if a.action == "add":
        show(O.research_add(json.loads(Path(a.file).read_text(encoding="utf-8"))))
    else:
        for row in O.research_list():
            print(f"- {row['title']} [{row['kind']}] decision: {row['decision']}")
            print(f"    measured: {row['task_measured']} | metric: {row['metric']} | limits: {row['limitations']}")


def tz_cmd(a):
    show(O.tz_convert(a.local, a.source, a.to))


def bundle_cmd(a):
    state = E.bundle_state()
    lock = SKILL_DIR / "bundle.lock.json"
    if a.action == "lock":
        write_json(lock, state)
        print(f"locked {state['bundle_version']} {state['hash']}")
    elif a.action == "verify":
        locked = read_json(lock)
        drift = [name for name in state["components"] if state["components"][name]["hash"] != locked["components"].get(name, {}).get("hash")]
        if drift:
            print(f"DRIFT in components {drift}. Bump their versions in bundle.json, rerun the benchmark gate, then lock.")
            sys.exit(1)
        print(f"bundle matches lock {locked['bundle_version']} {locked['hash']}")
    else:
        show(state)


def build_parser():
    p = argparse.ArgumentParser(prog="mx", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, func, *args):
        sp = sub.add_parser(name)
        for flags, kwargs in args:
            sp.add_argument(*flags, **kwargs)
        sp.set_defaults(func=func)
        return sp

    def arg(*flags, **kwargs):
        return (flags, kwargs)

    RUN = arg("--run", required=True, help="run directory printed by run-start")
    cmd("env-init", env_init, arg("--env", required=True), arg("--employer", required=True), arg("--project", required=True),
        arg("--account", required=True, help="a label for the Plaud account or workspace, never a credential"),
        arg("--output-dir", required=True), arg("--tz", default="America/Los_Angeles"), arg("--profile", default="general"))
    cmd("env-show", env_show, arg("--env", required=True))
    cmd("env-authorize-audio", env_authorize_audio, arg("--env", required=True), arg("--method", required=True),
        arg("--approved-by-user", required=True))
    cmd("run-start", run_start, arg("--env", required=True), arg("--reason"), arg("--model"), arg("--cap", action="append"))
    cmd("run-status", run_status, RUN)
    cmd("run-finish", run_finish, RUN)
    cmd("clarify", clarify, RUN, arg("--question", required=True), arg("--answer", required=True),
        arg("--covers", required=True), arg("--scope", required=True))
    cmd("discover-set", discover_set, RUN, arg("--method", required=True), arg("--date-from"), arg("--date-to"),
        arg("--query"), arg("--semantics"), arg("--note"))
    cmd("discover-dispose", discover_dispose, RUN, arg("--recording", required=True), arg("--as", dest="disposition", required=True),
        arg("--reason", required=True))
    cmd("bind", bind, RUN, arg("--recording", required=True), arg("--eligible", required=True), arg("--relevant", required=True),
        arg("--evidence-type", required=True), arg("--evidence", required=True), arg("--covers"), arg("--clarification"),
        arg("--title"), arg("--relevance-evidence"), arg("--hold-question"))
    cmd("hold", hold_cmd, RUN, arg("action", choices=["add", "answer"]), arg("--recording"), arg("--record"), arg("--field"),
        arg("--question"), arg("--why"), arg("--id"), arg("--answer"))
    cmd("manifest", manifest_cmd, RUN, arg("action", choices=["add-source", "add-reference", "add-tool", "freeze", "amend", "show"]),
        arg("--recording"), arg("--representation", action="append"), arg("--file"), arg("--kind", default="other"),
        arg("--name"), arg("--purpose"), arg("--scope"), arg("--approved-by-user"))
    cmd("ingest", ingest, RUN, arg("--file", action="append"), arg("--captures", action="store_true"), arg("--fidelity"),
        arg("--recording"), arg("--representation", default="transaction"))
    cmd("pin", pin, RUN, arg("--recording"), arg("--representation"))
    cmd("compare-representations", compare_reps, RUN, arg("--recording", required=True))
    cmd("packets", packets, RUN, arg("--max-chars", type=int, default=28000))
    cmd("validate", validate_cmd, RUN, arg("target", choices=["inventory", "draft", "final"]))
    cmd("reconcile-prepare", reconcile_prepare, RUN)
    cmd("source-check", source_check, RUN, arg("--record", required=True), arg("--field", required=True), arg("--source", required=True),
        arg("--tool", required=True), arg("--value", required=True), arg("--as-of", required=True),
        arg("--agrees", required=True, choices=["yes", "no", "not_comparable"]), arg("--authority-field"), arg("--verification-required"))
    cmd("corrections", corrections_cmd, RUN, arg("action", choices=["add", "apply", "transcript"]), arg("--record"), arg("--field"),
        arg("--value"), arg("--json", action="store_true"), arg("--reviewer", default=""), arg("--source", default=""), arg("--note"),
        arg("--rec"), arg("--turn"), arg("--original"), arg("--corrected"), arg("--approved-by", default=""), arg("--reason", default=""),
        arg("--class", dest="cls", default="other"))
    cmd("history", history_cmd, RUN, arg("action", choices=["match", "decide", "commit"]), arg("--record"), arg("--item"),
        arg("--reviewed-by", default=""))
    cmd("audio", audio_cmd, RUN, arg("action", choices=["request", "resolve"]), arg("--rec"), arg("--turn"), arg("--question"),
        arg("--window", type=int, default=20), arg("--id"), arg("--reviewer", default=""), arg("--method"), arg("--heard"),
        arg("--words", default="not_in_question"), arg("--speaker", default="not_in_question"), arg("--owner", default="not_in_question"),
        arg("--note"))
    cmd("usage", usage_cmd, RUN, arg("action", choices=["add", "summary"]), arg("--stage"), arg("--calls", type=int),
        arg("--tokens", type=int), arg("--duration-ms", type=int), arg("--retries", type=int), arg("--review-minutes", type=float),
        arg("--note"))
    cmd("render", render_cmd, RUN, arg("--publish", action="store_true"))
    cmd("coverage", coverage_cmd, RUN)
    cmd("pilot", pilot_cmd, arg("action", choices=["sample", "log", "report"]), arg("--env", required=True), arg("--seed", type=int, default=1),
        arg("--rate", type=float, default=0.2), arg("--run-id"), arg("--record"), arg("--stratum"), arg("--verdict"),
        arg("--minutes", type=float), arg("--reviewer"), arg("--note"))
    cmd("research", research_cmd, arg("action", choices=["add", "list"]), arg("--file"))
    cmd("tz", tz_cmd, arg("--local", required=True), arg("--from", dest="source", required=True), arg("--to", nargs="+", required=True))
    cmd("bundle", bundle_cmd, arg("action", choices=["show", "verify", "lock"]))
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except MxError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
