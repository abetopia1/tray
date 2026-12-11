"""The Plaud adapter: staging, pagination faults, pinning, sanitizing, exports and chunks."""

import copy
import json
import os
import unittest

from support import DEV, REC, Workspace, dev_segments, page
from mxlib import env as E
from mxlib import plaud as P
from mxlib.util import MxError, read_json, sanitize


class Pagination(Workspace):

    def stage(self, run, pages, cursors=None):
        for index, body in enumerate(pages):
            path = self.tmp / f"page{index}.json"
            cursor = (cursors or [None] * len(pages))[index]
            content = {"tool_input": {"file_id": REC, "cursor": cursor}, "tool_response": body} if cursor else body
            path.write_text(json.dumps(content), encoding="utf-8")
            P.ingest_file(run, path, "tool_result_file")

    def refusal(self, pages, cursors=None):
        run = self.open_run()
        self.stage(run, pages, cursors)
        with self.assertRaises(MxError) as caught:
            P.pin(run, REC, "transaction")
        return str(caught.exception)

    def test_two_clean_pages_pin(self):
        segs = dev_segments()
        run = self.open_run()
        self.stage(run, [page(segs[:4], 0, 8, cursor="c1"), page(segs[4:], 4, 8)], [None, "c1"])
        snapshot, _folder, _reused = P.pin(run, REC, "transaction")
        self.assertEqual(snapshot["turn_count"], 8)
        self.assertEqual([p["offset"] for p in snapshot["pages"]], [0, 4])

    def test_source_changed_between_pages(self):
        segs = dev_segments()
        message = self.refusal([page(segs[:4], 0, 8), page(segs[4:], 4, 8, fingerprint="sha256:" + "b" * 64)])
        self.assertIn("SOURCE_CHANGED", message)

    def test_missing_page(self):
        segs = dev_segments()
        self.assertIn("MISSING_PAGE", self.refusal([page(segs[:2], 0, 8), page(segs[6:], 6, 8)]))

    def test_incomplete_retrieval(self):
        segs = dev_segments()
        self.assertIn("INCOMPLETE", self.refusal([page(segs[:4], 0, 8)]))

    def test_duplicate_range(self):
        segs = dev_segments()
        self.assertIn("DUPLICATE_RANGE", self.refusal([page(segs[:4], 0, 8), page(segs[2:], 2, 8)]))

    def test_conflicting_page(self):
        segs = dev_segments()
        other = copy.deepcopy(segs[:4])
        other[0]["content"] = "Different words at the same offset."
        self.assertIn("CONFLICTING_PAGE", self.refusal([page(segs[:4], 0, 8), page(other, 0, 8), page(segs[4:], 4, 8)]))

    def test_repeated_cursor(self):
        segs = dev_segments()
        message = self.refusal([page(segs[:2], 0, 8), page(segs[2:4], 2, 8), page(segs[4:], 4, 8)], [None, "c1", "c1"])
        self.assertIn("REPEATED_CURSOR", message)

    def test_total_changed(self):
        segs = dev_segments()
        self.assertIn("TOTAL_CHANGED", self.refusal([page(segs[:4], 0, 8), page(segs[4:], 4, 9)]))

    def test_failed_pin_is_recorded(self):
        segs = dev_segments()
        run = self.open_run()
        self.stage(run, [page(segs[:4], 0, 8)])
        with self.assertRaises(MxError):
            P.pin(run, REC, "transaction")
        self.assertEqual(E.load_run(run["_dir"])["checks"][f"pin:{REC}:transaction"]["status"], "FAILED")


