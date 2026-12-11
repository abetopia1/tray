"""Plaud source adapter: capture parsing, page checks, pinned snapshots, packets."""

import json
import re
import shutil
from pathlib import Path

from . import ADAPTER_VERSION
from .env import alias_map, env_root, require_source, run_path, save_run, set_check
from .util import (MxError, SKILL_DIR, canonical, fmt_ms, loose_text, now_iso, read_json,
                   read_jsonl, sanitize, sha256_text, write_json, write_text)

FIDELITY = ("hook_captured", "tool_result_file", "plaud_export", "model_transcribed")

# Plaud returns segment start_time and end_time in milliseconds.

TIMESTAMP_UNIT = "ms"

TRANSCRIPT_BLOCKS = {
    "transaction": "transaction", "transcript": "transaction", "transcription": "transaction",
    "transaction_polish": "transaction_polish", "polished": "transaction_polish",
    "outline": "outline", "mark_memo": "mark_memo", "highlights": "mark_memo",
}


def extract_payload(obj):
    """Find the Plaud response inside whatever wrapper carried it.

    A hook delivers the tool result as a dict, a JSON string, or a list of
    content blocks. A saved tool-result file can hold any of the three.
    """
    if isinstance(obj, str):
        try:
            return extract_payload(json.loads(obj))
        except (json.JSONDecodeError, RecursionError):
            return None
    if isinstance(obj, list):
        for block in obj:
            if isinstance(block, dict) and "text" in block:
                found = extract_payload(block["text"])
                if found is not None:
                    return found
        return None
    if isinstance(obj, dict):
        if "segments" in obj or "marks" in obj or (obj.get("type") == "list" and "data" in obj):
            return obj
        for key in ("tool_response", "structuredContent", "content", "result", "output"):
            if key in obj:
                found = extract_payload(obj[key])
                if found is not None:
                    return found
    return None


def _cursor_hash(cursor):
    return sha256_text(cursor)[:16] if cursor else None


def stage_transcript_page(run, payload, fidelity, cursor_in=None, origin=None):
    """Store one transcript page for a manifest source after stripping access material."""
    if fidelity not in FIDELITY:
        raise MxError(f"fidelity must be one of {FIDELITY}")
    recording_id = payload.get("file_id")
    block = TRANSCRIPT_BLOCKS.get(payload.get("block") or payload.get("content_type") or "")
    if not recording_id or not block:
        raise MxError("capture is not a Plaud transcript page (no file_id or block)")
    require_source(run, recording_id, block)
    removed = []
    clean = sanitize(payload, removed)
    cursor_out = clean.pop("next_cursor", None)
    source = clean.get("source") or {}
    page = {
        "recording_id": recording_id,
        "representation": block,
        "fidelity": fidelity,
        "staged_at": now_iso(),
        "origin": origin,
        "plaud": {
            "schema_version": clean.get("schema_version"),
            "object_id": clean.get("object_id"),
            "content_version": clean.get("content_version"),
            "content_fingerprint": clean.get("content_fingerprint") or source.get("content_fingerprint"),
            "processing_status": clean.get("processing_status"),
            "availability": clean.get("availability"),
        },
        "offset": clean.get("offset"),
        "returned": clean.get("returned"),
        "total": clean.get("total"),
        "complete": clean.get("complete"),
        "cursor_in": _cursor_hash(cursor_in),
        "cursor_out": _cursor_hash(cursor_out),
        "sanitized": sorted(set(removed)),
        "segments": clean.get("segments") or [],
    }
    if page["offset"] is None:
        page["offset"] = 0
    if page["returned"] is None:
        page["returned"] = len(page["segments"])
    folder = run_path(run, "staging", recording_id, block)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"page-{page['offset']:06d}-{sha256_text(canonical(page['segments']))[:8]}.json"
    write_json(folder / name, page)
    return folder / name


