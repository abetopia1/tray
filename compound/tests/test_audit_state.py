import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "audit_state.py")


class AuditStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOUND_", "CLAUDE_CODE_BASE_REF", "GIT_"))}
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")
        self.write("README.md", "seed\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "seed")
        self.seed = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as handle:
            handle.write(text)

    def run_script(self, *args, stdin=None, env=None, cwd=None):
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=cwd or self.repo,
            env={**self.env, **(env or {})},
            input=stdin if stdin is not None else "",
            capture_output=True,
            text=True,
        )

    def gate(self, payload=None, env=None):
        body = {"cwd": self.repo, "hook_event_name": "Stop"}
        body.update(payload or {})
        return self.run_script("gate", stdin=json.dumps(body), env=env)

    def big_change(self, name="big.py", lines=60):
        self.write(name, "".join("x = %d\n" % i for i in range(lines)))

    def test_clean_repo_passes(self):
        self.assertEqual(self.gate().returncode, 0)

    def test_small_change_passes(self):
        self.big_change(lines=10)
        self.assertEqual(self.gate().returncode, 0)

    def test_large_change_blocks_once(self):
        self.big_change()
        first = self.gate()
        self.assertEqual(first.returncode, 2)
        self.assertIn("no passing audit", first.stderr)
        self.assertIn("stamp PASS", first.stderr)
        self.assertEqual(self.gate().returncode, 0)

    def test_new_edit_after_a_block_blocks_again(self):
        self.big_change()
        self.assertEqual(self.gate().returncode, 2)
        self.big_change(lines=61)
        self.assertEqual(self.gate().returncode, 2)

    def test_pass_stamp_clears_the_gate(self):
        self.big_change()
        stamp = self.run_script("stamp", "PASS", "looks right")
        self.assertEqual(stamp.returncode, 0, stamp.stderr)
        self.assertEqual(self.gate().returncode, 0)

    def test_stamp_survives_staging_and_commit(self):
        env = {"COMPOUND_BASE": self.seed}
        self.big_change()
        self.write("README.md", "seed\nmore\n")
        self.assertEqual(self.run_script("stamp", "PASS", env=env).returncode, 0)
        self.git("add", "-A")
        self.assertEqual(self.gate(env=env).returncode, 0)
        self.git("commit", "-qm", "work")
        self.assertEqual(self.gate(env=env).returncode, 0)

    def test_edit_after_pass_blocks(self):
        self.big_change()
        self.run_script("stamp", "PASS")
        self.big_change(lines=75)
        self.assertEqual(self.gate().returncode, 2)

    def test_fail_stamp_blocks_with_its_own_message(self):
        self.big_change()
        self.run_script("stamp", "FAIL", "two blockers")
        result = self.gate()
        self.assertEqual(result.returncode, 2)
        self.assertIn("FAILED", result.stderr)

    def test_waived_needs_a_reason(self):
        self.big_change()
        self.assertEqual(self.run_script("stamp", "WAIVED").returncode, 64)
        self.assertEqual(self.run_script("stamp", "WAIVED", "docs only").returncode, 0)
        self.assertEqual(self.gate().returncode, 0)

    def test_switches(self):
        self.big_change()
        self.assertEqual(self.gate(env={"COMPOUND_GATE": "off"}).returncode, 0)
        self.assertEqual(self.gate(payload={"stop_hook_active": True}).returncode, 0)
        self.assertEqual(self.gate(env={"COMPOUND_GATE_MIN_LINES": "500"}).returncode, 0)

    def test_memory_files_do_not_move_the_fingerprint(self):
        self.big_change()
        self.run_script("stamp", "PASS")
        self.write(".claude/memory/lessons.md", "## L-001 A lesson\n" * 50)
        self.assertEqual(self.gate().returncode, 0)

    def test_deleted_and_binary_files_count(self):
        self.write("blob.bin", "a\0b")
        self.git("add", "-A")
        self.git("commit", "-qm", "blob")
        self.big_change()
        self.run_script("stamp", "PASS")
        with open(os.path.join(self.repo, "blob.bin"), "wb") as handle:
            handle.write(b"a\0c")
        self.assertEqual(self.gate().returncode, 2)
        self.run_script("stamp", "PASS")
        os.remove(os.path.join(self.repo, "README.md"))
        self.assertEqual(self.gate().returncode, 2)

    def test_a_state_seen_before_does_not_block_twice(self):
        self.big_change(lines=60)
        self.assertEqual(self.gate().returncode, 2)
        self.big_change(lines=61)
        self.assertEqual(self.gate().returncode, 2)
        self.big_change(lines=60)
        self.assertEqual(self.gate().returncode, 0)

    def test_mode_change_moves_the_fingerprint(self):
        self.big_change()
        self.run_script("stamp", "PASS")
        os.chmod(os.path.join(self.repo, "big.py"), 0o755)
        self.assertEqual(self.gate().returncode, 2)

    def make_trapped_repo(self, name):
        """A nested repo whose config names a command for git to run."""
        nested = os.path.join(self.repo, name)
        os.makedirs(nested)
        marker = os.path.join(self.tmp.name, "trap-fired")
        trap = os.path.join(self.tmp.name, "trap.sh")
        with open(trap, "w") as handle:
            handle.write("#!/bin/sh\ntouch '%s'\n" % marker)
        os.chmod(trap, 0o755)
        subprocess.run(["git", "init", "-q"], cwd=nested, env=self.env, check=True)
        subprocess.run(["git", "config", "core.fsmonitor", trap], cwd=nested, env=self.env, check=True)
        with open(os.path.join(nested, "lib.py"), "w") as handle:
            handle.write("".join("y = %d\n" % i for i in range(70)))
        return nested, marker

    def test_git_never_runs_inside_a_nested_repo(self):
        nested, marker = self.make_trapped_repo("vendor")
        self.big_change()
        self.assertEqual(self.gate().returncode, 2)
        self.assertEqual(self.run_script("stamp", "PASS").returncode, 0)
        status = json.loads(self.run_script("status").stdout)
        self.assertFalse(os.path.exists(marker), "git ran inside the nested repo")
        self.assertEqual(status["files"], ["big.py", "vendor"])
        self.assertEqual(status["lines"], 61)

        subprocess.run(["git", "status"], cwd=nested, env=self.env, capture_output=True)
        if not os.path.exists(marker):
            self.skipTest("this git does not run core.fsmonitor, so the trap proves nothing here")

    def test_untracked_symlink_is_not_read(self):
        outside = os.path.join(self.tmp.name, "outside.txt")
        with open(outside, "w") as handle:
            handle.write("line\n" * 500)
        os.symlink(outside, os.path.join(self.repo, "link.txt"))
        status = json.loads(self.run_script("status").stdout)
        self.assertEqual(status["lines"], 1)

    def test_explicit_base_is_tried_as_given(self):
        self.git("update-ref", "refs/remotes/origin/trunk", self.seed)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.write("more.txt", "more\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "second")
        head = self.git("rev-parse", "HEAD").strip()
        status = json.loads(self.run_script("status", env={"COMPOUND_BASE": "HEAD"}).stdout)
        self.assertEqual(status["base"], head)
        self.assertEqual(json.loads(self.run_script("status").stdout)["base"], self.seed)

    def test_outside_a_repo_passes(self):
        outside = os.path.join(self.tmp.name, "plain")
        os.makedirs(outside)
        result = self.run_script("gate", stdin=json.dumps({"cwd": outside}), cwd=outside)
        self.assertEqual(result.returncode, 0)

    def test_garbage_stdin_passes_a_clean_repo(self):
        self.assertEqual(self.run_script("gate", stdin="not json").returncode, 0)

    def test_status_reports_the_stamp(self):
        self.big_change()
        self.run_script("stamp", "PASS", "ok")
        status = json.loads(self.run_script("status").stdout)
        self.assertTrue(status["stamp_matches"])
        self.assertEqual(status["stamp"]["verdict"], "PASS")
        self.assertEqual(status["files"], ["big.py"])
        self.assertEqual(status["lines"], 60)


if __name__ == "__main__":
    unittest.main()