class Pinning(Workspace):

    def test_snapshot_is_complete_and_read_only(self):
        run = self.dev_run()
        snapshot, folder, reused = P.pin(run, REC, "transaction")
        self.assertTrue(reused)
        self.assertEqual(snapshot["turn_count"], 8)
        self.assertEqual(snapshot["ids"], "plaud_segment_uid")
        self.assertEqual(snapshot["capture_fidelity"], "tool_result_file")
        self.assertTrue(snapshot["completeness"]["abrupt_ending"])
        for name in ("turns.jsonl", "snapshot.json"):
            self.assertEqual(os.stat(folder / name).st_mode & 0o222, 0, name)

    def test_segment_ids_survive(self):
        run = self.dev_run()
        snap = P.load_snapshots(run, representation="transaction")["R1"]
        self.assertEqual([snap["turns"][t]["segment_uid"] for t in snap["order"]],
                         [s["segment_uid"] for s in dev_segments()])
        self.assertEqual(snap["order"][0], "T0001")

    def test_times_in_seconds_are_refused(self):
        segs = copy.deepcopy(dev_segments())
        for seg in segs:
            seg["start_time"], seg["end_time"] = seg["start_time"] // 1000, seg["end_time"] // 1000
        run = self.open_run()
        run["discovery"]["candidates"][REC]["duration_ms"] = 35320
        path = self.tmp / "seconds.json"
        path.write_text(json.dumps(page(segs)), encoding="utf-8")
        P.ingest_file(run, path, "tool_result_file")
        with self.assertRaises(MxError) as caught:
            P.pin(run, REC, "transaction")
        self.assertIn("seconds", str(caught.exception))

    def test_end_before_start_is_refused(self):
        segs = copy.deepcopy(dev_segments())
        segs[2]["end_time"] = segs[2]["start_time"] - 1
        run = self.open_run()
        path = self.tmp / "bad.json"
        path.write_text(json.dumps(page(segs)), encoding="utf-8")
        P.ingest_file(run, path, "tool_result_file")
        with self.assertRaises(MxError) as caught:
            P.pin(run, REC, "transaction")
        self.assertIn("precedes start", str(caught.exception))

    def test_overlapping_speech_is_counted(self):
        segs = copy.deepcopy(dev_segments())
        segs[3]["start_time"] = segs[2]["start_time"] + 100
        run = self.open_run()
        path = self.tmp / "overlap.json"
        path.write_text(json.dumps(page(segs)), encoding="utf-8")
        P.ingest_file(run, path, "tool_result_file")
        snapshot, _folder, _reused = P.pin(run, REC, "transaction")
        self.assertGreaterEqual(snapshot["completeness"]["overlapping_turns"], 1)

    def test_duplicate_recording_is_flagged(self):
        other = "f_dev_copy"
        run = self.open_run(recordings=(REC, other))
        for rec in (REC, other):
            segs = copy.deepcopy(dev_segments())
            for seg in segs:
                seg["segment_uid"] = seg["segment_uid"].replace(REC, rec)
            path = self.tmp / f"{rec}.json"
            path.write_text(json.dumps(page(segs, rec=rec)), encoding="utf-8")
            P.ingest_file(run, path, "tool_result_file")
        first, _f, _r = P.pin(run, REC, "transaction")
        second, _f, _r = P.pin(run, other, "transaction")
        self.assertEqual(first["duplicate_of"], [])
        self.assertEqual(second["duplicate_of"], [REC])

    def test_changed_source_supersedes_and_marks_stale(self):
        first = self.finished_run()
        self.assertEqual(self.mx("history", "--run", first["_dir"], "match")[0], 0)
        self.assertEqual(self.mx("history", "--run", first["_dir"], "commit", "--reviewed-by", "Dana Reviewer")[0], 0)
        segs = copy.deepcopy(dev_segments())
        segs[2]["content"] = "For Cedar Falls, I will not ask the vendor to confirm a technician."
        run = self.open_run(reason="the transcript was regenerated")
        path = self.tmp / "changed.json"
        path.write_text(json.dumps(page(segs, fingerprint="sha256:" + "c" * 64)), encoding="utf-8")
        P.ingest_file(run, path, "tool_result_file")
        code, out, _err = self.mx("pin", "--run", run["_dir"])
        self.assertEqual(code, 0)
        self.assertIn("SOURCE CHANGED", out)
        register = read_json(E.env_root("t-dev") / "register" / "items.json")
        self.assertTrue(register)
        self.assertTrue(all(item["status"] == "stale_source_changed" for item in register.values()))


class Staging(Workspace):

    def test_nothing_outside_the_manifest_is_ingested(self):
        run = self.open_run()
        path = self.tmp / "other.json"
        path.write_text(json.dumps(page(dev_segments(), rec="f_not_in_manifest")), encoding="utf-8")
        with self.assertRaises(MxError) as caught:
            P.ingest_file(run, path, "tool_result_file")
        self.assertIn("not in the frozen manifest", str(caught.exception))

    def test_no_transcript_before_the_freeze(self):
        run = self.open_run(freeze=False)
        with self.assertRaises(MxError) as caught:
            P.ingest_file(run, DEV / "transcript.json", "tool_result_file")
        self.assertIn("freeze", str(caught.exception))

    def test_unlisted_representation_is_refused(self):
        run = self.open_run()
        body = page(dev_segments())
        body["block"] = body["content_type"] = "transaction_polish"
        path = self.tmp / "polish.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(MxError):
            P.ingest_file(run, path, "tool_result_file")

    def test_access_material_is_stripped(self):
        run = self.open_run()
        body = page(dev_segments())
        body["presigned_url"] = "https://bucket.example/audio.mp3?X-Amz-Signature=abc123&Expires=1700000000"
        body["segments"][0]["content"] += " See https://files.example/x?X-Amz-Signature=deadbeef for audio."
        path = self.tmp / "secret.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        _kind, staged = P.ingest_file(run, path, "tool_result_file")
        self.assertNotIn("X-Amz-Signature", staged.read_text(encoding="utf-8"))
        stored = read_json(staged)
        self.assertEqual(stored["sanitized"], ["presigned_url", "signed_url"])
        self.assertIn("[REDACTED signed_url]", stored["segments"][0]["content"])

    def test_sanitize_reports_what_it_removed(self):
        removed = []
        clean = sanitize({"token": "abc", "note": "Bearer abcdefghijklmnopqrstuvwxyz012345", "keep": 1}, removed)
        self.assertEqual(clean["keep"], 1)
        self.assertNotIn("token", clean)
        self.assertIn("[REDACTED bearer]", clean["note"])
        self.assertEqual(sorted(removed), ["bearer", "token"])

    def test_listing_keeps_no_titles(self):
        run = self.open_run(freeze=False)
        listing = {"type": "list", "page": 1, "page_size": 50, "complete": True,
                   "data": [{"id": "f_a", "name": "Private title", "start_at": "2026-12-01T10:00:00", "duration": 1000},
                            {"id": "f_b", "name": "Another title", "start_at": "2026-12-02T10:00:00", "duration": 2000}]}
        path = self.tmp / "listing.json"
        path.write_text(json.dumps(listing), encoding="utf-8")
        kind, count = P.ingest_file(run, path, "tool_result_file")
        self.assertEqual((kind, count), ("listing", 2))
        stored = (self.tmp / "home").rglob("run.json")
        text = "".join(p.read_text(encoding="utf-8") for p in stored)
        self.assertNotIn("Private title", text)
        discovery = E.load_run(run["_dir"])["discovery"]
        self.assertTrue(discovery["exhausted"])
        self.assertEqual(discovery["candidates"]["f_a"]["disposition"], "undecided")

    def test_wrappers_around_a_tool_result(self):
        body = page(dev_segments())
        text = json.dumps(body)
        self.assertEqual(P.extract_payload(text)["file_id"], REC)
        self.assertEqual(P.extract_payload([{"type": "text", "text": text}])["file_id"], REC)
        self.assertEqual(P.extract_payload({"tool_response": {"content": [{"type": "text", "text": text}]}})["file_id"], REC)
        self.assertIsNone(P.extract_payload("not json"))
        self.assertIsNone(P.extract_payload({"unrelated": 1}))


