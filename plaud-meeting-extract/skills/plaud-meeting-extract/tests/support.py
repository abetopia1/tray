"""Shared fixtures. Every test runs in a throwaway MX_HOME and uses the development case only."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

import mx  # noqa: E402
import mx_eval  # noqa: E402
from mxlib import env as E  # noqa: E402
from mxlib import history as H  # noqa: E402
from mxlib import plaud as P  # noqa: E402
from mxlib.util import read_json, write_json  # noqa: E402

DEV = SKILL / "benchmark" / "dev" / "vendor-technician"
REC = "f_dev_vendor_technician"


def page(segments, offset=0, total=None, fingerprint="sha256:" + "a" * 64, rec=REC, cursor=None):
    """A Plaud-shaped transcript page."""
    total = len(segments) if total is None else total
    return {"schema_version": "1", "file_id": rec, "block": "transaction", "content_type": "transaction",
            "content_fingerprint": fingerprint, "offset": offset, "total": total, "returned": len(segments),
            "limit": 500, "next_cursor": cursor, "complete": offset + len(segments) >= total, "segments": segments}


class Workspace(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mx-test-"))
        self._saved = {k: os.environ.get(k) for k in ("MX_HOME", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")}
        os.environ["MX_HOME"] = str(self.tmp / "home")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-test"
        os.environ.pop("CLAUDE_SESSION_ID", None)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    # Command line, in process

    def mx(self, *args):
        """Run one mx command. Returns (exit code, stdout, stderr)."""
        return self._call(mx.main, args)

    def ev(self, *args):
        return self._call(mx_eval.main, args)

    def _call(self, main, args):
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                main([str(a) for a in args])
            except SystemExit as exc:
                code = exc.code or 0
        return code, out.getvalue(), err.getvalue()

    # Environments and runs

    def new_env(self, env_id="t-dev", profile="fuzzys-toast"):
        if not (E.env_root(env_id) / "environment.json").exists():
            E.env_init(env_id, "Test Employer", "Point-of-sale rollout", "test-account",
                       str(self.tmp / "published" / env_id), "America/Chicago", profile)
            pack = read_json(DEV / "context_pack.json")
            pack["environment_id"] = env_id
            write_json(E.env_root(env_id) / "context" / "context_pack.json", pack)
        return env_id

    def open_run(self, env_id="t-dev", recordings=(REC,), reason=None, caps=None, freeze=True):
        """Start a run, bind each recording on the user's confirmation and freeze the manifest."""
        self.new_env(env_id)
        run = E.run_start(env_id, reason, caps or {}, "test-model")
        for rec in recordings:
            note = E.clarification_add(env_id, run["run_id"], "Is this recording in scope?", "yes", [rec], "individual")
            E.bind(run, rec, "yes", "yes", "user_confirmation_individual", "Test fixture", clarification_id=note["id"])
            E.manifest_add_source(run, rec, ["transaction"])
        if freeze:
            E.manifest_freeze(run, "test recordings")
        return run

    def dev_run(self, env_id="t-dev", reason=None, caps=None):
        """Take the development case up to its two packets."""
        run = self.open_run(env_id, reason=reason, caps=caps)
        case = read_json(DEV / "case.json")["recordings"][0]
        run["discovery"]["candidates"][REC].update(start_at=case["start_at"], duration_ms=case["duration_ms"])
        E.save_run(run)
        P.ingest_file(run, DEV / "transcript.json", "tool_result_file")
        P.pin(run, REC, "transaction")
        H.rerun_guard(run)
        P.build_packets(run)
        return E.load_run(run["_dir"])

    def reference(self, run, name):
        text = (DEV / "reference" / f"{name}.json").read_text(encoding="utf-8")
        return json.loads(text.replace("{{RUN_ID}}", run["run_id"]).replace("{{ENV_ID}}", run["environment_id"]))

    def write_passes(self, run):
        """Write the reference inventory and draft, validate both and seed reconciliation."""
        for name in ("inventory", "draft"):
            write_json(Path(run["_dir"]) / "passes" / f"{name}.json", self.reference(run, name))
            code, out, _err = self.mx("validate", "--run", run["_dir"], name)
            self.assertEqual(code, 0, out)
        code, out, err = self.mx("reconcile-prepare", "--run", run["_dir"])
        self.assertEqual(code, 0, out + err)

    def write_final(self, run, records=None, dispositions=None):
        folder = Path(run["_dir"]) / "reconcile"
        write_json(folder / "records.json", records if records is not None else self.reference(run, "records"))
        write_json(folder / "dispositions.json", dispositions if dispositions is not None else self.reference(run, "dispositions"))

    def final_codes(self, run, records=None, dispositions=None):
        """Validate final records. Returns (exit code, set of error codes)."""
        self.write_final(run, records, dispositions)
        code, _out, _err = self.mx("validate", "--run", run["_dir"], "final")
        report = read_json(Path(run["_dir"]) / "checks" / "final.json")
        return code, {e["code"] for e in report["errors"]}

    def finished_run(self, env_id="t-dev", reason=None):
        """A run taken through final validation, rendering and finish."""
        run = self.dev_run(env_id, reason=reason)
        self.write_passes(run)
        code, errors = self.final_codes(run)
        self.assertEqual((code, errors), (0, set()))
        self.assertEqual(self.mx("render", "--run", run["_dir"])[0], 0)
        self.assertEqual(self.mx("run-finish", "--run", run["_dir"])[0], 0)
        return E.load_run(run["_dir"])

    def record(self, doc, rid):
        return next(r for r in doc["records"] if r["id"] == rid)


def hook(script, event, home):
    """Run one hook script with a simulated event on stdin. Returns the parsed output, or None."""
    env = dict(os.environ, MX_HOME=str(home))
    done = subprocess.run([sys.executable, str(SCRIPTS / script)], input=json.dumps(event), capture_output=True,
                          text=True, env=env, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout) if done.stdout.strip() else None


def dev_segments():
    return read_json(DEV / "transcript.json")["segments"]