def stage_listing(run, payload, origin=None):
    """Record discovery candidates from a list_files page. Titles are not kept."""
    rows = payload.get("data") or []
    discovery = run["discovery"]
    discovery["pages"].append({"page": payload.get("page"), "page_size": payload.get("page_size"),
                               "returned": len(rows), "origin": origin, "at": now_iso()})
    if payload.get("page_size") is not None:
        discovery["exhausted"] = len(rows) < payload["page_size"]
    if payload.get("complete") is not None:
        discovery["scan_complete"] = payload["complete"]
    for row in rows:
        rec_id = row.get("id")
        if not rec_id:
            continue
        cand = discovery["candidates"].setdefault(rec_id, {"disposition": "undecided"})
        cand.update({"start_at": row.get("start_at") or row.get("created_at"),
                     "duration_ms": row.get("duration")})
    save_run(run)
    return len(rows)


def ingest_file(run, path, fidelity, recording_id=None, representation="transaction"):
    """Ingest one saved capture, tool-result file, model transcription or Plaud export."""
    path = Path(path).expanduser().resolve()
    text = path.read_text(encoding="utf-8", errors="replace")
    payload = extract_payload(text)
    cursor_in = None
    try:
        envelope = json.loads(text)
        if isinstance(envelope, dict) and isinstance(envelope.get("tool_input"), dict):
            cursor_in = envelope["tool_input"].get("cursor")
    except json.JSONDecodeError:
        envelope = None
    if payload is None:
        if fidelity != "plaud_export":
            raise MxError(f"{path} holds no Plaud response. For an exported transcript file use --fidelity plaud_export")
        if not recording_id:
            raise MxError("an exported file needs --recording, because the file does not carry the id")
        payload = parse_export(text, recording_id, representation)
    if "segments" in payload or "marks" in payload:
        return "transcript", stage_transcript_page(run, payload, fidelity, cursor_in, origin=path.name)
    return "listing", stage_listing(run, payload, origin=path.name)


_TS = r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?"


def _ts_ms(match):
    hours, minutes, seconds, frac = match
    ms = (int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)) * 1000
    return ms + int((frac or "0").ljust(3, "0"))


def parse_export(text, recording_id, representation):
    """Parse an exported transcript: SRT blocks, or 'time speaker' header lines.

    Exported files carry no segment ids, so ids are generated and flagged.
    """
    segments = []
    srt = re.compile(rf"{_TS}\s*-->\s*{_TS}\s*\n(.+?)(?:\n\s*\n|\Z)", re.S)
    for match in srt.finditer(text):
        groups = match.groups()
        body = " ".join(groups[8].split())
        speaker, _, rest = body.partition(":")
        if rest and len(speaker) <= 40:
            body, who = rest.strip(), speaker.strip()
        else:
            who = "Unknown"
        segments.append({"start_time": _ts_ms(groups[0:4]), "end_time": _ts_ms(groups[4:8]),
                         "speaker": who, "content": body})
    if not segments:
        header = re.compile(rf"^\[?{_TS}\]?\s+(.+?)\s*:?\s*$")
        current = None
        for line in text.splitlines():
            match = header.match(line.strip())
            if match and len(match.group(5)) <= 40:
                current = {"start_time": _ts_ms(match.groups()[0:4]), "end_time": None,
                           "speaker": match.group(5), "content": ""}
                segments.append(current)
            elif current is not None and line.strip():
                current["content"] = (current["content"] + " " + line.strip()).strip()
        for index, seg in enumerate(segments):
            nxt = segments[index + 1]["start_time"] if index + 1 < len(segments) else seg["start_time"]
            seg["end_time"] = max(nxt, seg["start_time"])
    if not segments:
        raise MxError("could not parse the exported transcript; expected SRT or 'HH:MM:SS Speaker' headers")
    for index, seg in enumerate(segments):
        seg["segment_uid"] = f"gen_{recording_id}_{index:05d}"
        seg["original_speaker"] = seg["speaker"]
        seg["generated_id"] = True
    return {"file_id": recording_id, "block": representation, "offset": 0, "total": len(segments),
            "returned": len(segments), "complete": True, "segments": segments}


# Pinning

def _load_pages(run, recording_id, representation):
    folder = run_path(run, "staging", recording_id, representation)
    pages = [read_json(p) for p in sorted(folder.glob("page-*.json"))]
    if not pages:
        raise MxError(f"no staged pages for {recording_id}/{representation}; ingest the transcript first")
    return pages