class Exports(Workspace):

    def test_srt_export(self):
        text = ("1\n00:00:01,000 --> 00:00:04,000\nAlex: I will send the cut sheet.\n\n"
                "2\n00:00:05,000 --> 00:00:07,500\nPriya: Thanks.\n")
        out = P.parse_export(text, "f_x", "transaction")
        self.assertEqual([s["speaker"] for s in out["segments"]], ["Alex", "Priya"])
        self.assertEqual(out["segments"][0]["start_time"], 1000)
        self.assertEqual(out["segments"][1]["end_time"], 7500)
        self.assertTrue(all(s["generated_id"] for s in out["segments"]))

    def test_header_export(self):
        text = "00:00:01 Alex\nI will send the cut sheet.\n\n00:00:05 Priya\nThanks.\n"
        out = P.parse_export(text, "f_x", "transaction")
        self.assertEqual(out["segments"][0]["content"], "I will send the cut sheet.")
        self.assertEqual(out["segments"][0]["end_time"], 5000)

    def test_unreadable_export_is_refused(self):
        with self.assertRaises(MxError):
            P.parse_export("just some prose with no times", "f_x", "transaction")

    def test_export_snapshot_marks_generated_ids(self):
        run = self.open_run()
        path = self.tmp / "export.srt"
        path.write_text("1\n00:00:01,000 --> 00:00:04,000\nAlex: I will send the cut sheet today.\n", encoding="utf-8")
        P.ingest_file(run, path, "plaud_export", recording_id=REC)
        snapshot, _folder, _reused = P.pin(run, REC, "transaction")
        self.assertEqual(snapshot["ids"], "generated")
        self.assertEqual(snapshot["capture_fidelity"], "plaud_export")


class Chunks(unittest.TestCase):

    def test_chunks_cover_every_turn_and_keep_ids(self):
        turns = [{"turn": f"T{i + 1:04d}", "text": "word " * 30} for i in range(40)]
        chunks = P.make_chunks(turns, max_chars=600, overlap=2)
        self.assertGreater(len(chunks), 3)
        self.assertEqual(chunks[0]["first"], "T0001")
        self.assertEqual(chunks[-1]["last"], "T0040")
        ids = [t["turn"] for t in turns]
        for before, after in zip(chunks, chunks[1:]):
            self.assertLessEqual(ids.index(after["first"]), ids.index(before["last"]))

    def test_one_long_turn_still_makes_a_chunk(self):
        turns = [{"turn": "T0001", "text": "x" * 5000}, {"turn": "T0002", "text": "short"}]
        chunks = P.make_chunks(turns, max_chars=100, overlap=1)
        self.assertEqual(chunks[0]["first"], "T0001")
        self.assertEqual(chunks[-1]["last"], "T0002")


class Packets(Workspace):

    def test_each_pass_gets_its_own_packet(self):
        run = self.dev_run()
        for name in ("inventory", "draft"):
            folder = E.run_path(run, "packets", name)
            packet = read_json(folder / "packet.json")
            self.assertEqual(packet["pass"], name)
            self.assertEqual(packet["scope"]["project"], "Point-of-sale rollout")
            names = sorted(p.name for p in folder.iterdir())
            self.assertEqual(names, ["chunks.json", "context_pack.json", "instructions.md", "packet.json",
                                     "profile.json", "transcript_R1.md"])
        inventory = (E.run_path(run, "packets", "inventory") / "instructions.md").read_text(encoding="utf-8")
        self.assertNotIn("Worked example", inventory)


if __name__ == "__main__":
    unittest.main()
