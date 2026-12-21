#!/usr/bin/env python3
"""Second opinion on the current change set from an OpenAI model.

    second_opinion.py --dry-run
    second_opinion.py --request "what the user asked for" [--focus "..."]

Sends the diff and the request text to the OpenAI Responses API and prints the
review. Nothing else leaves the machine: no repo name, remote, branch or author.

Exit codes: 0 review printed, 2 nothing to review or bad usage, 3 API or
network failure, 4 the outgoing text looks like it holds a credential.
"""

import argparse
import fnmatch
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit_state  # noqa: E402

DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MAX_CHARS = 150_000

# The cloud proxy swaps this for the real credential. Locally, set OPENAI_API_KEY.
PLACEHOLDER_KEY = "sk-proxy-placeholder"

SECRET_FILES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore",
    "id_rsa*", "id_ed25519*", "credentials*", "secrets.*", "*.tfstate",
]
SECRET_FILE_ALLOW = ["*.example", "*.sample", "*.template"]

# Each pattern avoids a leading \b, which fails after "_" or a digit.
#
# An sk- key needs a run of 20 letters and digits in its tail, which kebab-case
# names such as "task-1234-add-user-export" never have. Straight after a letter
# or digit, as in "task-<hex id>", the run must also mix digits and both cases.
SK_KEY = r"""
    (?<![A-Za-z0-9]) sk- (?=[A-Za-z0-9_-]*[A-Za-z0-9]{20}) [A-Za-z0-9_-]{24,}
  |
    sk-
    (?=[A-Za-z0-9_-]*?
       (?=[A-Za-z0-9]{0,19}[0-9]) (?=[A-Za-z0-9]{0,19}[A-Z]) (?=[A-Za-z0-9]{0,19}[a-z])
       [A-Za-z0-9]{20})
    [A-Za-z0-9_-]{24,}
"""

SECRET_PATTERNS = {
    "OpenAI-style key": re.compile(SK_KEY, re.VERBOSE),
    "AWS access key": re.compile(r"(?<![A-Z0-9])A[KS]IA[0-9A-Z]{16}(?![A-Z0-9])"),
    "GitHub token": re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "Slack token": re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{10,}"),
    "Google API key": re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    "Stripe key": re.compile(r"(?<![A-Za-z0-9])[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"),
    "JWT": re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
}

INSTRUCTIONS = """You are reviewing a change that you did not write. You get the request that \
prompted it and the diff. Report only what you can tie to a line in the diff.

Look for three things:
1. Correctness bugs. Name the input or state that triggers each one.
2. Parts of the request that the change does not deliver.
3. Behaviour the change adds that the request did not ask for and that could do harm.

Leave out style, naming and formatting. If the diff is sound, say so; an invented finding \
costs the author more than a missed one.

For each finding give: severity (blocker, major or minor), file and line, the failure \
scenario, and the smallest fix. End with one line, exactly "VERDICT: PASS" or "VERDICT: FAIL". \
FAIL means at least one blocker or major finding."""


def is_secret_file(path):
    name = os.path.basename(path)
    if any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILE_ALLOW):
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILES)


def collect_diff(root, base, pathspecs):
    """Return (diff text, files included, files held back)."""
    tracked = [path for path, _ in audit_state.tracked_changes(root, base, pathspecs)]
    untracked = audit_state.untracked_files(root, pathspecs)

    included, held_back, chunks = [], [], []

    keep = []
    for path in tracked:
        (held_back if is_secret_file(path) else keep).append(path)
    if keep:
        diff = audit_state.git(["diff", *audit_state.PLAIN_DIFF, base, "--", *keep], root)
        if diff is None:
            raise audit_state.GitError("git diff failed against base %r" % base)
        chunks.append(diff.decode("utf-8", "replace"))
        included += keep

    for path in untracked:
        full = os.path.join(root, path.rstrip("/"))
        if is_secret_file(path):
            held_back.append(path)
            continue
        # A link can point at a file outside the repo, past every check above.
        if os.path.islink(full):
            held_back.append(path + " (symlink)")
            continue
        if os.path.isdir(full):
            held_back.append(path + " (nested repository)")
            continue
        data = audit_state.read_capped(full)
        if b"\0" in data:
            held_back.append(path + " (binary)")
            continue
        lines = data.decode("utf-8", "replace").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        body = "".join("+" + line + "\n" for line in lines)
        chunks.append("diff --git a/%s b/%s\nnew file\n--- /dev/null\n+++ b/%s\n%s" % (path, path, path, body))
        included.append(path)

    return "".join(chunks), included, held_back


FILE_HEADER = re.compile(r"^diff --git a/(.*?) b/", re.MULTILINE)


def find_secrets(text):
    """Return [(where, pattern name)] for credential-shaped strings anywhere in the outgoing text.

    Added, removed and context lines all leave the machine, so all are scanned.
    """
    headers = [(match.start(), match.group(1)) for match in FILE_HEADER.finditer(text)]
    hits = []
    for name, pattern in SECRET_PATTERNS.items():
        for match in pattern.finditer(text):
            where = "the request text"
            for offset, path in headers:
                if offset > match.start():
                    break
                where = path
            if (where, name) not in hits:
                hits.append((where, name))
    return hits