def check_pages(pages):
    """Return (ordered pages, problems). Any problem blocks the pin."""
    problems = []
    fingerprints = {p["plaud"]["content_fingerprint"] for p in pages if p["plaud"]["content_fingerprint"]}
    if len(fingerprints) > 1:
        problems.append("SOURCE_CHANGED: the Plaud content fingerprint differs between pages. "
                        "The transcript changed during retrieval. Discard staging and retrieve again from the first page.")
    by_offset = {}
    for page in pages:
        prior = by_offset.get(page["offset"])
        if prior is None:
            by_offset[page["offset"]] = page
        elif canonical(prior["segments"]) != canonical(page["segments"]):
            problems.append(f"CONFLICTING_PAGE: two different pages claim offset {page['offset']}")
    ordered = [by_offset[o] for o in sorted(by_offset)]
    cursors = [p["cursor_in"] for p in ordered if p["cursor_in"]]
    if len(cursors) != len(set(cursors)):
        problems.append("REPEATED_CURSOR: the same cursor fetched two different offsets")
    expected = 0
    for page in ordered:
        if page["offset"] > expected:
            problems.append(f"MISSING_PAGE: items {expected} to {page['offset'] - 1} were never retrieved")
        elif page["offset"] < expected:
            problems.append(f"DUPLICATE_RANGE: the page at offset {page['offset']} overlaps items already retrieved")
        expected = max(expected, page["offset"] + page["returned"])
    for previous, page in zip(ordered, ordered[1:]):
        if previous["cursor_out"] and page["cursor_in"] and previous["cursor_out"] != page["cursor_in"]:
            problems.append(f"BROKEN_CHAIN: the page at offset {page['offset']} was not fetched with the cursor the previous page returned")
    totals = {p["total"] for p in ordered if p["total"] is not None}
    if len(totals) > 1:
        problems.append(f"TOTAL_CHANGED: pages report different totals {sorted(totals)}")
    total = max(totals) if totals else None
    if total is not None and expected < total:
        problems.append(f"INCOMPLETE: {expected} of {total} items retrieved; continue with the last cursor")
    if total is None and ordered and ordered[-1]["complete"] is False:
        problems.append("INCOMPLETE: the last page says more items remain")
    return ordered, problems


def _ends_mid_sentence(text):
    text = (text or "").strip()
    if not text:
        return True
    if text[-1] in ".?!\"')":
        return False
    return True


