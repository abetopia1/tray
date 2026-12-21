#!/usr/bin/env python3
"""Audit gate and audit stamp for the compound plugin.

    audit_state.py gate                    Stop hook. Exit 2 blocks the stop.
    audit_state.py stamp VERDICT [note]    Record PASS, FAIL or WAIVED.
    audit_state.py status                  Print the change set and its stamp.

The change set is every tracked and untracked change between the base ref and
the working tree. Its fingerprint hashes working tree content, so an audit done
before a commit still counts after it.
"""

import hashlib
import json
import os
import subprocess
import sys
import time

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_MIN_LINES = 40
MAX_UNTRACKED_BYTES = 1_000_000
MAX_BLOCKED_KEPT = 50
VERDICTS = ("PASS", "FAIL", "WAIVED")

# User git config can recolour or reroute diff output. These flags pin the format,
# and keep git from running a status inside each submodule.
PLAIN_DIFF = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=dirty"]

# Memory files change after an audit, when retro logs what the audit found.
EXCLUDES = [":(exclude).claude/memory", ":(exclude).claude/agent-memory"]


class GitError(RuntimeError):
    """A git command that the change set depends on failed."""


def git(args, cwd):
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
    except OSError:
        return None
    return proc.stdout if proc.returncode == 0 else None


def repo_root(cwd):
    out = git(["rev-parse", "--show-toplevel"], cwd)
    return out.decode().strip() if out else None


def state_dir(root):
    out = git(["rev-parse", "--absolute-git-dir"], root)
    return os.path.join(out.decode().strip(), "compound") if out else None


def base_ref(root):
    """Merge base with the default branch. Falls back to HEAD, which limits
    the change set to uncommitted work."""
    candidates = []
    explicit = os.environ.get("COMPOUND_BASE")
    if explicit:
        candidates += [explicit, "origin/" + explicit]
    session_base = os.environ.get("CLAUDE_CODE_BASE_REF")
    if session_base:
        candidates += ["origin/" + session_base, session_base]
    head = git(["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"], root)
    if head:
        candidates.append(head.decode().strip())
    candidates += ["origin/main", "origin/master"]

    for ref in candidates:
        merge_base = git(["merge-base", "HEAD", ref], root)
        if merge_base:
            return merge_base.decode().strip()
    if git(["rev-parse", "--verify", "-q", "HEAD"], root):
        return "HEAD"
    return EMPTY_TREE


def tracked_changes(root, base, pathspecs=None):
    """Return [(path, changed line count)] for tracked files that differ from base."""
    out = git(["diff", "--numstat", "-z", *PLAIN_DIFF, base, "--", *(pathspecs or ["."]), *EXCLUDES], root)
    if out is None:
        raise GitError("git diff failed against base %r" % base)
    changes = []
    for row in out.decode("utf-8", "replace").split("\0"):
        parts = row.split("\t", 2)
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        count = (int(added) if added.isdigit() else 1) + (int(deleted) if deleted.isdigit() else 1)
        changes.append((path, count))
    return changes


def untracked_files(root, pathspecs=None):
    out = git(["ls-files", "--others", "--exclude-standard", "-z", "--", *(pathspecs or ["."]), *EXCLUDES], root)
    if out is None:
        raise GitError("git ls-files failed")
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def read_capped(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(MAX_UNTRACKED_BYTES)
    except OSError:
        return b""


def count_lines(path):
    if os.path.islink(path) or os.path.isdir(path):
        return 1
    data = read_capped(path)
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def path_mark(path):
    """Describe a path's working tree state in a form that staging or committing does not change."""
    if os.path.islink(path):
        return "link:" + os.readlink(path)
    if os.path.isdir(path):
        return "dir"
    if not os.path.exists(path):
        return "deleted"
    digest = hashlib.sha256()
    try:
        mode = "x" if os.stat(path).st_mode & 0o111 else "-"
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return "unreadable"
    return mode + digest.hexdigest()


def change_set(root, base):
    """Return (fingerprint, changed line count, changed file list).

    Git is never run inside a nested repository or submodule, because git obeys
    that directory's own config and the config can name commands to execute.
    Such a directory counts as one line. A submodule's mark is its commit pointer
    as the outer repository's diff reports it.
    """
    tracked = dict(tracked_changes(root, base))
    counts = dict(tracked)
    for path in untracked_files(root):
        path = path.rstrip("/")
        counts[path] = count_lines(os.path.join(root, path))

    digest = hashlib.sha256()
    for path in sorted(counts):
        mark = path_mark(os.path.join(root, path))
        if mark == "dir" and path in tracked:
            pointer = git(["diff", *PLAIN_DIFF, base, "--", path], root) or b""
            mark = "dir:" + hashlib.sha256(pointer).hexdigest()
        digest.update(("%s\0%s\n" % (path, mark)).encode("utf-8", "replace"))
    return digest.hexdigest(), sum(counts.values()), sorted(counts)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, path)