def repo_relative(paths, root):
    """Turn path arguments, given relative to the working directory, into repo-relative paths."""
    real_root = os.path.realpath(root)
    relative = []
    for path in paths:
        rel = os.path.relpath(os.path.realpath(path), real_root)
        if rel == os.pardir or rel.startswith(os.pardir + os.sep):
            raise ValueError("%s is outside the repository" % path)
        relative.append(rel)
    return relative


def extract_text(response):
    if not isinstance(response, dict):
        return ""
    parts = []
    output = response.get("output")
    for item in output if isinstance(output, list) else []:
        content = item.get("content") if isinstance(item, dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") in ("output_text", "text") and isinstance(block.get("text"), str):
                parts.append(block["text"])
    fallback = response.get("output_text")
    return "\n".join(parts) or (fallback if isinstance(fallback, str) else "")


def call_model(base_url, model, prompt, timeout):
    body = json.dumps({"model": model, "instructions": INSTRUCTIONS, "input": prompt}).encode()
    request = urllib.request.Request(
        base_url.rstrip("/") + "/responses",
        data=body,
        headers={
            "Authorization": "Bearer " + (os.environ.get("OPENAI_API_KEY") or PLACEHOLDER_KEY),
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def api_error_message(error):
    try:
        detail = json.load(error)
        message = (detail.get("error") or {}).get("message")
        return message or json.dumps(detail)[:400]
    except (ValueError, AttributeError):
        return str(error.reason)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Second opinion on the current change set from an OpenAI model.")
    parser.add_argument("--request", default="", help="the user's request, in their words")
    parser.add_argument("--request-file", help="read the request from a file")
    parser.add_argument("--focus", default="", help="a question or area for the reviewer to weigh")
    parser.add_argument("--base", help="base ref (default: merge base with the default branch)")
    parser.add_argument("--model", default=os.environ.get("SECOND_OPINION_MODEL") or DEFAULT_MODEL)
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent, send nothing")
    parser.add_argument("paths", nargs="*", help="limit the review to these paths, relative to the working directory")
    args = parser.parse_args(argv)

    root = audit_state.repo_root(os.getcwd())
    if not root:
        sys.stderr.write("second-opinion: not inside a git repository.\n")
        return 2

    base = args.base or audit_state.base_ref(root)
    if audit_state.git(["rev-parse", "-q", "--verify", base + "^{tree}"], root) is None:
        sys.stderr.write("second-opinion: unknown base %r. Nothing sent.\n" % base)
        return 2

    request_text = args.request
    if args.request_file:
        try:
            with open(args.request_file, encoding="utf-8") as handle:
                request_text = handle.read()
        except OSError as error:
            sys.stderr.write("second-opinion: cannot read the request file: %s\n" % error)
            return 2
    request_text = request_text.strip() or "(no request text supplied; review the diff on its own merits)"

    try:
        paths = repo_relative(args.paths, root)
        diff, included, held_back = collect_diff(root, base, paths)
    except (ValueError, audit_state.GitError) as error:
        sys.stderr.write("second-opinion: %s. Nothing sent.\n" % error)
        return 2
    if not diff.strip():
        sys.stderr.write("second-opinion: no changes against %s.\n" % base[:12])
        if held_back:
            sys.stderr.write("  held back: %s\n" % ", ".join(held_back))
        return 2

    head = "REQUEST\n%s\n\n" % request_text
    if args.focus:
        head += "FOCUS\n%s\n\n" % args.focus.strip()
    head += "DIFF (%d files)\n" % len(included)

    truncated = len(diff) > args.max_chars
    prompt = head + (diff[: args.max_chars] + "\n[diff truncated here]\n" if truncated else diff)

    # The scan covers the full text first, so a cut cannot split a key into a
    # head that no longer matches. It then covers the exact text to be sent.
    secrets = find_secrets(head + diff)
    secrets += [hit for hit in find_secrets(prompt) if hit not in secrets]
    if secrets:
        sys.stderr.write("second-opinion: nothing sent. The outgoing text holds what looks like a credential:\n")
        for where, name in secrets:
            sys.stderr.write("  %s: %s\n" % (where, name))
        return 4

    base_url = os.environ.get("OPENAI_BASE_URL") or DEFAULT_BASE_URL
    sys.stderr.write(
        "second-opinion: %s, %d files, %d chars%s -> %s\n"
        % (args.model, len(included), len(prompt), " (truncated)" if truncated else "", base_url)
    )
    if held_back:
        sys.stderr.write("  held back: %s\n" % ", ".join(held_back))

    if args.dry_run:
        for path in included:
            print(path)
        return 0

    try:
        response = call_model(base_url, args.model, prompt, args.timeout)
    except urllib.error.HTTPError as error:
        sys.stderr.write("second-opinion: API error %s: %s\n" % (error.code, api_error_message(error)))
        return 3
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        sys.stderr.write("second-opinion: could not reach %s: %s\n" % (base_url, error))
        return 3
    except ValueError:
        sys.stderr.write("second-opinion: the reply from %s was not JSON.\n" % base_url)
        return 3

    text = extract_text(response)
    if not text:
        status = response.get("status") if isinstance(response, dict) else "unreadable reply"
        sys.stderr.write("second-opinion: the model returned no text (status %s).\n" % status)
        return 3
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