def pin(run, recording_id, representation="transaction", recording_meta=None):
    """Freeze staged pages into an immutable snapshot and report coverage."""
    source = require_source(run, recording_id, representation)
    pages = _load_pages(run, recording_id, representation)
    ordered, problems = check_pages(pages)
    if problems:
        set_check(run, f"pin:{recording_id}:{representation}", "FAILED", problems)
        save_run(run)
        raise MxError("pin refused:\n  " + "\n  ".join(problems))

    turns, seen_uids, issues = [], set(), []
    overlaps = non_monotonic = 0
    last_start, last_end = -1, -1
    for page in ordered:
        for seg in page["segments"]:
            uid = seg.get("segment_uid") or f"gen_{recording_id}_{len(turns):05d}"
            if uid in seen_uids:
                issues.append(f"duplicate segment id {uid}")
                continue
            seen_uids.add(uid)
            start, end = seg.get("start_time"), seg.get("end_time")
            for label, value in (("start", start), ("end", end)):
                if value is not None and (not isinstance(value, (int, float)) or value < 0):
                    issues.append(f"{uid}: {label} time {value!r} is not a non-negative number")
            if start is not None and end is not None and end < start:
                issues.append(f"{uid}: end {end} precedes start {start}")
            if start is not None:
                if start < last_start:
                    non_monotonic += 1
                if start < last_end:
                    overlaps += 1
                last_start = start
                last_end = max(last_end, end if end is not None else start)
            turns.append({
                "turn": f"T{len(turns) + 1:04d}",
                "segment_uid": uid,
                "start": start,
                "end": end,
                "speaker": seg.get("speaker") or "Unknown",
                "original_speaker": seg.get("original_speaker") or seg.get("speaker") or "Unknown",
                "text": seg.get("content") or "",
            })
    if issues:
        set_check(run, f"pin:{recording_id}:{representation}", "FAILED", issues[:20])
        save_run(run)
        raise MxError("pin refused:\n  " + "\n  ".join(issues[:20]))
    if not turns:
        raise MxError("the transcript has no segments")

    meta = dict(recording_meta or {})
    cand = run["discovery"]["candidates"].get(recording_id, {})
    meta.setdefault("start_at", cand.get("start_at"))
    meta.setdefault("duration_ms", cand.get("duration_ms"))
    duration = meta.get("duration_ms")
    unit_note = "Plaud documents segment times in milliseconds."
    unit_ok = True
    if duration:
        if last_end > duration * 1.2:
            unit_ok = False
            unit_note = f"Last segment ends at {last_end} but the recording lasts {duration} ms. Units or bounds are wrong."
        elif last_end and last_end < duration / 200:
            unit_ok = False
            unit_note = f"Last segment ends at {last_end} against a {duration} ms recording. Times look like seconds."
    fingerprint = "sha256:" + sha256_text(canonical(
        [[t["segment_uid"], t["start"], t["end"], t["speaker"], t["original_speaker"], t["text"]] for t in turns]))
    fidelities = sorted({p["fidelity"] for p in ordered})
    tail_gap = (duration - last_end) if duration and last_end >= 0 else None
    mid_sentence = _ends_mid_sentence(turns[-1]["text"])
    statuses = sorted({str(p["plaud"]["processing_status"]) for p in ordered})
    snapshot = {
        "schema": "mx.snapshot/1",
        "adapter_version": ADAPTER_VERSION,
        "environment_id": run["environment_id"],
        "recording_id": recording_id,
        "alias": source["alias"],
        "representation": representation,
        "fingerprint": fingerprint,
        "plaud": ordered[0]["plaud"],
        "retrieved_at": max(p["staged_at"] for p in ordered),
        "capture_fidelity": fidelities[0] if len(fidelities) == 1 else "mixed:" + "+".join(fidelities),
        "timestamp_unit": TIMESTAMP_UNIT,
        "timestamp_unit_check": {"ok": unit_ok, "note": unit_note},
        "ids": "generated" if any(t["segment_uid"].startswith("gen_") for t in turns) else "plaud_segment_uid",
        "pages": [{"offset": p["offset"], "returned": p["returned"], "cursor_in": p["cursor_in"],
                   "cursor_out": p["cursor_out"], "origin": p["origin"]} for p in ordered],
        "turn_count": len(turns),
        "speakers": sorted({t["speaker"] for t in turns}),
        "recording": {"start_at": meta.get("start_at"), "duration_ms": duration,
                      "start_at_basis": "Plaud returns start_at without an offset; treat it as UTC until confirmed"},
        "completeness": {
            "retrieved_items": len(turns),
            "reported_total": max((p["total"] for p in ordered if p["total"] is not None), default=None),
            "last_turn_end_ms": last_end if last_end >= 0 else None,
            "tail_gap_ms": tail_gap,
            "ends_mid_sentence": mid_sentence,
            "abrupt_ending": bool(mid_sentence),
            "processing_status": statuses,
            "overlapping_turns": overlaps,
            "out_of_order_turns": non_monotonic,
        },
    }
    if not unit_ok:
        set_check(run, f"pin:{recording_id}:{representation}", "FAILED", [unit_note])
        save_run(run)
        raise MxError("pin refused: " + unit_note)

    root = env_root(run["environment_id"]) / "snapshots" / recording_id / representation
    folder = root / fingerprint.split(":")[1][:16]
    superseded = [p.name for p in root.glob("*") if p.is_dir() and p != folder] if root.exists() else []
    snapshot["supersedes"] = superseded
    snapshot["duplicate_of"] = _find_duplicates(run, recording_id, turns)
    if not (folder / "snapshot.json").exists():
        folder.mkdir(parents=True, exist_ok=True)
        write_text(folder / "turns.jsonl", "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in turns), readonly=True)
        write_json(folder / "snapshot.json", snapshot, readonly=True)
        reused = False
    else:
        reused = True
    pins = run.setdefault("pins", {})
    pins[f"{recording_id}/{representation}"] = {"fingerprint": fingerprint, "path": str(folder), "reused": reused,
                                                 "superseded": superseded, "duplicate_of": snapshot["duplicate_of"]}
    notes = []
    if superseded:
        notes.append("an earlier snapshot of this recording has a different fingerprint; records derived from it are stale")
    if snapshot["duplicate_of"]:
        notes.append(f"content duplicates {snapshot['duplicate_of']}; cite one recording, and count the pair as one source")
    if snapshot["completeness"]["abrupt_ending"]:
        notes.append("the last turn ends mid-sentence; the recording may have stopped early")
    set_check(run, f"pin:{recording_id}:{representation}", "PASSED", notes or None)
    save_run(run)
    return snapshot, folder, reused


def _shingles(turns):
    return {sha256_text(loose_text(t["text"]))[:12] for t in turns if len(t["text"].split()) >= 4}


def _find_duplicates(run, recording_id, turns):
    """Name other recordings in this environment whose content largely repeats this one."""
    mine = _shingles(turns)
    if len(mine) < 3:
        return []
    matches = []
    root = env_root(run["environment_id"]) / "snapshots"
    for snap in root.glob("*/*/*/snapshot.json"):
        other = read_json(snap)
        if other["recording_id"] == recording_id:
            continue
        theirs = _shingles(read_jsonl(snap.parent / "turns.jsonl"))
        if not theirs:
            continue
        overlap = len(mine & theirs) / min(len(mine), len(theirs))
        if overlap >= 0.8 and other["recording_id"] not in matches:
            matches.append(other["recording_id"])
    return sorted(matches)


def load_snapshots(run, representation=None):
    """Return {alias: {'snapshot', 'turns': {turn_id: turn}, 'order': [turn_id]}}.

    With no representation named, each recording contributes its raw
    transaction block, or its exported file when that is all it has.
    """
    out = {}
    aliases = {v: k for k, v in alias_map(run).items()}
    pins = run.get("pins") or {}
    for key, pinned in pins.items():
        rec_id, rep = key.split("/")
        if representation and rep != representation:
            continue
        if not representation and rep != "transaction" and (f"{rec_id}/transaction" in pins or rep != "plaud_export"):
            continue
        folder = Path(pinned["path"])
        turns = read_jsonl(folder / "turns.jsonl")
        out[aliases[rec_id]] = {"snapshot": read_json(folder / "snapshot.json"),
                                "turns": {t["turn"]: t for t in turns},
                                "order": [t["turn"] for t in turns]}
    return out


# Packets

def make_chunks(turns, max_chars=28000, overlap=6):
    """Split turns into overlapping sections that keep the original turn ids."""
    chunks, start = [], 0
    while start < len(turns):
        size, end = 0, start
        while end < len(turns) and (size + len(turns[end]["text"]) <= max_chars or end == start):
            size += len(turns[end]["text"]) + 40
            end += 1
        chunks.append({"chunk": f"C{len(chunks) + 1:02d}", "first": turns[start]["turn"],
                       "last": turns[end - 1]["turn"], "turns": end - start})
        if end >= len(turns):
            break
        start = max(end - overlap, start + 1)
    return chunks


def render_transcript(alias, snap):
    lines = [f"# Recording {alias}", "",
             f"Pinned fingerprint: {snap['snapshot']['fingerprint']}",
             f"Turns: {snap['snapshot']['turn_count']}. Times are minutes:seconds from the start.",
             "Cite a turn by its id, for example T0007.", ""]
    for turn_id in snap["order"]:
        turn = snap["turns"][turn_id]
        lines.append(f"{turn_id} [{fmt_ms(turn['start'])}] {turn['speaker']}: {turn['text']}")
    return "\n".join(lines) + "\n"


PASSES = {"inventory": "pass-inventory.md", "draft": "pass-draft.md"}


def build_packets(run, max_chars=28000):
    """Give each pass its own copy of the pinned evidence, and nothing else.

    A packet never holds the other pass's output, a Plaud summary or note,
    the history register, or benchmark labels.
    """
    snaps = load_snapshots(run, representation="transaction")
    if not snaps:
        raise MxError("nothing is pinned; pin the transaction block of each source first")
    missing = [s["alias"] for s in run["manifest"]["sources"] if s["alias"] not in snaps]
    if missing:
        raise MxError(f"sources {missing} are in the manifest but not pinned")
    profile = read_json(SKILL_DIR / "profiles" / f"{run['profile']}.json")
    env = read_json(env_root(run["environment_id"]) / "environment.json")
    pack_ref = next((r for r in run["manifest"]["references"] if r["kind"] == "context_pack"), None)
    built = {}
    for name, prompt in PASSES.items():
        folder = run_path(run, "packets", name)
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        files = {}
        chunks = {}
        for alias, snap in sorted(snaps.items()):
            text = render_transcript(alias, snap)
            write_text(folder / f"transcript_{alias}.md", text)
            files[f"transcript_{alias}.md"] = sha256_text(text)
            chunks[alias] = make_chunks([snap["turns"][t] for t in snap["order"]], max_chars)
        write_json(folder / "chunks.json", chunks)
        write_json(folder / "profile.json", profile)
        if pack_ref:
            shutil.copyfile(run_path(run, pack_ref["file"]), folder / "context_pack.json")
        instructions = (SKILL_DIR / "references" / prompt).read_text(encoding="utf-8")
        if name == "draft":
            instructions += "\n\n" + (SKILL_DIR / "references" / "record-model.md").read_text(encoding="utf-8")
        write_text(folder / "instructions.md", instructions)
        meeting = {a: {"start_at": s["snapshot"]["recording"]["start_at"],
                       "start_at_basis": s["snapshot"]["recording"]["start_at_basis"],
                       "duration_ms": s["snapshot"]["recording"]["duration_ms"],
                       "abrupt_ending": s["snapshot"]["completeness"]["abrupt_ending"],
                       "duplicate_of": s["snapshot"]["duplicate_of"]} for a, s in snaps.items()}
        packet = {
            "schema": "mx.packet/1", "pass": name, "run_id": run["run_id"],
            "environment_id": run["environment_id"], "built_at": now_iso(),
            "output_file": str(run_path(run, "passes", f"{name}.json")),
            "scope": {"employer": env["employer"], "project": env["project"], "anchor_tz": env["anchor_tz"]},
            "recordings": meeting, "transcript_hashes": files,
            "excluded_by_design": ["the other pass's output", "Plaud summaries, notes and outlines",
                                   "the history register", "prior recaps", "benchmark labels"],
        }
        write_json(folder / "packet.json", packet)
        built[name] = str(folder)
    run_path(run, "passes").mkdir(exist_ok=True)
    run["packets"] = {"built_at": now_iso(), "paths": built}
    save_run(run)
    return built


def compare_representations(run, recording_id):
    """List turns where the polished text changes a protected token.

    Negation, modality, names, dates and numbers decide meaning, so a
    difference in any of them is a candidate for audio review.
    """
    pins = run.get("pins") or {}
    raw_key, polish_key = f"{recording_id}/transaction", f"{recording_id}/transaction_polish"
    if raw_key not in pins or polish_key not in pins:
        raise MxError("pin both the transaction and transaction_polish blocks to compare them")
    raw = read_jsonl(Path(pins[raw_key]["path"]) / "turns.jsonl")
    polish = read_jsonl(Path(pins[polish_key]["path"]) / "turns.jsonl")
    words = re.compile(r"\b(?:not|no|never|none|cannot|can't|won't|don't|didn't|isn't|wasn't|will|would|might|may|maybe|could|"
                       r"should|must|shall|probably|possibly)\b|\d+(?:[.,:/]\d+)*", re.I)
    names = re.compile(r"(?<=[a-z,;] )[A-Z][a-z]{2,}\b")

    def tokens(text):
        text = text.replace("\u2019", "'")
        return sorted([m.group(0).lower() for m in words.finditer(text)] + [m.group(0) for m in names.finditer(text)])

    by_time = {}
    for turn in polish:
        by_time.setdefault(turn["start"], turn)
    findings = []
    for turn in raw:
        other = by_time.get(turn["start"])
        if other is None:
            continue
        a, b = tokens(turn["text"]), tokens(other["text"])
        if a != b:
            findings.append({"turn": turn["turn"], "start": turn["start"], "raw": turn["text"],
                             "polished": other["text"],
                             "raw_only": sorted(set(a) - set(b)), "polished_only": sorted(set(b) - set(a))})
    return findings