def min_lines():
    try:
        return int(os.environ.get("COMPOUND_GATE_MIN_LINES", DEFAULT_MIN_LINES))
    except ValueError:
        return DEFAULT_MIN_LINES


def cmd_gate():
    payload = {}
    if not sys.stdin.isatty():
        try:
            payload = json.load(sys.stdin)
        except ValueError:
            payload = {}
    if not isinstance(payload, dict):
        payload = {}

    if os.environ.get("COMPOUND_GATE", "").lower() in ("off", "0", "false"):
        return 0
    if payload.get("stop_hook_active"):
        return 0

    root = repo_root(payload.get("cwd") or os.getcwd())
    if not root:
        return 0
    store = state_dir(root)
    if not store:
        return 0

    fingerprint, lines, files = change_set(root, base_ref(root))
    if lines < min_lines():
        return 0

    stamp = read_json(os.path.join(store, "audit.json"))
    stamped = stamp.get("fingerprint") == fingerprint
    if stamped and stamp.get("verdict") in ("PASS", "WAIVED"):
        return 0

    # One block per change set. A later stop on a state already blocked goes through.
    gate_path = os.path.join(store, "gate.json")
    blocked = read_json(gate_path).get("blocked")
    blocked = blocked if isinstance(blocked, list) else [blocked] if blocked else []
    if fingerprint in blocked:
        return 0
    write_json(gate_path, {"blocked": (blocked + [fingerprint])[-MAX_BLOCKED_KEPT:]})

    script = os.path.abspath(__file__)
    if stamped and stamp.get("verdict") == "FAIL":
        lead = "The last audit FAILED on this exact change set. Fix its findings, or tell the user plainly what remains open."
    else:
        lead = "%d changed lines across %d files have no passing audit." % (lines, len(files))
    sys.stderr.write(
        "compound audit gate: %s\n"
        "Run the auditor agent on this change (the audit skill has the steps), fix what it finds, "
        "then record the verdict:\n"
        '  python3 "%s" stamp PASS|FAIL "one-line summary"\n'
        "If the change since the last audit is trivial, record why instead and say so in your final message:\n"
        '  python3 "%s" stamp WAIVED "reason"\n' % (lead, script, script)
    )
    return 2


def cmd_stamp(argv):
    if not argv or argv[0].upper() not in VERDICTS:
        sys.stderr.write("usage: audit_state.py stamp PASS|FAIL|WAIVED [note]\n")
        return 64
    verdict = argv[0].upper()
    note = " ".join(argv[1:]).strip()
    if verdict == "WAIVED" and not note:
        sys.stderr.write("WAIVED needs a reason.\n")
        return 64

    root = repo_root(os.getcwd())
    store = state_dir(root) if root else None
    if not store:
        sys.stderr.write("Not inside a git repository.\n")
        return 1

    base = base_ref(root)
    fingerprint, lines, files = change_set(root, base)
    record = {
        "fingerprint": fingerprint,
        "verdict": verdict,
        "note": note,
        "lines": lines,
        "files": len(files),
        "base": base,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    write_json(os.path.join(store, "audit.json"), record)
    with open(os.path.join(store, "audit-log.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    print("audit stamp: %s on %d lines in %d files (%s)" % (verdict, lines, len(files), fingerprint[:12]))
    return 0


def cmd_status():
    root = repo_root(os.getcwd())
    store = state_dir(root) if root else None
    if not store:
        sys.stderr.write("Not inside a git repository.\n")
        return 1
    base = base_ref(root)
    fingerprint, lines, files = change_set(root, base)
    stamp = read_json(os.path.join(store, "audit.json"))
    print(json.dumps({
        "base": base,
        "lines": lines,
        "files": files,
        "fingerprint": fingerprint,
        "gate_min_lines": min_lines(),
        "stamp": stamp or None,
        "stamp_matches": stamp.get("fingerprint") == fingerprint,
    }, indent=2))
    return 0


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    if command == "gate":
        try:
            return cmd_gate()
        except Exception as exc:  # A broken gate must never trap a session.
            sys.stderr.write("compound audit gate skipped: %s\n" % exc)
            return 1
    if command in ("stamp", "status"):
        try:
            return cmd_stamp(argv[2:]) if command == "stamp" else cmd_status()
        except GitError as exc:
            sys.stderr.write("audit_state: %s\n" % exc)
            return 1
    sys.stderr.write(__doc__)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
