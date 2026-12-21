import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "second_opinion.py")

REVIEW = "1. major, calc.py:2, divides by zero when b is 0.\nVERDICT: FAIL"


class FakeOpenAI(http.server.BaseHTTPRequestHandler):
    requests = []
    status = 200
    reply = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": REVIEW}]}]}

    raw = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        type(self).requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        payload = type(self).raw if type(self).raw is not None else json.dumps(type(self).reply).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class SecondOpinionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = "http://127.0.0.1:%d/v1" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeOpenAI.requests = []
        FakeOpenAI.status = 200
        FakeOpenAI.raw = None
        FakeOpenAI.reply = SecondOpinionTest.ok_reply()
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "secret-project-name")
        os.makedirs(self.repo)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOUND_", "CLAUDE_CODE_BASE_REF", "GIT_", "OPENAI_", "SECOND_OPINION_"))}
        self.env.update({"OPENAI_BASE_URL": self.base_url, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")
        self.write("calc.py", "def div(a, b):\n    return a // b\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "seed")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def ok_reply():
        return {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": REVIEW}]}]}

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", newline="") as handle:
            handle.write(text)

    def run_script(self, *args, cwd=None):
        return subprocess.run([sys.executable, SCRIPT, *args], cwd=cwd or self.repo, env=self.env, capture_output=True, text=True)

    def fake_key(self):
        return "sk-" + "a1B2c3D4" * 4

    def assert_blocked(self, result):
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertNotIn(self.fake_key(), result.stderr)
        self.assertEqual(FakeOpenAI.requests, [])

    def test_sends_diff_and_request_and_prints_the_review(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        self.write("notes.txt", "new untracked file\n")
        result = self.run_script("--request", "Make div return a float", "--focus", "edge cases", "--model", "test-model")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), REVIEW)

        self.assertEqual(len(FakeOpenAI.requests), 1)
        sent = FakeOpenAI.requests[0]
        self.assertEqual(sent["path"], "/v1/responses")
        self.assertTrue(sent["auth"].startswith("Bearer "))
        self.assertEqual(sent["body"]["model"], "test-model")
        self.assertIn("VERDICT: PASS", sent["body"]["instructions"])
        prompt = sent["body"]["input"]
        self.assertIn("Make div return a float", prompt)
        self.assertIn("edge cases", prompt)
        self.assertIn("+    return a / b", prompt)
        self.assertIn("+new untracked file\n", prompt)
        self.assertNotIn("+new untracked file\n+\n", prompt)
        self.assertNotIn("secret-project-name", json.dumps(sent["body"]))
        self.assertNotIn("example.invalid", json.dumps(sent["body"]))

    def test_dry_run_sends_nothing(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["calc.py"])
        self.assertEqual(FakeOpenAI.requests, [])

    def test_credential_on_an_added_line_stops_the_send(self):
        self.write("config.py", 'API_KEY = "%s"\n' % self.fake_key())
        result = self.run_script("--request", "add config")
        self.assert_blocked(result)
        self.assertIn("config.py", result.stderr)

    def commit_file_with_key(self):
        self.write("settings.py", 'NAME = "a"\nAPI_KEY = "%s"\nMODE = "x"\n' % self.fake_key())
        self.git("add", "-A")
        self.git("commit", "-qm", "settings")

    def test_credential_on_a_removed_line_stops_the_send(self):
        self.commit_file_with_key()
        self.write("settings.py", 'NAME = "a"\nMODE = "x"\n')
        result = self.run_script("--request", "drop the key")
        self.assert_blocked(result)
        self.assertIn("settings.py", result.stderr)

    def test_credential_on_a_context_line_stops_the_send(self):
        self.commit_file_with_key()
        self.write("settings.py", 'NAME = "b"\nAPI_KEY = "%s"\nMODE = "x"\n' % self.fake_key())
        self.assert_blocked(self.run_script("--request", "rename"))

    def test_credential_survives_no_git_config(self):
        self.git("config", "color.ui", "always")
        self.git("config", "diff.external", "false")
        self.write("calc.py", 'KEY = "%s"\n' % self.fake_key())
        self.assert_blocked(self.run_script("--request", "x"))

    def test_credential_after_odd_line_breaks_stops_the_send(self):
        self.write("odd.txt", "a\rb\x0c" + self.fake_key() + "\rc")
        self.assert_blocked(self.run_script("--request", "x"))

    def test_credential_in_the_request_text_stops_the_send(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        result = self.run_script("--request", "use " + self.fake_key())
        self.assert_blocked(result)
        self.assertIn("the request text", result.stderr)

    def test_key_that_straddles_the_cut_stops_the_send(self):
        self.write("pad.txt", "x" * 400 + "\n" + self.fake_key() + "\n")
        for cut in range(380, 470, 6):
            FakeOpenAI.requests = []
            self.assert_blocked(self.run_script("--request", "x", "--max-chars", str(cut)))

    def test_pattern_edges(self):
        aws = "AKIA" + "ABCDEFGH12345678"
        github = "ghp_" + "a1B2c3D4e5" * 4
        blocked = [
            "token_" + self.fake_key(),
            "x%3D" + self.fake_key(),
            "9" + self.fake_key(),
            aws + "_SUFFIX",
            "prefix_" + github,
            "-----BEGIN PGP PRIVATE KEY " + "BLOCK-----",
            "-----BEGIN OPENSSH PRIVATE " + "KEY-----",
        ]
        for text in blocked:
            FakeOpenAI.requests = []
            self.write("edge.txt", text + "\n")
            result = self.run_script("--request", "x")
            self.assertEqual(result.returncode, 4, text[:12])
            self.assertEqual(FakeOpenAI.requests, [])

    def test_ordinary_names_are_not_credentials(self):
        ordinary = [
            ".mask-image-something-long-enough-here { }",
            ".task-list-item-container-wrapper-inner { }",
            "task-1234-Add-user-export-endpoint",
            "risk-assessment-matrix-2024-Q3-final.md",
            'data-testid="task-row-42-Edit-button-primary"',
            "--sk-color-primary-background-hover-state: red;",
            "task-550e8400e29b41d4a716446655440000",
            "disk-by_uuid_some_long_snake_case_identifier",
        ]
        self.write("ordinary.txt", "\n".join(ordinary) + "\n")
        result = self.run_script("--request", "x")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_key_shapes(self):
        shapes = [
            "sk-" + "a1b2c3d4" * 6,
            "sk-proj-" + "Ab1_" * 3 + "Zx9Qw8Er7Ty6Ui5Op4As3" + "-Df2",
            "sk-ant-api03-" + "Qw8Er7Ty6Ui5Op4As3Df2Gh1" + "_-x",
        ]
        for text in shapes:
            FakeOpenAI.requests = []
            self.write("edge.txt", 'KEY = "%s"\n' % text)
            result = self.run_script("--request", "x")
            self.assertEqual(result.returncode, 4, text[:10])
            self.assertEqual(FakeOpenAI.requests, [])

    def test_nested_repo_is_held_back(self):
        nested = os.path.join(self.repo, "vendor")
        os.makedirs(nested)
        subprocess.run(["git", "init", "-q"], cwd=nested, env=self.env, check=True)
        with open(os.path.join(nested, "lib.py"), "w") as handle:
            handle.write("NESTED-CONTENT\n")
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        result = self.run_script("--request", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("vendor/ (nested repository)", result.stderr)
        self.assertNotIn("NESTED-CONTENT", FakeOpenAI.requests[0]["body"]["input"])

    def test_untracked_symlink_is_held_back(self):
        outside = os.path.join(self.tmp.name, "outside.txt")
        with open(outside, "w") as handle:
            handle.write("OUTSIDE-CONTENT\n")
        os.symlink(outside, os.path.join(self.repo, "settings.txt"))
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        result = self.run_script("--request", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("settings.txt (symlink)", result.stderr)
        self.assertNotIn("OUTSIDE-CONTENT", FakeOpenAI.requests[0]["body"]["input"])

    def test_paths_resolve_from_the_working_directory(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        self.write("pkg/calc.py", "x = 1\n")
        self.write("pkg/new.py", "y = 1\n")
        pkg = os.path.join(self.repo, "pkg")
        self.assertEqual(self.run_script("--dry-run", "calc.py", cwd=pkg).stdout.split(), ["pkg/calc.py"])
        self.assertEqual(sorted(self.run_script("--dry-run", ".", cwd=pkg).stdout.split()), ["pkg/calc.py", "pkg/new.py"])
        self.assertEqual(self.run_script("--dry-run", "../calc.py", cwd=pkg).stdout.split(), ["calc.py"])
        outside = self.run_script("--dry-run", "../..", cwd=pkg)
        self.assertEqual(outside.returncode, 2)
        self.assertIn("outside the repository", outside.stderr)

    def test_unknown_base_sends_nothing(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        self.write("notes.txt", "untracked\n")
        result = self.run_script("--request", "x", "--base", "no-such-ref")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown base", result.stderr)
        self.assertEqual(FakeOpenAI.requests, [])

    def test_missing_request_file(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        result = self.run_script("--request-file", os.path.join(self.tmp.name, "absent.txt"))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(FakeOpenAI.requests, [])

    def test_unreadable_replies_exit_3(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        for raw in (b"<html>busy</html>", b"[1, 2]", b'"text"', b'{"output": ["x", {"content": "y"}]}', b"{}"):
            FakeOpenAI.raw = raw
            result = self.run_script("--request", "x")
            self.assertEqual(result.returncode, 3, raw)
            self.assertNotIn("Traceback", result.stderr)

    def test_secret_files_are_held_back(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        self.write(".env.local", "TOKEN=not-a-pattern-match\n")
        self.write(".env.local.example", "TOKEN=\n")
        result = self.run_script("--request", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("held back: .env.local", result.stderr)
        prompt = FakeOpenAI.requests[0]["body"]["input"]
        self.assertNotIn("not-a-pattern-match", prompt)
        self.assertIn(".env.local.example", prompt)

    def test_api_error_is_reported(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        FakeOpenAI.status = 429
        FakeOpenAI.reply = {"error": {"message": "You have no credits remaining."}}
        result = self.run_script("--request", "x")
        self.assertEqual(result.returncode, 3)
        self.assertIn("API error 429: You have no credits remaining.", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_no_changes(self):
        self.assertEqual(self.run_script("--request", "x").returncode, 2)

    def test_long_diff_is_truncated(self):
        self.write("calc.py", "".join("v%d = %d\n" % (i, i) for i in range(2000)))
        result = self.run_script("--request", "x", "--max-chars", "500")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("(truncated)", result.stderr)
        self.assertIn("[diff truncated here]", FakeOpenAI.requests[0]["body"]["input"])

    def test_path_limit(self):
        self.write("calc.py", "def div(a, b):\n    return a / b\n")
        self.write("other.py", "y = 1\n")
        result = self.run_script("--dry-run", "other.py")
        self.assertEqual(result.stdout.split(), ["other.py"])


if __name__ == "__main__":
    unittest.main()
